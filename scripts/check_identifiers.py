"""Verify the chosen stable identifiers against the raw data (read-only).

Usage: python scripts/check_identifiers.py
Exits with an error if any identifier is not unique, blank, or malformed.
"""
import hashlib
from pathlib import Path

import geopandas as gpd
import pandas as pd

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"


def check(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    if not ok:
        raise SystemExit(1)


def tower_id(df):
    return df.UniqSysID.astype(str) + "-" + df.LocNum.astype(str)


def fire_fingerprint(df):
    wkb = df.geometry.to_wkb().map(lambda b: hashlib.sha1(b).hexdigest()[:12])
    parts = [df.YEAR_, df.UNIT_ID, df.INC_NUM, df.FIRE_NAME, df.ALARM_DATE]
    return pd.concat([p.map(str) for p in parts] + [wkb], axis=1).apply("|".join, axis=1)


def main():
    t = gpd.read_file(RAW / "towers" / "cellular_towers_CA.geojson")
    check("Tower: UniqSysID + LocNum has no blanks", t[["UniqSysID", "LocNum"]].notna().all().all())
    check("Tower: UniqSysID + LocNum is unique", tower_id(t).is_unique, f"({len(t)} towers)")

    f = gpd.read_file(RAW / "fires" / "calfire_perimeters_CA.geojson")
    check("Fire: OBJECTID is unique", f.OBJECTID.is_unique, f"({len(f)} fires)")
    check("Fire: content fingerprint is unique", fire_fingerprint(f).is_unique)

    c = gpd.read_file(f"zip://{RAW / 'counties' / 'cb_2023_us_county_500k.zip'}")
    c = c[c.STATEFP == "06"]
    check("County: GEOID is unique, 58 California counties", c.GEOID.is_unique and len(c) == 58)

    x = pd.read_csv(RAW / "facilities" / "health_facility_locations.csv", dtype=str, encoding="utf-8-sig")
    check("Facility: FACID is 9 digits", x.FACID.str.fullmatch(r"\d{9}").all())
    check("Facility: FACID is unique", x.FACID.is_unique, f"({len(x)} facilities)")
    check("Facility: FIPS_COUNTY_CODE matches county GEOID (CA only)",
          set(x.FIPS_COUNTY_CODE[x.FIPS_COUNTY_CODE.str.startswith("06")]) <= set(c.GEOID))


if __name__ == "__main__":
    main()
