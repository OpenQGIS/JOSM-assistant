#!/usr/bin/env python3
"""路线 B：纯 Python 调用 pyosmium 自定义过滤，默认输出 .osm（也支持 .osm.pbf）。

相比 osmium 命令行的标签表达式，这里可以写自定义逻辑（例如要求同时满足
多个 key、按几何形状判断面、按成员类型取舍），并且完整保留标签与元数据。

三遍扫描：
  1. 找出命中的 way / relation，记录被引用的 node 和 way
  2. 记录被引用 way 的全部 node 引用
  3. 按 ID 集合写出 node / way / relation
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import osmium

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from josm_assistant.common import (
    ensure_distinct_paths,
    find_osmium,
    log,
    output_format_for,
    report_osm_health,
    strip_osm_suffix,
    warn_josm_pending_actions,
)


def tags_of(obj):
    return {tag.k: tag.v for tag in obj.tags}


def parse_key_rules(raw_keys):
    """解析 --key 规则：支持 key、key=val、key=v1,v2。"""
    rules = []
    for item in raw_keys:
        if "=" in item:
            k, raw_v = item.split("=", 1)
            vals = {v.strip() for v in raw_v.split(",") if v.strip()}
            rules.append((k.strip(), vals))
        else:
            rules.append((item.strip(), None))
    return rules


def is_area_way(way):
    nodes = way.nodes
    return len(nodes) >= 4 and nodes[0].ref == nodes[-1].ref


def is_area_relation(rel):
    return tags_of(rel).get("type") in ("multipolygon", "boundary")


class CollectMatches(osmium.SimpleHandler):
    """第 1 遍：找出命中的对象和直接引用的成员（含嵌套子 relation），不收录孤立无标签空点。"""

    def __init__(self, key_rules, include_lines, include_nodes=False):
        super().__init__()
        self.key_rules = key_rules
        self.include_lines = include_lines
        self.include_nodes = include_nodes
        self.ways = set()
        self.relations = set()
        self.nodes = set()
        self.ref_ways = set()
        self.ref_relations = set()
        self.matched_node_count = 0
        self.matched_way_count = 0
        self.matched_rel_count = 0

    def _hit(self, obj):
        tags = tags_of(obj)
        if not tags:
            return False
        for key, vals in self.key_rules:
            if key in tags and (vals is None or tags[key] in vals):
                return True
        return False

    def node(self, node):
        if self.include_nodes and self._hit(node):
            self.nodes.add(node.id)
            self.matched_node_count += 1

    def way(self, way):
        if self._hit(way) and (self.include_lines or is_area_way(way)):
            self.ways.add(way.id)
            self.matched_way_count += 1
            for node in way.nodes:
                self.nodes.add(node.ref)

    def relation(self, rel):
        if self._hit(rel) and (self.include_lines or is_area_relation(rel)):
            self.relations.add(rel.id)
            self.matched_rel_count += 1
            for member in rel.members:
                if member.type == "n":
                    self.nodes.add(member.ref)
                elif member.type == "w":
                    self.ref_ways.add(member.ref)
                elif member.type == "r":
                    self.ref_relations.add(member.ref)


class CollectSubRelations(osmium.SimpleHandler):
    """递归补齐被父 relation 引用的子 relation 及其成员。"""

    def __init__(self, wanted_relations):
        super().__init__()
        self.wanted_relations = wanted_relations
        self.nodes = set()
        self.ways = set()
        self.sub_relations = set()

    def relation(self, rel):
        if rel.id in self.wanted_relations:
            for member in rel.members:
                if member.type == "n":
                    self.nodes.add(member.ref)
                elif member.type == "w":
                    self.ways.add(member.ref)
                elif member.type == "r":
                    self.sub_relations.add(member.ref)


class CollectWayNodes(osmium.SimpleHandler):
    """第 2 遍：把被关系引用的 way 的 node 也补全。"""

    def __init__(self, wanted_ways):
        super().__init__()
        self.wanted_ways = wanted_ways
        self.nodes = set()

    def way(self, way):
        if way.id in self.wanted_ways:
            for node in way.nodes:
                self.nodes.add(node.ref)


class WriteSelection(osmium.SimpleHandler):
    """第 3 遍：按 ID 集合写出，对象本身不改动，标签和元数据原样保留。"""

    def __init__(self, writer, collector, way_nodes):
        super().__init__()
        self.writer = writer
        self.keep_nodes = collector.nodes | way_nodes
        self.keep_ways = collector.ways | collector.ref_ways
        self.keep_relations = collector.relations
        self.written = [0, 0, 0]

    def node(self, node):
        if node.id in self.keep_nodes:
            self.writer.add(node)
            self.written[0] += 1

    def way(self, way):
        if way.id in self.keep_ways:
            self.writer.add(way)
            self.written[1] += 1

    def relation(self, rel):
        if rel.id in self.keep_relations:
            self.writer.add(rel)
            self.written[2] += 1


def _prepare_ascii_path(path, tmpdir, name):
    """Windows 下 libosmium/pyosmium 无法直接打开含中文路径，借助 ASCII 临时硬链接/副本绕过。"""
    if os.name != "nt" or str(path).isascii():
        return path
    suffix = ".osm.pbf" if path.name.lower().endswith(".pbf") else ".osm"
    alias = Path(tmpdir) / f"{name}{suffix}"
    try:
        os.link(path, alias)
    except OSError:
        shutil.copy2(path, alias)
    return alias


def main():
    parser = argparse.ArgumentParser(
        description="pyosmium 自定义过滤：面数据筛选，默认输出 .osm（也支持 .osm.pbf）")
    parser.add_argument("input", help="输入 OSM 文件，XML 或 PBF 均可")
    parser.add_argument("-o", "--output",
                        help="输出 .osm（默认：<输入前缀>_filtered.osm）或 .osm.pbf")
    parser.add_argument("--key", action="append", default=[],
                        help="要提取的标签规则（支持 key、key=val、key=v1,v2），可重复；默认 natural/landuse/water/waterway")
    parser.add_argument("--include-lines", action="store_true",
                        help="同时提取线状要素（河流等），默认只提取面")
    parser.add_argument("--include-nodes", action="store_true",
                        help="同时提取命中标签的独立节点（POI），仍自动排除孤立无标签空点")
    parser.add_argument("--no-verify", action="store_true", help="跳过健康检查与引用完整性检查")
    args = parser.parse_args()

    keys = args.key or ["natural", "landuse", "water", "waterway"]
    key_rules = parse_key_rules(keys)
    source = Path(args.input)
    if not source.is_file():
        parser.error("输入文件不存在：" + str(source))

    target = Path(args.output) if args.output else source.with_name(f"{strip_osm_suffix(source)}_filtered.osm")
    try:
        out_format = output_format_for(target)
        ensure_distinct_paths(source, target)
    except ValueError as exc:
        parser.error(str(exc))

    warn_josm_pending_actions(source)
    target.parent.mkdir(parents=True, exist_ok=True)

    started = time.time()
    print("路线：pyosmium 自定义过滤（三遍扫描）")
    print("标签规则：%s" % ", ".join(keys))
    scope = "面 + 线" if args.include_lines else "仅面"
    if args.include_nodes:
        scope += " + 有标签节点"
    print("几何范围：%s" % scope)

    bits = osmium.osm.osm_entity_bits

    need_ascii_tmp = os.name == "nt" and (not str(source).isascii() or not str(target).isascii())
    tmpdir = tempfile.mkdtemp(prefix="pyosmium-") if need_ascii_tmp else None
    try:
        read_path = _prepare_ascii_path(source, tmpdir, "in") if tmpdir else source
        write_path = (Path(tmpdir) / ("out.osm" if out_format == "osm" else "out.osm.pbf")) if (tmpdir and not str(target).isascii()) else target

        print("第 1/3 遍：定位命中对象 ...", flush=True)
        collector = CollectMatches(key_rules, args.include_lines, include_nodes=args.include_nodes)
        scan_types = bits.WAY | bits.RELATION | (bits.NODE if args.include_nodes else bits.NOTHING)
        osmium.apply(osmium.io.Reader(str(read_path), types=scan_types), collector)
        print("  命中 node %d / way %d / relation %d" % (
            collector.matched_node_count, collector.matched_way_count, collector.matched_rel_count))

        pending_rels = collector.ref_relations - collector.relations
        while pending_rels:
            collector.relations |= pending_rels
            sub = CollectSubRelations(pending_rels)
            osmium.apply(osmium.io.Reader(str(read_path), types=bits.RELATION), sub)
            collector.nodes |= sub.nodes
            collector.ref_ways |= sub.ways
            pending_rels = sub.sub_relations - collector.relations

        print("第 2/3 遍：补全被引用 way 的节点 ...", flush=True)
        way_nodes = CollectWayNodes(collector.ways | collector.ref_ways)
        osmium.apply(osmium.io.Reader(str(read_path), types=bits.WAY), way_nodes)

        print("第 3/3 遍：写出 %s ..." % ("OSM XML" if out_format == "osm" else "PBF"), flush=True)
        out_file = osmium.io.File(str(write_path), out_format)
        with osmium.SimpleWriter(out_file, overwrite=True) as writer:
            selection = WriteSelection(writer, collector, way_nodes.nodes)
            osmium.apply(osmium.io.Reader(str(read_path)), selection)

        if write_path != target:
            shutil.move(str(write_path), str(target))
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)

    size = target.stat().st_size / 1024 / 1024
    print("完成：%s，%.2f MB，节点 %d / way %d / 关系 %d，耗时 %.1f 秒" % (
        target, size, selection.written[0], selection.written[1], selection.written[2],
        time.time() - started))

    if not args.no_verify:
        if out_format == "osm":
            log("输出体检：")
            report_osm_health(target, log_fn=log)
        osmium_bin = find_osmium()
        if osmium_bin:
            log("引用完整性检查（含 relation 成员）：")
            rc = subprocess.run([osmium_bin, "check-refs", "-r", str(target)]).returncode
            if rc != 0:
                log("! check-refs -r 失败，退出码 %d" % rc)
                return rc
        else:
            log("未找到 osmium 命令行，跳过 check-refs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
