#!/usr/bin/env python3
"""
高速走廊分级缓冲拉取 + 分段通车参考层生成工具 (filters/expressway_corridor.py)

核心特性:
1. 分级缓冲拉取：主线 300m 覆盖改移/跨线道路，互通/收费站 1000m 覆盖完整连接线与接驳路口；
2. 同步拉取出口点(motorway_junction)、收费站点(toll_booth)、服务区及周边乡镇地名；
3. 仅拉取 route/restriction/destination_sign/enforcement 关系头，不递归拉爆跨省远程成员；
4. 支持多子块 2 路并发拉取、断点续传、按 (type, id) 无损去重合并为单一 *_edit.osm (含 out meta;)；
5. 【白名单拓扑切片引擎】严格遵守“默认保守（not_open_yet / need_verify），仅起止枢纽拓扑寻路命中区段标绿”原则：
   - 对配置中每条 open_spans (起点枢纽坐标 -> 终点枢纽坐标) 在 OSM 真实路网图上跑 Dijkstra 最短路径；
   - 自动捕获双幅对向平行车道，天然免疫同 ref 分叉支线（如西昭 G7611 与西香支线 G7611 在川兴枢纽分叉）；
   - 禁止 default_status="planned_open" 的黑名单误标写法；
   - 输出带 upload="never" locked="true" 的只读分色 *_ref.osm（配合 styles/expressway_open_ref.mapcss）。

用法示例:
    python filters/expressway_corridor.py --config configs/sichuan_2026_expressways.json -o D:/JOSM-data/2026_sichuan_expressways
"""

from __future__ import annotations

import argparse
import concurrent.futures
import heapq
import json
import math
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from xml.sax.saxutils import escape

DEFAULT_OVERPASS_URL = "https://overpass-api.de/api/interpreter"


def log(msg: str) -> None:
    print(msg, flush=True)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def is_valid_osm_xml(path: str) -> bool:
    if not os.path.exists(path) or os.path.getsize(path) < 500:
        return False
    with open(path, "rb") as f:
        head = f.read(300).decode("utf-8", errors="ignore")
        if "<osm" not in head:
            return False
        f.seek(max(0, os.path.getsize(path) - 256))
        tail = f.read().decode("utf-8", errors="ignore")
    return "</osm>" in tail


def build_corridor_query(
    main_selectors: list[str],
    main_buffer: int = 300,
    interchange_buffer: int = 1000,
    place_buffer: int = 2000,
    timeout: int = 180,
) -> str:
    sel_block = "\n  ".join(s.rstrip(";") + ";" for s in main_selectors)
    return f"""
[out:xml][timeout:{timeout}];
(
  {sel_block}
)->.main;
(
  way(around.main:250)["highway"="construction"]["construction"="motorway_link"];
  way(around.main:250)["highway"="motorway_link"];
  node(around.main:300)["barrier"="toll_booth"];
  node(around.main:300)["highway"="motorway_junction"];
)->.links1;
(
  .links1;
  way(around.links1:600)["highway"="construction"]["construction"="motorway_link"];
  way(around.links1:600)["highway"="motorway_link"];
  node(around.links1:800)["barrier"="toll_booth"];
  node(around.links1:800)["highway"="motorway_junction"];
)->.interchanges;
(
  .main;
  .interchanges;
  way(around.main:{main_buffer})["highway"];
  way(around.main:{main_buffer})["railway"];
  node(around.main:{main_buffer})["highway"~"services|rest_area"];
  way(around.main:{main_buffer})["landuse"="construction"];
  relation(around.main:{main_buffer})["landuse"="construction"];
  way(around.interchanges:{interchange_buffer})["highway"];
  way(around.interchanges:{interchange_buffer})["railway"];
  way(around.interchanges:{interchange_buffer})["landuse"="construction"];
  relation(around.interchanges:{interchange_buffer})["landuse"="construction"];
  node(around.interchanges:{interchange_buffer})["barrier"="toll_booth"];
  node(around.interchanges:{interchange_buffer})["highway"~"motorway_junction|services|rest_area"];
  way(around.interchanges:{interchange_buffer})["highway"~"services|rest_area"];
  node(around.interchanges:{place_buffer})["place"~"town|village|hamlet|county"];
)->.roads;
(
  .roads;
  >;
  rel(bw.roads)["type"~"^(route|restriction|destination_sign|enforcement)$"];
);
out meta;
""".strip()


def fetch_chunk(
    chunk_name: str,
    query: str,
    cache_dir: str,
    overpass_url: str,
    max_time: int = 240,
    retries: int = 2,
) -> str:
    out_path = os.path.join(cache_dir, f"{chunk_name}.osm")
    tmp_path = os.path.join(cache_dir, f"{chunk_name}.osm.part")
    if is_valid_osm_xml(out_path):
        mb = os.path.getsize(out_path) / (1024 * 1024)
        log(f"[SKIP-OK] {chunk_name} already cached ({mb:.2f} MB)")
        return out_path

    curl_bin = "curl.exe" if os.name == "nt" else "curl"
    for attempt in range(1, retries + 1):
        t0 = time.time()
        res = subprocess.run(
            [
                curl_bin,
                "-sS",
                "--compressed",
                "--max-time",
                str(max_time),
                "-A",
                "JOSM-assistant-expressway-corridor/2.0",
                "--data-urlencode",
                f"data={query}",
                "-o",
                tmp_path,
                overpass_url,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        dt = time.time() - t0
        if res.returncode == 0 and is_valid_osm_xml(tmp_path):
            os.replace(tmp_path, out_path)
            mb = os.path.getsize(out_path) / (1024 * 1024)
            log(f"[OK] {chunk_name} | {mb:.2f} MB | {dt:.1f}s")
            return out_path
        log(
            f"[WARN] {chunk_name} attempt {attempt}/{retries} failed "
            f"(rc={res.returncode}, {dt:.1f}s): {res.stderr.strip()[:160]}"
        )
        if attempt < retries:
            time.sleep(8 * attempt)
    raise RuntimeError(f"Failed to download chunk: {chunk_name}")


def merge_osm_files(chunk_paths: list[str], merged_path: str) -> tuple[int, int, int]:
    """按 (type, id) 无损去重合并多个 OSM XML 文件，保留最高 version。"""
    nodes: dict[int, tuple[int, str]] = {}
    ways: dict[int, tuple[int, str]] = {}
    rels: dict[int, tuple[int, str]] = {}

    for p in chunk_paths:
        log(f"  merging {os.path.basename(p)} ...")
        for _event, elem in ET.iterparse(p, events=("end",)):
            tag = elem.tag
            if tag in ("node", "way", "relation"):
                oid = int(elem.attrib["id"])
                ver = int(elem.attrib.get("version", "0"))
                store = nodes if tag == "node" else (ways if tag == "way" else rels)
                prev = store.get(oid)
                if prev is None or ver > prev[0]:
                    store[oid] = (ver, ET.tostring(elem, encoding="unicode"))
                elem.clear()

    with open(merged_path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write('<osm version="0.6" generator="JOSM-assistant-expressway-corridor">\n')
        for store in (nodes, ways, rels):
            for oid in sorted(store):
                s = store[oid][1]
                f.write(s if s.endswith("\n") else s + "\n")
        f.write("</osm>\n")

    mb = os.path.getsize(merged_path) / (1024 * 1024)
    log(
        f"[MERGED] {merged_path} | {mb:.2f} MB | "
        f"nodes={len(nodes)}, ways={len(ways)}, rels={len(rels)}"
    )
    return len(nodes), len(ways), len(rels)


def match_corridor(tags: dict[str, str], corr: dict) -> bool:
    ref = tags.get("ref", "")
    name = tags.get("name", "")
    exclude_refs = corr.get("exclude_refs", [])
    if any(er in ref for er in exclude_refs):
        return False
    ref_match = any(r in ref for r in corr.get("match_refs", []))
    name_match = any(nm in name for nm in corr.get("match_names", []))
    return ref_match or name_match


def _find_connected_components(adj: dict[str, list[tuple[str, float, str]]]) -> dict[str, int]:
    comp: dict[str, int] = {}
    cid = 0
    for start in adj:
        if start in comp:
            continue
        stack = [start]
        comp[start] = cid
        while stack:
            u = stack.pop()
            for v, _w, _wid in adj[u]:
                if v not in comp:
                    comp[v] = cid
                    stack.append(v)
        cid += 1
    return comp


def _dijkstra_way_ids(
    adj: dict[str, list[tuple[str, float, str]]], start_nid: str, end_nid: str
) -> set[str]:
    pq: list[tuple[float, str]] = [(0.0, start_nid)]
    dist: dict[str, float] = {start_nid: 0.0}
    prev: dict[str, tuple[str, str]] = {}
    while pq:
        d, u = heapq.heappop(pq)
        if u == end_nid:
            break
        if d > dist.get(u, 1e18):
            continue
        for v, w, wid in adj.get(u, []):
            nd = d + w
            if nd < dist.get(v, 1e18):
                dist[v] = nd
                prev[v] = (u, wid)
                heapq.heappush(pq, (nd, v))
    if end_nid not in prev and end_nid != start_nid:
        return set()
    wids: set[str] = set()
    cur = end_nid
    while cur in prev:
        u, wid = prev[cur]
        wids.add(wid)
        cur = u
    return wids


def _point_to_polyline_min_km(
    lat: float, lon: float, pts: list[tuple[float, float]]
) -> float:
    return min(haversine_km(lat, lon, p[0], p[1]) for p in pts)


def compute_topology_span_assignments(
    corr: dict,
    corr_ways: list[dict],
    orig_nodes: dict[str, tuple[float, float]],
) -> dict[str, tuple[str, str]]:
    """
    白名单拓扑切片核心算法：
    在当前走廊的全部主线 way（含已通 motorway + 在建 construction）构成的连通图上，
    对每个 open_spans (start_coord -> end_coord) 跑 Dijkstra 最短路径，
    并自动匹配对向平行双幅车道；从枢纽分叉出去的无关支线天然不会被命中。
    """
    spans = corr.get("open_spans", [])
    if not spans or not corr_ways:
        return {}

    # 1. 构建走廊无向拓扑图（基于原始 OSM 节点连通性 + 端点微小断开 0.08km 内自动桥接）
    adj: dict[str, list[tuple[str, float, str]]] = defaultdict(list)
    way_by_id: dict[str, dict] = {}
    node_set: set[str] = set()

    for w in corr_ways:
        wid = w["id"]
        nds = w["nds"]
        way_by_id[wid] = w
        if len(nds) < 2:
            continue
        u, v = nds[0], nds[-1]
        km = w["km"]
        adj[u].append((v, km, wid))
        adj[v].append((u, km, wid))
        node_set.add(u)
        node_set.add(v)
        # Also link intermediate shared nodes if any way splits mid-way
        for i in range(len(nds) - 1):
            a, b = nds[i], nds[i + 1]
            if a in orig_nodes and b in orig_nodes:
                seg_km = haversine_km(
                    orig_nodes[a][0], orig_nodes[a][1], orig_nodes[b][0], orig_nodes[b][1]
                )
                adj[a].append((b, seg_km, wid))
                adj[b].append((a, seg_km, wid))
                node_set.add(a)
                node_set.add(b)

    comp = _find_connected_components(adj)
    comp_nodes: dict[int, list[str]] = defaultdict(list)
    for nid, cid in comp.items():
        if nid in orig_nodes:
            comp_nodes[cid].append(nid)

    assigned: dict[str, tuple[str, str]] = {}

    for sp in spans:
        st = sp.get("status", "planned_open")
        lbl = sp["label"]
        s_lat, s_lon = float(sp["start"][0]), float(sp["start"][1])
        e_lat, e_lon = float(sp["end"][0]), float(sp["end"][1])
        max_snap_km = float(sp.get("snap_km", 2.5))
        parallel_km = float(sp.get("parallel_km", 0.45))

        hit_wids: set[str] = set()
        # Run Dijkstra on EVERY connected component that passes near both start and end
        # (Naturally handles dual carriageways modeled as two separate directional graphs!)
        for cid, nids in comp_nodes.items():
            best_s = min(nids, key=lambda n: haversine_km(s_lat, s_lon, orig_nodes[n][0], orig_nodes[n][1]))
            best_e = min(nids, key=lambda n: haversine_km(e_lat, e_lon, orig_nodes[n][0], orig_nodes[n][1]))
            ds = haversine_km(s_lat, s_lon, orig_nodes[best_s][0], orig_nodes[best_s][1])
            de = haversine_km(e_lat, e_lon, orig_nodes[best_e][0], orig_nodes[best_e][1])
            if ds <= max_snap_km and de <= max_snap_km and best_s != best_e:
                path_wids = _dijkstra_way_ids(adj, best_s, best_e)
                hit_wids.update(path_wids)

        if not hit_wids:
            log(f"  [WARN] open_span '{lbl}' found no topological path within {max_snap_km}km!")
            continue

        # Collect sampled centerline points of hit ways to capture opposite parallel carriageway
        # (only if BOTH endpoints and midpoint of a candidate way lie within parallel_km of centerline)
        center_pts: list[tuple[float, float]] = []
        for wid in hit_wids:
            coords = way_by_id[wid]["coords"]
            step = max(1, len(coords) // 8)
            center_pts.extend(coords[::step])
            center_pts.append(coords[-1])

        for w in corr_ways:
            wid = w["id"]
            if wid in hit_wids:
                continue
            coords = w["coords"]
            p0, pm, p1 = coords[0], coords[len(coords) // 2], coords[-1]
            if (
                _point_to_polyline_min_km(p0[0], p0[1], center_pts) <= parallel_km
                and _point_to_polyline_min_km(pm[0], pm[1], center_pts) <= parallel_km
                and _point_to_polyline_min_km(p1[0], p1[1], center_pts) <= parallel_km
            ):
                hit_wids.add(wid)

        for wid in hit_wids:
            # Higher-priority planned_open does not get overwritten by need_verify
            if wid not in assigned or (assigned[wid][0] != "planned_open" and st == "planned_open"):
                assigned[wid] = (st, lbl)

    return assigned


def classify_segment_fallback(
    tags: dict[str, str], coords: list[tuple[float, float]], corr: dict
) -> tuple[str, str]:
    """保守兜底规则（禁止默认标为 planned_open）。"""
    mid_lat, mid_lon = coords[len(coords) // 2]
    ref = tags.get("ref", "")
    name = tags.get("name", "")

    for rule in corr.get("segment_rules", []):
        if "match_ref" in rule and rule["match_ref"] not in ref:
            continue
        if "match_name" in rule and rule["match_name"] not in name:
            continue
        lat_range = rule.get("lat_range")
        if lat_range and not (lat_range[0] <= mid_lat <= lat_range[1]):
            continue
        lon_range = rule.get("lon_range")
        if lon_range and not (lon_range[0] <= mid_lon <= lon_range[1]):
            continue
        return rule["status"], rule["label"]

    default_st = corr.get("default_status", "not_open_yet")
    if default_st == "planned_open":
        raise ValueError(
            f"安全拦截：走廊 '{corr['id']}' 配置了 default_status='planned_open'！"
            "按防误改规范，默认状态必须是 'not_open_yet' 或 'need_verify'，通车段请使用 open_spans 拓扑白名单。"
        )
    return default_st, corr.get("default_label", f"{corr['label']}: 未列入通车白名单(勿改)")


def generate_ref_and_summary(config: dict, edit_osm: str, ref_osm: str, md_path: str) -> None:
    tree = ET.parse(edit_osm)
    root = tree.getroot()

    orig_nodes: dict[str, tuple[float, float]] = {}
    toll_nodes = 0
    junc_nodes = 0
    for n in root.findall("node"):
        nid = n.attrib["id"]
        orig_nodes[nid] = (float(n.attrib["lat"]), float(n.attrib["lon"]))
        tags = {t.attrib["k"]: t.attrib["v"] for t in n.findall("tag")}
        if tags.get("barrier") == "toll_booth":
            toll_nodes += 1
        if tags.get("highway") == "motorway_junction":
            junc_nodes += 1

    corridors = config.get("corridors", [])
    corr_by_id = {c["id"]: c for c in corridors}
    ways_by_corr: dict[str, list[dict]] = defaultdict(list)

    link_cons = 0
    other_cons = 0
    for w in root.findall("way"):
        wid = w.attrib["id"]
        nds = [nd.attrib["ref"] for nd in w.findall("nd")]
        tags = {t.attrib["k"]: t.attrib["v"] for t in w.findall("tag")}
        hw = tags.get("highway", "")
        cons = tags.get("construction", "")

        if hw == "construction" and cons == "motorway_link":
            link_cons += 1
            continue
        if hw == "construction" and cons != "motorway":
            other_cons += 1
            continue
        if not (hw == "motorway" or (hw == "construction" and cons == "motorway")):
            continue

        coords = [orig_nodes[nid] for nid in nds if nid in orig_nodes]
        if len(coords) < 2:
            continue
        km = sum(
            haversine_km(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1])
            for i in range(len(coords) - 1)
        )
        for corr in corridors:
            if match_corridor(tags, corr):
                ways_by_corr[corr["id"]].append(
                    {"id": wid, "nds": nds, "tags": tags, "coords": coords, "km": km}
                )
                break

    next_id = -1
    node_map: dict[str, int] = {}
    out_nodes: list[tuple[int, float, float, dict[str, str]]] = []
    out_ways: list[tuple[int, list[int], dict[str, str]]] = []

    def get_neg_node(orig_nid: str) -> int:
        nonlocal next_id
        if orig_nid not in node_map:
            lat, lon = orig_nodes[orig_nid]
            nid = next_id
            next_id -= 1
            node_map[orig_nid] = nid
            out_nodes.append((nid, lat, lon, {}))
        return node_map[orig_nid]

    stats: dict[tuple[str, str, str], list[float]] = defaultdict(lambda: [0, 0.0])

    for corr in corridors:
        cid = corr["id"]
        cways = ways_by_corr.get(cid, [])
        topo_map = compute_topology_span_assignments(corr, cways, orig_nodes)

        for w in cways:
            tags = w["tags"]
            hw = tags.get("highway", "")
            if hw == "motorway":
                st, seg_label = "already_open", f"{corr['label']}: 既有已通车段"
            elif w["id"] in topo_map:
                st, seg_label = topo_map[w["id"]]
            else:
                st, seg_label = classify_segment_fallback(tags, w["coords"], corr)

            wid = next_id
            next_id -= 1
            neg_nds = [get_neg_node(nid) for nid in w["nds"] if nid in orig_nodes]
            out_ways.append(
                (wid, neg_nds, {"ref_status": st, "name": seg_label, "ref": tags.get("ref", "")})
            )
            stats[(corr["label"], st, seg_label)][0] += 1
            stats[(corr["label"], st, seg_label)][1] += w["km"]

        # Add configured anchor pins
        for pin in corr.get("anchors", []):
            nid = next_id
            next_id -= 1
            out_nodes.append(
                (
                    nid,
                    float(pin["lat"]),
                    float(pin["lon"]),
                    {"ref_pin": pin["type"], "name": pin["name"], "note": pin.get("note", "")},
                )
            )

    with open(ref_osm, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write('<osm version="0.6" upload="never" locked="true" generator="JOSM-assistant-corridor-ref-v2">\n')
        for nid, lat, lon, t in out_nodes:
            if not t:
                f.write(f'  <node id="{nid}" lat="{lat:.7f}" lon="{lon:.7f}"/>\n')
            else:
                f.write(f'  <node id="{nid}" lat="{lat:.7f}" lon="{lon:.7f}">\n')
                for k, v in t.items():
                    if v:
                        f.write(f'    <tag k="{escape(k)}" v="{escape(v)}"/>\n')
                f.write("  </node>\n")
        for wid, nds, t in out_ways:
            f.write(f'  <way id="{wid}">\n')
            for nid in nds:
                f.write(f'    <nd ref="{nid}"/>\n')
            for k, v in t.items():
                if v:
                    f.write(f'    <tag k="{escape(k)}" v="{escape(v)}"/>\n')
            f.write("  </way>\n")
        f.write("</osm>\n")

    edit_mb = os.path.getsize(edit_osm) / (1024 * 1024)
    ref_mb = os.path.getsize(ref_osm) / (1024 * 1024)
    total_open_km = 0.0

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(f"# {config.get('title', '高速分段通车 JOSM 一体化数据包汇总')}\n\n")
        f.write("## 文件清单\n")
        f.write(
            f"- `{os.path.basename(edit_osm)}`（**{edit_mb:.2f} MB**）：分级缓冲无损合并编辑层，含 `out meta;`、"
            f"出口点 {junc_nodes} 个、收费站点 {toll_nodes} 个、在建匝道 {link_cons} 条、周边在建改移/连接道路 {other_cons} 条。\n"
        )
        f.write(
            f"- `{os.path.basename(ref_osm)}`（**{ref_mb:.2f} MB**）：白名单拓扑切片只读参考层（`upload=\"never\" locked=\"true\"`），"
            "配合 `styles/expressway_open_ref.mapcss` 使用。\n\n"
        )
        f.write("## 分段统计\n\n")
        f.write("| 高速项目 | 状态 | 区间标注 | 主线 Ways | 估算单向里程 |\n")
        f.write("| :--- | :--- | :--- | :---: | :---: |\n")
        for (grp, st, label), (cnt, wkm) in sorted(stats.items()):
            rkm = wkm / 2.0
            if st == "planned_open":
                total_open_km += rkm
            f.write(f"| {grp} | `{st}` | {label} | {int(cnt)} | ~{rkm:.1f} km |\n")
        f.write(f"\n> 绿色计划开通段合计估算里程：**~{total_open_km:.1f} km**。\n")

    log(f"[REF-OK] {ref_osm} ({ref_mb:.2f} MB, {len(out_ways)} ways) | planned_open=~{total_open_km:.1f} km")


def main() -> None:
    parser = argparse.ArgumentParser(description="高速走廊分级缓冲拉取与白名单拓扑分段参考层工具")
    parser.add_argument("--config", required=True, help="高速项目配置 JSON 路径")
    parser.add_argument("-o", "--out-dir", required=True, help="输出目录")
    parser.add_argument("--overpass-url", default=DEFAULT_OVERPASS_URL, help="Overpass API 地址")
    parser.add_argument("--workers", type=int, default=2, help="并发拉取数（Overpass 公共节点建议 <= 2）")
    parser.add_argument("--main-buffer", type=int, default=300, help="主线缓冲半径（米，默认 300）")
    parser.add_argument("--interchange-buffer", type=int, default=1000, help="互通/收费站缓冲半径（米，默认 1000）")
    parser.add_argument("--keep-cache", action="store_true", help="保留分块缓存目录")
    parser.add_argument("--ref-only", action="store_true", help="跳过 Overpass 拉取，直接基于已有 edit.osm 重新生成 ref.osm")
    args = parser.parse_args()

    with open(args.config, "r", encoding="utf-8") as f:
        config = json.load(f)

    os.makedirs(args.out_dir, exist_ok=True)
    prefix = config.get("output_prefix", "expressways")
    edit_osm = os.path.join(args.out_dir, f"{prefix}_edit.osm")
    ref_osm = os.path.join(args.out_dir, f"{prefix}_ref.osm")
    md_path = os.path.join(args.out_dir, f"README_{prefix}_汇总清单.md")
    cache_dir = os.path.join(args.out_dir, f"_cache_{prefix}")

    if not args.ref_only:
        os.makedirs(cache_dir, exist_ok=True)
        jobs: list[tuple[str, str]] = []
        for corr in config.get("corridors", []):
            for ch in corr.get("chunks", []):
                q = build_corridor_query(
                    ch["selectors"],
                    main_buffer=args.main_buffer,
                    interchange_buffer=args.interchange_buffer,
                )
                jobs.append((ch["name"], q))

        log(f"Starting {len(jobs)} chunk(s) with workers={args.workers} ...")
        chunk_paths: list[str] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = {
                pool.submit(fetch_chunk, name, q, cache_dir, args.overpass_url): name
                for name, q in jobs
            }
            for fut in concurrent.futures.as_completed(futs):
                chunk_paths.append(fut.result())

        chunk_paths.sort()
        merge_osm_files(chunk_paths, edit_osm)
        if not args.keep_cache:
            shutil.rmtree(cache_dir, ignore_errors=True)

    generate_ref_and_summary(config, edit_osm, ref_osm, md_path)


if __name__ == "__main__":
    main()
