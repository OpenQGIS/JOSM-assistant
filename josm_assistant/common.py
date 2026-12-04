"""JOSM-assistant 公共工具：osmium 探测、格式判定、命令行执行与格式转换。"""

import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
PRESETS_DIR = ROOT_DIR / "presets"

PBF_FORMAT = "pbf,pbf_compression=zlib,pbf_compression_level=9,pbf_dense_nodes=true"
OSM_SUFFIXES = (".osm.pbf", ".osm.xml", ".pbf", ".osm", ".xml")

BUILTIN_PRESETS = {
    "road": ["nw/highway", "r/type=restriction"],
    "building": ["a/building", "n/building"],
    "water": ["nw/waterway", "nw/natural=water", "r/natural=water"],
    "rail": ["nw/railway", "r/route=train,subway,light_rail,tram,railway,monorail"],
    "poi": ["n/amenity", "n/shop", "n/office", "n/tourism"],
    "boundary": ["r/boundary=administrative", "nw/boundary=administrative"],
    "area": [
        "a/natural",
        "a/landuse",
        "a/water",
        "a/waterway",
        "nw/waterway=dam,weir,lock_gate,sluice_gate",
        "nwa/man_made=dyke,embankment,breakwater,groyne",
    ],
    "toll": [
        "nwa/barrier=toll_booth",
        "n/highway=toll_gantry,motorway_junction",
        "nwa/highway=services,rest_area",
        "nw/highway=motorway,motorway_link,trunk,trunk_link,primary,primary_link",
        "a/landuse=highway",
        "r/route=road",
        "r/type=restriction",
    ],
    "wetland": [
        "a/natural=wetland,water,mud,shoal,sand,beach",
        "a/wetland",
        "a/water",
        "nwa/waterway",
        "r/waterway",
        "w/natural=coastline",
        "nwa/man_made=dyke,embankment,breakwater,groyne",
        "a/landuse=reservoir,basin,salt_pond,aquaculture",
    ],
    "forest": [
        "a/natural=wood,scrub,heath,grassland",
        "a/landuse=forest,orchard,vineyard,plant_nursery,meadow,grass",
        "w/natural=tree_row",
    ],
}


def log(msg):
    print(msg, flush=True)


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


def load_expr_file(path):
    """读取逐行过滤表达式文件（支持 # 注释与空行）。"""
    result = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line:
                result.append(line)
    return result


def load_presets():
    """加载内置预设与 presets/*.txt 文件（同名文件优先于内置字典）。"""
    presets = dict(BUILTIN_PRESETS)
    if PRESETS_DIR.is_dir():
        for file_path in sorted(PRESETS_DIR.glob("*.txt")):
            exprs = load_expr_file(file_path)
            if exprs:
                presets[file_path.stem] = exprs
    return presets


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
            candidates += [
                Path(root) / "Library" / "bin" / "osmium.exe",
                Path(root) / "bin" / "osmium",
            ]
    for root in (Path.home(), Path("D:/"), Path("C:/")):
        for name in ("Miniforge3", "miniforge3", "Miniconda3", "miniconda3",
                     "Anaconda3", "anaconda3"):
            candidates.append(root / name / "Library" / "bin" / "osmium.exe")
            candidates.append(root / name / "bin" / "osmium")

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def is_xml_header(source):
    with source.open("rb") as f:
        head = f.read(64)
    return head.lstrip().startswith(b"<?xml") or b"<osm" in head


def ensure_distinct_paths(source, target):
    """防止输入输出指向同一文件导致边读边覆写损坏源数据。"""
    if source.expanduser().resolve() == target.expanduser().resolve():
        raise ValueError("输出路径不能与输入文件相同，否则会覆盖损坏源文件：" + str(target))


def has_josm_pending_actions(source):
    """流式检测 OSM XML 是否含 JOSM 未上传的 action='modify'/'delete' 标记。"""
    if not is_xml_header(source):
        return False
    needles = (b"action='modify'", b'action="modify"',
               b"action='delete'", b'action="delete"')
    overlap = b""
    with source.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                return False
            buf = overlap + chunk
            if any(n in buf for n in needles):
                return True
            overlap = buf[-32:]


def warn_josm_pending_actions(source):
    if has_josm_pending_actions(source):
        log("! 警告：输入 XML 含 JOSM 未上传的本地修改标记（action=modify/delete）。")
        log("  osmium / pyosmium 不会保留该属性，原有正 ID 要素的待上传状态会丢失；")
        log("  请先在 JOSM 上传源文件中的修改，再对输出文件继续编辑。")


def inspect_osm_health(path):
    """流式体检 OSM XML：统计孤立无标签空点/空线、缺失版本元数据及缺失引用。"""
    path = Path(path)
    if not path.is_file() or not is_xml_header(path):
        return None

    node_meta = {}      # id -> (has_tags, user, changeset, action)
    way_meta = {}       # id -> (has_tags, action)
    way_ref_nodes = set()
    rel_ref_nodes = set()
    rel_ref_ways = set()
    rel_ref_rels = set()
    rel_ids = set()
    missing_version = 0
    duplicate_ids = 0

    for _, elem in ET.iterparse(str(path), events=("end",)):
        tag = elem.tag
        if tag == "node":
            nid = int(elem.attrib["id"])
            if nid in node_meta:
                duplicate_ids += 1
            action = elem.attrib.get("action")
            if nid > 0 and "version" not in elem.attrib:
                missing_version += 1
            has_tags = elem.find("tag") is not None
            node_meta[nid] = (
                has_tags,
                elem.attrib.get("user", ""),
                elem.attrib.get("changeset", ""),
                action,
            )
            elem.clear()
        elif tag == "way":
            wid = int(elem.attrib["id"])
            if wid in way_meta:
                duplicate_ids += 1
            action = elem.attrib.get("action")
            if wid > 0 and "version" not in elem.attrib:
                missing_version += 1
            has_tags = elem.find("tag") is not None
            way_meta[wid] = (has_tags, action)
            for nd in elem.findall("nd"):
                way_ref_nodes.add(int(nd.attrib["ref"]))
            elem.clear()
        elif tag == "relation":
            rid = int(elem.attrib["id"])
            if rid in rel_ids:
                duplicate_ids += 1
            if rid > 0 and "version" not in elem.attrib:
                missing_version += 1
            rel_ids.add(rid)
            for m in elem.findall("member"):
                mtype = m.attrib.get("type")
                mref = int(m.attrib["ref"])
                if mtype == "node":
                    rel_ref_nodes.add(mref)
                elif mtype == "way":
                    rel_ref_ways.add(mref)
                elif mtype == "relation":
                    rel_ref_rels.add(mref)
            elem.clear()

    referenced_nodes = way_ref_nodes | rel_ref_nodes
    orphan_untagged_nodes = 0
    orphan_sources = Counter()
    for nid, (has_tags, user, changeset, action) in node_meta.items():
        if action == "delete":
            continue
        if not has_tags and nid not in referenced_nodes:
            orphan_untagged_nodes += 1
            orphan_sources[(user or "<unknown>", changeset or "<none>")] += 1

    orphan_untagged_ways = sum(
        1 for wid, (has_tags, action) in way_meta.items()
        if action != "delete" and not has_tags and wid not in rel_ref_ways
    )

    return {
        "nodes": len(node_meta),
        "ways": len(way_meta),
        "relations": len(rel_ids),
        "orphan_untagged_nodes": orphan_untagged_nodes,
        "orphan_sources": orphan_sources.most_common(5),
        "orphan_untagged_ways": orphan_untagged_ways,
        "missing_version": missing_version,
        "duplicate_ids": duplicate_ids,
        "missing_way_nodes": len(way_ref_nodes - node_meta.keys()),
        "missing_rel_nodes": len(rel_ref_nodes - node_meta.keys()),
        "missing_rel_ways": len(rel_ref_ways - way_meta.keys()),
        "missing_rel_rels": len(rel_ref_rels - rel_ids),
    }


def dedupe_osm_xml_versions(path):
    """若合并后的 OSM XML 存在同 (type, id) 多版本记录，仅保留最高 version 原地重写，返回移除条数。"""
    path = Path(path)
    best_ver = {}
    removed = 0
    for _, elem in ET.iterparse(str(path), events=("end",)):
        tag = elem.tag
        if tag in ("node", "way", "relation"):
            key = (tag, int(elem.attrib["id"]))
            try:
                ver = int(elem.attrib.get("version", "0"))
            except ValueError:
                ver = 0
            if key in best_ver:
                removed += 1
                if ver > best_ver[key]:
                    best_ver[key] = ver
            else:
                best_ver[key] = ver
            elem.clear()
    if removed == 0:
        return 0

    emitted = set()
    tmp = path.with_suffix(path.suffix + ".dedupe.tmp")
    with open(tmp, "w", encoding="utf-8") as out:
        out.write("<?xml version='1.0' encoding='UTF-8'?>\n")
        out.write('<osm version="0.6" generator="JOSM-assistant/dedupe">\n')
        for _, elem in ET.iterparse(str(path), events=("end",)):
            tag = elem.tag
            if tag == "bounds":
                out.write("  " + ET.tostring(elem, encoding="unicode").strip() + "\n")
                elem.clear()
            elif tag in ("node", "way", "relation"):
                key = (tag, int(elem.attrib["id"]))
                try:
                    ver = int(elem.attrib.get("version", "0"))
                except ValueError:
                    ver = 0
                if ver == best_ver[key] and key not in emitted:
                    emitted.add(key)
                    out.write("  " + ET.tostring(elem, encoding="unicode").strip() + "\n")
                elem.clear()
        out.write("</osm>\n")
    tmp.replace(path)
    return removed


def report_osm_health(path, log_fn=log):
    """打印 OSM XML 空点与元数据健康报告，返回统计字典（非 XML 返回 None）。"""
    stats = inspect_osm_health(path)
    if stats is None:
        return None
    log_fn("  孤立无标签空点: %d" % stats["orphan_untagged_nodes"])
    if stats["orphan_untagged_nodes"] > 0:
        top = ", ".join(
            f"{user}/cs={cs}({cnt})" for (user, cs), cnt in stats["orphan_sources"]
        )
        log_fn("  ! 发现孤立空点来源 Top5: " + top)
        log_fn("    JOSM 检索空点表达式: type:node untagged ways:0 relations:0")
    if stats["orphan_untagged_ways"] > 0:
        log_fn("  ! 孤立无标签空线: %d" % stats["orphan_untagged_ways"])
    if stats["duplicate_ids"] > 0:
        log_fn("  ! 发现 %d 条重复 (type, id) 记录（可能由跨块并发编辑导致）" % stats["duplicate_ids"])
    if stats["missing_version"] > 0:
        log_fn("  ! 有 %d 个正 ID 对象缺少 version 元数据，无法直接上传到 OSM" % stats["missing_version"])
    return stats


def run_cmd(cmd, dry_run=False, capture=True):
    log("+ " + " ".join(str(c) for c in cmd))
    if dry_run:
        return 0
    if not capture:
        return subprocess.run([str(c) for c in cmd], check=False).returncode
    proc = subprocess.run([str(c) for c in cmd], text=True, capture_output=True)
    if proc.stdout.strip():
        log(proc.stdout.rstrip())
    if proc.stderr.strip():
        print(proc.stderr.rstrip(), file=sys.stderr, flush=True)
    return proc.returncode


def convert_osm(source, target, out_format, verify_refs=True):
    """使用 osmium cat 进行 OSM/PBF 无损格式转换，并可选做 check-refs -r 引用检查。"""
    try:
        ensure_distinct_paths(source, target)
    except ValueError as exc:
        log("! " + str(exc))
        return 2

    osmium = find_osmium()
    if not osmium:
        log("! 找不到 osmium。请用 D:/Miniforge3/Library/bin/osmium.exe，或设置 OSMIUM_BIN 环境变量。")
        return 2

    warn_josm_pending_actions(source)
    log("输入：" + str(source) + " (%.2f MB)" % (source.stat().st_size / 1024 / 1024))
    log("输出：" + str(target))
    log("使用：" + osmium)

    target.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="osm-convert-")
    try:
        ext = ".osm" if out_format == "osm" else ".osm.pbf"
        tmp = Path(tmpdir) / ("converted" + ext)
        log("转换中 ...")
        rc = run_cmd([osmium, "cat", "-O", "-f", out_format, "-o", str(tmp), str(source)],
                     capture=False)
        if rc != 0:
            log("! 转换失败，退出码 %d" % rc)
            return rc

        if verify_refs:
            log("校验引用完整性（含 relation 成员）...")
            rc = run_cmd([osmium, "check-refs", "-r", str(tmp)], capture=False)
            if rc != 0:
                log("! check-refs -r 失败，退出码 %d" % rc)
                return rc

        shutil.move(str(tmp), str(target))
        log("完成：%s (%.2f MB)" % (target, target.stat().st_size / 1024 / 1024))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return 0
