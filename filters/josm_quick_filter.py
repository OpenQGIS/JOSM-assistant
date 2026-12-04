#!/usr/bin/env python3
"""路线 A（主入口）：把大体积 OSM PBF / OSM 简化成 .osm（默认）或 .osm.pbf。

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
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from josm_assistant.common import (
    PBF_FORMAT,
    ensure_distinct_paths,
    find_osmium,
    load_expr_file,
    load_presets,
    log,
    output_format_for,
    report_osm_health,
    run_cmd,
    strip_osm_suffix,
    warn_josm_pending_actions,
)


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
    if args.expr_file and not args.preset and not args.expr:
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

    report_osm_health(target, log_fn=log)

    log("")
    log("引用完整性检查（含 relation 成员）：")
    rc = run_cmd([osmium, "check-refs", "-r", target])
    if rc != 0:
        log("! 引用完整性检查发现缺失对象（退出码 %d），请检查是否因空间切片导致跨边界 relation 残缺。" % rc)
    return rc


def print_presets(presets):
    log("可用预设（位于 presets/*.txt，可用 --preset 多次叠加）：")
    for name in sorted(presets):
        log("  %-10s -> %s" % (name, ", ".join(presets[name])))


def main():
    presets = load_presets()
    parser = argparse.ArgumentParser(
        description="简化 OSM PBF / OSM 供 JOSM 快速编辑上传；默认输出 .osm")
    parser.add_argument("input", nargs="?", help="输入 .osm.pbf 或 .osm 文件")
    parser.add_argument("-o", "--output",
                        help="输出 .osm（默认：<输入前缀>_<预设或filtered>.osm）或 .osm.pbf")
    parser.add_argument("--preset", action="append", default=[], choices=sorted(presets),
                        help="内置要素预设，可重复叠加（如 --preset area --preset road）")
    parser.add_argument("--list-presets", action="store_true",
                        help="列出所有可用预设及其过滤表达式后退出")
    parser.add_argument("--expr", action="append", default=[],
                        help="osmium 过滤表达式，可重复；与 --preset 叠加")
    parser.add_argument("--expr-file", help="逐行存放过滤表达式的文件，# 开头为注释")
    parser.add_argument("--bbox", type=parse_bbox, help="先按 left,bottom,right,top 切片")
    parser.add_argument("--polygon", help="先按 geojson / poly / osm 多边形切片")
    parser.add_argument("--dry-run", action="store_true", help="只打印命令，不执行")
    parser.add_argument("--no-verify", action="store_true", help="跳过体检与引用检查")
    args = parser.parse_args()

    if args.list_presets:
        print_presets(presets)
        return 0

    if not args.input:
        parser.error("需要输入文件 input（查看预设请用 --list-presets）")
    if args.bbox and args.polygon:
        parser.error("--bbox 与 --polygon 不能同时使用")
    if args.polygon and not Path(args.polygon).is_file():
        parser.error("多边形文件不存在：" + args.polygon)
    if args.expr_file and not Path(args.expr_file).is_file():
        parser.error("表达式文件不存在：" + args.expr_file)

    exprs = []
    for preset_name in args.preset:
        exprs += presets[preset_name]
    exprs += args.expr
    if args.expr_file:
        exprs += load_expr_file(args.expr_file)
    if not exprs:
        parser.error("至少需要 --preset、--expr 或 --expr-file 之一")
    # 去重同时保持顺序
    args.exprs = list(dict.fromkeys(exprs))

    source = Path(args.input)
    if not source.is_file():
        parser.error("输入文件不存在：" + str(source))

    if args.output:
        target = Path(args.output)
    else:
        suffix_tag = "_".join(args.preset) if args.preset else "filtered"
        target = source.with_name(f"{strip_osm_suffix(source)}_{suffix_tag}.osm")

    try:
        out_format = output_format_for(target)
        ensure_distinct_paths(source, target)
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

    if not args.dry_run:
        warn_josm_pending_actions(source)
        target.parent.mkdir(parents=True, exist_ok=True)

    log("使用 osmium：" + osmium)
    log("表达式：" + ", ".join(args.exprs))
    if out_format == "osm":
        log("输出：%s（OSM XML，JOSM 免插件直接打开、Ctrl+S 保存与上传）" % target)
    else:
        log("输出：%s（OSM PBF；在 JOSM 中直接 Ctrl+S 写回需启用 pbf 插件）" % target)

    workdir = tempfile.mkdtemp(prefix="josm-filter-") if (args.bbox or args.polygon) else str(target.parent)
    try:
        for cmd in build_commands(args, source, target, out_format, workdir, osmium):
            rc = run_cmd(cmd, args.dry_run)
            if rc != 0:
                log("! 命令失败，退出码 %d" % rc)
                return rc
        if not args.dry_run and not args.no_verify:
            verify_rc = verify(target, osmium)
            if verify_rc:
                return verify_rc
    finally:
        if workdir != str(target.parent) and os.path.isdir(workdir):
            for item in Path(workdir).iterdir():
                item.unlink()
            os.rmdir(workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
