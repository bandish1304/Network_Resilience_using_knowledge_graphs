"""Profile the raw datasets (read-only) and write docs/phase2_data_profile.md.

Usage: python scripts/profile_data.py
"""
import re
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = ROOT / "docs" / "phase2_data_profile.md"

CA_BOUNDS = (-124.5, 32.5, -114.1, 42.1)  # approximate lon/lat box around California
lines = []


def out(text=""):
    text = re.sub(r"np\.int64\((-?\d+)\)", r"\1", text)
    lines.append(text)
    print(text)


def missing_table(df, cols=None):
    cols = cols or [c for c in df.columns if c != "geometry"]
    miss = df[cols].isna() | (df[cols].astype(str).apply(lambda s: s.str.strip()) == "")
    n = miss.sum()
    n = n[n > 0].sort_values(ascending=False)
    out("| Column | Missing/blank | % |")
    out("| --- | --- | --- |")
    for col, cnt in n.items():
        out(f"| {col} | {cnt:,} | {cnt / len(df):.1%} |")
    if n.empty:
        out("| (none) | 0 | 0% |")


def in_ca_box(x, y):
    return (x.between(CA_BOUNDS[0], CA_BOUNDS[2])) & (y.between(CA_BOUNDS[1], CA_BOUNDS[3]))


def profile_towers():
    out("## 1. Cellular towers")
    g = gpd.read_file(RAW / "towers" / "cellular_towers_CA.geojson")
    out(f"- Rows: **{len(g):,}**; columns: {len(g.columns) - 1}")
    out(f"- CRS: `{g.crs}`; geometry types: {dict(g.geom_type.value_counts())}")
    out(f"- Empty/null geometries: {int(g.geometry.isna().sum() + g.geometry.is_empty.sum())}")
    out(f"- Columns: {', '.join(c for c in g.columns if c != 'geometry')}")
    out("\n**Missing or blank values**\n")
    missing_table(g)
    out("\n**Duplicates**\n")
    out(f"- Fully duplicated rows (ignoring OBJECTID): {int(g.drop(columns=['OBJECTID', 'geometry']).duplicated().sum())}")
    out(f"- Duplicate `UniqSysID`: {int(g.UniqSysID.duplicated().sum())} (only {g.UniqSysID.nunique()} distinct)")
    out(f"- Duplicate (`UniqSysID`,`LocNum`): {int(g.duplicated(['UniqSysID', 'LocNum']).sum())}")
    out(f"- Duplicate (`Callsign`,`LocNum`): {int(g.duplicated(['Callsign', 'LocNum']).sum())}")
    xy = pd.DataFrame({"x": g.geometry.x, "y": g.geometry.y})
    out(f"- Towers sharing identical coordinates with another tower: {int(xy.duplicated(keep=False).sum())} "
        f"({xy.drop_duplicates().shape[0]:,} distinct locations)")
    out("\n**Geographic coverage**\n")
    b = g.total_bounds
    out(f"- Bounding box (lon/lat): {b[0]:.3f}, {b[1]:.3f} to {b[2]:.3f}, {b[3]:.3f}")
    outside = ~in_ca_box(xy.x, xy.y)
    out(f"- Points outside the California bounding box: {int(outside.sum())}")
    cnt = g.LocCounty.str.strip().replace("", pd.NA).dropna().str.upper().value_counts()
    out(f"- Distinct counties: {cnt.size} (1 tower has a blank county); `LocState` values: {dict(g.LocState.value_counts())}")
    out(f"- Top counties: {', '.join(f'{k.title()} ({v})' for k, v in cnt.head(8).items())}")
    out(f"- Counties with fewest towers: {', '.join(f'{k.title()} ({v})' for k, v in cnt.tail(5).items())}")
    # compare stored decimal degrees with geometry
    d = ((g.latdec - xy.y).abs().max(), (g.londec - xy.x).abs().max())
    out(f"- Max difference between `latdec`/`londec` and geometry: {d[0]:.6f}, {d[1]:.6f} degrees")
    out("\n**Categories**\n")
    out(f"- `LicStatus`: {dict(g.LicStatus.value_counts())}")
    out(f"- `StrucType`: {dict(g.StrucType.str.strip().replace('', '(blank)').value_counts())}")
    out(f"- Distinct licensees: {g.Licensee.nunique()}; top: "
        f"{'; '.join(f'{k} ({v})' for k, v in g.Licensee.value_counts().head(5).items())}")
    out("- Date fields: none (this layer is a snapshot; the service was last edited 2025-08-25)")
    out()


def profile_fires():
    out("## 2. CAL FIRE fire perimeters")
    g = gpd.read_file(RAW / "fires" / "calfire_perimeters_CA.geojson")
    out(f"- Rows: **{len(g):,}**; columns: {len(g.columns) - 1}")
    out(f"- CRS: `{g.crs}` (raw download was requested in WGS84); geometry types: {dict(g.geom_type.value_counts())}")
    out(f"- Null geometries: {int(g.geometry.isna().sum())}; empty: {int(g.geometry.is_empty.sum())}")
    valid = g.geometry.is_valid
    out(f"- Invalid geometries: **{int((~valid).sum())}**")
    out(f"- Columns: {', '.join(c for c in g.columns if c != 'geometry')}")
    out("\n**Missing or blank values**\n")
    missing_table(g)
    out("\n**Duplicates**\n")
    out(f"- Duplicate `OBJECTID`: {int(g.OBJECTID.duplicated().sum())}")
    ik = g.INC_NUM.notna() & (g.INC_NUM.astype(str).str.strip() != "") & (g.INC_NUM != "00000000")
    out(f"- `INC_NUM` is the placeholder `00000000` on {int((g.INC_NUM == '00000000').sum()):,} rows; "
        f"among the {int(ik.sum()):,} real values, duplicates: {int(g[ik].INC_NUM.duplicated().sum()):,}")
    ir = g.IRWINID.notna() & (g.IRWINID.astype(str).str.strip() != "")
    out(f"- Rows with an `IRWINID`: {int(ir.sum()):,}; duplicate `IRWINID` among those: {int(g[ir].IRWINID.duplicated().sum())}")
    key = ["FIRE_NAME", "YEAR_", "ALARM_DATE"]
    out(f"- Duplicate (`FIRE_NAME`,`YEAR_`,`ALARM_DATE`): {int(g.duplicated(key).sum())}")
    wkb = g.geometry.to_wkb()
    out(f"- Exact duplicate geometries: {int(wkb.duplicated().sum())}")
    out("\n**Dates and years**\n")
    out(f"- `YEAR_` range: {int(g.YEAR_.min())} to {int(g.YEAR_.max())}; missing `YEAR_`: {int(g.YEAR_.isna().sum())}")
    # date fields are stored as epoch milliseconds
    a = pd.to_datetime(g.ALARM_DATE, unit="ms", errors="coerce", utc=True)
    c = pd.to_datetime(g.CONT_DATE, unit="ms", errors="coerce", utc=True)
    out(f"- `ALARM_DATE`: parseable {int(a.notna().sum()):,}; range {a.min().date()} to {a.max().date()}")
    out(f"- `CONT_DATE`: parseable {int(c.notna().sum()):,}; range {c.min().date()} to {c.max().date()}")
    out(f"- Rows where `CONT_DATE` is before `ALARM_DATE`: {int((c < a).sum())}")
    yr_mismatch = a.dt.year.notna() & (a.dt.year != g.YEAR_)
    out(f"- Rows where the `ALARM_DATE` year differs from `YEAR_`: {int(yr_mismatch.sum())}")
    y = g.YEAR_.dropna().astype(int)
    recent = g[g.YEAR_ >= 2000]
    out(f"- Fires from 2000 onward: **{int((y >= 2000).sum()):,}** ({(y >= 2000).mean():.1%}); before 2000: {int((y < 2000).sum()):,}")
    out(f"- Among the 2000+ fires: missing `ALARM_DATE` {int(recent.ALARM_DATE.isna().sum())}, "
        f"missing `FIRE_NAME` {int((recent.FIRE_NAME.isna() | (recent.FIRE_NAME.astype(str).str.strip() == '')).sum())}, "
        f"invalid geometry {int((~recent.geometry.is_valid).sum())}")
    by = y.value_counts().sort_index()
    out(f"- Fires per decade: { {int(k): int(v) for k, v in y.floordiv(10).mul(10).value_counts().sort_index().items()} }")
    out(f"- Fewest fires in a year since 2000: {int(by[by.index >= 2000].min())} (year {int(by[by.index >= 2000].idxmin())}); "
        f"most: {int(by[by.index >= 2000].max())} (year {int(by[by.index >= 2000].idxmax())})")
    out("\n**Geographic coverage**\n")
    b = g.total_bounds
    out(f"- Bounding box (lon/lat): {b[0]:.3f}, {b[1]:.3f} to {b[2]:.3f}, {b[3]:.3f}")
    ctr = g.geometry.representative_point()
    out(f"- Perimeters whose representative point is outside the California bounding box: {int((~in_ca_box(ctr.x, ctr.y)).sum())}")
    out(f"- `STATE` values: {dict(g.STATE.value_counts())}")
    out("\n**Attributes**\n")
    out(f"- `AGENCY`: {dict(g.AGENCY.value_counts().head(8))}")
    out(f"- `CAUSE` codes: {dict(g.CAUSE.value_counts().head(10))}")
    out(f"- `GIS_ACRES`: min {g.GIS_ACRES.min():.2f}, median {g.GIS_ACRES.median():.1f}, max {g.GIS_ACRES.max():,.0f}; "
        f"missing {int(g.GIS_ACRES.isna().sum())}, zero/negative {int((g.GIS_ACRES <= 0).sum())}")
    out(f"- Fires under 10 acres: {int((g.GIS_ACRES < 10).sum()):,}")
    out()


def profile_facilities():
    out("## 3. Healthcare facilities (CDPH)")
    df = pd.read_csv(RAW / "facilities" / "health_facility_locations.csv", dtype=str, encoding="utf-8-sig")
    out(f"- Rows: **{len(df):,}**; columns: {len(df.columns)}")
    out("- CRS: not stored in the file; `LATITUDE`/`LONGITUDE` are treated as WGS84 (EPSG:4326)")
    out(f"- Columns: {', '.join(df.columns)}")
    out("\n**Missing or blank values** (columns with any)\n")
    missing_table(df)
    out("\n**Duplicates**\n")
    out(f"- Duplicate `FACID`: {int(df.FACID.duplicated().sum())}")
    out(f"- Fully duplicated rows: {int(df.duplicated().sum())}")
    name_addr = df.duplicated(["FACNAME", "ADDRESS", "CITY"], keep=False)
    out(f"- Rows sharing the same name + address + city with another row: {int(name_addr.sum())}")
    lat = pd.to_numeric(df.LATITUDE, errors="coerce")
    lon = pd.to_numeric(df.LONGITUDE, errors="coerce")
    out("\n**Geographic coverage**\n")
    out(f"- Missing/non-numeric coordinates: {int((lat.isna() | lon.isna()).sum())}")
    zero = ((lat == 0) | (lon == 0)).sum()
    out(f"- Coordinates equal to zero: {int(zero)}")
    outside = ~in_ca_box(lon, lat) & lat.notna()
    out(f"- Coordinates outside the California bounding box: {int(outside.sum())}")
    if outside.any():
        cols = ["FACID", "FACNAME", "CITY", "COUNTY_NAME", "LATITUDE", "LONGITUDE"]
        out(f"  - {df.loc[outside, cols].to_dict('records')}")
    xy = pd.DataFrame({"x": lon, "y": lat}).dropna()
    out(f"- Facilities sharing identical coordinates with another facility: {int(xy.duplicated(keep=False).sum()):,} "
        f"({xy.drop_duplicates().shape[0]:,} distinct locations)")
    out(f"- Distinct counties: {df.COUNTY_NAME.nunique()}; top: "
        f"{', '.join(f'{k} ({v})' for k, v in df.COUNTY_NAME.value_counts().head(6).items())}")
    out("\n**Categories**\n")
    out(f"- `FAC_TYPE_CODE`: {dict(df.FAC_TYPE_CODE.value_counts())}")
    out(f"- `LICENSED_CERTIFIED`: {dict(df.LICENSED_CERTIFIED.value_counts())}")
    out(f"- `FAC_STATUS_TYPE_CODE`: {dict(df.FAC_STATUS_TYPE_CODE.value_counts())}")
    out(f"- `LICENSE_STATUS_DESCRIPTION`: {dict(df.LICENSE_STATUS_DESCRIPTION.value_counts().head(6))}")
    out("\n**Dates**\n")
    for c in ["DATA_DATE", "INITIAL_LICENSE_DATE", "LICENSE_EFFECTIVE_DATE", "LICENSE_EXPIRATION_DATE"]:
        s = pd.to_datetime(df[c], errors="coerce")
        out(f"- `{c}`: parseable {int(s.notna().sum()):,}; range {s.min().date() if s.notna().any() else None} to "
            f"{s.max().date() if s.notna().any() else None}")
    exp = pd.to_datetime(df.LICENSE_EXPIRATION_DATE, errors="coerce")
    data_date = pd.to_datetime(df.DATA_DATE, errors="coerce").max()
    out(f"- Licenses with an expiration date before the data date ({data_date.date()}): {int((exp < data_date).sum()):,}")
    cap = pd.to_numeric(df.CAPACITY, errors="coerce")
    out(f"- `CAPACITY`: present for {int(cap.notna().sum()):,} rows; median {cap.median():.0f}; max {cap.max():.0f}")
    out()


def profile_counties():
    out("## 4. County boundaries (US Census, 2023, 1:500k)")
    zp = RAW / "counties" / "cb_2023_us_county_500k.zip"
    with zipfile.ZipFile(zp) as z:
        out(f"- Files in zip: {', '.join(n for n in z.namelist())}")
    g = gpd.read_file(f"zip://{zp}")
    out(f"- National rows: {len(g):,}; CRS: `{g.crs}`")
    ca = g[g.STATEFP == "06"]
    out(f"- California rows (`STATEFP` = 06): **{len(ca)}**; geometry types: {dict(ca.geom_type.value_counts())}; "
        f"invalid: {int((~ca.geometry.is_valid).sum())}")
    out(f"- Columns: {', '.join(c for c in g.columns if c != 'geometry')}")
    out(f"- Duplicate `GEOID` in California: {int(ca.GEOID.duplicated().sum())}; duplicate `NAME`: {int(ca.NAME.duplicated().sum())}")
    b = ca.total_bounds
    out(f"- California bounding box (lon/lat): {b[0]:.3f}, {b[1]:.3f} to {b[2]:.3f}, {b[3]:.3f}")
    out(f"- Date fields: none (vintage 2023)")
    out()
    return ca


def cross_checks(ca):
    out("## 5. Cross-dataset checks")
    t = gpd.read_file(RAW / "towers" / "cellular_towers_CA.geojson")
    f = pd.read_csv(RAW / "facilities" / "health_facility_locations.csv", dtype=str, encoding="utf-8-sig")
    f["LATITUDE"] = pd.to_numeric(f.LATITUDE, errors="coerce")
    f["LONGITUDE"] = pd.to_numeric(f.LONGITUDE, errors="coerce")
    ok = f.dropna(subset=["LATITUDE", "LONGITUDE"])
    fg = gpd.GeoDataFrame(ok, geometry=gpd.points_from_xy(ok.LONGITUDE, ok.LATITUDE), crs=4326)
    ca = ca.to_crs(4326)

    # county names
    cnames = set(ca.NAME.str.upper())
    tn = t.LocCounty.str.strip().str.upper()
    out(f"- Tower county names not matching a Census California county name: "
        f"{int((~tn.isin(cnames)).sum())} rows -> {sorted(set(tn[~tn.isin(cnames)]))[:10]}")
    fn = f.COUNTY_NAME.str.strip().str.upper()
    out(f"- Facility county names not matching a Census California county name: "
        f"{int((~fn.isin(cnames)).sum())} rows -> {sorted(set(fn[~fn.isin(cnames)]))[:10]}")

    # point-in-county checks
    tj = gpd.sjoin(t, ca[["NAME", "geometry"]], how="left", predicate="within")
    tj = tj[~tj.index.duplicated()]
    out(f"- Towers that fall inside no California county polygon (e.g., coastal or offshore): {int(tj.NAME.isna().sum())}")
    mism = tj.NAME.notna() & (tj.NAME.str.upper() != tj.LocCounty.str.strip().str.upper())
    out(f"- Towers whose recorded county differs from the county polygon they fall in: {int(mism.sum())}")
    fj = gpd.sjoin(fg, ca[["NAME", "geometry"]], how="left", predicate="within")
    fj = fj[~fj.index.duplicated()]
    out(f"- Facilities that fall inside no California county polygon: {int(fj.NAME.isna().sum())}")
    fm = fj.NAME.notna() & (fj.NAME.str.upper() != fj.COUNTY_NAME.str.strip().str.upper())
    out(f"- Facilities whose recorded county differs from the county polygon they fall in: {int(fm.sum())}")
    out()


def main():
    out("# Phase 2, Step 1: Data Profile")
    out()
    out("Generated by `python scripts/profile_data.py` from the unmodified files in `data/raw/`. "
        "Nothing has been cleaned or filtered yet.")
    out()
    profile_towers()
    profile_fires()
    profile_facilities()
    ca = profile_counties()
    cross_checks(ca)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nWrote {OUT}")


if __name__ == "__main__":
    main()
