#!/usr/bin/env python3
"""路线 C：Overpass 按需下载，默认输出 .osm（也支持转成 .osm.pbf）。

适合只处理某个小范围、又不想在本地准备整省数据的场景。
默认只生成 Overpass QL，加 --fetch 才会联网下载并保存。

注意：递归取出的节点用 out body，保留标签和元数据，避免上传时误删服务器标签。
"""

import argparse
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from josm_assistant.common import find_osmium, output_format_for

DEFAULT_ENDPOINT = "https://overpass-api.de/api/interpreter"
REMARK_RE = re.compile(r"<remark>(.*?)</remark>", re.IGNORECASE | re.DOTALL)


def build_query(bbox, keys, timeout, types="nwr"):
    left, bottom, right, top = bbox
    statements = []
    for key in keys:
        escaped = key.replace('"', '\\"')
        if types == "nwr":
            statements.append('  nwr["%s"](%s,%s,%s,%s);' % (escaped, bottom, left, top, right))
        else:
            statements.append('  way["%s"](%s,%s,%s,%s);' % (escaped, bottom, left, top, right))
            statements.append('  relation["%s"](%s,%s,%s,%s);' % (escaped, bottom, left, top, right))
    body = "\n".join(statements)
    return ("[out:xml][timeout:%d];\n(\n%s\n);\nout body;\n>;\nout body qt;\n"
            % (timeout, body))


def validate_overpass_xml(payload):
    """校验 Overpass 返回是否为有效 OSM XML 且不含超时/限流 remark 报错。"""
    head = payload[:512].lstrip()
    if not (head.startswith(b"<?xml") or b"<osm" in head):
        return "返回内容不是有效 OSM XML（可能是 Overpass 限流或 HTML 错误页）"
    text = payload.decode("utf-8", errors="replace")
    match = REMARK_RE.search(text)
    if match:
        remark = match.group(1).strip()
        lower = remark.lower()
        if any(word in lower for word in ("error", "timed out", "timeout", "memory", "abort")):
            return "Overpass 返回错误 remark：" + remark
    return None


def main():
    parser = argparse.ArgumentParser(
        description="Overpass 按 bbox + 标签下载，默认输出 .osm（也支持 .osm.pbf）")
    parser.add_argument("--bbox", required=True,
                        help="left,bottom,right,top，例如 110.3,18.1,110.5,18.3")
    parser.add_argument("-o", "--output",
                        help="输出 .osm（--fetch 时默认 overpass_result.osm）或 .osm.pbf")
    parser.add_argument("--key", action="append", default=[],
                        help="标签 key，可重复；默认 natural/landuse/water/waterway")
    parser.add_argument("--types", choices=("nwr", "wr"), default="nwr",
                        help="查询对象类型：nwr（含独立节点，默认）或 wr（仅 way+relation）")
    parser.add_argument("--timeout", type=int, default=180, help="Overpass 超时秒数")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="Overpass 服务地址")
    parser.add_argument("--fetch", action="store_true", help="联网下载并保存；默认只打印查询")
    parser.add_argument("--no-verify", action="store_true", help="跳过 check-refs -r 校验")
    args = parser.parse_args()

    parts = [p.strip() for p in args.bbox.split(",")]
    if len(parts) != 4:
        parser.error("--bbox 需要 left,bottom,right,top 四个数")
    try:
        bbox = tuple(float(p) for p in parts)
    except ValueError:
        parser.error("--bbox 含非数字")
    if not (-180 <= bbox[0] < bbox[2] <= 180 and -90 <= bbox[1] < bbox[3] <= 90):
        parser.error("--bbox 坐标范围不合法")

    keys = args.key or ["natural", "landuse", "water", "waterway"]
    query = build_query(bbox, keys, args.timeout, types=args.types)

    print("技术路线：Overpass 按需下载")
    print("标签 key：%s（对象类型：%s）" % (", ".join(keys), args.types))
    print("--- Overpass QL ---")
    print(query)
    print("-------------------")

    if not args.fetch:
        print("只生成查询。把上面的 QL 粘到 JOSM 的 Overpass 下载窗口即可；")
        print("或加 --fetch [-o 输出路径.osm] 直接下载保存。")
        return 0

    target = Path(args.output) if args.output else Path("overpass_result.osm")
    try:
        out_format = output_format_for(target)
    except ValueError as exc:
        parser.error(str(exc))

    osmium = find_osmium()
    if out_format != "osm" and osmium is None:
        parser.error("找不到 osmium，无法把下载结果转成 PBF")

    print("向 %s 请求数据 ..." % args.endpoint, flush=True)
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(args.endpoint, data=data,
                                 headers={"User-Agent": "josm-quick-filter/1.0"})
    with urllib.request.urlopen(req, timeout=args.timeout + 30) as resp:
        payload = resp.read()
    if not payload.strip():
        print("服务返回空数据")
        return 1

    err = validate_overpass_xml(payload)
    if err:
        print("! " + err)
        return 1

    target.parent.mkdir(parents=True, exist_ok=True)
    if out_format == "osm":
        target.write_bytes(payload)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "overpass.osm"
            xml_path.write_bytes(payload)
            cmd = [osmium, "cat", "-O", "-f", out_format, "-o", str(target), str(xml_path)]
            print("+ " + " ".join(cmd))
            rc = subprocess.run(cmd).returncode
            if rc != 0:
                return rc

    if not args.no_verify and osmium:
        print("引用完整性检查（含 relation 成员）：")
        rc = subprocess.run([osmium, "check-refs", "-r", str(target)]).returncode
        if rc != 0:
            print("! check-refs -r 失败，退出码 %d" % rc)
            return rc

    print("完成：%s，%.2f MB" % (target, target.stat().st_size / 1024 / 1024))
    print("JOSM 打开后照常编辑、Ctrl+S 保存与上传；本文件保留了标签与元数据。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
