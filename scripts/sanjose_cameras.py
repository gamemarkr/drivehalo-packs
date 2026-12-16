#!/usr/bin/env python3
"""Fetches the City of San Jose's official speed and red light camera sites and saves them to scripts/data/sanjose-cameras.json.

Source: the city's public GIS service, the layer behind its camera map (https://maps.visualizedot.com/TrafficSafety/SpeedCameras/):
https://geo.sanjoseca.gov/server/rest/services/DOT/DOT_TrafficSignalsParkingOpsLayers/MapServer/26
(33 Vision Zero speed camera sites + 4 red light sites). Data (c) City of San Jose. If the request fails the existing
snapshot is kept, so a build never loses the list.

    python3 scripts/sanjose_cameras.py
"""
import json, os, sys, urllib.parse, urllib.request

URL = "https://geo.sanjoseca.gov/server/rest/services/DOT/DOT_TrafficSignalsParkingOpsLayers/MapServer/26/query"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sanjose-cameras.json")


def main():
    q = urllib.parse.urlencode({"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson"})
    try:
        feats = json.load(urllib.request.urlopen(urllib.request.Request(f"{URL}?{q}", headers={"User-Agent": "DriveHalo-camera-list"}), timeout=60))["features"]
    except Exception as e:
        print(f"could not reach the city's service ({e}); keeping {OUT}"); return
    rows = []
    for f in feats:
        p, g = f["properties"], f.get("geometry")
        if not g or p.get("CAMERATYPE") not in ("Speed", "Red Light"):
            continue
        rows.append({"id": int(p["INTID"]), "type": "speed" if p["CAMERATYPE"] == "Speed" else "red light",
                     "lat": round(g["coordinates"][1], 6), "lng": round(g["coordinates"][0], 6),
                     "title": f"{p['LOCATION']}" + (f" ({p['TRAVELDIRECTION']})" if p.get("TRAVELDIRECTION") else ""),
                     "district": p.get("COUNCILDISTRICT")})
    if len(rows) < 20:
        sys.exit(f"only {len(rows)} cameras came back; not overwriting the snapshot")
    rows.sort(key=lambda r: r["id"])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"source": "City of San Jose, https://geo.sanjoseca.gov (layer DOT_TrafficSignalsParkingOpsLayers/26)", "cameras": rows}, open(OUT, "w"), indent=1)
    print(f"{len(rows)} cameras ({sum(r['type']=='speed' for r in rows)} speed, {sum(r['type']=='red light' for r in rows)} red light) -> {OUT}")


if __name__ == "__main__":
    main()
