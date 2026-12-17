#!/usr/bin/env python3
"""Pulls the latest OpenStreetMap data into DriveHalo: speed limits, red light and speed cameras.

    python3 scripts/refresh_osm.py limits  --cells n37-w122 n37-w123 n38-w123   # rebuild speed-limit packs (.dhsl)
    python3 scripts/refresh_osm.py cameras                                       # rebuild the camera pack (.dhrc)
    python3 scripts/refresh_osm.py compare                                       # map: our cameras vs OSM cameras
    python3 scripts/refresh_osm.py all --cells n37-w122 n37-w123 n38-w123        # all three

Output goes to build-packs/osm-refresh/. Add --install to also copy the packs into ios/DriveHalo/Resources
(the app bundles them; rebuild and ship a new build, or host them for in-app download).

A cell name is "n<lat>-w<lon>": lower-left corner of a 1 degree square (n37-w122 = lat 37..38, lon -122..-121).
Speed limits come from the `maxspeed` tags on OSM roads. Cameras come from OSM nodes tagged highway=speed_camera or
enforcement=traffic_signals|red_light_camera|maxspeed (and enforcement relations). By default the camera pack is the
existing list PLUS every OSM camera that is not within 75 m of one already in it; use --osm-only for OSM alone.

Uses the public Overpass API (fair use: small requests, pauses between them). Data (c) OpenStreetMap contributors, ODbL.
OSM may lag behind an edit by a few minutes; Overpass is usually within a minute or two.
"""
import argparse, json, math, os, shutil, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import build_pack, build_cameras  # noqa: E402

OUT = os.path.join(ROOT, "build-packs", "osm-refresh")
RES = os.path.join(ROOT, "ios", "DriveHalo", "Resources")
EP = build_pack.ENDPOINTS
MATCH_M = 75


def overpass(query, tries=4):
    err = None
    for i in range(tries):
        for ep in EP:
            try:
                req = urllib.request.Request(ep, urllib.parse.urlencode({"data": query}).encode(), {"User-Agent": "DriveHalo-osm-refresh"})
                return json.load(urllib.request.urlopen(req, timeout=300))
            except Exception as e:  # rate limits and timeouts are normal on the public servers
                err = f"{ep}: {type(e).__name__}: {e}" + (f" (HTTP {e.code})" if hasattr(e, "code") else "")
                print("  overpass retry:", err, flush=True)
                time.sleep(8 * (i + 1))
    raise SystemExit(f"Overpass failed ({err}). The Geofabrik route (--geofabrik) does not use Overpass.")


def dist_m(a, b):
    la = math.radians(a[0] - b[0]); lo = math.radians(a[1] - b[1])
    h = math.sin(la / 2) ** 2 + math.cos(math.radians(a[0])) * math.cos(math.radians(b[0])) * math.sin(lo / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def near(p, pts, m):
    return any(abs(q[0] - p[0]) < m / 111000 * 1.5 and dist_m(p, q) < m for q in pts)


def parse_cell(c):
    n, w = c.split("-")
    return int(n[1:]), -int(w[1:])


# ---------------------------------------------------------------- speed limits
def build_limits(cells, install):
    os.makedirs(OUT, exist_ok=True)
    for c in cells:
        lat, lon = parse_cell(c)
        recs, skipped, step = [], 0, 0.25   # 0.25 degree pieces keep each Overpass request small
        seen = set()
        for i in range(4):
            for j in range(4):
                bb = [lat + i * step, lon + j * step, lat + (i + 1) * step, lon + (j + 1) * step]
                r, s = build_pack.records_from_overpass(bb)
                skipped += s
                for rec in r:
                    key = (rec[0], rec[2], rec[3], rec[4][0], rec[4][-1])   # a road crossing two pieces comes back twice
                    if key not in seen:
                        seen.add(key); recs.append(rec)
                print(f"  {c} piece {i}{j}: {len(r)} roads", flush=True)
                time.sleep(3)
        path = os.path.join(OUT, f"us-{c}.dhsl")
        size, tiles = build_pack.write_pack_v2(recs, path, bbox=(lat, lon, lat + 1, lon + 1))
        print(f"{path}: {len(recs)} roads, {size/1024:.0f} KiB (non-numeric skipped: {skipped})")
        if install:
            shutil.copy(path, os.path.join(RES, f"us-{c}.dhsl")); print(f"  installed into {RES}")


# ---------------------------------------------------------------- cameras
def kind_of(tags):
    en = (tags.get("enforcement") or "").lower().replace(" ", "_")
    if tags.get("highway") == "speed_display":
        return None
    if en in ("traffic_signals", "red_light_camera", "red_light"):
        return "red light"
    if en == "maxspeed" or (tags.get("highway") == "speed_camera" and en in ("", "maxspeed")):
        return "speed"
    return None


def osm_cameras(bbox="32.5,-124.5,42.0,-114.0"):
    q = (f'[out:json][timeout:240];(node["highway"="speed_camera"]({bbox});node["enforcement"]({bbox});'
         f'relation["type"="enforcement"]({bbox}););out tags center;'
         f'relation["type"="enforcement"]({bbox})->.r;node(r.r:"device");out;')
    els = overpass(q)["elements"]
    nodes = {e["id"]: e for e in els if e["type"] == "node" and "lat" in e}
    rels = [e for e in els if e["type"] == "relation"]
    out = []
    for e in els:
        if e["type"] == "node" and e.get("tags"):
            k = kind_of(e["tags"])
            if k: out.append((e["lat"], e["lon"], k, e["id"], e["tags"].get("name") or e["tags"].get("description") or "OpenStreetMap camera", e["tags"].get("maxspeed")))
    for r in rels:   # the camera itself is the relation's `device` member; the relation's own tags say what it enforces
        k = kind_of(r.get("tags", {}))
        c = r.get("center")
        if k and c: out.append((c["lat"], c["lon"], k, r["id"], r.get("tags", {}).get("name") or "OpenStreetMap camera", r["tags"].get("maxspeed")))
    uniq = []
    for o in out:   # a camera mapped as a node and as a relation device appears twice
        if not any(u[2] == o[2] and abs(u[0] - o[0]) < 0.0003 and dist_m(o, u) < 20 for u in uniq): uniq.append(o)
    return uniq


def osm_cameras_pbf(pbf):
    """Cameras from a Geofabrik extract: no Overpass, no rate limits. Needs `pip install osmium`."""
    import osmium
    out, device_nodes = [], {}
    for n in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(osmium.filter.KeyFilter("highway", "enforcement", "man_made")):
        if not n.location.valid():
            continue
        t = {k: v for k, v in n.tags}
        k = kind_of(t)
        pos = (n.location.lat, n.location.lon)
        if k:
            out.append((pos[0], pos[1], k, n.id, t.get("name") or t.get("description") or "OpenStreetMap camera", t.get("maxspeed")))
        if k or t.get("man_made") == "surveillance":
            device_nodes[n.id] = pos      # a relation's `device` member may be a bare surveillance node
    for r in osmium.FileProcessor(pbf, osmium.osm.RELATION).with_filter(osmium.filter.TagFilter(("type", "enforcement"))):
        t = {k: v for k, v in r.tags}
        k = kind_of(t)
        if not k:
            continue
        for m in r.members:
            if m.type == "n" and m.role == "device" and m.ref in device_nodes:
                p = device_nodes[m.ref]
                out.append((p[0], p[1], k, r.id, t.get("name") or "OpenStreetMap camera", t.get("maxspeed")))
    uniq = []
    for o in out:   # the same camera as a node and as a relation device
        if not any(u[2] == o[2] and abs(u[0] - o[0]) < 0.0003 and dist_m(o, u) < 20 for u in uniq): uniq.append(o)
    return uniq


def download_geofabrik(path):
    import subprocess, tempfile
    dest = os.path.join(tempfile.mkdtemp(), "extract.osm.pbf")
    url = f"https://download.geofabrik.de/{path}-latest.osm.pbf"
    print(f"downloading {url} ...", flush=True)
    subprocess.check_call(["curl", "-sSL", "--fail", "--retry", "5", "--retry-delay", "15", "-o", dest, url])
    return dest


def pack_cameras(path):
    return [(lat, lon, kind, sid, name, lim, status) for sid, lat, lon, kind, status, lim, name in build_cameras.dump(path)]


def official_lists():
    """Camera sites published by cities themselves (scripts/data/*.json, refreshed by e.g. sanjose_cameras.py)."""
    import glob
    out = []
    for f in sorted(glob.glob(os.path.join(HERE, "data", "*-cameras.json"))):
        out += json.load(open(f))["cameras"]
    return out


def apply_official(rows, official):
    """The city's own list wins: speed cameras from other sources inside its area are dropped (the old list there is stale),
    red light cameras are dropped only where the city lists one within 300 m, and the official cameras are added."""
    if not official:
        return rows
    speed = [o for o in official if o["type"] == "speed"]
    lat0, lat1 = min(o["lat"] for o in speed) - 0.03, max(o["lat"] for o in speed) + 0.03
    lon0, lon1 = min(o["lng"] for o in speed) - 0.03, max(o["lng"] for o in speed) + 0.03
    red = [(o["lat"], o["lng"]) for o in official if o["type"] == "red light"]
    kept, dropped = [], 0
    for r in rows:
        if r["type"] == "speed" and lat0 <= r["lat"] <= lat1 and lon0 <= r["lng"] <= lon1:
            dropped += 1; continue
        if r["type"] == "red_light" and near((r["lat"], r["lng"]), red, 300):
            dropped += 1; continue
        kept.append(r)
    for o in official:
        kept.append({"lat": o["lat"], "lng": o["lng"], "type": "speed" if o["type"] == "speed" else "red_light", "id": 2_000_000_000 + o["id"],
                     "title": o["title"][:200], "speed_limit": "0", "status": "active"})
    print(f"  official lists: {len(official)} cameras added, {dropped} older entries replaced")
    return kept


def build_camera_pack(osm_only, install, out=None, filename="us-ca-cameras.dhrc", pbf=None, geofabrik=None, use_osm=True, base_file=None):
    out = out or OUT
    os.makedirs(out, exist_ok=True)
    if not use_osm:
        osm = []
    elif geofabrik:
        osm = osm_cameras_pbf(download_geofabrik(geofabrik))
    else:
        osm = osm_cameras_pbf(pbf) if pbf else osm_cameras()
    base_path = base_file or os.path.join(RES, "us-ca-cameras.dhrc")
    base = [] if (osm_only and not base_file) else [c for c in pack_cameras(base_path) if c[2] in ("red light", "speed", "proposed")]
    rows = [{"lat": c[0], "lng": c[1], "type": {"red light": "red_light", "speed": "speed", "proposed": "proposed_intersections"}[c[2]], "id": c[3],
             "title": c[4], "speed_limit": c[5], "status": "active" if c[6] == "active" else "pending"} for c in base]
    kept = [(c[0], c[1]) for c in base if c[2] != "proposed"]
    added = 0
    for lat, lon, k, oid, name, lim in osm:
        if near((lat, lon), [(c[0], c[1]) for c in base if c[2] == k], MATCH_M):
            continue
        rows.append({"lat": lat, "lng": lon, "type": "red_light" if k == "red light" else "speed", "id": 1_000_000_000 + oid % 1_000_000_000,
                     "title": name[:200], "speed_limit": "".join(ch for ch in (lim or "") if ch.isdigit()) or "0", "status": "active"})
        added += 1
    rows = apply_official(rows, official_lists())
    path = os.path.join(out, filename)
    n, size = build_cameras.write(rows, path)
    print(f"{path}: {n} cameras ({len(base)} existing + {added} new from OSM; OSM total {len(osm)}), {size/1024:.0f} KiB")
    if install:
        shutil.copy(path, os.path.join(RES, "us-ca-cameras.dhrc")); print(f"  installed into {RES}")


# ---------------------------------------------------------------- compare map
PAGE = """<!doctype html><meta charset=utf-8><title>DriveHalo cameras vs OpenStreetMap</title>
<link rel=stylesheet href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>html,body,#m{height:100%;margin:0}.k{position:absolute;z-index:1000;top:10px;right:10px;background:#fff;padding:10px 12px;font:13px system-ui;border-radius:8px;box-shadow:0 1px 6px #0006;line-height:1.7}
.d{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:6px;vertical-align:middle;border:2px solid}</style>
<div id=m></div><div class=k><b>Cameras: ours vs OSM</b><br>
<span class=d style="background:#1e6bff;border-color:#1e6bff"></span>Ours only (__O__)<br>
<span class=d style="background:#ff8a00;border-color:#ff8a00"></span>OSM only (__S__)<br>
<span class=d style="background:#22b455;border-color:#22b455"></span>In both, within __M__ m (__B__)<br>
Square = speed camera, circle = red light<br><small>Use the layer control to hide any group.</small></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const D=__DATA__;
const map=L.map('m').setView([37.35,-121.95],10);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(map);
const C={ours:'#1e6bff',osm:'#ff8a00',both:'#22b455'},NAME={ours:'Ours only',osm:'OSM only',both:'In both'};
const groups={};for(const g in C){groups[NAME[g]]=L.layerGroup().addTo(map);}
for(const p of D){const sq=p.k==='speed';
 const icon=L.divIcon({className:'',iconSize:[14,14],html:`<div style="width:14px;height:14px;background:${C[p.g]};border:2px solid #fff;border-radius:${sq?'2px':'50%'};box-shadow:0 0 3px #000a;opacity:.9"></div>`});
 L.marker([p.a,p.o],{icon}).bindPopup(`<b>${p.k==='speed'?'Speed':'Red light'} camera</b><br>${p.n||''}<br>${NAME[p.g]}<br>${p.a.toFixed(5)}, ${p.o.toFixed(5)}`).addTo(groups[NAME[p.g]]);}
L.control.layers(null,groups,{collapsed:false,position:'topleft'}).addTo(map);
</script>"""


def compare():
    ours = [c for c in pack_cameras(os.path.join(RES, "us-ca-cameras.dhrc")) if c[2] in ("red light", "speed") and c[6] == "active"]
    osm = osm_cameras()
    pts = []
    both = ours_only = osm_only = 0
    for c in ours:
        hit = near((c[0], c[1]), [(o[0], o[1]) for o in osm if o[2] == c[2]], MATCH_M)
        pts.append({"a": round(c[0], 6), "o": round(c[1], 6), "k": "speed" if c[2] == "speed" else "red", "n": c[4], "g": "both" if hit else "ours"})
        both += hit; ours_only += not hit
    for o in osm:
        if not near((o[0], o[1]), [(c[0], c[1]) for c in ours if c[2] == o[2]], MATCH_M):
            pts.append({"a": round(o[0], 6), "o": round(o[1], 6), "k": "speed" if o[2] == "speed" else "red", "n": o[4], "g": "osm"}); osm_only += 1
    html = (PAGE.replace("__DATA__", json.dumps(pts)).replace("__O__", str(ours_only)).replace("__S__", str(osm_only))
            .replace("__B__", str(both)).replace("__M__", str(MATCH_M)))
    path = os.path.join(ROOT, "docs", "release", "preview", "camera-compare.html")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write(html)
    print("View it over http (OpenStreetMap's tile servers reject pages opened as files):\n  python3 -m http.server 8765 --directory docs/release/preview   then open http://localhost:8765/camera-compare.html")
    print(f"{path}\n  ours only {ours_only} | OSM only {osm_only} | both {both}")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["limits", "cameras", "compare", "all"])
    ap.add_argument("--cells", nargs="+", default=["n37-w122", "n37-w123", "n38-w123"])
    ap.add_argument("--install", action="store_true", help="copy results into ios/DriveHalo/Resources")
    ap.add_argument("--osm-only", action="store_true", help="cameras: OSM only, drop the existing list")
    ap.add_argument("--out", help="cameras: output folder (default build-packs/osm-refresh); the hosted site uses --out site --camera-file cameras.dhrc")
    ap.add_argument("--camera-file", default="us-ca-cameras.dhrc", help="cameras: output file name")
    ap.add_argument("--base", help="cameras: start from this .dhrc (e.g. the live site's list) instead of the bundled one")
    ap.add_argument("--no-osm", action="store_true", help="cameras: leave OpenStreetMap out (existing list + official city lists only)")
    ap.add_argument("--pbf", help="cameras: read a local .osm.pbf instead of calling Overpass")
    ap.add_argument("--geofabrik", help='cameras: download this Geofabrik extract and read it, e.g. "north-america/us/california"')
    a = ap.parse_args()
    if a.what in ("limits", "all"): build_limits(a.cells, a.install)
    if a.what in ("cameras", "all"): build_camera_pack(a.osm_only, a.install, a.out, a.camera_file, a.pbf, a.geofabrik, use_osm=not a.no_osm, base_file=a.base)
    if a.what == "compare": compare()


if __name__ == "__main__":
    main()
