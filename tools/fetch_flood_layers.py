#!/usr/bin/env python3
"""
Download the CWQT portal's flood layers as GeoJSON (lat/long, WGS84) into data/flooding/.

Usage (from the repository's top folder):
    python tools/fetch_flood_layers.py                  # all layers, into data/flooding/
    python tools/fetch_flood_layers.py --out some/dir   # choose the folder
    python tools/fetch_flood_layers.py nj_cafe_4ft      # just one (or several) by key

After a new download: delete the older file of the same layer (the newest name wins anyway), and
update that layer's dates in data/data_sources.csv. The FloodNet sensors file is downloaded too,
but isn't on the map yet.

Standard library only. Each output file is named <key>_<YYYY-MM-DD>.geojson, so
the portal's `*` file patterns in data/layers.json pick up newer downloads.

ArcGIS services return at most 2,000 features per request, so this script pages
through each layer (resultOffset) and merges the pages into one FeatureCollection.
Sources and terms are listed in each layer's "source" and "credit" below; copy
them into data/data_sources.csv when a layer is added to the map.
"""

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request

# --------------------------------------------------------------------------
# Layers. "where" filters keep only what the portal needs (1% zones, the
# portal's NJ counties). "simplify" is ArcGIS maxAllowableOffset in degrees
# (0.00002 deg is about 2 m); used only for the very large single-polygon
# layers so the server can return them. The portal script simplifies further.
# --------------------------------------------------------------------------
NJ_PFIRM_COUNTIES = ["Hudson", "Bergen", "Essex", "Union", "Middlesex", "Somerset"]
NJ_CAFE_COUNTIES = ["HUDSON", "BERGEN", "ESSEX", "UNION", "MIDDLESEX"]  # tidal counties in the portal area
NJ_ALL_COUNTIES = NJ_CAFE_COUNTIES + ["SOMERSET", "PASSAIC"]  # portal keeps only 11 Passaic towns
# FEMA county map IDs: Hudson, Bergen, Essex, Union, Middlesex, Somerset, Passaic
NJ_DFIRM_IDS = ["34017C", "34003C", "34013C", "34039C", "34023C", "34035C", "34031C"]

LAYERS = {
    "nyc_pfirm_2015_1pct": {
        "type": "arcgis",
        "url": "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/S_FLD_HAZ_AR/FeatureServer/0",
        "where": "FLD_ZONE IN ('AE','VE','A','AO')",
        "fields": "FLD_ZONE,STATIC_BFE",
        "order": "FID",
        "source": "NYC DCP, FEMA 2015 Preliminary FIRM (S_FLD_HAZ_AR)",
        "credit": "FEMA via NYC Department of City Planning",
    },
    # Rutgers' statewide FEMA 1% composite (as of 2025-03-11): preliminary FIRMs where they
    # exist (the same 2015-2017 pieces as the PFIRM-only merge) and FEMA's effective NFHL
    # everywhere else, so Passaic and the rest of Somerset are covered too. Zones A, AE, AH,
    # AO, VE only (no 500-year). Preliminary pieces carry a null DFIRM_ID, so select them by
    # MERGE_SRC and the effective pieces by DFIRM_ID.
    "nj_fema_1pct": {
        "type": "arcgis",
        "url": "https://services1.arcgis.com/ze0XBzU1FXj94DJq/arcgis/rest/services/FEMA_1pct_Fld/FeatureServer/0",
        "where": ("(" + " OR ".join(f"MERGE_SRC LIKE '{c}_PFIRM%'" for c in NJ_PFIRM_COUNTIES) + ")"
                  " OR (MERGE_SRC LIKE 'NFHL%' AND DFIRM_ID IN (" + ",".join(f"'{d}'" for d in NJ_DFIRM_IDS) + "))"),
        "fields": "FLD_ZONE,STATIC_BFE,MERGE_SRC,DFIRM_ID",
        "order": "OBJECTID",
        "source": ("FEMA 1% Annual Chance Flood for New Jersey 20250311 (Rutgers Modified): "
                   "preliminary FIRMs where they exist, effective FIRMs elsewhere"),
        "credit": "FEMA; Rutgers University CUPR",
    },
    # 2080s, not 2050s: NPCC4's 90th-percentile rise for the 2080s (45 in) is the closest
    # match to NJ CAFE's 4 ft (48 in), so the two make one comparable "future" layer.
    # The 2050s layer is Flood_Plain_100yr_2050/FeatureServer/1 if it's ever wanted.
    "nyc_future_floodplain_2080s_1pct": {
        "type": "arcgis",
        "url": "https://services6.arcgis.com/yG5s3afENB5iO9fj/arcgis/rest/services/Flood_Plain_100yr_2080/FeatureServer/3",
        "where": "1=1",
        "fields": "*",
        "order": "FID",
        "simplify": 0.00002,
        "source": "NYC DCP Coastal Flood Hazard Mapper (2026), 2080s 1% floodplain: NPCC4 90th-percentile SLR (45 in) on 2015 PFIRM BFEs",
        "credit": "NYC Department of City Planning",
    },
    "nj_cafe_4ft": {
        "type": "arcgis",
        "url": "https://services1.arcgis.com/QWdNfRs7lkPq4g4Q/arcgis/rest/services/Tidal_Climate_Adjusted_Flood_Elevation_CAFE_SLR_4ft/FeatureServer/23",
        # FLD_ZONE: today's 1% zones (AE, VE, AO, A - NO BFE, FW floodway) plus 'SLR 4FT' (the
        # extra land reached with 4 ft more water). 'OW' (open water) is dropped so rivers
        # and the bay aren't shaded as flood zone.
        "where": "FLD_ZONE <> 'OW' AND COUNTY IN (" + ",".join(f"'{c}'" for c in NJ_CAFE_COUNTIES) + ")",
        "fields": "FLD_ZONE,COUNTY",
        "order": "OBJECTID",
        "source": "NJDEP Bureau of GIS, Tidal Climate Adjusted Flood Elevation (CAFE SLR 4ft)",
        "credit": ("This map was developed using New Jersey Department of Environmental Protection "
                   "Geographic Information System digital data, but this secondary product has not been "
                   "verified by NJDEP and is not state-authorized or endorsed."),
    },
    # Inland counterpart to CAFE: Rutgers' estimate of FEMA 1% + 3 ft statewide (NJDEP Inland
    # Flood Protection Rule). One polygon per municipality, so few features but large ones.
    # Layer 0 only; layer 1 holds low-lying areas cut off from the flood zone, left out here.
    # Built on Rutgers' 2023 FEMA composite (worst case of effective and preliminary maps).
    "nj_inland_dfe_3ft": {
        "type": "arcgis",
        "url": "https://services1.arcgis.com/ze0XBzU1FXj94DJq/arcgis/rest/services/NJ_FEMA_FP3_4_9_2024/FeatureServer/0",
        "where": "COUNTY IN (" + ",".join(f"'{c}'" for c in NJ_ALL_COUNTIES) + ")",
        "fields": "MUN,COUNTY",
        "order": "FID",
        "simplify": 0.00002,
        "source": "Rutgers NJ Inland Design Flood Elevation (FEMA 1% Chance Annual Flood Plus 3 Feet), 2024",
        "credit": "Rutgers University, NJ Agricultural Experiment Station, Office of Research Analytics",
    },
    "nyc_stormwater_moderate_current": {
        "type": "arcgis",
        "url": "https://services2.arcgis.com/IsDCghZ73NgoYoz5/ArcGIS/rest/services/Moderate_Current_Sea_Levels/FeatureServer/0",
        "where": "1=1",
        "fields": "Flooding_Category",
        "order": "OBJECTID",
        "simplify": 0.00002,
        "source": "NYC Stormwater Flood Map, Moderate Flood (2.13 in/hr) with Current Sea Levels (DEP/MOCEJ)",
        "credit": "NYC DEP / NYC Mayor's Office of Climate & Environmental Justice",
    },
    "floodnet_sensors": {
        "type": "socrata",
        "url": "https://data.cityofnewyork.us/resource/kb2e-tjy3.geojson",
        "source": "FloodNet: Sensor Deployment Metadata (NYC Open Data kb2e-tjy3)",
        "credit": "FloodNet (NYU, CUNY) via NYC Open Data",
    },
}

PAGE_SIZE = 1000          # below the 2,000 server cap, so large polygons don't time out
USER_AGENT = "SWIM-CWQT-portal/1.0 (flood layer fetch)"


def get_json(url, params, tries=4):
    """GET url?params and parse JSON, retrying on transient errors."""
    full = url + "?" + urllib.parse.urlencode(params)
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=300) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # network hiccup or server busy
            if attempt == tries:
                raise RuntimeError(f"Failed after {tries} tries: {full}\n{exc}") from exc
            time.sleep(5 * attempt)


def fetch_arcgis(cfg):
    features, offset = [], 0
    while True:
        params = {
            "where": cfg["where"],
            "outFields": cfg["fields"],
            "orderByFields": cfg["order"],
            "resultOffset": offset,
            "resultRecordCount": PAGE_SIZE,
            "outSR": 4326,
            "geometryPrecision": 6,
            "f": "geojson",
        }
        if cfg.get("simplify"):
            params["maxAllowableOffset"] = cfg["simplify"]
        page = get_json(cfg["url"].rstrip("/") + "/query", params)
        if "error" in page:
            raise RuntimeError(f"ArcGIS error: {page['error']}")
        batch = page.get("features", [])
        features.extend(batch)
        print(f"    {len(features):>6} features", flush=True)
        more = page.get("exceededTransferLimit") or page.get("properties", {}).get("exceededTransferLimit")
        if not batch or not more:
            return features
        offset += len(batch)


def fetch_socrata(cfg):
    page = get_json(cfg["url"], {"$limit": 50000})
    return page.get("features", [])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("keys", nargs="*", help=f"layers to fetch (default: all): {', '.join(LAYERS)}")
    default_out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "flooding")
    ap.add_argument("--out", default=default_out, help="output folder (default: data/flooding)")
    args = ap.parse_args()

    keys = args.keys or list(LAYERS)
    unknown = [k for k in keys if k not in LAYERS]
    if unknown:
        sys.exit(f"Unknown layer(s): {', '.join(unknown)}. Choose from: {', '.join(LAYERS)}")

    os.makedirs(args.out, exist_ok=True)
    today = dt.date.today().isoformat()
    for key in keys:
        cfg = LAYERS[key]
        print(f"{key}: {cfg['source']}", flush=True)
        feats = fetch_arcgis(cfg) if cfg["type"] == "arcgis" else fetch_socrata(cfg)
        fc = {
            "type": "FeatureCollection",
            "metadata": {"source": cfg["source"], "service": cfg["url"], "credit": cfg["credit"], "retrieved": today},
            "features": feats,
        }
        path = os.path.join(args.out, f"{key}_{today}.geojson")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(fc, fh, separators=(",", ":"))
        print(f"  -> {path}  ({len(feats)} features, {os.path.getsize(path) / 1e6:.1f} MB)\n", flush=True)


if __name__ == "__main__":
    main()
