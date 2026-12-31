#!/usr/bin/env python3
"""行政边界多边形拓扑拆线与分级参考层生成工具 (filters/admin_boundary_ref.py)

将村/社区行政区划面 GeoJSON 拓扑去重拆解为唯一边界线段，并在三交点精确打断：
  - 按层级拆分为独立文件，互不干扰：
    1) 镇级层：镇街界 (admin_level=8) + 区县外边界 (admin_level=6)
    2) 村级层：村/社区内部界 (admin_level=10) + 飞地/内环高亮
  - 每层同时输出：
    * 纯线 GeoJSON（含 boundary=administrative / admin_level / border_label / is_enclave 等字段）
    * JOSM 只读参考层 *_ref.osm（upload="never" locked="true"，全负 ID，不带正式 OSM 标签，
      配合 styles/josm_edit_ref.mapcss 使用）

用法示例:
    python filters/admin_boundary_ref.py D:/JOSM-data/潼南县村界.geojson ^
        -o D:/JOSM-data/tongnan_boundary --prefix tongnan --district-name 潼南区
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import xml.etree.ElementTree as ET
import xml.sax.saxutils as saxutils
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

from shapely import STRtree, set_precision
from shapely.geometry import LineString, Point, Polygon as ShpPolygon, mapping, shape
from shapely.ops import polygonize, unary_union


OUTER_LEVEL_INFO: Dict[str, Tuple[str, str]] = {
    "2": ("国界", "province_outer"),
    "4": ("省外边界", "province_outer"),
    "5": ("市外边界", "city_outer"),
    "6": ("区县外边界", "district_outer"),
}


class EdgeOwner(NamedTuple):
    feat_idx: int
    district: str
    town: str
    village: str
    part_idx: int
    is_exclave_part: bool
    is_hole_ring: bool


class LineMeta(NamedTuple):
    layer: str            # "town" or "village"
    admin_level: str      # "4", "5", "6", "8", "10"
    level_type: str       # "省外边界", "市外边界", "区县外边界", "区县界", "镇街界", "村界"
    ref_boundary: str     # "province_outer", "city_outer", "district_outer", "town", "village", "enclave"
    border_label: str     # e.g. "新胜镇-卧佛镇" / "南刊村-盘山村" / "潼南区(新胜镇)-外边界"
    ref_name: str         # display text in *_ref.osm
    is_enclave: bool
    is_outer: bool        # True when len(uniq) == 1 (outermost perimeter of input dataset)
    left_town: str
    right_town: str
    left_village: str
    right_village: str


class OsmOuterLevelMatcher:
    """从现有 OSM 行政边界提取 2/4/5/6 级最高权威等级线，用于外边界最近线空间匹配与跨级切分。"""

    def __init__(self, osm_path: Path, max_km: float = 3.0) -> None:
        self.osm_path = osm_path
        self.max_km = max_km
        self.max_deg = max_km / 95.0  # 保守度换算半径（粗筛用）
        self.geoms: List[LineString] = []
        self.levels: List[int] = []
        self._load(osm_path)
        self.tree = STRtree(self.geoms) if self.geoms else None

    def _load(self, osm_path: Path) -> None:
        nodes: Dict[str, Coord] = {}
        ways: Dict[str, Tuple[List[str], Dict[str, str]]] = {}
        way_min_lvl: Dict[str, int] = {}

        for _, elem in ET.iterparse(str(osm_path), events=("end",)):
            tag = elem.tag
            if tag == "node":
                nodes[elem.attrib["id"]] = (float(elem.attrib["lon"]), float(elem.attrib["lat"]))
                elem.clear()
            elif tag == "way":
                nds = [nd.attrib["ref"] for nd in elem.findall("nd")]
                tags = {t.attrib["k"]: t.attrib["v"] for t in elem.findall("tag")}
                wid = elem.attrib["id"]
                ways[wid] = (nds, tags)
                if tags.get("boundary") == "administrative":
                    lvl_s = tags.get("admin_level", "")
                    if lvl_s.isdigit():
                        lvl = int(lvl_s)
                        if lvl in (2, 4, 5, 6):
                            prev = way_min_lvl.get(wid)
                            if prev is None or lvl < prev:
                                way_min_lvl[wid] = lvl
                elem.clear()
            elif tag == "relation":
                tags = {t.attrib["k"]: t.attrib["v"] for t in elem.findall("tag")}
                if tags.get("boundary") == "administrative":
                    lvl_s = tags.get("admin_level", "")
                    if lvl_s.isdigit():
                        lvl = int(lvl_s)
                        if lvl in (2, 4, 5, 6):
                            for m in elem.findall("member"):
                                if m.attrib.get("type") == "way":
                                    wid = m.attrib["ref"]
                                    prev = way_min_lvl.get(wid)
                                    if prev is None or lvl < prev:
                                        way_min_lvl[wid] = lvl
                elem.clear()

        for wid, lvl in way_min_lvl.items():
            w = ways.get(wid)
            if not w:
                continue
            coords = [nodes[nid] for nid in w[0] if nid in nodes]
            if len(coords) >= 2:
                self.geoms.append(LineString(coords))
                self.levels.append(lvl)

    @staticmethod
    def _seg_len_km(a: Coord, b: Coord) -> float:
        cos_lat = math.cos(math.radians((a[1] + b[1]) * 0.5))
        dx = (b[0] - a[0]) * 111.32 * cos_lat
        dy = (b[1] - a[1]) * 111.32
        return math.hypot(dx, dy)

    def _match_point_level(self, lon: float, lat: float, default_level: str) -> str:
        if self.tree is None:
            return default_level
        pt = Point(lon, lat)
        cand_idxs = self.tree.query(pt.buffer(self.max_deg))
        if len(cand_idxs) == 0:
            return default_level

        cos_lat = math.cos(math.radians(lat))
        best_lvl: Optional[int] = None
        best_km = self.max_km + 1.0
        for idx in cand_idxs:
            idx_i = int(idx)
            # 用度距离近似换算 km（按纬圈平均缩放）
            d_deg = self.geoms[idx_i].distance(pt)
            d_km = d_deg * 111.32 * ((1.0 + cos_lat) * 0.5)
            lvl = self.levels[idx_i]
            if d_km <= self.max_km:
                if (d_km < best_km - 1e-4) or (abs(d_km - best_km) <= 1e-4 and (best_lvl is None or lvl < best_lvl)):
                    best_km = d_km
                    best_lvl = lvl
        return str(best_lvl) if best_lvl is not None else default_level

    def split_outer_chain(
        self, chain: List[Coord], default_level: str
    ) -> Tuple[List[Tuple[str, List[Coord]]], List[Coord]]:
        """对一条外边界折线按最近 OSM 高等级边界线匹配等级，并在切换点自动切分。

        返回: ([(matched_level, sub_chain), ...], transition_points)
        """
        n_segs = len(chain) - 1
        if n_segs <= 0 or self.tree is None:
            return [(default_level, chain)], []

        seg_lvls: List[str] = []
        seg_lens: List[float] = []
        for i in range(n_segs):
            a, b = chain[i], chain[i + 1]
            mx, my = (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5
            seg_lvls.append(self._match_point_level(mx, my, default_level))
            seg_lens.append(self._seg_len_km(a, b))

        # 轻量去抖：把夹在相同等级之间的极短孤立片段（< 3 段且 < 0.35 km）平滑归并
        runs: List[List] = []  # [level, start_idx, end_idx_excl, total_km]
        for i, lvl in enumerate(seg_lvls):
            if runs and runs[-1][0] == lvl:
                runs[-1][2] = i + 1
                runs[-1][3] += seg_lens[i]
            else:
                runs.append([lvl, i, i + 1, seg_lens[i]])

        changed = True
        while changed and len(runs) >= 3:
            changed = False
            for r_i in range(1, len(runs) - 1):
                prev_r, cur_r, next_r = runs[r_i - 1], runs[r_i], runs[r_i + 1]
                if prev_r[0] == next_r[0] and (cur_r[2] - cur_r[1]) < 3 and cur_r[3] < 0.35:
                    prev_r[2] = next_r[2]
                    prev_r[3] += cur_r[3] + next_r[3]
                    del runs[r_i : r_i + 2]
                    changed = True
                    break

        out: List[Tuple[str, List[Coord]]] = []
        transitions: List[Coord] = []
        for r_idx, (lvl, s_i, e_i, _) in enumerate(runs):
            sub_chain = chain[s_i : e_i + 1]
            out.append((lvl, sub_chain))
            if r_idx > 0:
                transitions.append(chain[s_i])
        return out, transitions


Coord = Tuple[float, float]
Edge = Tuple[Coord, Coord]


def qpt(pt) -> Coord:
    """量化坐标到小数点后 7 位（约 1 cm），确保共享顶点精确匹配。"""
    return (round(float(pt[0]), 7), round(float(pt[1]), 7))


def canonical_edge(p1: Coord, p2: Coord) -> Edge:
    return (p1, p2) if p1 < p2 else (p2, p1)


def approx_area_km2(geom) -> float:
    """近似计算 WGS-84 几何面积（km²），用于过滤亚米级微缝假飞地。"""
    if geom.is_empty:
        return 0.0
    lat = geom.representative_point().y
    cos_lat = math.cos(math.radians(lat))
    return float(geom.area) * 111.32 * 111.32 * max(cos_lat, 0.1)


def chain_len_m(chain: List[Coord]) -> float:
    """计算折线近似长度（米）。"""
    if len(chain) < 2:
        return 0.0
    total = 0.0
    for a, b in zip(chain, chain[1:]):
        cos_lat = math.cos(math.radians((a[1] + b[1]) * 0.5))
        dx = (b[0] - a[0]) * 111320.0 * cos_lat
        dy = (b[1] - a[1]) * 111320.0
        total += math.hypot(dx, dy)
    return total


def trim_junction_crowd(chain: List[Coord], clearance_m: float) -> Tuple[List[Coord], int]:
    """仅清理开放折线首尾交叉点附近距离小于 clearance_m 的紧邻冗余折点。

    严格锁定首尾交叉点坐标不变，中间段折点保持原始精度，避免 JOSM 拖点捕捉时误吸到紧邻碎点。
    """
    if clearance_m <= 0.0 or len(chain) < 3 or chain[0] == chain[-1]:
        return chain, 0

    def _pt_dist_m(a: Coord, b: Coord) -> float:
        cos_lat = math.cos(math.radians((a[1] + b[1]) * 0.5))
        return math.hypot((b[0] - a[0]) * 111320.0 * cos_lat, (b[1] - a[1]) * 110574.0)

    start, end = chain[0], chain[-1]
    lo = 1
    hi = len(chain) - 2
    while lo <= hi and _pt_dist_m(start, chain[lo]) < clearance_m:
        lo += 1
    while hi >= lo and _pt_dist_m(end, chain[hi]) < clearance_m:
        hi -= 1

    trimmed = [start] + chain[lo : hi + 1] + [end]
    return trimmed, len(chain) - len(trimmed)


def clean_planar_features(
    feats: List[dict],
    sliver_max_km2: float = 0.05,
    tiny_part_max_km2: float = 0.0005,
) -> List[dict]:
    """平面拓扑修复：通过 unary_union + polygonize 消除相邻多边形间的不共点、微缝与极小孤立碎片。"""
    orig_geoms = []
    orig_props = []
    boundaries = []
    for ft in feats:
        g = set_precision(shape(ft["geometry"]).buffer(0), 1e-6)
        if g.is_empty:
            continue
        orig_geoms.append(g)
        orig_props.append(ft.get("properties") or {})
        boundaries.append(g.boundary)

    if not orig_geoms:
        return feats

    noded = unary_union(boundaries)
    faces = list(polygonize(noded))
    tree = STRtree(orig_geoms)
    owner_faces: Dict[int, list] = collections.defaultdict(list)
    sliver_cnt = 0

    for face in faces:
        area_km2 = approx_area_km2(face)
        pt = face.representative_point()
        best_idx: Optional[int] = None
        for idx in tree.query(pt):
            if orig_geoms[int(idx)].contains(pt):
                best_idx = int(idx)
                break
        if best_idx is None and area_km2 < sliver_max_km2:
            sliver_cnt += 1
            best_len = -1.0
            for idx in tree.query(face.buffer(1e-5)):
                shared = face.boundary.intersection(orig_geoms[int(idx)].boundary).length
                if shared > best_len:
                    best_len = shared
                    best_idx = int(idx)
        if best_idx is not None:
            owner_faces[best_idx].append(face)

    # 第二轮：吸收原始 SHP 自带的极小孤立次部件（< tiny_part_max_km2，如 1m² 跨镇微三角碎片）
    merged_by_idx: Dict[int, object] = {}
    tiny_orphans: List[Tuple[int, object]] = []
    for idx, f_list in sorted(owner_faces.items()):
        m = unary_union(f_list).buffer(0)
        if m.is_empty:
            continue
        if m.geom_type == "MultiPolygon" and len(m.geoms) > 1:
            parts = sorted(list(m.geoms), key=lambda g: g.area, reverse=True)
            kept = [parts[0]]
            for part in parts[1:]:
                if approx_area_km2(part) < tiny_part_max_km2:
                    tiny_orphans.append((idx, part))
                else:
                    kept.append(part)
            merged_by_idx[idx] = unary_union(kept).buffer(0)
        else:
            merged_by_idx[idx] = m

    absorbed_tiny = 0
    if tiny_orphans:
        valid_idxs = sorted(merged_by_idx.keys())
        valid_geoms = [merged_by_idx[i] for i in valid_idxs]
        main_tree = STRtree(valid_geoms)
        extra_adds: Dict[int, list] = collections.defaultdict(list)
        for src_idx, part in tiny_orphans:
            best_nbr: Optional[int] = None
            best_len = 0.0
            for t_i in main_tree.query(part.buffer(1e-5)):
                cand_idx = valid_idxs[int(t_i)]
                if cand_idx == src_idx:
                    continue
                shared = part.boundary.intersection(valid_geoms[int(t_i)].boundary).length
                if shared > best_len:
                    best_len = shared
                    best_nbr = cand_idx
            if best_nbr is not None:
                extra_adds[best_nbr].append(part)
                absorbed_tiny += 1
            else:
                extra_adds[src_idx].append(part)
        for dst_idx, p_list in extra_adds.items():
            merged_by_idx[dst_idx] = unary_union([merged_by_idx[dst_idx]] + p_list).buffer(0)

    cleaned = []
    for idx in sorted(merged_by_idx.keys()):
        merged = merged_by_idx[idx]
        if merged.is_empty:
            continue
        cleaned.append({
            "type": "Feature",
            "properties": orig_props[idx],
            "geometry": mapping(merged),
        })
    print(
        f"[CLEAN-TOPOLOGY] {len(feats)} feats -> {len(faces)} faces, "
        f"absorbed {sliver_cnt} gap-slivers + {absorbed_tiny} tiny-parts (<{tiny_part_max_km2*1e6:.0f} m²)"
    )
    return cleaned


def extract_rings(geom, min_exclave_km2: float = 0.0005) -> List[Tuple[int, bool, List[Coord], bool]]:
    """从 Polygon / MultiPolygon 提取全部环。

    返回列表元素: (part_idx, is_exclave_part, ring_coords, is_hole_ring)
    多部件按面积降序排列，仅面积 >= min_exclave_km2 的次部件视为真实外飞地。
    """
    if geom.geom_type == "Polygon":
        parts = [geom]
    elif geom.geom_type == "MultiPolygon":
        parts = sorted(list(geom.geoms), key=lambda g: g.area, reverse=True)
    else:
        return []

    rings: List[Tuple[int, bool, List[Coord], bool]] = []
    for part_idx, poly in enumerate(parts):
        is_exclave = (part_idx > 0) and (approx_area_km2(poly) >= min_exclave_km2)
        ext = [qpt(c) for c in poly.exterior.coords]
        rings.append((part_idx, is_exclave, ext, False))
        for interior in poly.interiors:
            is_real_hole = approx_area_km2(ShpPolygon(interior)) >= min_exclave_km2
            hole = [qpt(c) for c in interior.coords]
            rings.append((part_idx, is_exclave, hole, is_real_hole))
    return rings


def classify_edge(owners: List[EdgeOwner], outer_level: str = "6") -> Optional[LineMeta]:
    """根据边段归属判定行政级别、层级与标准标识。

    注意：
    - 镇级层 (layer="town") 不再继承村级飞地/内环标记，镇级飞地由融合后的镇级面单独判定；
    - 拼链阶段按纯拓扑归属键分组，避免连续边界在中间被截断。
    """
    # 去重同一要素重复命中
    by_feat: Dict[int, EdgeOwner] = {}
    for o in owners:
        if o.feat_idx not in by_feat:
            by_feat[o.feat_idx] = o
        else:
            prev = by_feat[o.feat_idx]
            by_feat[o.feat_idx] = prev._replace(
                is_exclave_part=prev.is_exclave_part or o.is_exclave_part,
                is_hole_ring=prev.is_hole_ring or o.is_hole_ring,
            )
    uniq = list(by_feat.values())
    if not uniq:
        return None

    if len(uniq) == 1:
        o = uniq[0]
        lvl_type, ref_b = OUTER_LEVEL_INFO.get(outer_level, ("区县外边界", "district_outer"))
        label = f"{o.district}({o.town})-外边界"
        return LineMeta(
            layer="town",
            admin_level=outer_level,
            level_type=lvl_type,
            ref_boundary=ref_b,
            border_label=label,
            ref_name=label,
            is_enclave=False,
            is_outer=True,
            left_town=o.town,
            right_town="",
            left_village="",
            right_village="",
        )

    # 2 个及以上归属面（正常拓扑为 2）
    uniq.sort(key=lambda x: (x.town, x.village))
    o1, o2 = uniq[0], uniq[1]

    if o1.district != o2.district:
        p1, p2 = sorted([(o1.district, o1.town), (o2.district, o2.town)])
        label = f"{p1[0]}({p1[1]})-{p2[0]}({p2[1]})"
        return LineMeta(
            layer="town",
            admin_level="6",
            level_type="区县界",
            ref_boundary="district_outer",
            border_label=label,
            ref_name=label,
            is_enclave=False,
            is_outer=False,
            left_town=o1.town,
            right_town=o2.town,
            left_village="",
            right_village="",
        )

    if o1.town != o2.town:
        t1, t2 = sorted([o1.town, o2.town])
        label = f"{t1}-{t2}"
        return LineMeta(
            layer="town",
            admin_level="8",
            level_type="镇街界",
            ref_boundary="town",
            border_label=label,
            ref_name=label,
            is_enclave=False,
            is_outer=False,
            left_town=o1.town,
            right_town=o2.town,
            left_village="",
            right_village="",
        )

    # 同镇不同村
    v1, v2 = sorted([o1.village, o2.village])
    label = f"{v1}-{v2}"
    is_enc = (
        o1.is_exclave_part
        or o2.is_exclave_part
        or o1.is_hole_ring
        or o2.is_hole_ring
    )
    if o1.is_hole_ring or o2.is_hole_ring:
        ref_name = f"【内环】{label}"
    elif o1.is_exclave_part or o2.is_exclave_part:
        ref_name = f"【飞地】{label}"
    else:
        ref_name = label
    return LineMeta(
        layer="village",
        admin_level="10",
        level_type="村界",
        ref_boundary="enclave" if is_enc else "village",
        border_label=label,
        ref_name=ref_name,
        is_enclave=is_enc,
        is_outer=False,
        left_town=o1.town,
        right_town=o2.town,
        left_village=v1,
        right_village=v2,
    )


def trace_chains(edges: List[Edge], junctions: Set[Coord]) -> List[List[Coord]]:
    """把同属性边段拼接成连续折线，但在 junctions（三交点）处严格断开。"""
    adj: Dict[Coord, List[int]] = collections.defaultdict(list)
    for idx, (u, v) in enumerate(edges):
        adj[u].append(idx)
        adj[v].append(idx)

    visited = [False] * len(edges)
    chains: List[List[Coord]] = []

    def is_stop(pt: Coord) -> bool:
        return pt in junctions or len(adj[pt]) != 2

    # 1. 先从所有端点/三交点出发追踪开放折线
    for pt, e_list in adj.items():
        if not is_stop(pt):
            continue
        for start_e in e_list:
            if visited[start_e]:
                continue
            visited[start_e] = True
            u, v = edges[start_e]
            cur = v if u == pt else u
            chain = [pt, cur]
            while not is_stop(cur):
                nxt_e = None
                for cand in adj[cur]:
                    if not visited[cand]:
                        nxt_e = cand
                        break
                if nxt_e is None:
                    break
                visited[nxt_e] = True
                a, b = edges[nxt_e]
                cur = b if a == cur else a
                chain.append(cur)
            chains.append(chain)

    # 2. 再处理无三交点的纯闭合环（如孤立内环）
    for idx, (u, v) in enumerate(edges):
        if visited[idx]:
            continue
        visited[idx] = True
        chain = [u, v]
        cur = v
        while cur != u:
            nxt_e = None
            for cand in adj[cur]:
                if not visited[cand]:
                    nxt_e = cand
                    break
            if nxt_e is None:
                break
            visited[nxt_e] = True
            a, b = edges[nxt_e]
            cur = b if a == cur else a
            chain.append(cur)
        chains.append(chain)

    return chains


def write_geojson(path: Path, features_out: List[dict]) -> None:
    fc = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features_out,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def write_ref_osm(
    path: Path,
    chains_with_meta: List[Tuple[LineMeta, List[Coord]]],
    pins: List[Tuple[Coord, Dict[str, str]]],
) -> Tuple[int, int]:
    """写出只读锁死 *_ref.osm（负 ID、自动共点去重、不带正式 OSM 标签）。"""
    coord_to_nid: Dict[Coord, int] = {}
    node_tags: Dict[int, Dict[str, str]] = {}
    next_id = -1

    def get_nid(pt: Coord) -> int:
        nonlocal next_id
        nid = coord_to_nid.get(pt)
        if nid is None:
            nid = next_id
            next_id -= 1
            coord_to_nid[pt] = nid
        return nid

    ways_out: List[Tuple[int, List[int], Dict[str, str]]] = []
    for meta, chain in chains_with_meta:
        nids = [get_nid(pt) for pt in chain]
        wid = next_id
        next_id -= 1
        tags = {
            "ref_boundary": meta.ref_boundary,
            "ref_admin_level": meta.admin_level,
            "name": meta.ref_name,
        }
        if meta.is_enclave:
            tags["ref_enclave"] = "yes"
        ways_out.append((wid, nids, tags))

    # 独立的标注点 / 飞地提示点 / 三交点
    for pt, tags in pins:
        if tags.get("ref_boundary_pin") == "junction":
            nid = get_nid(pt)
            node_tags.setdefault(nid, {}).update(tags)
        else:
            nid = next_id
            next_id -= 1
            coord_to_nid[(pt[0] + 1e-9 * abs(nid), pt[1])] = nid  # 保证独立点不覆盖边界顶点
            # 直接单独记录坐标
            node_tags[nid] = {"__lon__": str(pt[0]), "__lat__": str(pt[1]), **tags}

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<osm version="0.6" generator="JOSM-assistant/admin_boundary_ref" upload="never" locked="true">',
    ]

    # 输出边界共点节点
    written_nids: Set[int] = set()
    for (lon, lat), nid in coord_to_nid.items():
        if nid in node_tags and "__lon__" in node_tags[nid]:
            continue
        written_nids.add(nid)
        t = node_tags.get(nid)
        if t:
            lines.append(f'  <node id="{nid}" visible="true" lat="{lat:.7f}" lon="{lon:.7f}">')
            for k, v in t.items():
                lines.append(f'    <tag k={saxutils.quoteattr(k)} v={saxutils.quoteattr(v)}/>')
            lines.append("  </node>")
        else:
            lines.append(f'  <node id="{nid}" visible="true" lat="{lat:.7f}" lon="{lon:.7f}"/>')

    # 输出独立提示点（镇/村质心、飞地/内环菱形点）
    for nid, t in node_tags.items():
        if nid in written_nids or "__lon__" not in t:
            continue
        lon = float(t["__lon__"])
        lat = float(t["__lat__"])
        lines.append(f'  <node id="{nid}" visible="true" lat="{lat:.7f}" lon="{lon:.7f}">')
        for k, v in t.items():
            if k.startswith("__"):
                continue
            lines.append(f'    <tag k={saxutils.quoteattr(k)} v={saxutils.quoteattr(v)}/>')
        lines.append("  </node>")

    # 输出边界折线
    for wid, nids, tags in ways_out:
        lines.append(f'  <way id="{wid}" visible="true">')
        for nid in nids:
            lines.append(f'    <nd ref="{nid}"/>')
        for k, v in tags.items():
            lines.append(f'    <tag k={saxutils.quoteattr(k)} v={saxutils.quoteattr(v)}/>')
        lines.append("  </way>")

    lines.append("</osm>\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return len(written_nids) + sum(1 for t in node_tags.values() if "__lon__" in t), len(ways_out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="将村/镇行政区划面 GeoJSON 拆解为拓扑去重、分层独立的纯线 GeoJSON 与 JOSM 只读 *_ref.osm"
    )
    parser.add_argument("input_geojson", help="输入村/社区多边形 GeoJSON 路径")
    parser.add_argument("-o", "--out-dir", required=True, help="输出目录")
    parser.add_argument("--prefix", default="admin", help="输出文件名前缀（如 tongnan）")
    parser.add_argument("--district-field", default="QXMC", help="区县名称字段（默认 QXMC）")
    parser.add_argument("--town-field", default="XZJMC", help="镇街名称字段（默认 XZJMC）")
    parser.add_argument("--village-field", default="SQCMC", help="村/社区名称字段（默认 SQCMC）")
    parser.add_argument("--district-name", default=None, help="覆盖区县名称（如将旧称 潼南县 统一为 潼南区）")
    parser.add_argument("--town", action="append", default=[], help="仅保留指定镇街（可重复），默认输出全区")
    parser.add_argument(
        "--outer-level",
        choices=("4", "5", "6"),
        default=None,
        help="无 OSM 参考时的默认最外圈行政级别（不传时自动推断：单区县=6，多区县=5）",
    )
    parser.add_argument(
        "--osm-ref",
        default=None,
        help="可选：传入现有 *_admin_edit.osm，自动匹配外边界的 OSM 真实等级（4/5/6）并在跨级处切分",
    )
    parser.add_argument(
        "--osm-match-km",
        type=float,
        default=3.0,
        help="外边界匹配 OSM 高等级线的最大半径（km，默认 3.0）",
    )
    parser.add_argument(
        "--clean-topology",
        action="store_true",
        help="先执行平面拓扑修复（消除原始 SHP 相邻多边形间不共点与微缝），适合未做拓扑清理的数据源",
    )
    parser.add_argument(
        "--junction-clearance-m",
        type=float,
        default=5.0,
        help="仅对纯线 GeoJSON 生效：清理距首尾交叉点小于该距离(米)的紧邻冗余折点，中间段保持原始精度，*_ref.osm 保持完整节点（默认 5.0，设 0 关闭）",
    )
    args = parser.parse_args()

    src = Path(args.input_geojson)
    out_dir = Path(args.out_dir)
    data = json.loads(src.read_text(encoding="utf-8"))
    feats = data.get("features", [])
    if not feats:
        raise SystemExit("输入 GeoJSON 无任何要素")

    if args.clean_topology:
        feats = clean_planar_features(feats)

    town_filter = set(args.town)

    # 自动推断默认最外圈级别：多区县输入默认 5（市界），单区县输入默认 6（区县界）
    distinct_districts = {
        (args.district_name or str((ft.get("properties") or {}).get(args.district_field) or "").strip())
        for ft in feats
    }
    distinct_districts.discard("")
    default_outer_level = args.outer_level or ("5" if len(distinct_districts) >= 2 else "6")

    osm_matcher: Optional[OsmOuterLevelMatcher] = None
    if args.osm_ref:
        osm_ref_path = Path(args.osm_ref)
        osm_matcher = OsmOuterLevelMatcher(osm_ref_path, max_km=args.osm_match_km)
        lvl_counts = collections.Counter(osm_matcher.levels)
        print(
            f"[OSM-REF] loaded {len(osm_matcher.geoms)} high-level boundary ways from {osm_ref_path.name} "
            f"(levels={dict(sorted(lvl_counts.items()))}, match_km={args.osm_match_km})"
        )

    # 1. 解析多边形，提取边归属、质心与飞地/内环提示点
    edge_owners: Dict[Edge, List[EdgeOwner]] = collections.defaultdict(list)
    town_geoms: Dict[str, list] = collections.defaultdict(list)
    village_pins: List[Tuple[Coord, Dict[str, str]]] = []
    enclave_pins: List[Tuple[Coord, Dict[str, str]]] = []
    parsed_geoms: List[Tuple[int, str, str, object]] = []

    for idx, feat in enumerate(feats):
        props = feat.get("properties") or {}
        district = args.district_name or str(props.get(args.district_field) or "").strip()
        town = str(props.get(args.town_field) or "").strip()
        village = str(props.get(args.village_field) or "").strip()
        if not town or not village:
            continue
        geom = shape(feat["geometry"])
        parsed_geoms.append((idx, town, village, geom))

        if not town_filter or town in town_filter:
            town_geoms[town].append(geom)
            rep = geom.representative_point()
            village_pins.append((
                qpt((rep.x, rep.y)),
                {"ref_boundary_pin": "village", "name": village, "ref_town": town},
            ))

        rings = extract_rings(geom)
        # 记录村级真实外飞地中心提示点（过滤 < 500 m² 微缝假碎片）
        if geom.geom_type == "MultiPolygon" and len(geom.geoms) > 1:
            parts = sorted(list(geom.geoms), key=lambda g: g.area, reverse=True)
            for p_idx, part in enumerate(parts[1:], start=2):
                if (not town_filter or town in town_filter) and approx_area_km2(part) >= 0.0005:
                    rp = part.representative_point()
                    enclave_pins.append((
                        qpt((rp.x, rp.y)),
                        {
                            "ref_boundary_pin": "enclave",
                            "name": f"【飞地】{town}·{village} (块{p_idx})",
                            "ref_enclave_type": "exclave",
                        },
                    ))
        # 记录村级真实内环提示点（过滤 < 500 m² 微缝假洞）
        poly_list = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
        for poly in poly_list:
            for h_idx, interior in enumerate(poly.interiors, start=1):
                hole_poly = ShpPolygon(interior)
                if (not town_filter or town in town_filter) and approx_area_km2(hole_poly) >= 0.0005:
                    rp = hole_poly.representative_point()
                    enclave_pins.append((
                        qpt((rp.x, rp.y)),
                        {
                            "ref_boundary_pin": "enclave",
                            "name": f"【内环】{town}·{village}内洞{'' if h_idx == 1 else h_idx}",
                            "ref_enclave_type": "hole",
                        },
                    ))

        for part_idx, is_exclave, ring_coords, is_hole in rings:
            owner = EdgeOwner(idx, district, town, village, part_idx, is_exclave, is_hole)
            for a, b in zip(ring_coords, ring_coords[1:]):
                if a == b:
                    continue
                edge_owners[canonical_edge(a, b)].append(owner)

    # 2. 对每条唯一边分类并按【纯拓扑归属键】分组（杜绝 is_enclave 差异把连续边界在中间截断）
    GroupKey = Tuple[str, str, bool, str]  # (layer, admin_level, is_outer, border_label)
    grouped_edges: Dict[GroupKey, List[Edge]] = collections.defaultdict(list)
    group_base_meta: Dict[GroupKey, LineMeta] = {}
    edge_enclave_flag: Dict[Edge, bool] = {}
    layer_vertex_deg: Dict[str, Dict[Coord, int]] = {
        "town": collections.Counter(),
        "village": collections.Counter(),
    }

    for edge, owners in edge_owners.items():
        if town_filter and not any(o.town in town_filter for o in owners):
            continue
        meta = classify_edge(owners, outer_level=default_outer_level)
        if meta is None:
            continue
        gkey: GroupKey = (meta.layer, meta.admin_level, meta.is_outer, meta.border_label)
        grouped_edges[gkey].append(edge)
        if gkey not in group_base_meta:
            group_base_meta[gkey] = meta._replace(
                is_enclave=False,
                ref_boundary=("village" if meta.layer == "village" else meta.ref_boundary),
                ref_name=meta.border_label,
            )
        if meta.is_enclave:
            edge_enclave_flag[edge] = True
        layer_vertex_deg[meta.layer][edge[0]] += 1
        layer_vertex_deg[meta.layer][edge[1]] += 1

    # 全局三交点（任一顶点在全区边界网中度数 >= 3）
    global_deg: Dict[Coord, int] = collections.Counter()
    for e_list in grouped_edges.values():
        for u, v in e_list:
            global_deg[u] += 1
            global_deg[v] += 1
    global_junctions = {pt for pt, deg in global_deg.items() if deg >= 3}

    town_junctions = {pt for pt, deg in layer_vertex_deg["town"].items() if deg >= 3}

    # 3. 融合镇级面，独立判定真实镇级飞地/内环（面积 >= 0.01 km² = 10,000 m²）
    town_pins: List[Tuple[Coord, Dict[str, str]]] = []
    town_enclave_pins: List[Tuple[Coord, Dict[str, str]]] = []
    town_enclave_rings: List[LineString] = []
    for town, g_list in sorted(town_geoms.items()):
        u_geom = unary_union(g_list).buffer(0)
        rp = u_geom.representative_point()
        town_pins.append((qpt((rp.x, rp.y)), {"ref_boundary_pin": "town", "name": town}))

        if u_geom.geom_type == "MultiPolygon" and len(u_geom.geoms) > 1:
            t_parts = sorted(list(u_geom.geoms), key=lambda g: g.area, reverse=True)
            for p_idx, part in enumerate(t_parts[1:], start=2):
                if approx_area_km2(part) >= 0.01:
                    trp = part.representative_point()
                    town_enclave_pins.append((
                        qpt((trp.x, trp.y)),
                        {
                            "ref_boundary_pin": "enclave",
                            "name": f"【镇飞地】{town} (块{p_idx})",
                            "ref_enclave_type": "exclave",
                        },
                    ))
                    town_enclave_rings.append(LineString(part.exterior.coords))
        t_polys = [u_geom] if u_geom.geom_type == "Polygon" else list(u_geom.geoms)
        for t_poly in t_polys:
            for h_idx, interior in enumerate(t_poly.interiors, start=1):
                h_poly = ShpPolygon(interior)
                if approx_area_km2(h_poly) >= 0.01:
                    hrp = h_poly.representative_point()
                    town_enclave_pins.append((
                        qpt((hrp.x, hrp.y)),
                        {
                            "ref_boundary_pin": "enclave",
                            "name": f"【镇内环】{town}内洞{'' if h_idx == 1 else h_idx}",
                            "ref_enclave_type": "hole",
                        },
                    ))
                    town_enclave_rings.append(LineString(interior.coords))

    town_enclave_tree = STRtree(town_enclave_rings) if town_enclave_rings else None

    for layer in ("town", "village"):
        chains_with_meta: List[Tuple[LineMeta, List[Coord]]] = []
        geojson_feats: List[dict] = []
        layer_junctions: Set[Coord] = set()
        break_pts = town_junctions if layer == "town" else global_junctions
        vdeg = layer_vertex_deg[layer]

        extra_transition_pins: Set[Coord] = set()
        dropped_spurs = 0
        trimmed_junction_pts = 0
        for gkey, edges in grouped_edges.items():
            if gkey[0] != layer:
                continue
            base_meta = group_base_meta[gkey]
            chains = trace_chains(edges, break_pts)
            for chain in chains:
                c_len_m = chain_len_m(chain)
                if len(chain) < 2 or c_len_m < 0.1:
                    dropped_spurs += 1
                    continue
                # 剔除一端悬空（deg == 1）且长度 < 5m 的微缝毛刺
                if (vdeg[chain[0]] == 1 or vdeg[chain[-1]] == 1) and c_len_m < 5.0:
                    dropped_spurs += 1
                    continue
                # 剔除原始 SHP 微缝残留的极小闭合碎环（镇级周长 < 100m / 村级 < 30m，绝非真实行政飞地）
                min_ring_m = 100.0 if layer == "town" else 30.0
                if chain[0] == chain[-1] and c_len_m < min_ring_m:
                    dropped_spurs += 1
                    continue

                # 整链判定是否为真实飞地/内环（绝不在连续普通界线中间切碎）
                chain_is_enclave = False
                if layer == "town" and town_enclave_tree is not None:
                    mid = chain[len(chain) // 2]
                    mp = Point(mid)
                    for r_idx in town_enclave_tree.query(mp.buffer(1e-5)):
                        if town_enclave_rings[int(r_idx)].distance(mp) <= 1e-5:
                            chain_is_enclave = True
                            break
                elif layer == "village":
                    n_seg = len(chain) - 1
                    enc_segs = sum(
                        1 for a, b in zip(chain, chain[1:])
                        if edge_enclave_flag.get(canonical_edge(a, b), False)
                    )
                    if n_seg > 0 and enc_segs / n_seg >= 0.8:
                        chain_is_enclave = True

                meta = base_meta
                if chain_is_enclave:
                    meta = base_meta._replace(
                        is_enclave=True,
                        ref_boundary="enclave",
                        ref_name=f"【飞地】{base_meta.border_label}",
                    )

                if meta.is_outer and osm_matcher is not None:
                    sub_parts, transitions = osm_matcher.split_outer_chain(chain, default_outer_level)
                    extra_transition_pins.update(transitions)
                else:
                    sub_parts = [(meta.admin_level, chain)]

                for matched_lvl, sub_chain in sub_parts:
                    if meta.is_outer and matched_lvl != meta.admin_level:
                        lvl_type, ref_b = OUTER_LEVEL_INFO.get(
                            matched_lvl, (meta.level_type, meta.ref_boundary)
                        )
                        sub_meta = meta._replace(
                            admin_level=matched_lvl,
                            level_type=lvl_type,
                            ref_boundary="enclave" if meta.is_enclave else ref_b,
                        )
                    else:
                        sub_meta = meta

                    chains_with_meta.append((sub_meta, sub_chain))
                    if sub_chain[0] in break_pts:
                        layer_junctions.add(sub_chain[0])
                    if sub_chain[-1] in break_pts:
                        layer_junctions.add(sub_chain[-1])
                    gj_chain, n_trimmed = trim_junction_crowd(sub_chain, args.junction_clearance_m)
                    trimmed_junction_pts += n_trimmed
                    geojson_feats.append({
                        "type": "Feature",
                        "properties": {
                            "boundary": "administrative",
                            "admin_level": sub_meta.admin_level,
                            "border_label": sub_meta.border_label,
                        },
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[pt[0], pt[1]] for pt in gj_chain],
                        },
                    })

        gj_path = out_dir / f"{args.prefix}_{layer}_boundary_lines.geojson"
        osm_path = out_dir / f"{args.prefix}_{layer}_boundary_ref.osm"
        write_geojson(gj_path, geojson_feats)

        pins: List[Tuple[Coord, Dict[str, str]]] = []
        if layer == "town":
            pins.extend(town_pins)
            pins.extend(town_enclave_pins)
            for jp in layer_junctions:
                if layer_vertex_deg["town"][jp] >= 3:
                    pins.append((jp, {"ref_boundary_pin": "junction"}))
            for tp in extra_transition_pins:
                pins.append((tp, {"ref_boundary_pin": "junction"}))
        else:
            pins.extend(village_pins)
            pins.extend(enclave_pins)
            for jp in layer_junctions:
                pins.append((jp, {"ref_boundary_pin": "junction"}))

        n_nodes, n_ways = write_ref_osm(osm_path, chains_with_meta, pins)
        enclave_ways = sum(1 for m, _ in chains_with_meta if m.is_enclave)
        lvl_stat = collections.Counter(m.admin_level for m, _ in chains_with_meta)
        print(
            f"[{layer.upper()}] {gj_path.name}: {len(geojson_feats)} lines "
            f"(levels={dict(sorted(lvl_stat.items()))}, enclave/hole={enclave_ways}, "
            f"dropped_spurs={dropped_spurs}, trimmed_junction_pts={trimmed_junction_pts}) | "
            f"{osm_path.name}: {n_nodes} nodes, {n_ways} ways, {len(pins)} pins"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
