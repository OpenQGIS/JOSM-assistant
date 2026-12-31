#!/usr/bin/env python3
"""Batch-match and inject OSM place=* nodes as admin_centre into boundary relations.

Pure Python (zero third-party dependencies):
- Assembles closed outer rings from relation ways and runs ray-casting point-in-polygon.
- Matches place nodes by exact name, stem match (handling 乡->镇/街道 renames),
  and falls back to exact name within ~0.05 deg (~5 km) of bbox for ring-shaped towns
  whose government sits in an adjacent subdistrict.
- Preserves full server metadata on injected nodes (no action attribute) and marks
  only modified relations with action="modify". Writes to a new output file.
"""

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path


def stem(name: str) -> str:
    for suf in ("街道办事处", "街道", "民族镇", "民族乡", "铺镇", "镇", "乡", "铺", "社区", "村"):
        if name.endswith(suf) and len(name) > len(suf):
            return name[: -len(suf)]
    return name


def parse_id_filter(spec: str):
    """Parse comma-separated IDs or start-end ranges (e.g. '23183751-23183794,1001')."""
    if not spec:
        return None
    ids = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part and not part.startswith("-"):
            a, b = part.split("-", 1)
            for val in range(int(a), int(b) + 1):
                ids.add(str(val))
        else:
            ids.add(part)
    return ids


def build_rings(way_node_lists):
    """Assemble closed rings from unoriented way node sequences."""
    segs = [list(nds) for nds in way_node_lists if len(nds) >= 2]
    rings = []
    while segs:
        ring = segs.pop(0)
        changed = True
        while changed and ring[0] != ring[-1]:
            changed = False
            for i, s in enumerate(segs):
                if s[0] == ring[-1]:
                    ring.extend(s[1:])
                    segs.pop(i)
                    changed = True
                    break
                if s[-1] == ring[-1]:
                    ring.extend(reversed(s[:-1]))
                    segs.pop(i)
                    changed = True
                    break
                if s[-1] == ring[0]:
                    ring = s[:-1] + ring
                    segs.pop(i)
                    changed = True
                    break
                if s[0] == ring[0]:
                    ring = list(reversed(s[1:])) + ring
                    segs.pop(i)
                    changed = True
                    break
        if len(ring) >= 4 and ring[0] == ring[-1]:
            rings.append(ring)
    return rings


def point_in_ring(x: float, y: float, poly_pts) -> bool:
    inside = False
    n = len(poly_pts)
    for i in range(n - 1):
        x1, y1 = poly_pts[i]
        x2, y2 = poly_pts[i + 1]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-18) + x1):
            inside = not inside
    return inside


def point_in_rings(x: float, y: float, rings_pts) -> bool:
    return any(point_in_ring(x, y, rp) for rp in rings_pts)


def main():
    parser = argparse.ArgumentParser(
        description="Match and inject OSM place=* nodes as admin_centre into boundary relations."
    )
    parser.add_argument("--edit", required=True, help="Input JOSM .osm file containing boundary relations")
    parser.add_argument("--places", required=True, help="Overpass out-meta .osm file containing place=* nodes")
    parser.add_argument("--out", help="Output merged .osm file (default: <edit_stem>_centres.osm)")
    parser.add_argument("--admin-level", default="8", help="Target admin_level to process (default: 8)")
    parser.add_argument("--ids", default="", help="Optional relation ID filter, e.g. '23183751-23183794'")
    parser.add_argument("--pad", type=float, default=0.05, help="Fallback bbox padding in degrees (~5km)")
    parser.add_argument("--write", action="store_true", help="Write merged .osm file (omit for dry-run)")
    args = parser.parse_args()

    out_path = args.out
    if not out_path:
        p = Path(args.edit)
        out_path = str(p.with_name(f"{p.stem}_centres{p.suffix}"))

    target_ids = parse_id_filter(args.ids)

    ptree = ET.parse(args.places)
    proot = ptree.getroot()
    places = []
    place_elems = {}
    for n in proot.findall("node"):
        nid = n.attrib["id"]
        place_elems[nid] = n
        tags = {t.attrib["k"]: t.attrib["v"] for t in n.findall("tag")}
        if "place" in tags and "name" in tags:
            places.append({
                "id": nid,
                "lat": float(n.attrib["lat"]),
                "lon": float(n.attrib["lon"]),
                "place": tags["place"],
                "name": tags["name"],
                "tags": tags,
            })
    print(f"Loaded {len(places)} named place nodes from {args.places}")

    etree = ET.parse(args.edit)
    root = etree.getroot()
    existing_node_ids = set()
    coords = {}
    for n in root.findall("node"):
        nid = n.attrib["id"]
        existing_node_ids.add(nid)
        coords[nid] = (float(n.attrib["lon"]), float(n.attrib["lat"]))
    ways = {w.attrib["id"]: [nd.attrib["ref"] for nd in w.findall("nd")] for w in root.findall("way")}

    matched = []
    unmatched = []
    skipped = 0

    for r in root.findall("relation"):
        rid = r.attrib["id"]
        if target_ids is not None and rid not in target_ids:
            continue
        tags = {t.attrib["k"]: t.attrib["v"] for t in r.findall("tag")}
        if tags.get("boundary") != "administrative":
            continue
        if args.admin_level and tags.get("admin_level") != str(args.admin_level):
            continue
        rname = tags.get("name", "")
        if not rname:
            continue
        if any(m.attrib.get("role") == "admin_centre" for m in r.findall("member")):
            skipped += 1
            continue

        way_lists = []
        for m in r.findall("member"):
            if m.attrib.get("type") == "way" and m.attrib.get("role", "outer") in ("outer", ""):
                nds = ways.get(m.attrib["ref"], [])
                if len(nds) >= 2:
                    way_lists.append(nds)
        rings = build_rings(way_lists)
        rings_pts = [[coords[nid] for nid in ring if nid in coords] for ring in rings]
        if not rings_pts:
            unmatched.append((rid, rname, []))
            print(f"WARN {rid} {rname}: no closed ring")
            continue

        xs = [pt[0] for rp in rings_pts for pt in rp]
        ys = [pt[1] for rp in rings_pts for pt in rp]
        minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)

        inside = [
            p for p in places
            if minx <= p["lon"] <= maxx and miny <= p["lat"] <= maxy
            and point_in_rings(p["lon"], p["lat"], rings_pts)
        ]

        rstem = stem(rname)
        best = None
        best_score = -1
        for p in inside:
            pname = p["name"]
            pstem = stem(pname)
            score = 0
            if pname == rname:
                score = 100
            elif pstem == rstem:
                score = 90
            elif rstem in pname or pstem in rname:
                score = 75
            if score > 0:
                if p["place"] in ("town", "suburb"):
                    score += 5
                elif p["place"] == "quarter":
                    score += 3
                if score > best_score:
                    best_score = score
                    best = p

        if not best:
            pad = args.pad
            nearby = [
                p for p in places
                if (minx - pad) <= p["lon"] <= (maxx + pad)
                and (miny - pad) <= p["lat"] <= (maxy + pad)
                and p["name"] == rname
            ]
            if nearby:
                nearby.sort(key=lambda p: 0 if p["place"] in ("town", "suburb") else 1)
                best = nearby[0]
                best_score = 99

        if best:
            matched.append((r, rid, rname, best, best_score))
            print(f"OK   {rid} {rname:6s} -> node/{best['id']:11s} ({best['place']:7s}) name={best['name']} [score={best_score}]")
        else:
            cands = [(p["id"], p["place"], p["name"]) for p in inside]
            unmatched.append((rid, rname, cands))
            print(f"MISS {rid} {rname:6s} | inside={cands[:6]}")

    total = len(matched) + len(unmatched)
    print(f"\nSummary: {len(matched)}/{total} matched, {len(unmatched)} unmatched, {skipped} already had admin_centre")

    if args.write and matched:
        first_way_idx = 0
        for idx, child in enumerate(list(root)):
            if child.tag in ("way", "relation"):
                first_way_idx = idx
                break
        inserted_nodes = 0
        for r, rid, rname, best, score in matched:
            nid = best["id"]
            if nid not in existing_node_ids:
                node_el = place_elems[nid]
                node_el.attrib.pop("action", None)
                root.insert(first_way_idx, node_el)
                first_way_idx += 1
                existing_node_ids.add(nid)
                inserted_nodes += 1
            mem = ET.Element("member", {"type": "node", "ref": nid, "role": "admin_centre"})
            insert_pos = len(list(r))
            for idx, child in enumerate(list(r)):
                if child.tag == "tag":
                    insert_pos = idx
                    break
            r.insert(insert_pos, mem)
            r.set("action", "modify")

        ET.indent(etree, space="  ")
        etree.write(out_path, encoding="UTF-8", xml_declaration=True)
        print(f"Wrote {out_path}: inserted {inserted_nodes} new nodes, updated {len(matched)} relations with action='modify'")


if __name__ == "__main__":
    main()
