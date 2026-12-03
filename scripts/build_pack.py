#!/usr/bin/env python3
"""Builds a DriveHalo speed-limit region pack (.dhsl) from OpenStreetMap data.

Format (DHSL v1) is documented in shared/DriveHaloCore/Sources/DriveHaloCore/SpeedLimit.swift.

Sources:
  --bbox S,W,N,E     small areas via the Overpass API (fair use; use for metro-size boxes)
  --pbf FILE.pbf     whole regions from a Geofabrik extract (needs `pip install osmium`);
                     this is what the GitHub Actions job uses for full US states
  --synthetic OUT    tiny deterministic pack used by the cross-language format test

Data © OpenStreetMap contributors, ODbL. Packs built from it are a derived database and
must be shared under ODbL with attribution.
"""
import argparse, json, math, re, struct, sys, time, urllib.parse, urllib.request

TILE_MILLI_DEG = 50
CLASS = {"motorway": 1, "trunk": 2, "primary": 3, "secondary": 4, "tertiary": 5,
         "residential": 6, "living_street": 6, "unclassified": 6, "service": 7}
HIGHWAYS = "motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link|tertiary|tertiary_link|unclassified|residential|living_street|service"
ENDPOINTS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]


def parse_maxspeed(v):
    """-> (value, is_mph) or None. Only plain numeric limits; no guessing from words."""
    if not v:
        return None
    m = re.fullmatch(r"\s*(\d{1,3})\s*(mph|km/h|kmh|kph)?\s*", v.strip().lower())
    if not m:
        return None
    n = int(m.group(1))
    if n < 5 or n > 160:
        return None
    return n, m.group(2) == "mph"


def road_class(h):
    return CLASS.get(h.replace("_link", ""), 8)


def ways_from_tags(tags, pts):
    """Yield (limit, mph, cls, direction, points) records for one OSM way."""
    cls = road_class(tags.get("highway", ""))
    oneway = tags.get("oneway") in ("yes", "true", "1")
    both = parse_maxspeed(tags.get("maxspeed"))
    fwd = parse_maxspeed(tags.get("maxspeed:forward"))
    bwd = parse_maxspeed(tags.get("maxspeed:backward"))
    if fwd or bwd:
        if fwd:
            yield (*fwd, cls, 1, pts)
        if bwd and not oneway:
            yield (*bwd, cls, 2, pts)
    elif both:
        yield (*both, cls, 1 if oneway else 0, pts)


def write_pack(records, path):
    tile = TILE_MILLI_DEG / 1000
    tiles = {}
    lat_min = lon_min = 1e9
    lat_max = lon_max = -1e9
    for rec in records:
        pts = rec[4]
        keys = set()
        for lat, lon in pts:
            keys.add((math.floor(lon / tile), math.floor(lat / tile)))
            lat_min, lat_max = min(lat_min, lat), max(lat_max, lat)
            lon_min, lon_max = min(lon_min, lon), max(lon_max, lon)
        for k in keys:
            tiles.setdefault(k, []).append(rec)
    body = bytearray()
    index = []
    header_size = 28 + 16 * len(tiles)
    for k in sorted(tiles):
        start = header_size + len(body)
        body += struct.pack("<I", len(tiles[k]))
        for limit, mph, cls, direction, pts in tiles[k]:
            pts = pts[:65535]
            body += struct.pack("<HBBBH", limit, 1 if mph else 0, cls, direction, len(pts))
            for lat, lon in pts:
                body += struct.pack("<ii", round(lat * 1e6), round(lon * 1e6))
        index.append((k, start, header_size + len(body) - start))
    out = bytearray(b"DHSL") + struct.pack("<BBH", 1, 0, TILE_MILLI_DEG)
    out += struct.pack("<iiii", round(lat_min * 1e6), round(lon_min * 1e6), round(lat_max * 1e6), round(lon_max * 1e6))
    out += struct.pack("<I", len(tiles))
    for (x, y), off, ln in index:
        out += struct.pack("<iiII", x, y, off, ln)
    out += body
    open(path, "wb").write(out)
    return len(out), len(tiles)


# ---------------------------------------------------------------------------
# DHSL v2: compact tiles (see SpeedLimit.swift). 1e-5 degree units, ~2 m geometry simplification,
# delta + varint coding, one flags byte and one limit byte per way.
# Matching tolerates 20-60 m of GPS error, so 1 m quantisation and 2 m simplification do not change results.

UNIT = 1e-5                 # degrees per stored unit (about 1.1 m)
SIMPLIFY_M = 2.0
M_PER_MICRODEG = 0.111195   # metres per 1e-6 degree of latitude


def _zig(n):
    return (n << 1) ^ (n >> 63)


def _varint(n, out):
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def _simplify(pts, eps):
    """Douglas-Peucker on metric coordinates; pts = [(x, y)]. Returns kept indices."""
    keep = {0, len(pts) - 1}
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        best, bi = -1.0, a
        for i in range(a + 1, b):
            x0, y0 = pts[i]
            d = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / length if length else math.hypot(x0 - x1, y0 - y1)
            if d > best:
                best, bi = d, i
        if best > eps:
            keep.add(bi)
            stack.append((a, bi)); stack.append((bi, b))
    return sorted(keep)


def compact_way(limit, mph, cls, direction, pts):
    """-> (flags, limit, [(lat_u, lon_u)]) or None. pts are (lat, lon) in degrees (float) or micro-degrees (int)."""
    scale = 1e-6 if isinstance(pts[0][0], int) else 1.0
    deg = [(la * scale, lo * scale) for la, lo in pts]
    k = math.cos(math.radians(deg[0][0]))
    metric = [(lo * k * 111195.0, la * 111195.0) for la, lo in deg]
    kept = [deg[i] for i in _simplify(metric, SIMPLIFY_M)]
    q = []
    for la, lo in kept:
        p = (round(la / UNIT), round(lo / UNIT))
        if not q or p != q[-1]:
            q.append(p)
    if len(q) < 2:
        return None
    flags = (1 if mph else 0) | (direction & 3) << 1 | (cls & 15) << 3
    return flags, limit, q


def _segment_hits_rect(x1, y1, x2, y2, rx0, ry0, rx1, ry1):
    """Liang-Barsky: does the segment touch the rectangle?"""
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - rx0), (dx, rx1 - x1), (-dy, y1 - ry0), (dy, ry1 - y1)):
        if p == 0:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                if t > t1: return False
                t0 = max(t0, t)
            else:
                if t < t0: return False
                t1 = min(t1, t)
    return True


PAD_U = 100   # 0.001 degree (about 90 m): a way is stored in every tile it passes within this distance of


def _tiles_of_path(q, tile_u):
    """Every tile a path passes through or within ~90 m of, including tiles it only crosses between two simplified points."""
    keys = set()
    for (la1, lo1), (la2, lo2) in zip(q, q[1:]):
        tx0 = math.floor((min(lo1, lo2) - PAD_U) / tile_u); tx1 = math.floor((max(lo1, lo2) + PAD_U) / tile_u)
        ty0 = math.floor((min(la1, la2) - PAD_U) / tile_u); ty1 = math.floor((max(la1, la2) + PAD_U) / tile_u)
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                if (tx, ty) in keys:
                    continue
                if _segment_hits_rect(lo1, la1, lo2, la2, tx * tile_u - PAD_U, ty * tile_u - PAD_U, (tx + 1) * tile_u + PAD_U, (ty + 1) * tile_u + PAD_U):
                    keys.add((tx, ty))
    return keys


def write_pack_v2(records, path, bbox=None):
    """records: (limit, mph, cls, direction, pts). bbox = (S, W, N, E) degrees to declare as coverage, else the data extent."""
    tile_u = round(TILE_MILLI_DEG / 1000 / UNIT)
    tiles = {}
    seen = set()
    lat_min = lon_min = 1e9
    lat_max = lon_max = -1e9
    for rec in records:
        c = compact_way(*rec)
        if c is None:
            continue
        flags, limit, q = c
        key = (flags, limit, tuple(q))
        if key in seen:
            continue
        seen.add(key)
        for la, lo in q:
            lat_min, lat_max = min(lat_min, la * UNIT), max(lat_max, la * UNIT)
            lon_min, lon_max = min(lon_min, lo * UNIT), max(lon_max, lo * UNIT)
        for k in _tiles_of_path(q, tile_u):
            tiles.setdefault(k, []).append((flags, limit, q))
    body = bytearray()
    index = []
    header_size = 28 + 16 * len(tiles)
    for k in sorted(tiles):
        start = header_size + len(body)
        _varint(len(tiles[k]), body)
        ox, oy = k[0] * tile_u, k[1] * tile_u
        for flags, limit, q in tiles[k]:
            body += bytes((flags, min(limit, 255)))
            _varint(len(q), body)
            _varint(_zig(q[0][0] - oy), body); _varint(_zig(q[0][1] - ox), body)
            for (a, b), (c2, d) in zip(q, q[1:]):
                _varint(_zig(c2 - a), body); _varint(_zig(d - b), body)
        index.append((k, start, header_size + len(body) - start))
    if bbox is None:
        bbox = (lat_min, lon_min, lat_max, lon_max)
    out = bytearray(b"DHSL") + struct.pack("<BBH", 2, 0, TILE_MILLI_DEG)
    out += struct.pack("<iiii", *[round(v * 1e6) for v in bbox])
    out += struct.pack("<I", len(tiles))
    for (x, y), off, ln in index:
        out += struct.pack("<iiII", x, y, off, ln)
    out += body
    with open(path, "wb") as f:
        f.write(out)
    return len(out), len(tiles)


def from_overpass(bbox):
    s, w, n, e = bbox
    q = f'[out:json][timeout:240];way["highway"~"^({HIGHWAYS})$"]["maxspeed"~"."]({s},{w},{n},{e});out tags geom;'
    data = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for attempt in range(6):
        for ep in ENDPOINTS:
            try:
                req = urllib.request.Request(ep, data=data, headers={"User-Agent": "DriveHalo-pack-builder/0.1"})
                doc = json.load(urllib.request.urlopen(req, timeout=300))
                return doc["elements"]
            except Exception as ex:
                last = ex
        time.sleep(10 * (attempt + 1))
    raise last


def records_from_overpass(bbox):
    recs, skipped = [], 0
    for el in from_overpass(bbox):
        geom = el.get("geometry") or []
        pts = [(g["lat"], g["lon"]) for g in geom]
        if len(pts) < 2:
            continue
        got = list(ways_from_tags(el.get("tags", {}), pts))
        if not got:
            skipped += 1
        recs.extend(got)
    return recs, skipped


def records_from_pbf(path):
    import osmium  # type: ignore

    class H(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.recs, self.skipped = [], 0

        def way(self, w):
            t = dict((k, v) for k, v in w.tags)
            if t.get("highway", "").replace("_link", "") not in CLASS or "maxspeed" not in t and "maxspeed:forward" not in t and "maxspeed:backward" not in t:
                return
            try:
                pts = [(n.lat, n.lon) for n in w.nodes]
            except Exception:
                return
            got = list(ways_from_tags(t, pts))
            if not got:
                self.skipped += 1
            self.recs.extend(got)

    h = H()
    h.apply_file(path, locations=True)
    return h.recs, h.skipped


def synthetic():
    lat, lon = 37.35, -121.95
    d = 100.0 / 111195.0
    return [
        (65, True, 1, 0, [(lat, lon), (lat, lon + 0.01)]),
        (35, True, 6, 0, [(lat + 2 * d, lon), (lat + 2 * d, lon + 0.01)]),
        (50, False, 3, 1, [(lat + 6 * d, lon), (lat + 6 * d, lon + 0.01)]),
    ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", help="output .dhsl path")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--bbox")
    g.add_argument("--pbf")
    g.add_argument("--synthetic", action="store_true")
    ap.add_argument("--v1", action="store_true", help="write the old, larger DHSL v1 layout")
    a = ap.parse_args()
    if a.synthetic:
        recs, skipped = synthetic(), 0
    elif a.bbox:
        recs, skipped = records_from_overpass([float(x) for x in a.bbox.split(",")])
    else:
        recs, skipped = records_from_pbf(a.pbf)
    size, tiles = (write_pack if a.v1 else write_pack_v2)(recs, a.out)
    print(f"{a.out}: {len(recs)} way records, {tiles} tiles, {size/1024:.0f} KiB (skipped non-numeric: {skipped})")


if __name__ == "__main__":
    main()
