#!/usr/bin/env python3
"""Writes manifest.json for a folder of .dhsl region packs (sha256 + size), ready to host as static files.
Usage: make_manifest.py packs-out/ [--names "us-ca-san-jose=California: San Jose area"]"""
import hashlib, json, os, struct, sys

NAMES = {"us-ca-norcal": "Northern California", "us-ca-socal": "Southern California",
         "us-ca-san-jose": "California: San Jose area", "us-de-delaware": "Delaware"}

def main(folder):
    names_file = os.path.join(folder, ".names.json")   # written by fetch_site.py: names of packs that were not rebuilt
    if os.path.exists(names_file):
        for k, v in json.load(open(names_file)).items():
            NAMES.setdefault(k, v)
    entries = []
    for f in sorted(os.listdir(folder)):
        if not f.endswith(".dhsl"): continue
        path = os.path.join(folder, f)
        data = open(path, "rb").read()
        pid = f[:-5]
        # bounding box of the data, from the pack header: lets the app pick the right pack for where you are
        la0, lo0, la1, lo1 = [v / 1e6 for v in struct.unpack_from("<iiii", data, 8)]
        entries.append({"id": pid, "name": NAMES.get(pid, pid), "bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(), "path": f,
                        "bbox": [round(la0, 4), round(lo0, 4), round(la1, 4), round(lo1, 4)]})
    manifest = {"version": 1, "attribution": "Map data © OpenStreetMap contributors (ODbL)", "packs": entries}
    # The community camera list (built by refresh_osm.py cameras) rides along; older apps ignore the extra key.
    cams = os.path.join(folder, "cameras.dhrc")
    if os.path.exists(cams):
        data = open(cams, "rb").read()
        manifest["cameras"] = {"path": "cameras.dhrc", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                               "count": int.from_bytes(data[6:10], "little")}
    json.dump(manifest, open(os.path.join(folder, "manifest.json"), "w"), indent=1)
    print(f"{len(entries)} packs -> {folder}/manifest.json")

if __name__ == "__main__":
    main(sys.argv[1])
