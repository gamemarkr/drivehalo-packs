#!/usr/bin/env python3
"""Builds speed-limit region packs for the whole United States from OpenStreetMap (task 3.5).

For each of the 50 states + DC it downloads the Geofabrik extract, pulls out every road with a numeric
`maxspeed`, and cuts the result into 1-degree grid cells (about 69 x 50 miles). A cell becomes one `.dhsl`
pack, so the phone only ever downloads the few cells around it (a few MB), never a whole state.
Cells that touch two states are merged (roads that cross the border are de-duplicated).

    .venv/bin/python scripts/build_us.py site                    # everything (hours; resumable)
    .venv/bin/python scripts/build_us.py site --only delaware rhode-island
    .venv/bin/python scripts/build_us.py site --cell 0.5         # finer cells

Work files live in <out>/.work (safe to delete afterwards). Re-running skips states already processed.
Output: <out>/us-n37-w122.dhsl ..., manifest.json, README.txt, stats.json.
The pack format is DHSL v1 (shared/DriveHaloCore/.../SpeedLimit.swift); records come from build_pack.py.
"""
import argparse, json, math, os, pickle, struct, subprocess, sys, time, urllib.request
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_pack  # noqa: E402

INDEX_URL = "https://download.geofabrik.de/index-v1-nogeom.json"
TILE_MILLI_DEG = build_pack.TILE_MILLI_DEG
# 50 states + DC (the territories are left out: tiny and not a launch market).
STATE_CODES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def states(work):
    path = os.path.join(work, "geofabrik-index.json")
    if not os.path.exists(path):
        # curl with retries and IPv4: a runner's network can blip ("Network is unreachable"), and one blip must not fail the build.
        for attempt in range(6):
            if subprocess.call(["curl", "-4", "-sSL", "--fail", "--retry", "3", "--retry-delay", "5", "-o", path + ".part", INDEX_URL]) == 0:
                os.replace(path + ".part", path)
                break
            time.sleep(15 * (attempt + 1))
        else:
            raise SystemExit("could not download the Geofabrik index after 6 tries")
    out = []
    for f in json.load(open(path))["features"]:
        p = f["properties"]
        code = (p.get("iso3166-2") or [""])[0].replace("US-", "")
        if p.get("parent") == "us" and code in STATE_CODES:
            out.append({"id": p["id"].split("/")[1], "name": p["name"], "code": code, "url": p["urls"]["pbf"]})
    return sorted(out, key=lambda s: s["id"])


def cell_of(lat, lon, cell):
    return (math.floor(lat / cell), math.floor(lon / cell))


def md5_ok(path, url):
    """Geofabrik publishes <file>.md5 next to every extract."""
    import hashlib
    try:
        want = urllib.request.urlopen(url + ".md5", timeout=60).read().decode().split()[0]
    except Exception:
        return True      # no checksum available: rely on the reader's own checks
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == want


def process_state(args):
    """Download one state, return after writing <work>/state/<id>.pkl = {cell: [records]} with integer micro-degree points."""
    s, work, cell, keep_pbf = args
    done = os.path.join(work, "state", s["id"] + ".pkl")
    if os.path.exists(done):
        return s["id"], "cached", 0, 0
    t0 = time.time()
    pbf = os.path.join(work, "pbf", s["id"] + ".osm.pbf")
    os.makedirs(os.path.dirname(pbf), exist_ok=True)
    try:
        recs = None
        for attempt in range(3):
            if not os.path.exists(pbf):
                part = pbf + ".part"
                for dl in range(5):
                    r = subprocess.call(["curl", "-4", "-sSL", "--fail", "-C", "-", "-o", part, s["url"]])
                    if r == 0:
                        break
                    time.sleep(15 * (dl + 1))
                else:
                    return s["id"], "download failed", 0, 0
                if not md5_ok(part, s["url"]):      # a resumed or truncated download must never be processed
                    os.remove(part)
                    continue
                os.replace(part, pbf)
            try:
                recs, skipped = build_pack.records_from_pbf(pbf)
                break
            except Exception:
                os.remove(pbf)                      # corrupt: fetch again
        if recs is None:
            return s["id"], "could not read a valid extract", 0, 0
    except Exception as ex:
        return s["id"], f"error: {ex}", 0, 0
    cells = {}
    for limit, mph, cls, direction, pts in recs:
        ipts = tuple((round(la * 1e6), round(lo * 1e6)) for la, lo in pts[:65535])
        rec = (limit, mph, cls, direction, ipts)
        for k in {cell_of(la / 1e6, lo / 1e6, cell) for la, lo in ipts}:
            cells.setdefault(k, []).append(rec)
    os.makedirs(os.path.dirname(done), exist_ok=True)
    with open(done + ".tmp", "wb") as f:
        pickle.dump(cells, f, protocol=4)
    os.replace(done + ".tmp", done)
    if not keep_pbf:
        os.remove(pbf)
    return s["id"], "ok", len(recs), round(time.time() - t0)


def cell_id(lat_i, lon_i, cell):
    lat, lon = lat_i * cell, lon_i * cell
    f = (lambda v: ("%g" % abs(v)).replace(".", "p"))
    return f"us-{'n' if lat >= 0 else 's'}{f(lat)}-{'e' if lon >= 0 else 'w'}{f(lon)}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--only", nargs="*", help="state ids, e.g. delaware new-york")
    ap.add_argument("--cell", type=float, default=1.0, help="grid size in degrees (default 1.0)")
    ap.add_argument("--cells", nargs="*", help="write only these cells, e.g. us-n37-w122 (give every state they touch in --only, "
                                              "or border cells come out incomplete). Packs already in the output folder are kept.")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--keep-pbf", action="store_true")
    a = ap.parse_args()
    work = os.path.join(a.out, ".work")
    os.makedirs(os.path.join(work, "state"), exist_ok=True)
    allstates = states(work)
    chosen = [s for s in allstates if not a.only or s["id"] in a.only]
    print(f"{len(chosen)} states, {a.cell} degree cells, {a.workers} workers", flush=True)

    # 1) download + extract, a few states at a time (large states first so the tail is short)
    order = sorted(chosen, key=lambda s: s["id"] not in ("california", "texas", "new-york", "florida", "pennsylvania", "ohio", "illinois"))
    with Pool(a.workers) as pool:
        for sid, status, n, secs in pool.imap_unordered(process_state, [(s, work, a.cell, a.keep_pbf) for s in order]):
            print(f"  {sid}: {status} ({n} limit records, {secs}s)", flush=True)
            if status not in ("ok", "cached"):
                sys.exit(f"stopped: {sid} {status}")

    # 2) merge the states cell by cell (border cells get roads from both states), write packs
    chunks = os.path.join(work, "cells")
    os.makedirs(chunks, exist_ok=True)
    for f in os.listdir(chunks):
        os.remove(os.path.join(chunks, f))
    owner = {}      # cell -> {state name: count}
    for s in chosen:
        with open(os.path.join(work, "state", s["id"] + ".pkl"), "rb") as fh:
            cells = pickle.load(fh)
        for k, recs in cells.items():
            with open(os.path.join(chunks, f"{k[0]}_{k[1]}.pkl"), "ab") as ch:
                pickle.dump(recs, ch, protocol=4)
            owner.setdefault(k, {})[s["name"]] = owner.setdefault(k, {}).get(s["name"], 0) + len(recs)
        del cells
        print(f"  binned {s['id']}", flush=True)

    names, stats = {}, {"cells": 0, "bytes": 0, "ways": 0, "largest": [], "perState": {}}
    sizes = []
    want = set(a.cells) if a.cells else None
    for k in sorted(owner):
        if want is not None and cell_id(k[0], k[1], a.cell) not in want:
            continue
        seen, recs = set(), []
        with open(os.path.join(chunks, f"{k[0]}_{k[1]}.pkl"), "rb") as ch:
            while True:
                try:
                    part = pickle.load(ch)
                except EOFError:
                    break
                for r in part:
                    if r not in seen:
                        seen.add(r); recs.append(r)
        cid = cell_id(k[0], k[1], a.cell)
        s0, w0 = k[0] * a.cell, k[1] * a.cell
        size, _ = build_pack.write_pack_v2(recs, os.path.join(a.out, cid + ".dhsl"), (s0, w0, s0 + a.cell, w0 + a.cell))
        main_state = max(owner[k], key=owner[k].get)
        names[cid] = f"{main_state} {abs(s0):g}°{'N' if s0 >= 0 else 'S'} {abs(w0):g}°{'E' if w0 >= 0 else 'W'}"
        stats["cells"] += 1; stats["bytes"] += size; stats["ways"] += len(recs)
        stats["perState"][main_state] = stats["perState"].get(main_state, 0) + size
        sizes.append((size, cid))
    sizes.sort(reverse=True)
    stats["largest"] = [{"id": c, "bytes": b} for b, c in sizes[:10]]
    stats["medianBytes"] = sizes[len(sizes) // 2][0] if sizes else 0

    import make_manifest
    # Names of cells that were not rebuilt come from the live manifest (written by fetch_site.py).
    old_names = os.path.join(a.out, ".names.json")
    if os.path.exists(old_names):
        make_manifest.NAMES.update(json.load(open(old_names)))
    make_manifest.NAMES.update(names)
    make_manifest.main(a.out)
    open(os.path.join(a.out, "README.txt"), "w").write(
        "DriveHalo speed-limit region packs.\n"
        "Derived from OpenStreetMap data, (c) OpenStreetMap contributors, available under the Open Database Licence (ODbL) 1.0:\n"
        "https://www.openstreetmap.org/copyright\n"
        "These files are a derived database and are shared under the same licence.\n")
    json.dump(stats, open(os.path.join(a.out, "stats.json"), "w"), indent=1)
    print(f"{stats['cells']} packs, {stats['bytes']/1e6:.0f} MB total, median {stats['medianBytes']/1e3:.0f} KB, "
          f"largest {sizes[0][0]/1e6:.1f} MB" if sizes else "no packs")


if __name__ == "__main__":
    main()
