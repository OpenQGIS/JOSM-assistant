#!/usr/bin/env python3
"""逆向合并（Patch）：把 JOSM 编辑后的子集 .osm 合回全量底图 .osm / .osm.pbf。

支持两种 ID 策略：
  1. --id-mode negative（默认，可继续回 JOSM 编辑并上传到 OSM）：
     - 正 ID：按 (type, id) 覆盖底图旧对象；带 action="delete" 则从底图删除
     - 负 ID（未上传的本地新建要素）：保留负数；若底图也已有负 ID，自动整体平移避让冲突，
       并同步改写 way/nd 与 relation/member 引用
     - 输出 .osm 时保留 JOSM 的 action="modify" 标记（输出 .osm.pbf 时会由 osmium 剥离）

  2. --id-mode private（私有离线底图 / QGIS / 矢量切片用，不可再上传 OSM）：
     - 将底图与补丁中的全部负 ID 统一映射到高位私有正 ID 段（默认 90,000,000,000 起），
       同步改写全部引用，补齐 version="1"，可选写入 local:orig_id 溯源标签
     - 经 osmium sort 按规范顺序输出 .osm 或 .osm.pbf，兼容下游 GIS 与切片工具

用法示例：
    # 合回底图并继续在 JOSM 编辑上传（保留负 ID 与 action）
    python converters/merge_osm.py D:/JOSM-data/hainan.osm.pbf D:/JOSM-data/hainan_area.osm -o D:/JOSM-data/hainan_merged.osm

    # 合回底图生成私有离线 PBF（负 ID 转 900 亿以上私有正 ID）
    python converters/merge_osm.py D:/JOSM-data/hainan.osm.pbf D:/JOSM-data/hainan_area.osm --id-mode private --tag-local-id -o D:/JOSM-data/hainan_private.osm.pbf
"""

import argparse
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from josm_assistant.common import (
    ensure_distinct_paths,
    find_osmium,
    is_xml_header,
    log,
    output_format_for,
    run_cmd,
    strip_osm_suffix,
)

KINDS = ("node", "way", "relation")
MEMBER_TYPE_TO_KIND = {"node": "node", "way": "way", "relation": "relation"}
DEFAULT_PRIVATE_ID_BASE = 90_000_000_000


def _ensure_xml(source, tmpdir, label, osmium):
    """若输入为 PBF，先转为临时 XML 以便精确合并。"""
    if is_xml_header(source):
        return source
    if not osmium:
        raise RuntimeError("输入为 PBF，但找不到 osmium，无法解包合并：" + str(source))
    out_xml = Path(tmpdir) / f"{label}.osm"
    rc = run_cmd([osmium, "cat", "-O", "-f", "osm", "-o", str(out_xml), str(source)],
                 capture=False)
    if rc != 0:
        raise RuntimeError(f"osmium 解包 {source} 失败（退出码 {rc}）")
    return out_xml


def _parse_version(elem):
    raw = elem.attrib.get("version")
    try:
        return int(raw) if raw is not None else 0
    except ValueError:
        return 0


def _load_patch(patch_xml):
    """读取补丁 .osm，按正 ID / 负 ID / 删除集合分类。"""
    pos = {k: {} for k in KINDS}
    neg = {k: {} for k in KINDS}
    deleted = {k: set() for k in KINDS}
    bounds = []
    seen_bounds = set()

    for _, elem in ET.iterparse(str(patch_xml), events=("end",)):
        tag = elem.tag
        if tag == "bounds":
            key = tuple(sorted(elem.attrib.items()))
            if key not in seen_bounds:
                seen_bounds.add(key)
                bounds.append(ET.tostring(elem, encoding="unicode"))
            elem.clear()
        elif tag in KINDS:
            oid = int(elem.attrib["id"])
            action = elem.attrib.get("action")
            if action == "delete":
                if oid > 0:
                    deleted[tag].add(oid)
            elif oid > 0:
                pos[tag][oid] = (_parse_version(elem), elem)
            else:
                neg[tag][oid] = elem
            # 不 clear 留存的 elem；但如果是 delete 则可清空
            if action == "delete":
                elem.clear()
    return pos, neg, deleted, bounds


def _scan_base_ids(base_xml):
    """轻量流式扫描底图 ID 范围（负 ID 集合与最大正 ID），常数内存占用。"""
    neg_ids = {k: set() for k in KINDS}
    max_pos = {k: 0 for k in KINDS}
    bounds = []
    seen_bounds = set()
    root = None

    for event, elem in ET.iterparse(str(base_xml), events=("start", "end")):
        if event == "start":
            if root is None:
                root = elem
            continue
        tag = elem.tag
        if tag == "bounds":
            key = tuple(sorted(elem.attrib.items()))
            if key not in seen_bounds:
                seen_bounds.add(key)
                bounds.append(ET.tostring(elem, encoding="unicode"))
            root.clear()
        elif tag in KINDS:
            oid = int(elem.attrib["id"])
            if oid < 0:
                neg_ids[tag].add(oid)
            elif oid > max_pos[tag]:
                max_pos[tag] = oid
            root.clear()
    return neg_ids, max_pos, bounds


def _build_id_maps(id_mode, private_base, base_neg, base_max_pos, patch_pos, patch_neg):
    """生成底图与补丁各自的负 ID 映射表。"""
    base_map = {k: {} for k in KINDS}
    patch_map = {k: {} for k in KINDS}

    if id_mode == "negative":
        for k in KINDS:
            if base_neg[k] and patch_neg[k]:
                # 底图已有负 ID，将补丁负 ID 平移到更小负数避免冲突
                cursor = min(base_neg[k]) - 1
                for oid in sorted(patch_neg[k], reverse=True):
                    patch_map[k][oid] = cursor
                    cursor -= 1
        return base_map, patch_map

    # private 模式：底图与补丁的全部负 ID 统一映射到高位私有正 ID
    for k in KINDS:
        patch_max = max(patch_pos[k].keys(), default=0)
        cursor = max(private_base, base_max_pos[k] + 1, patch_max + 1)
        for oid in sorted(base_neg[k], reverse=True):
            base_map[k][oid] = cursor
            cursor += 1
        for oid in sorted(patch_neg[k], reverse=True):
            patch_map[k][oid] = cursor
            cursor += 1
    return base_map, patch_map


def _rewrite_element(elem, id_map, id_mode, tag_local_id=False):
    """按映射表原地改写元素 ID、way/nd 与 relation/member 引用，并处理私有模式属性。"""
    kind = elem.tag
    oid = int(elem.attrib["id"])
    new_id = id_map[kind].get(oid, oid)
    was_negative = oid < 0

    if new_id != oid:
        elem.attrib["id"] = str(new_id)

    if kind == "way":
        node_map = id_map["node"]
        if node_map:
            for child in elem:
                if child.tag == "nd":
                    ref = int(child.attrib["ref"])
                    if ref in node_map:
                        child.attrib["ref"] = str(node_map[ref])
    elif kind == "relation":
        for child in elem:
            if child.tag == "member":
                mkind = MEMBER_TYPE_TO_KIND.get(child.attrib.get("type"))
                if mkind and id_map[mkind]:
                    ref = int(child.attrib["ref"])
                    if ref in id_map[mkind]:
                        child.attrib["ref"] = str(id_map[mkind][ref])

    if id_mode == "private":
        elem.attrib.pop("action", None)
        if was_negative:
            if "version" not in elem.attrib:
                elem.attrib["version"] = "1"
            if tag_local_id:
                has_tag = any(c.tag == "tag" and c.attrib.get("k") == "local:orig_id"
                              for c in elem)
                if not has_tag:
                    t = ET.Element("tag", {"k": "local:orig_id", "v": str(oid)})
                    elem.append(t)

    return ET.tostring(elem, encoding="unicode")


def merge_files(base_path, patch_path, target_path, id_mode="negative",
                private_base=DEFAULT_PRIVATE_ID_BASE, tag_local_id=False,
                prefer="patch", verify_refs=True):
    out_format = output_format_for(target_path)
    ensure_distinct_paths(base_path, target_path)
    ensure_distinct_paths(patch_path, target_path)

    osmium = find_osmium()
    if out_format != "osm" and not osmium:
        raise RuntimeError("输出 .osm.pbf 需要 osmium-tool，但未找到 osmium。")
    if id_mode == "negative" and out_format != "osm":
        log("! 提示：--id-mode negative 输出 .osm.pbf 时，osmium 会剥离 JOSM 专用 action 属性；")
        log("  如需保留未上传修改状态（action=modify），请输出 .osm。")

    tmpdir = tempfile.mkdtemp(prefix="osm-merge-")
    try:
        base_xml = _ensure_xml(base_path, tmpdir, "base", osmium)
        patch_xml = _ensure_xml(patch_path, tmpdir, "patch", osmium)

        log("1/3 读取补丁文件：" + str(patch_path))
        patch_pos, patch_neg, deleted, patch_bounds = _load_patch(patch_xml)
        log("    补丁正 ID：%d nodes / %d ways / %d relations" % (
            len(patch_pos["node"]), len(patch_pos["way"]), len(patch_pos["relation"])))
        log("    补丁负 ID：%d nodes / %d ways / %d relations；删除：%d/%d/%d" % (
            len(patch_neg["node"]), len(patch_neg["way"]), len(patch_neg["relation"]),
            len(deleted["node"]), len(deleted["way"]), len(deleted["relation"])))

        log("2/3 扫描底图 ID 范围：" + str(base_path))
        base_neg, base_max_pos, base_bounds = _scan_base_ids(base_xml)
        base_map, patch_map = _build_id_maps(
            id_mode, private_base, base_neg, base_max_pos, patch_pos, patch_neg)

        if id_mode == "negative":
            shifted = sum(len(v) for v in patch_map.values())
            if shifted:
                log("    检测到双方均含负 ID，已自动平移补丁中 %d 个负 ID 避让冲突" % shifted)
        else:
            mapped_total = sum(len(v) for v in base_map.values()) + sum(len(v) for v in patch_map.values())
            log("    私有 ID 模式：已将 %d 个负 ID 映射为 >= %d 的私有正 ID" % (
                mapped_total, private_base))

        log("3/3 流式合并并写出 ...")
        part_paths = {k: Path(tmpdir) / f"{k}.part" for k in KINDS}
        emitted_pos = {k: set() for k in KINDS}
        stats = {"replaced": 0, "deleted": 0, "added_pos": 0, "added_neg": 0, "kept_base": 0}

        # 预先按 ID 升序准备补丁中的正 ID 列表，流式归并时保持严格升序，使 osmium check-refs -r 直接通过
        sorted_patch_pos = {k: sorted(patch_pos[k].keys()) for k in KINDS}
        pos_cursor = {k: 0 for k in KINDS}
        neg_parts = {k: [] for k in KINDS}

        def _flush_pending_pos(kind, up_to_oid, writer):
            ids = sorted_patch_pos[kind]
            idx = pos_cursor[kind]
            while idx < len(ids) and ids[idx] < up_to_oid:
                pid = ids[idx]
                idx += 1
                if pid not in emitted_pos[kind]:
                    _, patch_elem = patch_pos[kind][pid]
                    xml_str = _rewrite_element(patch_elem, patch_map, id_mode, tag_local_id)
                    writer.write("  " + xml_str.strip() + "\n")
                    emitted_pos[kind].add(pid)
                    stats["added_pos"] += 1
            pos_cursor[kind] = idx

        with open(part_paths["node"], "w", encoding="utf-8") as fn, \
             open(part_paths["way"], "w", encoding="utf-8") as fw, \
             open(part_paths["relation"], "w", encoding="utf-8") as fr:
            writers = {"node": fn, "way": fw, "relation": fr}

            root = None
            for event, elem in ET.iterparse(str(base_xml), events=("start", "end")):
                if event == "start":
                    if root is None:
                        root = elem
                    continue
                tag = elem.tag
                if tag not in KINDS:
                    if tag not in ("nd", "tag", "member"):
                        root.clear()
                    continue

                oid = int(elem.attrib["id"])
                if oid < 0:
                    mapped_id = base_map[tag].get(oid, oid)
                    xml_str = _rewrite_element(elem, base_map, id_mode, tag_local_id)
                    neg_parts[tag].append((mapped_id, xml_str.strip()))
                    stats["kept_base"] += 1
                    root.clear()
                    continue

                _flush_pending_pos(tag, oid, writers[tag])

                if oid in deleted[tag]:
                    stats["deleted"] += 1
                    root.clear()
                    continue

                if oid in patch_pos[tag]:
                    patch_ver, patch_elem = patch_pos[tag][oid]
                    base_ver = _parse_version(elem)
                    emitted_pos[tag].add(oid)
                    if prefer == "newer" and base_ver > patch_ver:
                        xml_str = _rewrite_element(elem, base_map, id_mode, tag_local_id)
                        stats["kept_base"] += 1
                    else:
                        xml_str = _rewrite_element(patch_elem, patch_map, id_mode, tag_local_id)
                        stats["replaced"] += 1
                    writers[tag].write("  " + xml_str.strip() + "\n")
                    root.clear()
                    continue

                xml_str = _rewrite_element(elem, base_map, id_mode, tag_local_id)
                writers[tag].write("  " + xml_str.strip() + "\n")
                stats["kept_base"] += 1
                root.clear()

            # 刷出剩余的新增正 ID（大于底图最大正 ID 的新上传对象）与补丁负 ID
            for k in KINDS:
                _flush_pending_pos(k, 1 << 62, writers[k])
                for oid, patch_elem in patch_neg[k].items():
                    mapped_id = patch_map[k].get(oid, oid)
                    xml_str = _rewrite_element(patch_elem, patch_map, id_mode, tag_local_id)
                    neg_parts[k].append((mapped_id, xml_str.strip()))
                    stats["added_neg"] += 1

        # 汇总去重后的 bounds 与三段数据（负 ID 按映射后 ID 升序排在正 ID 之前；private 模式后续走 osmium sort）
        merged_xml = Path(tmpdir) / "merged.osm"
        all_bounds = []
        seen_b = set()
        for b in base_bounds + patch_bounds:
            if b not in seen_b:
                seen_b.add(b)
                all_bounds.append(b)

        with open(merged_xml, "w", encoding="utf-8") as out:
            out.write("<?xml version='1.0' encoding='UTF-8'?>\n")
            out.write('<osm version="0.6" generator="JOSM-assistant/merge_osm">\n')
            for b in all_bounds:
                out.write("  " + b.strip() + "\n")
            for k in KINDS:
                if id_mode == "negative":
                    # libosmium / JOSM 规范：负 ID 按绝对值升序（-1, -2, -3...）排在正 ID 之前
                    for _, xml_line in sorted(neg_parts[k], key=lambda item: abs(item[0])):
                        out.write("  " + xml_line + "\n")
                with open(part_paths[k], "r", encoding="utf-8") as src:
                    shutil.copyfileobj(src, out)
                if id_mode != "negative":
                    for _, xml_line in sorted(neg_parts[k], key=lambda item: item[0]):
                        out.write("  " + xml_line + "\n")
            out.write("</osm>\n")

        target_path.parent.mkdir(parents=True, exist_ok=True)
        if id_mode == "negative" and out_format == "osm":
            # 保留 JOSM 原始 action 属性，不经 osmium 重写
            shutil.move(str(merged_xml), str(target_path))
        else:
            if not osmium:
                if out_format == "osm":
                    shutil.move(str(merged_xml), str(target_path))
                else:
                    raise RuntimeError("找不到 osmium，无法写出 .osm.pbf")
            else:
                sorted_tmp = Path(tmpdir) / ("sorted" + (".osm" if out_format == "osm" else ".osm.pbf"))
                rc = run_cmd([osmium, "sort", "-O", "-f", out_format, "-o", str(sorted_tmp), str(merged_xml)],
                             capture=False)
                if rc != 0:
                    log("! osmium sort 失败，退出码 %d" % rc)
                    return rc
                shutil.move(str(sorted_tmp), str(target_path))

        log("合并统计：保留底图 %d | 覆盖更新 %d | 删除 %d | 新增正ID %d | 新增本地ID %d" % (
            stats["kept_base"], stats["replaced"], stats["deleted"],
            stats["added_pos"], stats["added_neg"]))
        log("完成：%s (%.2f MB)" % (target_path, target_path.stat().st_size / 1024 / 1024))

        if verify_refs and osmium:
            log("校验引用完整性（含 relation 成员）...")
            rc = run_cmd([osmium, "check-refs", "-r", str(target_path)], capture=False)
            if rc != 0:
                log("! check-refs -r 失败（退出码 %d），可能存在被删除节点仍被底图其他要素引用。" % rc)
                return rc
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(
        description="把 JOSM 编辑后的子集 .osm 逆向合回全量底图 .osm / .osm.pbf")
    ap.add_argument("base", help="全量底图文件（.osm.pbf 或 .osm）")
    ap.add_argument("patch", help="编辑后的补丁文件（通常是 JOSM 保存的 .osm）")
    ap.add_argument("-o", "--output",
                    help="输出路径（默认 <底图前缀>_merged.osm；也可指定 .osm.pbf）")
    ap.add_argument("--id-mode", choices=("negative", "private"), default="negative",
                    help="negative=保留负ID并避让冲突（可继续上传OSM，默认）；private=转高位私有正ID（离线PBF/GIS用）")
    ap.add_argument("--private-id-base", type=int, default=DEFAULT_PRIVATE_ID_BASE,
                    help="private 模式下的起始私有正 ID（默认 90000000000）")
    ap.add_argument("--tag-local-id", action="store_true",
                    help="private 模式下写入 local:orig_id 标签记录原负 ID")
    ap.add_argument("--prefer", choices=("patch", "newer"), default="patch",
                    help="同正 ID 冲突策略：patch=补丁强制覆盖（默认）；newer=高 version 优先")
    ap.add_argument("--no-verify", action="store_true", help="跳过 osmium check-refs -r 校验")
    args = ap.parse_args()

    base = Path(args.base).expanduser().resolve()
    patch = Path(args.patch).expanduser().resolve()
    if not base.is_file():
        ap.error("底图文件不存在：" + str(base))
    if not patch.is_file():
        ap.error("补丁文件不存在：" + str(patch))

    default_out = base.with_name(strip_osm_suffix(base) + "_merged.osm")
    target = Path(args.output).expanduser().resolve() if args.output else default_out

    try:
        return merge_files(
            base, patch, target,
            id_mode=args.id_mode,
            private_base=args.private_id_base,
            tag_local_id=args.tag_local_id,
            prefer=args.prefer,
            verify_refs=not args.no_verify,
        )
    except (ValueError, RuntimeError) as exc:
        log("! " + str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
