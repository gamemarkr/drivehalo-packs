#!/usr/bin/env python3
"""Builds a camera pack (.dhrc) from the California camera map on ticketsnipers.com.

    python3 scripts/build_cameras.py build-packs/cameras/us-ca-cameras.dhrc            # fetch + write
    python3 scripts/build_cameras.py out.dhrc --json all.json                           # from a saved response
    python3 scripts/build_cameras.py --dump file.dhrc                                   # read one back

The page loads its markers from one public request (admin-ajax.php action=cacm_fetch), the same one the map
makes. The data belongs to its publisher: check their terms before shipping it in the app.

DHRC v1 (little endian):
  magic "DHRC" | version u8 (=1) | reserved u8 | count u32 | bbox 4 x i32 micro-deg (south, west, north, east)
  | stringTableOffset u32 | then `count` fixed 20-byte records, sorted by latitude:
      lat i32 (micro-deg) | lon i32 | sourceId u32 | nameOffset u32 (into the string table)
      | type u8 (0 red light, 1 speed, 2 proposed intersection) | status u8 (0 active, 1 pending/proposed)
      | limitMph u8 (0 = unknown) | reserved u8
  string table: for each name, u16 length + UTF-8 bytes
"""
import argparse, json, struct, sys, urllib.parse, urllib.request

URL = "https://www.ticketsnipers.com/wp-admin/admin-ajax.php"
TYPES = {"red_light": 0, "speed": 1, "proposed_intersections": 2}
STATUS = {"active": 0, "pending": 1}


def fetch():
    body = urllib.parse.urlencode({"action": "cacm_fetch", "type": "", "county": "", "city": ""}).encode()
    req = urllib.request.Request(URL, body, {"User-Agent": "DriveHalo-pack-builder"})
    return json.load(urllib.request.urlopen(req, timeout=120))


def write(cams, path):
    rows = []
    for c in cams:
        try:
            lat, lon = round(float(c["lat"]) * 1e6), round(float(c["lng"]) * 1e6)
            t = TYPES[c["type"]]
        except (KeyError, ValueError):
            continue
        if not (32_000_000 <= lat <= 42_100_000 and -124_500_000 <= lon <= -114_000_000):
            continue                                   # outside California: a typo in the source
        st = STATUS.get(c.get("status"), 1)
        limit = int(c["speed_limit"]) if str(c.get("speed_limit", "")).isdigit() else 0
        rows.append((lat, lon, int(c["id"]), (c.get("title") or "").strip()[:200], t, st, min(limit, 255)))
    rows.sort()
    strings, offsets = bytearray(), []
    for r in rows:
        offsets.append(len(strings))
        b = r[3].encode("utf-8")
        strings += struct.pack("<H", len(b)) + b
    head = 4 + 1 + 1 + 4 + 16 + 4
    str_off = head + 20 * len(rows)
    lats = [r[0] for r in rows]; lons = [r[1] for r in rows]
    out = bytearray(b"DHRC" + struct.pack("<BBI", 1, 0, len(rows)))
    out += struct.pack("<4i", min(lats), min(lons), max(lats), max(lons)) + struct.pack("<I", str_off)
    for r, o in zip(rows, offsets):
        out += struct.pack("<iiIIBBBB", r[0], r[1], r[2], o, r[4], r[5], r[6], 0)
    out += strings
    open(path, "wb").write(out)
    return len(rows), len(out)


def dump(path):
    d = open(path, "rb").read()
    assert d[:4] == b"DHRC"
    ver, _, n = struct.unpack_from("<BBI", d, 4)
    south, west, north, east, so = struct.unpack_from("<4iI", d, 10)
    print(f"v{ver} {n} cameras, bbox {south/1e6:.4f},{west/1e6:.4f} .. {north/1e6:.4f},{east/1e6:.4f}")
    for i in range(n):
        lat, lon, sid, no, t, st, lim, _ = struct.unpack_from("<iiIIBBBB", d, 30 + 20 * i)
        (ln,) = struct.unpack_from("<H", d, so + no)
        yield sid, lat / 1e6, lon / 1e6, ("red light", "speed", "proposed")[t], ("active", "pending")[st], lim, d[so + no + 2: so + no + 2 + ln].decode()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?")
    ap.add_argument("--json", help="use a saved response instead of fetching")
    ap.add_argument("--dump")
    a = ap.parse_args()
    if a.dump:
        for row in dump(a.dump):
            print(*row, sep="\t")
        return
    if not a.out:
        sys.exit("need an output path")
    cams = json.load(open(a.json)) if a.json else fetch()
    n, size = write(cams, a.out)
    print(f"{n} of {len(cams)} cameras -> {a.out} ({size} bytes)")


if __name__ == "__main__":
    main()
