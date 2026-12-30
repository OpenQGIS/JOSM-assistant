#!/usr/bin/env python3
"""
多源高速互通 POI 交叉参考查询基础脚本 (filters/interchange_poi_ref.py)

功能:
1. 从任意 *_edit.osm 自动聚类识别所有高速互通中心点（无需手动打点）；
2. 内置精确坐标系转换（WGS-84 <-> GCJ-02 迭代反算亚米级 / BD-09 -> WGS-84）；
3. 支持多源可插拔周边定点查询（有哪个 Key 自动启用哪个源，支持环境变量或 .env 文件）：
   - 高德地图 (AMAP_KEY)   : 收费站(180200) / 高速出入口(180100) / 服务区(180300)
   - 百度地图 (BAIDU_AK)   : 圆形周边检索 收费站$高速出口$服务区
   - 天地图   (TIANDITU_TK): 官方标准地名周边检索（原生 CGCS2000 ≈ WGS-84 免纠偏）
4. 自动从 POI 名称中正则提取可能包含的高速出口编号（有则提取、无则留空）；
5. 输出带 upload="never" locked="true" 的 JOSM 只读参考层 (*_poi_ref.osm) + 多源交叉对照表 (*_poi_ref.csv)。

用法示例:
    # 1. 免 Key 预演：先查看从 edit.osm 自动聚出的全部互通中心点
    python filters/interchange_poi_ref.py D:/JOSM-data/2026_sichuan_expressways/sichuan_2026_all5_edit.osm --dry-run

    # 2. 配置环境变量 AMAP_KEY / BAIDU_AK / TIANDITU_TK（或使用 --env-file .env）后正式查询
    python filters/interchange_poi_ref.py D:/JOSM-data/2026_sichuan_expressways/sichuan_2026_all5_edit.osm -o D:/JOSM-data/2026_sichuan_expressways
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import subprocess
import time
import urllib.parse
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

# ============================================================
# 1. 坐标系精确转换 (WGS-84 <-> GCJ-02 / BD-09)
# ============================================================
_PI = math.pi
_X_PI = _PI * 3000.0 / 180.0
_A = 6378245.0
_EE = 0.00669342162296594323


def _out_of_china(lat: float, lon: float) -> bool:
    return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * _PI) + 40.0 * math.sin(y / 3.0 * _PI)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * _PI) + 320.0 * math.sin(y * _PI / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * _PI) + 40.0 * math.sin(x / 3.0 * _PI)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * _PI) + 300.0 * math.sin(x / 30.0 * _PI)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lat: float, lon: float) -> tuple[float, float]:
    if _out_of_china(lat, lon):
        return lat, lon
    dlat = _transform_lat(lon - 105.0, lat - 35.0)
    dlon = _transform_lon(lon - 105.0, lat - 35.0)
    radlat = lat / 180.0 * _PI
    magic = math.sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * _PI)
    dlon = (dlon * 180.0) / (_A / sqrtmagic * math.cos(radlat) * _PI)
    return lat + dlat, lon + dlon


def gcj02_to_wgs84(lat: float, lon: float) -> tuple[float, float]:
    """迭代反算 GCJ-02 -> WGS-84，精度可达 < 0.1 米。"""
    if _out_of_china(lat, lon):
        return lat, lon
    w_lat, w_lon = lat, lon
    for _ in range(8):
        g_lat, g_lon = wgs84_to_gcj02(w_lat, w_lon)
        d_lat = g_lat - lat
        d_lon = g_lon - lon
        w_lat -= d_lat
        w_lon -= d_lon
        if abs(d_lat) < 1e-8 and abs(d_lon) < 1e-8:
            break
    return w_lat, w_lon


def bd09_to_gcj02(lat: float, lon: float) -> tuple[float, float]:
    x = lon - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * _X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * _X_PI)
    return z * math.sin(theta), z * math.cos(theta)


def bd09_to_wgs84(lat: float, lon: float) -> tuple[float, float]:
    g_lat, g_lon = bd09_to_gcj02(lat, lon)
    return gcj02_to_wgs84(g_lat, g_lon)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ============================================================
# 2. 从 edit.osm 自动聚类识别所有高速互通中心点
# ============================================================
def extract_interchange_clusters(osm_path: str, cluster_km: float = 2.2) -> list[dict]:
    tree = ET.parse(osm_path)
    root = tree.getroot()

    nodes: dict[str, tuple[float, float]] = {}
    places: list[tuple[float, float, str]] = []
    for n in root.findall("node"):
        nid = n.attrib["id"]
        lat, lon = float(n.attrib["lat"]), float(n.attrib["lon"])
        nodes[nid] = (lat, lon)
        tags = {t.attrib["k"]: t.attrib["v"] for t in n.findall("tag")}
        if "place" in tags and "name" in tags:
            places.append((lat, lon, tags["name"]))

    main_nodes: set[str] = set()
    link_ways: list[tuple[list[str], dict[str, str]]] = []
    for w in root.findall("way"):
        nds = [nd.attrib["ref"] for nd in w.findall("nd")]
        tags = {t.attrib["k"]: t.attrib["v"] for t in w.findall("tag")}
        hw = tags.get("highway", "")
        cons = tags.get("construction", "")
        if hw == "motorway" or (hw == "construction" and cons == "motorway"):
            main_nodes.update(nds)
        elif hw == "motorway_link" or (hw == "construction" and cons == "motorway_link"):
            link_ways.append((nds, tags))

    touch_pts: list[tuple[float, float]] = []
    for nds, _tags in link_ways:
        for nid in nds:
            if nid in main_nodes and nid in nodes:
                touch_pts.append(nodes[nid])
                break

    clusters: list[list[tuple[float, float]]] = []
    for lat, lon in sorted(touch_pts, key=lambda p: (-p[0], p[1])):
        placed = False
        for cl in clusters:
            clat = sum(p[0] for p in cl) / len(cl)
            clon = sum(p[1] for p in cl) / len(cl)
            if haversine_km(lat, lon, clat, clon) < cluster_km:
                cl.append((lat, lon))
                placed = True
                break
        if not placed:
            clusters.append([(lat, lon)])

    result = []
    for idx, cl in enumerate(clusters, 1):
        clat = sum(p[0] for p in cl) / len(cl)
        clon = sum(p[1] for p in cl) / len(cl)
        near_place = ""
        if places:
            np = min(places, key=lambda p: haversine_km(clat, clon, p[0], p[1]))
            near_place = f"{np[2]}({haversine_km(clat, clon, np[0], np[1]):.1f}km)"
        result.append(
            {
                "cluster_id": f"IC-{idx:02d}",
                "lat": clat,
                "lon": clon,
                "link_count": len(cl),
                "near_place": near_place,
            }
        )
    return result


# ============================================================
# 3. HTTP 请求与多源查询器 (高德 / 百度 / 天地图)
# ============================================================
_EXIT_REF_RE = re.compile(r"(\d+[A-Za-z]?)\s*(?:号)?出口|出口\s*(\d+[A-Za-z]?)")


def extract_exit_ref(name: str) -> str:
    m = _EXIT_REF_RE.search(name or "")
    if not m:
        return ""
    return m.group(1) or m.group(2) or ""


def classify_poi_kind(name: str, raw_type: str = "") -> str:
    text = f"{name} {raw_type}"
    if "收费站" in text or "180200" in raw_type:
        return "toll_booth"
    if "服务区" in text or "停车区" in text or "180300" in raw_type:
        return "services"
    return "exit"


def http_get_json(url: str, params: dict[str, str], timeout: int = 20) -> dict:
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    curl_bin = "curl.exe" if os.name == "nt" else "curl"
    res = subprocess.run(
        [curl_bin, "-sS", "--compressed", "--max-time", str(timeout), full_url],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if res.returncode != 0 or not res.stdout.strip().startswith("{"):
        raise RuntimeError(f"HTTP error rc={res.returncode}: {res.stderr[:120]} {res.stdout[:120]}")
    return json.loads(res.stdout)


def query_amap(lat: float, lon: float, radius: int, api_key: str) -> list[dict]:
    g_lat, g_lon = wgs84_to_gcj02(lat, lon)
    data = http_get_json(
        "https://restapi.amap.com/v3/place/around",
        {
            "key": api_key,
            "location": f"{g_lon:.6f},{g_lat:.6f}",
            "radius": str(radius),
            "types": "180200|180100|180300",
            "offset": "25",
            "page": "1",
        },
    )
    if data.get("status") != "1":
        raise RuntimeError(f"AMap API error: {data.get('info')} ({data.get('infocode')})")
    out = []
    for p in data.get("pois", []):
        loc = p.get("location", "")
        if "," not in loc:
            continue
        plon_s, plat_s = loc.split(",", 1)
        w_lat, w_lon = gcj02_to_wgs84(float(plat_s), float(plon_s))
        nm = p.get("name", "")
        tc = p.get("typecode", "")
        out.append(
            {
                "uid": f"amap:{p.get('id', nm)}",
                "source": "amap",
                "kind": classify_poi_kind(nm, tc),
                "name": nm,
                "exit_ref": extract_exit_ref(nm),
                "address": p.get("address", "") if isinstance(p.get("address"), str) else "",
                "lat": w_lat,
                "lon": w_lon,
            }
        )
    return out


def query_baidu(lat: float, lon: float, radius: int, ak: str) -> list[dict]:
    data = http_get_json(
        "https://api.map.baidu.com/place/v2/search",
        {
            "ak": ak,
            "query": "收费站$高速出口$服务区",
            "location": f"{lat:.6f},{lon:.6f}",
            "coord_type": "1",  # 直接传 WGS-84
            "ret_coordtype": "gcj02ll",
            "radius": str(radius),
            "output": "json",
            "page_size": "20",
        },
    )
    if data.get("status") != 0:
        raise RuntimeError(f"Baidu API error: {data.get('message')} ({data.get('status')})")
    out = []
    for p in data.get("results", []):
        loc = p.get("location") or {}
        if "lat" not in loc or "lng" not in loc:
            continue
        w_lat, w_lon = gcj02_to_wgs84(float(loc["lat"]), float(loc["lng"]))
        nm = p.get("name", "")
        out.append(
            {
                "uid": f"baidu:{p.get('uid', nm)}",
                "source": "baidu",
                "kind": classify_poi_kind(nm),
                "name": nm,
                "exit_ref": extract_exit_ref(nm),
                "address": p.get("address", ""),
                "lat": w_lat,
                "lon": w_lon,
            }
        )
    return out


def query_tianditu(lat: float, lon: float, radius: int, tk: str) -> list[dict]:
    out = []
    for kw in ("收费站", "服务区", "互通"):
        post_str = json.dumps(
            {
                "keyWord": kw,
                "level": "12",
                "pointLonlat": f"{lon:.6f},{lat:.6f}",
                "queryRadius": str(radius),
                "queryType": "3",
                "start": "0",
                "count": "20",
            },
            ensure_ascii=False,
        )
        data = http_get_json("http://api.tianditu.gov.cn/v2/search", {"postStr": post_str, "type": "query", "tk": tk})
        for p in data.get("pois") or []:
            ll = p.get("lonlat", "")
            parts = ll.replace(",", " ").split()
            if len(parts) < 2:
                continue
            plon, plat = float(parts[0]), float(parts[1])
            nm = p.get("name", "")
            out.append(
                {
                    "uid": f"tianditu:{p.get('hotPointID', nm)}",
                    "source": "tianditu",
                    "kind": classify_poi_kind(nm, kw),
                    "name": nm,
                    "exit_ref": extract_exit_ref(nm),
                    "address": p.get("address", ""),
                    "lat": plat,  # CGCS2000 ≈ WGS-84
                    "lon": plon,
                }
            )
    return out


# ============================================================
# 4. 导出 JOSM 只读参考层 (*_poi_ref.osm) 与多源对照 CSV
# ============================================================
def load_env_file(path: str | None) -> str | None:
    candidates = [path] if path else []
    candidates.extend([r"D:\JOSM-data\keys.txt", "keys.txt", ".env"])
    for p in candidates:
        if p and os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    val = v.strip().strip('"').strip("'")
                    if val:
                        os.environ.setdefault(k.strip(), val)
            return p
    return None


def write_outputs(pois: list[dict], out_osm: str, out_csv: str) -> None:
    # Write CSV
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["cluster_id", "source", "kind", "name", "exit_ref", "lat", "lon", "address", "uid"],
        )
        writer.writeheader()
        for p in pois:
            writer.writerow(
                {
                    "cluster_id": p["cluster_id"],
                    "source": p["source"],
                    "kind": p["kind"],
                    "name": p["name"],
                    "exit_ref": p["exit_ref"],
                    "lat": f"{p['lat']:.7f}",
                    "lon": f"{p['lon']:.7f}",
                    "address": p["address"],
                    "uid": p["uid"],
                }
            )

    # Write JOSM upload-locked reference OSM
    with open(out_osm, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write('<osm version="0.6" upload="never" locked="true" generator="JOSM-assistant-interchange-poi-ref">\n')
        for idx, p in enumerate(pois, 1):
            nid = -idx
            label = f"[{p['source']}] {p['name']}" + (f" (出口{p['exit_ref']})" if p["exit_ref"] else "")
            f.write(f'  <node id="{nid}" lat="{p["lat"]:.7f}" lon="{p["lon"]:.7f}">\n')
            f.write(f'    <tag k="ref_poi" v="{escape(p["kind"])}"/>\n')
            f.write(f'    <tag k="ref_source" v="{escape(p["source"])}"/>\n')
            f.write(f'    <tag k="name" v="{escape(label)}"/>\n')
            if p["exit_ref"]:
                f.write(f'    <tag k="ref_exit" v="{escape(p["exit_ref"])}"/>\n')
            if p["address"]:
                f.write(f'    <tag k="note" v="{escape(p["address"])}"/>\n')
            f.write(f'    <tag k="cluster_id" v="{escape(p["cluster_id"])}"/>\n')
            f.write("  </node>\n")
        f.write("</osm>\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="多源高速互通 POI 交叉参考查询工具 (高德/百度/天地图)")
    parser.add_argument("edit_osm", help="输入的 *_edit.osm 文件路径")
    parser.add_argument("-o", "--out-dir", help="输出目录（默认与 edit_osm 同目录）")
    parser.add_argument("--radius", type=int, default=1500, help="每个互通的周边查询半径（米，默认 1500）")
    parser.add_argument("--cluster-km", type=float, default=2.2, help="互通匝道聚类半径（公里，默认 2.2）")
    parser.add_argument("--env-file", default=None, help="密钥文件路径（默认依次自动查找 D:/JOSM-data/keys.txt -> ./keys.txt -> ./.env）")
    parser.add_argument("--delay", type=float, default=0.35, help="每次 API 请求间隔秒数（防 QPS 限流）")
    parser.add_argument("--dry-run", action="store_true", help="仅聚类输出互通中心点，不发起在线 API 请求")
    parser.add_argument("--export-workbench", action="store_true", help="免 Key 自动导出三联同步工作台 (tools/interchange_workbench.html) 可导入的 JSON 清单")
    args = parser.parse_args()

    load_env_file(args.env_file)
    clusters = extract_interchange_clusters(args.edit_osm, cluster_km=args.cluster_km)
    print(f"[CLUSTERS] 从 {os.path.basename(args.edit_osm)} 自动识别出 {len(clusters)} 个高速互通中心点：", flush=True)
    for cl in clusters:
        print(
            f"  {cl['cluster_id']} | ({cl['lat']:.5f}, {cl['lon']:.5f}) | "
            f"links={cl['link_count']:2d} | near={cl['near_place']}",
            flush=True,
        )

    if args.export_workbench:
        out_dir = args.out_dir or os.path.dirname(os.path.abspath(args.edit_osm))
        os.makedirs(out_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(args.edit_osm))[0].replace("_edit", "")
        wb_path = os.path.join(out_dir, f"{stem}_workbench.json")
        wb_data = {
            "title": f"{stem} ({len(clusters)})",
            "items": [
                {
                    "id": f"{stem}-{cl['cluster_id']}",
                    "name": f"{cl['cluster_id']} {cl['near_place'] or '互通'}",
                    "lat": round(cl["lat"], 6),
                    "lon": round(cl["lon"], 6),
                    "note": f"匝道数: {cl['link_count']}",
                    "osmObj": "",
                }
                for cl in clusters
            ],
        }
        with open(wb_path, "w", encoding="utf-8") as f:
            json.dump(wb_data, f, ensure_ascii=False, indent=2)
        print(f"\n[WORKBENCH-OK] 已导出三联工作台清单: {wb_path}", flush=True)
        if args.dry_run:
            return

    if args.dry_run:
        print("\n[--dry-run] 已跳过在线查询。配置 AMAP_KEY / BAIDU_AK / TIANDITU_TK 后去掉 --dry-run 即可拉取。", flush=True)
        return

    amap_key = os.environ.get("AMAP_KEY", "").strip()
    baidu_ak = os.environ.get("BAIDU_AK", "").strip()
    tdt_tk = os.environ.get("TIANDITU_TK", "").strip()

    enabled = []
    if amap_key:
        enabled.append(("amap", lambda lat, lon: query_amap(lat, lon, args.radius, amap_key)))
    if baidu_ak:
        enabled.append(("baidu", lambda lat, lon: query_baidu(lat, lon, args.radius, baidu_ak)))
    if tdt_tk:
        enabled.append(("tianditu", lambda lat, lon: query_tianditu(lat, lon, args.radius, tdt_tk)))

    if not enabled:
        raise SystemExit(
            "未检测到任何 API Key！请在环境变量或 .env 中至少配置一个："
            "AMAP_KEY（高德）、BAIDU_AK（百度）、TIANDITU_TK（天地图）。"
        )

    print(f"\n[QUERY] 已启用数据源: {[name for name, _ in enabled]} | 共 {len(clusters)} 个互通点...", flush=True)
    dedup: dict[str, dict] = {}
    for cl in clusters:
        for src_name, fn in enabled:
            try:
                items = fn(cl["lat"], cl["lon"])
                for it in items:
                    it["cluster_id"] = cl["cluster_id"]
                    dedup.setdefault(it["uid"], it)
            except Exception as e:
                print(f"  [WARN] {cl['cluster_id']} {src_name} failed: {e}", flush=True)
            time.sleep(args.delay)

    out_dir = args.out_dir or os.path.dirname(os.path.abspath(args.edit_osm))
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(args.edit_osm))[0].replace("_edit", "")
    out_osm = os.path.join(out_dir, f"{stem}_poi_ref.osm")
    out_csv = os.path.join(out_dir, f"{stem}_poi_ref.csv")

    pois = sorted(dedup.values(), key=lambda x: (x["cluster_id"], x["source"], x["kind"], x["name"]))
    write_outputs(pois, out_osm, out_csv)
    print(f"\n[DONE] 共获取去重 POI {len(pois)} 条：\n  OSM 参考层: {out_osm}\n  交叉对照表: {out_csv}", flush=True)


if __name__ == "__main__":
    main()
