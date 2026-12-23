#!/usr/bin/env python3
"""Downloads every pack from the live pack site into a folder, so a partial rebuild can be published on top of it.

    python3 scripts/fetch_site.py site --url https://gamemarkr.github.io/drivehalo-packs/ [--skip us-n37-w122 ...]

Files whose SHA-256 already matches the manifest are not downloaded again. The manifest is NOT copied (it is rebuilt)."""
import argparse, hashlib, json, os, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

def fetch(url, timeout=120, tries=6):
    """GitHub Pages answers 503/429 now and then; one hiccup among ~1,000 files must not fail the whole build."""
    for i in range(tries):
        try:
            return urllib.request.urlopen(url, timeout=timeout).read()
        except Exception as e:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1) ** 2)    # 2, 8, 18, 32, 50 s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--url", required=True)
    ap.add_argument("--skip", nargs="*", default=[], help="pack ids to leave out (they are about to be rebuilt)")
    ap.add_argument("--only-cameras", action="store_true", help="fetch just the current camera list (a fallback if refreshing it fails)")
    a = ap.parse_args()
    base = a.url.rstrip("/") + "/"
    m = json.loads(fetch(base + "manifest.json", 60))
    os.makedirs(a.out, exist_ok=True)
    c = m.get("cameras")
    if c:
        data = fetch(base + c["path"], 60)
        if hashlib.sha256(data).hexdigest() == c["sha256"]:
            open(os.path.join(a.out, c["path"]), "wb").write(data)
    if a.only_cameras:
        print("camera list kept" if c else "no camera list on the site yet"); return
    json.dump({e["id"]: e["name"] for e in m["packs"]}, open(os.path.join(a.out, ".names.json"), "w"))   # build_us.py keeps these names
    todo = [e for e in m["packs"] if e["id"] not in a.skip]

    def get(e):
        dest = os.path.join(a.out, e["path"])
        if os.path.exists(dest) and hashlib.sha256(open(dest, "rb").read()).hexdigest() == e["sha256"]:
            return 0
        data = fetch(base + e["path"])
        if hashlib.sha256(data).hexdigest() != e["sha256"]:
            raise SystemExit(f"checksum mismatch for {e['path']}")
        open(dest, "wb").write(data)
        return 1
    with ThreadPoolExecutor(8) as ex:
        n = sum(ex.map(get, todo))
    print(f"{len(todo)} packs in {a.out} ({n} downloaded)")

if __name__ == "__main__":
    main()
