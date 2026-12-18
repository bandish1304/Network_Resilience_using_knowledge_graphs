# Phase 8, Step 1: NOAA Storm Events at County Resolution

The NOAA extension imports California Storm Events records dated 2000 onward, retaining every event type only when NOAA explicitly codes its location as a county. The graph uses `(:StormEvent)-[:AFFECTED_COUNTY]->(:County)`. It does not create tower links from NOAA records.

## Source and location precision

The source is NOAA NCEI's [Storm Events bulk CSV directory](https://www.ncei.noaa.gov/pub/data/swdi/stormevents/csvfiles/), which provides per-data-year `details` CSVs compressed as gzip. The directory's [README](https://www.ncei.noaa.gov/pub/data/swdi/stormevents/csvfiles/README) explains that `dYYYY` identifies the data year and `cYYYYMMDD` identifies the file creation/correction date. The [bulk CSV format specification](https://www.ncei.noaa.gov/pub/data/swdi/stormevents/csvfiles/Storm-Data-Bulk-csv-Format.pdf) defines `EVENT_ID` as the event key and distinguishes the `CZ_TYPE` location codes:

- `C`: county/parish
- `Z`: NWS forecast zone
- `M`: marine area

Only rows where `STATE` is California and `CZ_TYPE` is `C` are imported. For these rows, the county portion in `CZ_FIPS` is zero-padded and prefixed with California's state FIPS (`06`) to match the graph's five-character `County.county_geoid`. Zone and marine rows are counted as out-of-scope because their codes are not county FIPS. Some event types are normally reported only at zone or marine resolution; those records are not reassigned to counties. Thus “all event types” means all types present among county-coded California records, not all NOAA records in California.

`BEGIN_DATE_TIME` and `END_DATE_TIME` are retained as local clock values in ISO-like text form, with `CZ_TIMEZONE` retained separately. The source format specification describes a different date representation than the current CSVs, so processing uses the verified current `DD-MON-YY HH:MM:SS` format and rejects malformed county-record dates rather than silently dropping them.

## Download and import

From the project root on Windows:

```powershell
python scripts\download_noaa_storm_events.py
powershell -ExecutionPolicy Bypass -File scripts\apply_schema.ps1
python scripts\import_noaa_storm_events.py
```

The downloader reads the NOAA directory listing, chooses the newest `c` correction for each available year from 2000 through the current available data year, downloads the compressed source files, verifies gzip integrity, and records byte sizes and SHA-256 checksums in `data/raw/noaa_storm_events/manifest.json`. If a previously downloaded file still matches its recorded checksum, it is reused. Raw NOAA files are not modified.

The importer verifies every source checksum and the prepared 58-county dataset, then validates each county FIPS against the prepared county keys before writing. It records source files, checksums, code version, counts, and location precision in a `Calculation` node. Stable `EVENT_ID` values and `MERGE` support reruns; old `AFFECTED_COUNTY` links for reimported events are reconciled, and events absent from the current source snapshot are removed after the current rows have loaded.

## Verified snapshot

The 2026-12-04 download contains 1,657,168 source rows across 27 annual files (data years 2000–2026). Of these, 38,286 rows are California records: 12,137 are county-coded and were imported; 26,149 are forecast-zone or marine records and were excluded. The retained records cover all 58 California counties and 20 event types.

Graph checks found 12,137 unique `StormEvent` nodes, each with exactly one `AFFECTED_COUNTY` link to a `County`; all retained nodes have `location_precision=county` and `source_cz_type=C`. There are no relationships between `StormEvent` and `Tower`. Re-running the importer preserved the graph totals at 37,040 nodes and 89,634 relationships, with one completed NOAA import calculation and no duplicate event IDs or event/county pairs. The graph retains two superseded NOAA calculation records from earlier importer versions for provenance.

Run the focused processing tests with:

```powershell
python -m unittest tests.test_noaa_storm_events -v
```

## Graph query

The reusable county summary is in [queries/noaa_storm_events.cypher](../queries/noaa_storm_events.cypher). For example:

```cypher
MATCH (calculation:Calculation {
    method: 'noaa_storm_event_county_import',
    status: 'completed'
})
MATCH (event:StormEvent {calculation_id: calculation.calculation_id})
      -[:AFFECTED_COUNTY]->(county:County)
WHERE event.event_year >= 2000
RETURN county.county_name AS county,
       event.event_type AS event_type,
       count(DISTINCT event) AS event_count
ORDER BY event_count DESC, county, event_type;
```

`AFFECTED_COUNTY` means the NOAA record is associated with that county in the details file. It does not establish a precise impact footprint, damage, service disruption, or exposure of any specific tower or facility. A county-level event is not spatially intersected with individual tower coordinates.

For this snapshot, San Bernardino had the most county-coded records (1,472), followed by San Diego (991) and Riverside (823). The exact result depends on the selected source corrections; use the manifest when citing counts.

## Limits

- NOAA records can be corrected; the downloader selects the newest correction currently listed for each year. Record retrieval and source-file checksums in the NOAA manifest when reporting counts.
- NOAA Storm Events is not a complete catalog of every hazardous weather event; the database has reporting and event-type coverage rules and a lag before recent events appear.
- County-coded records have county-level—not point-level—location precision. Forecast-zone and marine records are excluded rather than mapped to counties without an explicit, validated zone-to-county method.
- The project has no tower outage telemetry, network topology, measured coverage, or storm-impact polygons for these records. Do not describe a NOAA county relationship as tower-level exposure or proof of service loss.
