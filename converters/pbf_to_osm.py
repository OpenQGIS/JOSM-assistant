#!/usr/bin/env python3
"""把 .osm.pbf 转成 JOSM 原生可读写上传的 .osm (XML)，无需安装 JOSM 的 pbf 插件。

用法：
    python converters/pbf_to_osm.py D:/JOSM-data/hainan_area.osm.pbf
    python converters/pbf_to_osm.py D:/JOSM-data/hainan_area.osm.pbf -o D:/JOSM-data/hainan_area.osm
"""

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from josm_assistant.common import convert_osm, is_xml_header, log, strip_osm_suffix


def main():
    ap = argparse.ArgumentParser(
        description="把 .osm.pbf 转成 JOSM 免插件可直接保存上传的 .osm (XML)")
    ap.add_argument("source", help="输入 .osm.pbf 文件")
    ap.add_argument("-o", "--output", help="输出 .osm 文件，默认同目录同名换后缀")
    ap.add_argument("--no-verify", action="store_true", help="跳过 check-refs 校验")
    args = ap.parse_args()

    source = Path(args.source).expanduser().resolve()
    if not source.is_file():
        log("! 输入文件不存在：" + str(source))
        return 2

    default_target = source.with_name(strip_osm_suffix(source) + ".osm")
    target = Path(args.output).expanduser().resolve() if args.output else default_target
    if not target.name.lower().endswith(".osm"):
        log("! 输出必须是 .osm，实际：" + target.name)
        return 2

    if is_xml_header(source):
        log("! 输入文件看起来已经是 XML，不需要从 PBF 转换。")
        return 2

    rc = convert_osm(source, target, "osm", verify_refs=not args.no_verify)
    if rc == 0:
        log("这个文件可直接用 JOSM 打开、Ctrl+S 保存与上传变更集（无需 pbf 插件）。")
    return rc


if __name__ == "__main__":
    sys.exit(main())
