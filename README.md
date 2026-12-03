# DriveHalo speed-limit packs

Builds the region packs (`.dhsl`) that the DriveHalo iOS app downloads, and publishes them with GitHub Pages.

- Source data: OpenStreetMap, extracted per US state from Geofabrik.
- Output: one pack per 1° cell (about 1,000 files, ~82 MB in total) plus `manifest.json`.
- Rebuilt automatically on the 1st of every month. Run it by hand from the Actions tab ("Build speed-limit packs" → Run workflow).
- Published at https://gamemarkr.github.io/drivehalo-packs/

Map data © OpenStreetMap contributors, available under the Open Database Licence (ODbL) 1.0: https://www.openstreetmap.org/copyright.
The packs are a derived database and are shared under the same licence.
