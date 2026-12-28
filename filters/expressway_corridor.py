#!/usr/bin/env python3
"""
高速走廊分级缓冲拉取 + 分段通车参考层生成工具 (filters/expressway_corridor.py)

核心特性:
1. 分级缓冲拉取：主线 300m 覆盖改移/跨线道路，互通/收费站 1000m 覆盖完整连接线与接驳路口；
2. 同步拉取出口点(motorway_junction)、收费站点(toll_booth)、服务区及周边乡镇地名；
3. 仅拉取 route/restriction/destination_sign/enforcement 关系头，不递归拉爆跨省远程成员；
4. 支持多子块 2 路并发拉取、断点续传、按 ID 无损去重合并为单一 *_edit.osm (含 out meta;)；
5. 自动沿 OSM 真实高速主线拓扑切片，生成带 upload="never" locked="true" 的只读分色 *_ref.osm
   （配合 styles/expressway_open_ref.mapcss 在 JOSM 中一眼区分开通段/未通段/待复核段）。

用法示例:
    python filters/expressway_corridor.py --config configs/sichuan_2026_expressways.json -o D:/JOSM-data/2026_sichuan_expressways
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import shutil
import subprocess
import sys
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
  way(around.main:150)["highway"="construction"]["construction"="motorway_link"];
  way(around.main:150)["highway"="motorway_link"];
  node(around.main:300)["barrier"="toll_booth"];
  node(around.main:300)["highway"="motorway_junction"];
)->.interchanges;
(
  .main;
  .interchanges;
  way(around.main:{main_buffer})["highway"];
  way(around.interchanges:{interchange_buffer})["highway"];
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
                "JOSM-assistant-expressway-corridor/1.0",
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


def classify_segment(tags: dict[str, str], coords: list[tuple[float, float]], corr: dict) -> tuple[str, str]:
    hw = tags.get("highway", "")
    if hw == "motorway":
        return "already_open", f"{corr['label']}: 既有已通车段"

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

    return corr.get("default_status", "planned_open"), corr.get("default_label", corr["label"])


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
    corridor_pts: dict[str, list[tuple[float, float]]] = defaultdict(list)
    link_cons = 0
    other_cons = 0

    corridors = config.get("corridors", [])
    for w in root.findall("way"):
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

        matched_corr = None
        for corr in corridors:
            if match_corridor(tags, corr):
                matched_corr = corr
                break
        if matched_corr is None:
            continue

        km = sum(
            haversine_km(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1])
            for i in range(len(coords) - 1)
        )
        st, seg_label = classify_segment(tags, coords, matched_corr)
        if st == "planned_open":
            corridor_pts[matched_corr["id"]].append(coords[len(coords) // 2])

        wid = next_id
        next_id -= 1
        neg_nds = [get_neg_node(nid) for nid in nds if nid in orig_nodes]
        out_ways.append(
            (wid, neg_nds, {"ref_status": st, "name": seg_label, "ref": tags.get("ref", "")})
        )
        stats[(matched_corr["label"], st, seg_label)][0] += 1
        stats[(matched_corr["label"], st, seg_label)][1] += km

    # Add fixed anchor pins & auto boundary pins
    for corr in corridors:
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
        auto_pins = corr.get("auto_endpoints")
        pts = corridor_pts.get(corr["id"], [])
        if auto_pins and pts:
            axis = auto_pins.get("axis", "lat")
            if axis == "lon":
                p_start = min(pts, key=lambda p: p[1])
                p_end = max(pts, key=lambda p: p[1])
            else:
                p_start = max(pts, key=lambda p: p[0])
                p_end = min(pts, key=lambda p: p[0])
            for lbl, (lat, lon) in [(auto_pins["start_name"], p_start), (auto_pins["end_name"], p_end)]:
                nid = next_id
                next_id -= 1
                out_nodes.append(
                    (
                        nid,
                        lat,
                        lon,
                        {
                            "ref_pin": auto_pins.get("type", "open_boundary"),
                            "name": lbl,
                            "note": auto_pins.get("note", ""),
                        },
                    )
                )

    with open(ref_osm, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write('<osm version="0.6" upload="never" locked="true" generator="JOSM-assistant-corridor-ref">\n')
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
            f"- `{os.path.basename(ref_osm)}`（**{ref_mb:.2f} MB**）：只读分色参考层（`upload=\"never\" locked=\"true\"`），"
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
    parser = argparse.ArgumentParser(description="高速走廊分级缓冲拉取与分段通车参考层生成工具")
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
