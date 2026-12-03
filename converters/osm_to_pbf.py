#!/usr/bin/env python3
"""把 JOSM 另存出来的 .osm (XML) 转回 .osm.pbf，无需安装 JOSM 的 pbf 插件。

工作流：JOSM 编辑 -> File > Save As 选 OSM Server file (*.osm) -> 跑本脚本 -> 得到 .osm.pbf

用法：
    python converters/osm_to_pbf.py D:/JOSM-data/hainan_edit.osm
    python converters/osm_to_pbf.py D:/JOSM-data/hainan_edit.osm -o D:/JOSM-data/hainan_small.osm.pbf
"""

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from josm_assistant.common import (
    PBF_FORMAT,
    convert_osm,
    is_xml_header,
    log,
    strip_osm_suffix,
)


def main():
    ap = argparse.ArgumentParser(description="JOSM 导出的 .osm (XML) 转回 .osm.pbf")
    ap.add_argument("source", help="输入 .osm / .osm.xml (XML 文本，JOSM 另存为得到)")
    ap.add_argument("-o", "--output", help="输出 .osm.pbf，默认同目录同名换后缀")
    ap.add_argument("--no-verify", action="store_true", help="跳过 check-refs 校验")
    args = ap.parse_args()

    source = Path(args.source).expanduser().resolve()
    if not source.is_file():
        log("! 输入文件不存在：" + str(source))
        return 2

    default_target = source.with_name(strip_osm_suffix(source) + ".osm.pbf")
    target = Path(args.output).expanduser().resolve() if args.output else default_target
    if target.suffix.lower() != ".pbf":
        log("! 输出必须是 .osm.pbf，实际：" + target.name)
        return 2

    if not is_xml_header(source):
        log("! 输入文件看起来不是 XML（开头不是 <?xml 或 <osm）。")
        log("  如果它本来就是 PBF，不需要转换，直接改名为 .osm.pbf 即可。")
        return 2

    rc = convert_osm(source, target, PBF_FORMAT, verify_refs=not args.no_verify)
    if rc == 0:
        log("这个文件可直接用 JOSM 打开；若要在 JOSM 中 Ctrl+S 直接写回 PBF，需启用 pbf 插件。")
    return rc


if __name__ == "__main__":
    sys.exit(main())
