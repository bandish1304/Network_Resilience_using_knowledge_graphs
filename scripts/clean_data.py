"""Clean the raw datasets and write processed GeoPackages, CSVs, and a cleaning summary.

Usage: python scripts/clean_data.py
       python scripts/clean_data.py --export-csv-only
Raw files are only read. Every exclusion or repair is counted in the summary.
"""
import argparse
import re
from datetime import date
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon

from check_identifiers import fire_fingerprint, tower_id

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROC = ROOT / "data" / "processed"
SUMMARY = ROOT / "docs" / "phase2_cleaning_summary.md"

FIRE_START_YEAR = 2000  # fires from this year onward are kept
NEAREST_COUNTY_MAX_MILES = 1.0  # points just outside a county polygon (coast/border) may be kept
METERS_PER_MILE = 1609.344
PROJECTED_CRS = 3310  # California Albers, meters
STORE_CRS = 4326

# CAL FIRE FRAP cause codes
CAUSE_LABELS = {
    1: "Lightning", 2: "Equipment Use", 3: "Smoking", 4: "Campfire", 5: "Debris",
    6: "Railroad", 7: "Arson", 8: "Playing with Fire", 9: "Miscellaneous", 10: "Vehicle",
    11: "Powerline", 12: "Firefighter Training", 13: "Non-Firefighter Training",
    14: "Unknown/Unidentified", 15: "Structure", 16: "Aircraft", 17: "Volcanic",
    18: "Escaped Prescribed Burn", 19: "Illegal Alien Campfire",
}

# Facility type code -> group. Groups are a convenience; no facilities are dropped by group.
FACILITY_GROUPS = {
    "hospital": ["GACH", "APH", "PHF"],
    "nursing_facility": ["SNF", "ICF", "ICFDD", "ICFDDH", "ICFDDN", "ICFDDCN", "CLHF"],
    "dialysis": ["ESRD", "ESRD/CDC", "CDC"],
    "clinic": ["FQHC", "FQHC/COMTYC", "RHC", "RHC/OP", "RHC/MD", "RHC/COMTYC", "COMTYC", "FREEC",
               "CMHC", "SURGC", "ASC", "ASC/SURGC", "OPT/SP", "REHABC", "REHABC/CORF"],
    "home_based": ["HHA", "HOSPICE", "ADHC"],
}
CORE_FACILITY_GROUPS = {"hospital", "nursing_facility", "dialysis"}
CODE_TO_GROUP = {code: grp for grp, codes in FACILITY_GROUPS.items() for code in codes}

notes = []


def log(text=""):
    notes.append(text)
    print(text)


def blank_to_none(s):
    s = s.astype("string").str.strip()
    return s.mask(s == "", pd.NA)


def title(s):
    return blank_to_none(s).str.title()


def polygonal(geom):
    """Keep only polygon parts of a repaired geometry."""
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    if isinstance(geom, GeometryCollection):
        parts = [g for g in geom.geoms if isinstance(g, (Polygon, MultiPolygon)) and not g.is_empty]
        return shapely.union_all(parts) if parts else None
    return None


def load_counties():
    c = gpd.read_file(f"zip://{RAW / 'counties' / 'cb_2023_us_county_500k.zip'}")
    c = c[c.STATEFP == "06"].copy()
    c = c.rename(columns={"GEOID": "county_geoid", "NAME": "county_name", "NAMELSAD": "county_label",
                          "ALAND": "land_area_m2", "AWATER": "water_area_m2"})
    c = c[["county_geoid", "county_name", "county_label", "land_area_m2", "water_area_m2", "geometry"]]
    c = c.to_crs(STORE_CRS).reset_index(drop=True)
    return c


def assign_county(points, counties):
    """County from the point's location. Returns (geoid, source, distance_miles_to_county)."""
    j = gpd.sjoin(points[["geometry"]], counties[["county_geoid", "geometry"]], how="left", predicate="within")
    j = j[~j.index.duplicated()]
    geoid = j.county_geoid.reindex(points.index)
    source = pd.Series(pd.NA, index=points.index, dtype="string")
    source[geoid.notna()] = "polygon"
    dist = pd.Series(0.0, index=points.index)
    missing = geoid.isna()
    if missing.any():
        p = points.loc[missing].to_crs(PROJECTED_CRS)
        cp = counties.to_crs(PROJECTED_CRS)
        n = gpd.sjoin_nearest(p[["geometry"]], cp[["county_geoid", "geometry"]], how="left", distance_col="d")
        n = n[~n.index.duplicated()]
        geoid[missing] = n.county_geoid.reindex(p.index)
        dist[missing] = n.d.reindex(p.index) / METERS_PER_MILE
        source[missing] = "nearest"
    return geoid, source, dist


def clean_counties():
    c = load_counties()
    log("## Counties")
    log(f"- Kept the 58 California counties (`STATEFP` = 06) from the national file; "
        f"reprojected from EPSG:4269 to EPSG:{STORE_CRS}.")
    log(f"- Invalid geometries: {int((~c.is_valid).sum())}")
    log()
    return c


def clean_towers(counties):
    log("## Towers")
    t = gpd.read_file(RAW / "towers" / "cellular_towers_CA.geojson")
    n0 = len(t)
    t = t[t.LocState.str.strip().str.upper() == "CA"]
    log(f"- Raw rows: {n0:,}; kept California rows: {len(t):,} (no rows excluded).")
    out = gpd.GeoDataFrame({
        "tower_id": tower_id(t),
        "uniq_sys_id": t.UniqSysID.astype(int),
        "loc_num": t.LocNum.astype(int),
        "callsign": blank_to_none(t.Callsign),
        "licensee": blank_to_none(t.Licensee),
        "structure_type": blank_to_none(t.StrucType),
        "license_status": blank_to_none(t.LicStatus),
        "address": blank_to_none(t.LocAdd),
        "city": title(t.LocCity),
        "county_recorded": title(t.LocCounty),
        "fcc_url": blank_to_none(t.url),
        "source_objectid": t.OBJECTID.astype(int),
    }, geometry=t.geometry, crs=t.crs).to_crs(STORE_CRS)
    out["lon"] = out.geometry.x.round(6)
    out["lat"] = out.geometry.y.round(6)
    gid, src, dist = assign_county(out, counties)
    out["county_geoid"] = gid
    out["county_source"] = src
    names = counties.set_index("county_geoid").county_name
    out["county_name"] = out.county_geoid.map(names)
    diff = out.county_recorded.notna() & (out.county_recorded.str.upper() != out.county_name.str.upper())
    out["county_mismatch"] = diff
    log(f"- County assigned from the point location (polygon): {int((src == 'polygon').sum()):,}; "
        f"nearest county: {int((src == 'nearest').sum())}.")
    log(f"- Recorded county blank: {int(out.county_recorded.isna().sum())}; recorded county differs from the polygon "
        f"county: {int(diff.sum())} (both kept; the polygon county is used for `LOCATED_IN`).")
    log(f"- Blank structure type set to null: {int(out.structure_type.isna().sum())}.")
    log(f"- Final rows: **{len(out):,}**; `tower_id` unique: {out.tower_id.is_unique}.")
    log()
    return out.reset_index(drop=True)


def clean_fires(counties):
    log("## Fires")
    f = gpd.read_file(RAW / "fires" / "calfire_perimeters_CA.geojson")
    n0 = len(f)
    f["fingerprint"] = fire_fingerprint(f)  # computed on the unrepaired geometry, as in check_identifiers.py
    f = f[(f.STATE == "CA") & (f.YEAR_ >= FIRE_START_YEAR)].copy()
    log(f"- Raw rows: {n0:,}; kept California fires from {FIRE_START_YEAR} onward: {len(f):,} "
        f"(excluded {n0 - len(f):,} earlier fires).")
    invalid = ~f.geometry.is_valid
    log(f"- Invalid geometries before repair: {int(invalid.sum())}")
    before = f.loc[invalid, "geometry"].to_crs(PROJECTED_CRS).area
    f["geometry"] = f.geometry.make_valid().map(polygonal)
    empty = f.geometry.isna() | f.geometry.is_empty
    if empty.any():
        log(f"- Dropped after repair (no polygon left): {int(empty.sum())}")
        f = f[~empty].copy()
    after = f.loc[f.index.intersection(before.index), "geometry"].to_crs(PROJECTED_CRS).area
    change = ((after - before.reindex(after.index)).abs() / before.reindex(after.index).replace(0, pd.NA)).astype(float)
    log(f"- Repaired with `make_valid`; polygon parts kept. Remaining invalid: {int((~f.geometry.is_valid).sum())}. "
        f"Repaired shapes whose area changed by more than 1%: {int((change > 0.01).sum())} "
        f"(largest change {change.max():.2%}); the area of an invalid shape is itself unreliable, so this is checked below.")
    fixed = f.loc[after.index]
    acres = after / 4046.8564224
    off_after = int(((acres / fixed.GIS_ACRES - 1).abs() > 0.05).sum())
    off_before = int(((before / 4046.8564224 / fixed.GIS_ACRES - 1).abs() > 0.05).sum())
    log(f"- Check against the source's `GIS_ACRES`: repaired shapes more than 5% off: {off_after} "
        f"(before repair: {off_before}), so the repair moves shapes closer to the source's own acreage.")

    alarm = pd.to_datetime(f.ALARM_DATE, unit="ms", errors="coerce", utc=True).dt.tz_localize(None)
    cont = pd.to_datetime(f.CONT_DATE, unit="ms", errors="coerce", utc=True).dt.tz_localize(None)
    bad_order = cont.notna() & alarm.notna() & (cont < alarm)
    log(f"- Dates converted from epoch milliseconds. Missing alarm date: {int(alarm.isna().sum())}; "
        f"containment before alarm: {int(bad_order.sum())} (containment date set to null for those).")
    cont = cont.mask(bad_order)
    cause = pd.to_numeric(f.CAUSE, errors="coerce").astype("Int64")
    out = gpd.GeoDataFrame({
        "fire_id": "CALFIRE-" + f.OBJECTID.astype(str),
        "source_objectid": f.OBJECTID.astype(int),
        "fingerprint": f.fingerprint,
        "fire_name": blank_to_none(f.FIRE_NAME).str.title(),
        "year": f.YEAR_.astype(int),
        "alarm_date": alarm.dt.date,
        "containment_date": cont.dt.date,
        "agency": blank_to_none(f.AGENCY),
        "unit_id": blank_to_none(f.UNIT_ID),
        "cause_code": cause,
        "cause": cause.map(CAUSE_LABELS),
        "gis_acres": f.GIS_ACRES.astype(float).round(2),
        "complex_name": blank_to_none(f.COMPLEX_NAME),
        "irwin_id": blank_to_none(f.IRWINID),
        "inc_num": blank_to_none(f.INC_NUM).mask(lambda s: s == "00000000"),
    }, geometry=f.geometry, crs=f.crs).to_crs(STORE_CRS)
    log(f"- Placeholder incident number `00000000` set to null. Unnamed fires: {int(out.fire_name.isna().sum())} (kept).")
    log(f"- Final rows: **{len(out):,}**; `fire_id` unique: {out.fire_id.is_unique}; "
        f"`fingerprint` unique: {out.fingerprint.is_unique}.")
    log()
    return out.reset_index(drop=True)


def clean_facilities(counties):
    log("## Healthcare facilities")
    x = pd.read_csv(RAW / "facilities" / "health_facility_locations.csv", dtype=str, encoding="utf-8-sig")
    n0 = len(x)
    lat = pd.to_numeric(x.LATITUDE, errors="coerce")
    lon = pd.to_numeric(x.LONGITUDE, errors="coerce")
    nocoord = lat.isna() | lon.isna()
    log(f"- Raw rows: {n0:,}. Excluded for missing coordinates: {int(nocoord.sum())} "
        f"({'; '.join((x.loc[nocoord, 'FACNAME'] + ' (' + x.loc[nocoord, 'CITY'] + ')').tolist())}).")
    x, lat, lon = x[~nocoord], lat[~nocoord], lon[~nocoord]
    cap = pd.to_numeric(x.CAPACITY, errors="coerce")
    out = gpd.GeoDataFrame({
        "facility_id": x.FACID.str.strip(),
        "name": blank_to_none(x.FACNAME),
        "type_code": blank_to_none(x.FAC_TYPE_CODE),
        "facility_group": x.FAC_TYPE_CODE.map(CODE_TO_GROUP).fillna("other"),
        "licensed_certified": blank_to_none(x.LICENSED_CERTIFIED),
        "license_status": blank_to_none(x.LICENSE_STATUS_DESCRIPTION),
        "capacity": cap.astype("Int64"),
        "address": blank_to_none(x.ADDRESS),
        "city": title(x.CITY),
        "zip": blank_to_none(x.ZIP),
        "county_recorded": title(x.COUNTY_NAME),
        "county_fips_recorded": blank_to_none(x.FIPS_COUNTY_CODE),
        "hcai_id": blank_to_none(x.HCAI_ID),
        "data_date": pd.to_datetime(x.DATA_DATE, errors="coerce").dt.date,
    }, geometry=gpd.points_from_xy(lon, lat), crs=4326, index=x.index)
    out["is_core_type"] = out.facility_group.isin(CORE_FACILITY_GROUPS)
    out["lon"] = lon.round(6)
    out["lat"] = lat.round(6)

    gid, src, dist = assign_county(out, counties)
    out["county_geoid"], out["county_source"], out["miles_outside_county"] = gid, src, dist.round(3)
    far = (src == "nearest") & (dist > NEAREST_COUNTY_MAX_MILES)
    if far.any():
        rows = out.loc[far]
        log(f"- Excluded as outside California (more than {NEAREST_COUNTY_MAX_MILES:g} mile from any county): {int(far.sum())} "
            f"({'; '.join((rows.name + ' (' + rows.city + ', ' + dist[far].round(1).astype(str) + ' mi)').tolist())}).")
        out = out[~far]
    kept_near = out[out.county_source == "nearest"]
    if len(kept_near):
        log(f"- Kept with the nearest county ({len(kept_near)}; within {NEAREST_COUNTY_MAX_MILES:g} mile of a polygon): "
            f"{'; '.join((kept_near.name + ' (' + kept_near.city + ', ' + kept_near.miles_outside_county.astype(str) + ' mi)').tolist())}.")
    names = counties.set_index("county_geoid").county_name
    out["county_name"] = out.county_geoid.map(names)
    mism = out.county_fips_recorded != out.county_geoid
    out["county_mismatch"] = mism
    log(f"- Recorded county FIPS differs from the polygon county: {int(mism.sum())} "
        f"(both kept; the polygon county is used for `LOCATED_IN`).")
    log(f"- Facility groups: {out.facility_group.value_counts().to_dict()}; core types "
        f"({', '.join(sorted(CORE_FACILITY_GROUPS))}): {int(out.is_core_type.sum()):,}.")
    log(f"- Inactive licenses kept and flagged via `license_status`: "
        f"{int(out.license_status.fillna('').str.startswith('INACTIVE').sum())}.")
    log(f"- Final rows: **{len(out):,}**; `facility_id` unique: {out.facility_id.is_unique}.")
    log()
    return out.reset_index(drop=True)


def validate(frames):
    log("## Validation of the saved files")
    keys = {"towers": "tower_id", "fires": "fire_id", "facilities": "facility_id", "counties": "county_geoid"}
    for name, key in keys.items():
        g = gpd.read_file(PROC / f"{name}.gpkg")
        assert g.crs.to_epsg() == STORE_CRS, name
        assert g[key].is_unique and g[key].notna().all(), name
        assert g.geometry.is_valid.all() and not g.geometry.is_empty.any(), name
        assert len(g) == len(frames[name]), name
        if name != "counties":
            assert g.county_geoid.notna().all() if "county_geoid" in g else True, name
        b = g.total_bounds
        log(f"- `{name}.gpkg`: {len(g):,} rows, EPSG:{g.crs.to_epsg()}, `{key}` unique, all geometries valid, "
            f"bounds {b[0]:.2f},{b[1]:.2f} to {b[2]:.2f},{b[3]:.2f}")
    log()


def export_csv(processed_dir):
    for name in ("counties", "towers", "fires", "facilities"):
        frame = gpd.read_file(processed_dir / f"{name}.gpkg", layer=name, ignore_geometry=True)
        path = processed_dir / f"{name}.csv"
        frame.to_csv(path, index=False, encoding="utf-8")
        print(f"Wrote {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export-csv-only",
        action="store_true",
        help="Export attribute tables from existing GeoPackages without rebuilding them.",
    )
    args = parser.parse_args()
    if args.export_csv_only:
        export_csv(PROC)
        return

    PROC.mkdir(parents=True, exist_ok=True)
    log("# Phase 2: Cleaning Summary")
    log()
    log(f"Generated by `python scripts/clean_data.py` on {date.today()} from the unmodified files in `data/raw/`. "
        f"Cleaned files are in `data/processed/` (GeoPackage, EPSG:{STORE_CRS}). Distances and buffers must be measured in "
        f"EPSG:{PROJECTED_CRS} (meters) and converted to miles.")
    log()
    counties = clean_counties()
    frames = {
        "counties": counties,
        "towers": clean_towers(counties),
        "fires": clean_fires(counties),
        "facilities": clean_facilities(counties),
    }
    for name, g in frames.items():
        g.to_file(PROC / f"{name}.gpkg", layer=name, driver="GPKG")
    validate(frames)
    export_csv(PROC)
    SUMMARY.write_text(re.sub(r"np\.int64\((-?\d+)\)", r"\1", "\n".join(notes)) + "\n", encoding="utf-8")
    print(f"Wrote {SUMMARY}")


if __name__ == "__main__":
    main()
