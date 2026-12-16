# DriveHalo speed-limit packs

Builds the region packs (`.dhsl`) that the DriveHalo iOS app downloads, and publishes them with GitHub Pages.

- Source data: OpenStreetMap, extracted per US state from Geofabrik.
- Output: one pack per 1° cell (about 1,000 files, ~82 MB in total) plus `manifest.json`.
- Also published: `cameras.dhrc`, the red light and speed camera list read live from OpenStreetMap (listed in `manifest.json`).
- Rebuilt automatically on the 1st of every month. Run it by hand from the Actions tab ("Build speed-limit packs" → Run workflow).
- Published at https://gamemarkr.github.io/drivehalo-packs/

Map data © OpenStreetMap contributors, available under the Open Database Licence (ODbL) 1.0: https://www.openstreetmap.org/copyright.
The packs are a derived database and are shared under the same licence.

## Fast refresh (after you edit OpenStreetMap)

Run "Build speed-limit packs" from the Actions tab with `states` (e.g. `california`) and `cells` (e.g. `us-n37-w122 us-n37-w123`),
or from the DriveHalo project: `python3 scripts/publish_osm.py --region bay-area` (or `--cameras-only`).
Untouched packs are copied from the live site; only the named cells are rebuilt, then `manifest.json` is rewritten.
The app compares checksums, so it picks up the new files by itself (once a day, or "Check for updates" in the app).
Speed-limit edits appear after the next daily Geofabrik extract; camera edits within minutes.
