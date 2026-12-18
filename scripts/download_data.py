"""Download unmodified raw copies of the core datasets and write a manifest.

Usage: python scripts/download_data.py [towers] [fires] [facilities] [counties]
With no arguments all core datasets are downloaded. Raw files are never edited.
"""
import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
MANIFEST = RAW / "manifest.json"
UA = {"User-Agent": "Mozilla/5.0"}

TOWERS_URL = (
    "https://services2.arcgis.com/FiaPA4ga0iQKduv3/arcgis/rest/services/"
    "Cellular_Towers_in_the_United_States/FeatureServer/0"
)
FIRES_URL = (
    "https://services1.arcgis.com/jUJYIo9tSA7EHvfZ/arcgis/rest/services/"
    "California_Historic_Fire_Perimeters/FeatureServer/2"
)
FACILITIES_URL = (
    "https://data.chhs.ca.gov/dataset/3b5b80e8-6b8d-4715-b3c0-2699af6e72e5/"
    "resource/f0ae5731-fef8-417f-839d-54a0ed3a126e/download/health_facility_locations.csv"
)
COUNTIES_URL = "https://www2.census.gov/geo/tiger/GENZ2023/shp/cb_2023_us_county_500k.zip"


class _RedirectHandler(urllib.request.HTTPRedirectHandler):
    """Drop the explicit :443 from redirects; it breaks signed S3 download URLs."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, newurl.replace(":443/", "/"))


_OPENER = urllib.request.build_opener(_RedirectHandler)


def get(url, retries=4):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with _OPENER.open(req, timeout=180) as resp:
                return resp.read()
        except Exception as exc:  # network errors are retried with backoff
            if attempt == retries - 1:
                raise
            print(f"  retry {attempt + 1} after error: {exc}")
            time.sleep(2 ** attempt)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def arcgis_download(layer_url, where, out_file, page_size, out_fields="*"):
    """Page through an ArcGIS FeatureServer layer and save GeoJSON (WGS84)."""
    base = {"where": where, "returnCountOnly": "true", "f": "json"}
    total = json.loads(get(f"{layer_url}/query?{urllib.parse.urlencode(base)}"))["count"]
    print(f"  {total} features expected")
    features = []
    offset = 0
    while offset < total:
        params = {
            "where": where,
            "outFields": out_fields,
            "outSR": 4326,
            "orderByFields": "OBJECTID",
            "resultOffset": offset,
            "resultRecordCount": page_size,
            "f": "geojson",
        }
        page = json.loads(get(f"{layer_url}/query?{urllib.parse.urlencode(params)}"))
        batch = page.get("features", [])
        if not batch:
            break
        features.extend(batch)
        offset += len(batch)
        print(f"  {len(features)}/{total}")
    out_file.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8"
    )
    return len(features), total


def record(manifest, key, url, path, **extra):
    manifest[key] = {
        "source_url": url,
        "file": str(path.relative_to(ROOT)).replace("\\", "/"),
        "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        **extra,
    }


def main():
    wanted = set(sys.argv[1:]) or {"towers", "fires", "facilities", "counties"}
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}

    if "towers" in wanted:
        print("Cellular towers (California)")
        d = RAW / "towers"
        d.mkdir(exist_ok=True)
        out = d / "cellular_towers_CA.geojson"
        n, total = arcgis_download(TOWERS_URL, "LocState='CA'", out, 1000)
        record(manifest, "towers", TOWERS_URL, out, records=n, expected=total,
               filter="LocState='CA'")

    if "fires" in wanted:
        print("CAL FIRE fire perimeters (California)")
        d = RAW / "fires"
        d.mkdir(exist_ok=True)
        out = d / "calfire_perimeters_CA.geojson"
        n, total = arcgis_download(FIRES_URL, "STATE='CA'", out, 500)
        record(manifest, "fires", FIRES_URL, out, records=n, expected=total,
               filter="STATE='CA'")

    if "facilities" in wanted:
        print("CDPH healthcare facilities")
        d = RAW / "facilities"
        d.mkdir(exist_ok=True)
        out = d / "health_facility_locations.csv"
        out.write_bytes(get(FACILITIES_URL))
        record(manifest, "facilities", FACILITIES_URL, out)

    if "counties" in wanted:
        print("Census county boundaries (national; filter to California later)")
        d = RAW / "counties"
        d.mkdir(exist_ok=True)
        out = d / "cb_2023_us_county_500k.zip"
        out.write_bytes(get(COUNTIES_URL))
        record(manifest, "counties", COUNTIES_URL, out)

    MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Manifest written to {MANIFEST}")


if __name__ == "__main__":
    main()
