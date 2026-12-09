#!/usr/bin/env python3
"""路线 C：Overpass 按需下载，默认输出 .osm（也支持转成 .osm.pbf）。

适合只处理某个小范围、又不想在本地准备整省数据的场景。
默认只生成 Overpass QL，加 --fetch 才会联网下载并保存。

注意：
  - 使用 (._;>;); out meta; 按标准 type+ID 升序一次性去重输出标签与完整元数据（version/timestamp/changeset/uid/user），
    确保 JOSM 可直接编辑上传、osmium check-refs 可直接校验，且不会误删服务器标签。
  - 按标签或预设精准拉取要素及其引用节点，避免像全范围下载那样把孤立无标签空点一并拉下来。
"""

import argparse
import gzip
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from josm_assistant.common import (
    dedupe_osm_xml_versions,
    find_osmium,
    load_presets,
    log,
    output_format_for,
    report_osm_health,
    strip_osm_suffix,
)

DEFAULT_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)
DEFAULT_ENDPOINT = DEFAULT_ENDPOINTS[0]
REMARK_RE = re.compile(r"<remark>(.*?)</remark>", re.IGNORECASE | re.DOTALL)
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}


def _format_tag_clause(expr):
    """把 key、key=val 或 key=v1,v2 转为 Overpass 标签过滤器。"""
    if "=" not in expr:
        k = expr.replace('"', '\\"')
        return '["%s"]' % k
    k, raw_v = expr.split("=", 1)
    k = k.replace('"', '\\"')
    vals = [v.strip() for v in raw_v.split(",") if v.strip()]
    if len(vals) == 1:
        v = vals[0].replace('"', '\\"')
        return '["%s"="%s"]' % (k, v)
    pattern = "|".join(re.escape(v).replace('"', '\\"') for v in vals)
    return '["%s"~"^(%s)$"]' % (k, pattern)


def _osmium_expr_to_overpass(expr, bbox_str):
    """把 osmium 预设表达式（如 a/natural=wood,scrub、nw/highway）转为 Overpass 语句列表。"""
    if "/" in expr:
        prefix, tag_expr = expr.split("/", 1)
    else:
        prefix, tag_expr = "nwr", expr
    clause = _format_tag_clause(tag_expr)

    # osmium 类型前缀：n=node, w=way, r=relation, a=area(way+relation)
    want_n = "n" in prefix
    want_w = "w" in prefix or "a" in prefix
    want_r = "r" in prefix or "a" in prefix

    if want_n and want_w and want_r:
        return [f"  nwr{clause}({bbox_str});"]
    stmts = []
    if want_n:
        stmts.append(f"  node{clause}({bbox_str});")
    if want_w:
        stmts.append(f"  way{clause}({bbox_str});")
    if want_r:
        stmts.append(f"  relation{clause}({bbox_str});")
    return stmts


def build_query(bbox, keys, timeout, types="nwr", preset_exprs=None, with_shared_ways=False):
    left, bottom, right, top = bbox
    bbox_str = f"{bottom},{left},{top},{right}"
    statements = []
    for expr in (preset_exprs or []):
        statements.extend(_osmium_expr_to_overpass(expr, bbox_str))
    for key in keys:
        clause = _format_tag_clause(key)
        if types == "nwr":
            statements.append(f"  nwr{clause}({bbox_str});")
        else:
            statements.append(f"  way{clause}({bbox_str});")
            statements.append(f"  relation{clause}({bbox_str});")
    # 去重保序
    statements = list(dict.fromkeys(statements))
    body = "\n".join(statements)
    if with_shared_ways:
        return (
            "[out:xml][timeout:%d];\n"
            "(\n%s\n)->.target;\n"
            "(.target; .target >;)->.down;\n"
            "way(bn.down)->.shared_ways;\n"
            "(.down; .shared_ways; .shared_ways >;);\n"
            "out meta;\n"
            % (timeout, body)
        )
    return ("[out:xml][timeout:%d];\n(\n%s\n);\n(._;>;);\nout meta;\n"
            % (timeout, body))


def validate_overpass_xml(payload):
    """校验 Overpass 返回是否为有效 OSM XML 且不含超时/限流 remark 报错。"""
    head = payload[:512].lstrip()
    if b"<osm" not in head:
        return "返回内容不是有效 OSM XML（可能是 Overpass 限流或 HTML/XHTML 错误页）"
    if b"</osm>" not in payload[-256:]:
        return "OSM XML 不完整（缺少 </osm> 结束标签，可能是传输中途截断）"
    text = payload.decode("utf-8", errors="replace")
    match = REMARK_RE.search(text)
    if match:
        remark = match.group(1).strip()
        lower = remark.lower()
        if any(word in lower for word in ("error", "timed out", "timeout", "memory", "abort")):
            return "Overpass 返回错误 remark：" + remark
    return None


def parse_grid(text):
    """解析 --grid COLS×ROWS（如 2x2、3x2）。"""
    m = re.fullmatch(r"\s*(\d+)\s*[xX×]\s*(\d+)\s*", text)
    if not m:
        raise argparse.ArgumentTypeError("--grid 格式应为 列x行，例如 2x2 或 3x3")
    cols, rows = int(m.group(1)), int(m.group(2))
    if cols < 1 or rows < 1 or cols * rows > 100:
        raise argparse.ArgumentTypeError("--grid 行列须 >= 1 且总块数 <= 100")
    return cols, rows


def split_bbox(bbox, cols, rows):
    """把 (left, bottom, right, top) 均分为 rows 行 × cols 列子范围。"""
    left, bottom, right, top = bbox
    lons = [round(left + (right - left) * i / cols, 6) for i in range(cols + 1)]
    lats = [round(bottom + (top - bottom) * j / rows, 6) for j in range(rows + 1)]
    lons[0], lons[-1] = left, right
    lats[0], lats[-1] = bottom, top
    tiles = []
    for r in range(rows):
        for c in range(cols):
            tiles.append((r, c, (lons[c], lats[r], lons[c + 1], lats[r + 1])))
    return tiles


def fetch_overpass(endpoints, query, timeout, retries=3):
    """请求 Overpass（gzip 流式传输 + 实时进度），遇 429/5xx/超时/remark 自动退避并轮换镜像重试。"""
    if isinstance(endpoints, str):
        endpoints = (endpoints,)
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_err = None
    for attempt in range(1, retries + 2):
        endpoint = endpoints[(attempt - 1) % len(endpoints)]
        if attempt > 1 and len(endpoints) > 1:
            log(f"    切换镜像：{endpoint}")
        req = urllib.request.Request(
            endpoint,
            data=data,
            headers={
                "User-Agent": "josm-quick-filter/1.3",
                "Accept-Encoding": "gzip",
            },
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout + 30) as resp:
                chunks = []
                received = 0
                next_report = 1024 * 1024
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    received += len(chunk)
                    if received >= next_report:
                        log(f"    传输中：已接收 {received / 1024 / 1024:.1f} MB ({time.monotonic() - t0:.1f}s)")
                        next_report += 1024 * 1024
                raw = b"".join(chunks)
                is_gz = resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b"
                payload = gzip.decompress(raw) if is_gz else raw
                elapsed = time.monotonic() - t0
                if is_gz and received > 0:
                    log(f"    传输完成：压缩 {received / 1024 / 1024:.2f} MB → XML {len(payload) / 1024 / 1024:.2f} MB（{elapsed:.1f}s）")
            if not payload.strip():
                last_err = "服务返回空数据"
            else:
                err = validate_overpass_xml(payload)
                if err is None:
                    return payload
                last_err = err
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}: {exc.reason}"
            if exc.code not in RETRYABLE_HTTP_CODES:
                raise RuntimeError(last_err) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ssl.SSLCertVerificationError):
                if len(endpoints) == 1:
                    raise RuntimeError(
                        "HTTPS 证书校验失败（当前 Python 可能缺少系统根证书，建议改用 Miniforge/Conda Python）："
                        + str(exc.reason)
                    ) from exc
                last_err = f"HTTPS 证书校验失败：{exc.reason}"
            else:
                last_err = f"网络错误：{exc.reason}"
        except (TimeoutError, OSError) as exc:
            last_err = f"连接超时或中断：{exc}"

        if attempt <= retries:
            wait_sec = min(5 * (2 ** (attempt - 1)), 30)
            log(f"  ! 第 {attempt} 次请求失败（{last_err}），{wait_sec} 秒后重试 ...")
            time.sleep(wait_sec)
    raise RuntimeError(f"连续 {retries + 1} 次请求失败：{last_err}")


def main():
    presets = load_presets()
    parser = argparse.ArgumentParser(
        description="Overpass 按 bbox + 预设/标签下载（支持网格分块断点续传与本地合并），默认输出 .osm")
    parser.add_argument("--bbox",
                        help="left,bottom,right,top，例如 110.3,18.1,110.5,18.3")
    parser.add_argument("-o", "--output",
                        help="输出 .osm（--fetch 时默认 overpass_result.osm）或 .osm.pbf")
    parser.add_argument("--preset", action="append", default=[], choices=sorted(presets),
                        help="内置要素预设（复用 presets/*.txt），可重复叠加")
    parser.add_argument("--list-presets", action="store_true",
                        help="列出所有可用预设后退出")
    parser.add_argument("--key", action="append", default=[],
                        help="标签过滤（支持 key、key=val、key=v1,v2），可重复；未指定预设和 key 时默认 natural/landuse/water/waterway")
    parser.add_argument("--types", choices=("nwr", "wr"), default="nwr",
                        help="--key 查询对象类型：nwr（含独立节点，默认）或 wr（仅 way+relation）")
    parser.add_argument("--grid", type=parse_grid, default=(1, 1),
                        help="网格分块拉取再本地 osmium merge 合并，如 2x2、3x3（适合整省专题数据，默认 1x1 不分块）")
    parser.add_argument("--cache-dir",
                        help="分块缓存目录（默认输出同目录 .overpass_cache_<文件名>；中断后重跑自动断点续传）")
    parser.add_argument("--keep-cache", action="store_true",
                        help="分块合并成功后保留缓存目录（默认成功后自动清理）")
    parser.add_argument("--delay", type=float, default=3.0,
                        help="分块请求之间的礼貌等待秒数（默认 3.0，避免触发 Overpass 限流）")
    parser.add_argument("--retries", type=int, default=3,
                        help="单次/单块遇 429/502/504/超时时的重试次数（默认 3）")
    parser.add_argument("--clip", action="store_true",
                        help="合并后按 --bbox 用 osmium extract -s smart 裁剪外省超大 relation 多余成员，显著减小体积")
    parser.add_argument("--with-shared-ways", action="store_true",
                        help="通过 Overpass way(bn) 额外补拉与目标要素共用节点的父 way（如与用地粘连的道路/边界），避免 JOSM 删面时误删共用节点导致上传 412 冲突")
    parser.add_argument("--timeout", type=int, default=180, help="Overpass 超时秒数")
    parser.add_argument("--endpoint", default=None,
                        help="指定单个 Overpass 服务地址；默认自动在多镜像间故障转移")
    parser.add_argument("--fetch", action="store_true", help="联网下载并保存；默认只打印查询")
    parser.add_argument("--no-verify", action="store_true", help="跳过健康检查与 check-refs -r 校验")
    args = parser.parse_args()

    if args.list_presets:
        print("可用预设（位于 presets/*.txt，可用 --preset 多次叠加）：")
        for name in sorted(presets):
            print("  %-10s -> %s" % (name, ", ".join(presets[name])))
        return 0

    if not args.bbox:
        parser.error("需要 --bbox（查看预设请用 --list-presets）")

    parts = [p.strip() for p in args.bbox.split(",")]
    if len(parts) != 4:
        parser.error("--bbox 需要 left,bottom,right,top 四个数")
    try:
        bbox = tuple(float(p) for p in parts)
    except ValueError:
        parser.error("--bbox 含非数字")
    if not (-180 <= bbox[0] < bbox[2] <= 180 and -90 <= bbox[1] < bbox[3] <= 90):
        parser.error("--bbox 坐标范围不合法")

    preset_exprs = []
    for preset_name in args.preset:
        preset_exprs.extend(presets[preset_name])
    keys = args.key if (args.key or preset_exprs) else ["natural", "landuse", "water", "waterway"]
    cols, rows = args.grid
    is_chunked = cols * rows > 1
    query = build_query(
        bbox, keys, args.timeout, types=args.types, preset_exprs=preset_exprs,
        with_shared_ways=args.with_shared_ways)

    print("技术路线：Overpass 按需下载（out meta 去重，不拉取孤立空点）")
    if args.preset:
        print("要素预设：%s" % ", ".join(args.preset))
    if keys:
        print("标签规则：%s（对象类型：%s）" % (", ".join(keys), args.types))
    if args.with_shared_ways:
        print("共点保护：已开启 --with-shared-ways（通过 way(bn) 补拉共用节点的父 way，防止误删共用节点）")
    if is_chunked:
        print("分块网格：%dx%d（共 %d 块，串行拉取 + 断点续传 + 本地 osmium merge 去重合并）" % (
            cols, rows, cols * rows))
    else:
        print("--- Overpass QL ---")
        print(query)
        print("-------------------")

    if not args.fetch:
        if is_chunked:
            print("分块子范围预览：")
            for idx, (r, c, sub_bbox) in enumerate(split_bbox(bbox, cols, rows), 1):
                print("  [%d/%d] tile_%d_%d: %s,%s,%s,%s" % (
                    idx, cols * rows, r, c, sub_bbox[0], sub_bbox[1], sub_bbox[2], sub_bbox[3]))
            print("加 --fetch [-o 输出路径.osm] 即可开始分块下载并自动合并。")
        else:
            print("只生成查询。把上面的 QL 粘到 JOSM 的 Overpass 下载窗口即可；")
            print("或加 --fetch [-o 输出路径.osm] 直接下载保存。")
        return 0

    target = Path(args.output) if args.output else Path("overpass_result.osm")
    try:
        out_format = output_format_for(target)
    except ValueError as exc:
        parser.error(str(exc))

    osmium = find_osmium()
    if (out_format != "osm" or is_chunked or args.clip) and osmium is None:
        parser.error("找不到 osmium，无法完成分块合并、裁剪或 PBF 转换")

    endpoints = (args.endpoint,) if args.endpoint else DEFAULT_ENDPOINTS
    target.parent.mkdir(parents=True, exist_ok=True)

    if not is_chunked:
        log("向 %s 请求数据 ..." % endpoints[0])
        try:
            payload = fetch_overpass(endpoints, query, args.timeout, retries=args.retries)
        except RuntimeError as exc:
            log("! " + str(exc))
            return 1

        if out_format == "osm":
            target.write_bytes(payload)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                xml_path = Path(tmp) / "overpass.osm"
                xml_path.write_bytes(payload)
                cmd = [osmium, "cat", "-O", "-f", out_format, "-o", str(target), str(xml_path)]
                log("+ " + " ".join(cmd))
                rc = subprocess.run(cmd).returncode
                if rc != 0:
                    return rc
    else:
        cache_dir = Path(args.cache_dir) if args.cache_dir else (
            target.parent / f".overpass_cache_{strip_osm_suffix(target)}"
        )
        cache_dir.mkdir(parents=True, exist_ok=True)
        tiles = split_bbox(bbox, cols, rows)
        tile_paths = []
        total = len(tiles)
        log("分块缓存目录：%s（如中途失败，重跑同命令自动断点续传）" % cache_dir)

        for idx, (r, c, sub_bbox) in enumerate(tiles, 1):
            tile_path = cache_dir / f"tile_{r}_{c}.osm"
            tile_paths.append(tile_path)
            if tile_path.is_file() and tile_path.stat().st_size > 0:
                if validate_overpass_xml(tile_path.read_bytes()) is None:
                    log("[%d/%d] 复用已有缓存：%s (%.2f MB)" % (
                        idx, total, tile_path.name, tile_path.stat().st_size / 1024 / 1024))
                    continue

            sub_query = build_query(
                sub_bbox, keys, args.timeout, types=args.types, preset_exprs=preset_exprs,
                with_shared_ways=args.with_shared_ways)
            log("[%d/%d] 拉取 %s (%s,%s,%s,%s) ..." % (
                idx, total, tile_path.name, sub_bbox[0], sub_bbox[1], sub_bbox[2], sub_bbox[3]))
            try:
                payload = fetch_overpass(endpoints, sub_query, args.timeout, retries=args.retries)
            except RuntimeError as exc:
                log("! 分块 %s 拉取失败：%s" % (tile_path.name, exc))
                log("  已完成的分块保留在 %s，稍后重跑同一命令即可断点续传。" % cache_dir)
                return 1

            tmp_tile = tile_path.with_suffix(".osm.tmp")
            tmp_tile.write_bytes(payload)
            tmp_tile.replace(tile_path)
            log("    已保存 %s (%.2f MB)" % (tile_path.name, tile_path.stat().st_size / 1024 / 1024))

            if idx < total and args.delay > 0:
                time.sleep(args.delay)

        log("正在用 osmium merge 合并去重 %d 个分块 ..." % total)
        cmd = [osmium, "merge", "-O", "-f", out_format, "-o", str(target)] + [str(p) for p in tile_paths]
        log("+ " + " ".join(cmd))
        rc = subprocess.run(cmd).returncode
        if rc != 0:
            log("! osmium merge 失败，退出码 %d（分块缓存已保留在 %s）" % (rc, cache_dir))
            return rc

        if not args.keep_cache:
            shutil.rmtree(cache_dir, ignore_errors=True)

    if args.clip:
        log("按目标 bbox 裁剪外围超大 relation 多余成员（smart 策略保留完整 way）...")
        bbox_arg = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}"
        clipped_tmp = target.with_name(target.name + ".clip.tmp")
        cmd = [osmium, "extract", "-O", "-s", "smart", "-b", bbox_arg,
               "-f", out_format, "-o", str(clipped_tmp), str(target)]
        log("+ " + " ".join(cmd))
        rc = subprocess.run(cmd).returncode
        if rc != 0:
            if clipped_tmp.exists():
                clipped_tmp.unlink()
            log("! osmium extract 裁剪失败，退出码 %d" % rc)
            return rc
        clipped_tmp.replace(target)

    if not args.no_verify:
        if out_format == "osm":
            log("输出体检：")
            stats = report_osm_health(target, log_fn=log)
            if stats and stats.get("duplicate_ids", 0) > 0:
                removed = dedupe_osm_xml_versions(target)
                log("  已自动去重 %d 条跨块并发编辑产生的旧版本重复记录" % removed)
        if osmium:
            log("引用完整性检查（含 relation 成员）：")
            rc = subprocess.run([osmium, "check-refs", "-r", str(target)]).returncode
            if rc != 0:
                log("! check-refs -r 失败，退出码 %d" % rc)
                return rc

    log("完成：%s，%.2f MB" % (target, target.stat().st_size / 1024 / 1024))
    log("JOSM 打开后照常编辑、Ctrl+S 保存与上传；本文件保留了标签与元数据。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
