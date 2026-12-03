#!/usr/bin/env python3
"""把大体积 OSM PBF / OSM 简化成小体积 .osm（默认）或 .osm.pbf，供 JOSM 快速编辑并上传变更集。

默认输出原生 .osm (XML)，JOSM 无需任何插件即可直接打开、Ctrl+S 保存与上传变更集；
若显式指定 -o xxx.osm.pbf，也可输出 PBF（但在 JOSM 中直接保存 PBF 需启用 pbf 插件）。
全程保留 id/version/timestamp/changeset/uid/user 和全部标签，只做两件事：
  1. 可选的空间切片（osmium extract，smart 策略保证 way 引用完整）
  2. 按标签过滤（osmium tags-filter，默认补齐被引用对象）
不导出 GeoJSON、shapefile 等非 OSM 格式。
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PRESETS = {
    "road": ["nw/highway", "r/type=restriction"],
    "building": ["a/building", "n/building"],
    "water": ["nw/waterway", "nw/natural=water", "r/natural=water"],
    "rail": ["nw/railway", "r/type=route"],
    "poi": ["n/amenity", "n/shop", "n/office", "n/tourism"],
    "boundary": ["r/boundary=administrative", "nw/boundary=administrative"],
    "area": ["a/natural", "a/landuse", "a/water", "a/waterway"],
}

PBF_FORMAT = "pbf,pbf_compression=zlib,pbf_compression_level=9,pbf_dense_nodes=true"
OSM_SUFFIXES = (".osm.pbf", ".osm.xml", ".pbf", ".osm", ".xml")


def strip_osm_suffix(path):
    """去掉常见 OSM 复合扩展名，返回基础文件名（不含目录）。"""
    name = path.name
    lower = name.lower()
    for suffix in OSM_SUFFIXES:
        if lower.endswith(suffix):
            return name[:-len(suffix)]
    return path.stem


def output_format_for(target):
    """根据输出路径后缀返回 osmium 格式参数，只允许 .osm 与 .pbf/.osm.pbf。"""
    lower = target.name.lower()
    if lower.endswith(".osm"):
        return "osm"
    if lower.endswith(".pbf"):
        return PBF_FORMAT
    raise ValueError("输出必须是 .osm 或 .osm.pbf，本工具不导出其他格式：" + target.name)


def log(msg):
    print(msg, flush=True)


def run(cmd, dry_run=False):
    log("+ " + " ".join(str(c) for c in cmd))
    if dry_run:
        return 0
    proc = subprocess.run([str(c) for c in cmd], text=True, capture_output=True)
    if proc.stdout.strip():
        log(proc.stdout.rstrip())
    if proc.stderr.strip():
        print(proc.stderr.rstrip(), file=sys.stderr, flush=True)
    return proc.returncode


def find_osmium():
    """探测 osmium 可执行文件：先查 PATH / OSMIUM_BIN，再查 Miniforge/conda 常见位置。"""
    found = shutil.which("osmium")
    if found:
        return found

    candidates = []
    env_bin = os.environ.get("OSMIUM_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    for key in ("CONDA_PREFIX", "MAMBA_ROOT_PREFIX", "CONDA_ROOT"):
        root = os.environ.get(key)
        if root:
            candidates += [Path(root) / "Library" / "bin" / "osmium.exe",
                           Path(root) / "bin" / "osmium"]
    for root in (Path.home(), Path("D:/"), Path("C:/")):
        for name in ("Miniforge3", "miniforge3", "Miniconda3", "miniconda3",
                     "Anaconda3", "anaconda3"):
            candidates.append(root / name / "Library" / "bin" / "osmium.exe")
            candidates.append(root / name / "bin" / "osmium")

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def parse_bbox(text):
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("--bbox 需要 left,bottom,right,top 四个数")
    try:
        vals = [float(p) for p in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--bbox 含有非数字") from exc
    left, bottom, right, top = vals
    if not (-180 <= left < right <= 180 and -90 <= bottom < top <= 90):
        raise argparse.ArgumentTypeError("--bbox 坐标范围不合法")
    return ",".join(parts)


def load_expr_file(path):
    result = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line:
                result.append(line)
    return result


def build_commands(args, source, target, out_format, workdir, osmium):
    """返回按顺序执行的命令。空间切片用临时 PBF 提速，标签过滤按目标格式输出。"""
    cmds = []
    filter_input = source

    if args.bbox or args.polygon:
        sliced = Path(workdir) / "sliced.osm.pbf"
        cmd = [osmium, "extract", "-O", "-s", "smart", "-f", PBF_FORMAT, "-o", sliced]
        if args.bbox:
            cmd += ["-b", args.bbox]
        else:
            cmd += ["-p", args.polygon]
        cmd += [source]
        cmds.append(cmd)
        filter_input = sliced

    cmd = [osmium, "tags-filter", "-O", "-f", out_format, "-o", target, filter_input]
    if args.expr_file:
        cmd += ["-e", args.expr_file]
    else:
        cmd += args.exprs
    cmds.append(cmd)
    return cmds


def verify(target, osmium):
    proc = subprocess.run([osmium, "fileinfo", "-e", "-j", str(target)],
                          text=True, capture_output=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        log("! fileinfo 读取失败：" + proc.stderr.strip())
        return
    info = json.loads(proc.stdout)

    def get(dotted, default=None):
        if dotted in info:
            return info[dotted]
        cur = info
        for key in dotted.split("."):
            if not isinstance(cur, dict) or key not in cur:
                return default
            cur = cur[key]
        return cur

    size = get("file.size")
    counts = get("data.count", {}) or {}
    log("")
    log("输出体检：")
    log("  文件        : %s" % target)
    if size is not None:
        log("  大小        : %.2f MB" % (int(size) / 1024 / 1024))
    log("  节点/way/关系: %s / %s / %s" % (
        counts.get("nodes", "?"), counts.get("ways", "?"), counts.get("relations", "?")))

    version = get("data.metadata.all_objects.version")
    if version is None:
        version = get("metadata.all_objects.version")
    if version is True or version == "yes":
        log("  版本元数据  : 完整（可上传）")
    else:
        log("  ! 版本元数据缺失或只覆盖部分对象，请勿直接上传")

    log("")
    log("引用完整性检查：")
    run([osmium, "check-refs", target])


def main():
    parser = argparse.ArgumentParser(
        description="简化 OSM PBF / OSM 供 JOSM 快速编辑上传；默认输出 .osm")
    parser.add_argument("input", help="输入 .osm.pbf 或 .osm 文件")
    parser.add_argument("-o", "--output",
                        help="输出 .osm（默认：<输入前缀>_<预设或filtered>.osm）或 .osm.pbf")
    parser.add_argument("--preset", choices=sorted(PRESETS), help="内置要素预设")
    parser.add_argument("--expr", action="append", default=[],
                        help="osmium 过滤表达式，可重复；与 --preset 叠加")
    parser.add_argument("--expr-file", help="逐行存放过滤表达式的文件，# 开头为注释")
    parser.add_argument("--bbox", type=parse_bbox, help="先按 left,bottom,right,top 切片")
    parser.add_argument("--polygon", help="先按 geojson / poly / osm 多边形切片")
    parser.add_argument("--dry-run", action="store_true", help="只打印命令，不执行")
    parser.add_argument("--no-verify", action="store_true", help="跳过体检与引用检查")
    args = parser.parse_args()

    if args.bbox and args.polygon:
        parser.error("--bbox 与 --polygon 不能同时使用")
    if args.polygon and not Path(args.polygon).is_file():
        parser.error("多边形文件不存在：" + args.polygon)
    if args.expr_file and not Path(args.expr_file).is_file():
        parser.error("表达式文件不存在：" + args.expr_file)

    exprs = list(PRESETS.get(args.preset, [])) + args.expr
    if args.expr_file:
        exprs += load_expr_file(args.expr_file)
    if not exprs:
        parser.error("至少需要 --preset、--expr 或 --expr-file 之一")
    args.exprs = exprs

    source = Path(args.input)
    if not source.is_file():
        parser.error("输入文件不存在：" + str(source))

    if args.output:
        target = Path(args.output)
    else:
        suffix_tag = args.preset or "filtered"
        target = source.with_name(f"{strip_osm_suffix(source)}_{suffix_tag}.osm")

    try:
        out_format = output_format_for(target)
    except ValueError as exc:
        parser.error(str(exc))

    if target.exists() and not args.dry_run:
        log("提示：输出文件已存在，osmium 会用 -O 覆盖它")

    osmium = find_osmium()
    if osmium is None and not args.dry_run:
        log("! 找不到 osmium。请先安装 osmium-tool：")
        log("  WSL2 / Debian / Ubuntu : sudo apt install osmium-tool")
        log("  conda (含 Windows)     : conda install -c conda-forge osmium-tool")
        return 2
    if osmium is None:
        osmium = "osmium"  # dry-run 只打印命令，无须真实路径

    log("使用 osmium：" + osmium)
    log("表达式：" + ", ".join(exprs))
    if out_format == "osm":
        log("输出：%s（OSM XML，JOSM 免插件直接打开、Ctrl+S 保存与上传）" % target)
    else:
        log("输出：%s（OSM PBF；在 JOSM 中直接 Ctrl+S 写回需启用 pbf 插件）" % target)

    workdir = tempfile.mkdtemp(prefix="josm-filter-") if (args.bbox or args.polygon) else str(target.parent)
    try:
        for cmd in build_commands(args, source, target, out_format, workdir, osmium):
            rc = run(cmd, args.dry_run)
            if rc != 0:
                log("! 命令失败，退出码 %d" % rc)
                return rc
        if not args.dry_run and not args.no_verify:
            verify(target, osmium)
    finally:
        if workdir != str(target.parent) and os.path.isdir(workdir):
            for item in Path(workdir).iterdir():
                item.unlink()
            os.rmdir(workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
