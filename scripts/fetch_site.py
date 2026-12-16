#!/usr/bin/env python3
"""Downloads every pack from the live pack site into a folder, so a partial rebuild can be published on top of it.

    python3 scripts/fetch_site.py site --url https://gamemarkr.github.io/drivehalo-packs/ [--skip us-n37-w122 ...]

Files whose SHA-256 already matches the manifest are not downloaded again. The manifest is NOT copied (it is rebuilt)."""
import argparse, hashlib, json, os, urllib.request
from concurrent.futures import ThreadPoolExecutor

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--url", required=True)
    ap.add_argument("--skip", nargs="*", default=[], help="pack ids to leave out (they are about to be rebuilt)")
    a = ap.parse_args()
    base = a.url.rstrip("/") + "/"
    m = json.load(urllib.request.urlopen(base + "manifest.json", timeout=60))
    os.makedirs(a.out, exist_ok=True)
    json.dump({e["id"]: e["name"] for e in m["packs"]}, open(os.path.join(a.out, ".names.json"), "w"))   # build_us.py keeps these names
    todo = [e for e in m["packs"] if e["id"] not in a.skip]

    def get(e):
        dest = os.path.join(a.out, e["path"])
        if os.path.exists(dest) and hashlib.sha256(open(dest, "rb").read()).hexdigest() == e["sha256"]:
            return 0
        data = urllib.request.urlopen(base + e["path"], timeout=120).read()
        if hashlib.sha256(data).hexdigest() != e["sha256"]:
            raise SystemExit(f"checksum mismatch for {e['path']}")
        open(dest, "wb").write(data)
        return 1
    with ThreadPoolExecutor(8) as ex:
        n = sum(ex.map(get, todo))
    print(f"{len(todo)} packs in {a.out} ({n} downloaded)")

if __name__ == "__main__":
    main()
