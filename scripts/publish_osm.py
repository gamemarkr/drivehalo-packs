#!/usr/bin/env python3
"""Publishes fresh OpenStreetMap data (speed limits + cameras) to the pack website the app downloads from.

    python3 scripts/publish_osm.py --region bay-area          # rebuild the Bay Area cells + camera list, then publish
    python3 scripts/publish_osm.py --cameras-only             # only the red light / speed camera list
    python3 scripts/publish_osm.py --cells us-n34-w119 us-n34-w118 --states california
    python3 scripts/publish_osm.py --all                      # full rebuild of every state (hours)

It starts the "Build speed-limit packs" workflow of the GitHub repo that serves the packs (needs `gh` signed in) and waits
for it. The workflow copies every untouched pack from the live site, rebuilds only what you asked for from OpenStreetMap,
rewrites manifest.json (checksums), and deploys to GitHub Pages. The app notices the new checksums:
  * automatically: once a day when it comes to the front (Wi-Fi, unless cellular downloads are allowed), or
  * on demand: Settings > Speed limit data > Download regions > "Check for updates".

An OSM edit shows up in the speed-limit packs after the next daily Geofabrik extract (usually within 24 hours); camera
edits show up within minutes, because the camera list is read live from the Overpass API.
"""
import argparse, subprocess, sys

REPO = "gamemarkr/drivehalo-packs"
WORKFLOW = "packs.yml"
REGIONS = {"bay-area": ("california", ["us-n37-w122", "us-n37-w123", "us-n38-w123"])}


def gh(*args, capture=False):
    r = subprocess.run(["gh", *args], text=True, capture_output=capture)
    if r.returncode != 0:
        sys.exit(f"gh {' '.join(args[:2])} failed:\n{r.stderr if capture else ''}")
    return r.stdout if capture else ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--region", choices=sorted(REGIONS))
    g.add_argument("--cells", nargs="+", help="cell ids, e.g. us-n37-w122")
    g.add_argument("--cameras-only", action="store_true")
    g.add_argument("--all", action="store_true", help="rebuild every state (the monthly job does this too)")
    ap.add_argument("--states", default="california", help="Geofabrik states the cells touch (default california)")
    ap.add_argument("--no-cameras", action="store_true", help="leave the camera list as it is")
    ap.add_argument("--no-wait", action="store_true", help="start the workflow and return")
    ap.add_argument("--repo", default=REPO)
    a = ap.parse_args()

    if a.all: states, cells = "", []
    elif a.cameras_only: states, cells = "none", []
    elif a.region: states, cells = REGIONS[a.region][0], REGIONS[a.region][1]
    else: states, cells = a.states, a.cells
    fields = ["-f", f"states={states}", "-f", f"cells={' '.join(cells)}", "-f", f"cameras={'false' if a.no_cameras else 'true'}"]
    print(f"Starting {WORKFLOW} in {a.repo}: states={states or 'all'} cells={' '.join(cells) or '-'} cameras={not a.no_cameras}")
    gh("workflow", "run", WORKFLOW, "-R", a.repo, *fields)
    if a.no_wait:
        print(f"Started. Watch it at https://github.com/{a.repo}/actions"); return
    import time; time.sleep(8)    # the run takes a moment to appear
    run_id = gh("run", "list", "-R", a.repo, "--workflow", WORKFLOW, "--limit", "1", "--json", "databaseId", "-q", ".[0].databaseId", capture=True).strip()
    subprocess.run(["gh", "run", "watch", run_id, "-R", a.repo, "--exit-status"])
    print(f"Done. Live at https://{a.repo.split('/')[0]}.github.io/{a.repo.split('/')[1]}/manifest.json")


if __name__ == "__main__":
    main()
