"""把 JOSM 另存出来的 .osm (XML) 转回 .osm.pbf，无需安装 JOSM 的 pbf 插件。

工作流：JOSM 编辑 -> File > Save As 选 OSM Server file (*.osm) -> 跑本脚本 -> 得到 .osm.pbf

用法：
    python osm_to_pbf.py D:/JOSM-data/hainan_edit.osm
    python osm_to_pbf.py D:/JOSM-data/hainan_edit.osm -o D:/JOSM-data/hainan_small.osm.pbf
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from josm_quick_filter import PBF_FORMAT, find_osmium, strip_osm_suffix


def log(msg):
    print(msg, flush=True)


def run(cmd):
    log("  $ " + " ".join(str(x) for x in cmd))
    return subprocess.run(cmd, check=False).returncode


def is_xml_header(source):
    with source.open("rb") as f:
        head = f.read(64)
    return head.lstrip().startswith(b"<?xml") or b"<osm" in head


def convert_osm(source, target, out_format, verify_refs=True):
    """使用 osmium cat 进行 OSM/PBF 无损格式转换，并可选做 check-refs 引用检查。"""
    osmium = find_osmium()
    if not osmium:
        log("! 找不到 osmium。请用 D:/Miniforge3/Library/bin/osmium.exe，或设置 OSMIUM_BIN 环境变量。")
        return 2

    log("输入：" + str(source) + " (%.2f MB)" % (source.stat().st_size / 1024 / 1024))
    log("输出：" + str(target))
    log("使用：" + osmium)

    target.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="osm-convert-")
    try:
        ext = ".osm" if out_format == "osm" else ".osm.pbf"
        tmp = Path(tmpdir) / ("converted" + ext)
        log("转换中 ...")
        rc = run([osmium, "cat", "-O", "-f", out_format, "-o", str(tmp), str(source)])
        if rc != 0:
            log("! 转换失败，退出码 %d" % rc)
            return rc

        if verify_refs:
            log("校验引用完整性 ...")
            rc = run([osmium, "check-refs", str(tmp)])
            if rc != 0:
                log("! check-refs 失败，退出码 %d" % rc)
                return rc

        shutil.move(str(tmp), str(target))
        log("完成：%s (%.2f MB)" % (target, target.stat().st_size / 1024 / 1024))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return 0


def main():
    ap = argparse.ArgumentParser(description="JOSM 导出的 .osm (XML) 转回可编辑上传的 .osm.pbf")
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
