# Phase 2, Step 2: Stable Identifiers

Verified by `python scripts/check_identifiers.py` against the unmodified raw data. An identifier is "stable" here if it is present on every row, unique, and comes from the source (or is built only from source fields). Names are kept as properties but are never used as keys.

## Chosen identifiers

| Node | Graph key (`id`) | Built from | Why |
| --- | --- | --- | --- |
| `Tower` | `{UniqSysID}-{LocNum}`, e.g. `11518-1` | Source fields | Unique on all 1,079 rows, never blank. `UniqSysID` is the FCC licence key (it appears as `licKey` in each tower's FCC link) and `LocNum` is the location number within that licence |
| `FirePerimeter` | `CALFIRE-{OBJECTID}`, e.g. `CALFIRE-2364` | Source `OBJECTID` | Unique and never blank, but see the caveat below |
| `County` | `GEOID`, e.g. `06037` (Los Angeles) | Census FIPS code | Unique across the 58 California counties, 5 digits (state 06 + county) |
| `HealthcareFacility` | `FACID`, e.g. `010000001` | Source field | 9 digits, unique and never blank on all 14,878 rows. Read it as text, because 1,988 values start with 0 |

Keep the source's own fields on each node as well (for example `UniqSysID`, `LocNum`, `Callsign`, `OBJECTID`), so every result traces back to the source record.

## Why other candidates were rejected

**Towers**
- `UniqSysID` alone: only 67 distinct values for 1,079 towers, because one licence covers many locations.
- `LocNum` alone: only 143 distinct values, repeated across licences.
- `Callsign` alone: also 67 values. It maps one-to-one to `UniqSysID`, so `Callsign` + `LocNum` would work too, but the licence key is the better choice.
- `OBJECTID`: unique, but it is just a row number assigned by the hosting service.
- Coordinates: 209 towers share a location with another tower.

**Fires** (2000 onward: 8,878 fires)
- `INC_NUM`: set to the placeholder `00000000` on 7,561 rows, and 922 of the 2000+ fires have a placeholder or blank. Real values repeat too.
- `IRWINID`: missing on 5,247 of the 2000+ fires, and shared by several fires in 15 cases (for example, five separate 2015 fires share one ID, which looks like an incident complex).
- `FIRE_NUM`, `COMPLEX_ID`: blank on most rows.
- `FIRE_NAME` (with or without year): names repeat, and 51 of the 2000+ fires have none.
- (`YEAR_`, `UNIT_ID`, `INC_NUM`): 794 duplicates among the 2000+ fires.
- Geometry: 5 pairs of different fires have identical shapes, so shape alone is not a key either.

**Counties**
- `NAME`: unique within California, but it is a name. Use it as a label only.
- `COUNTYFP` (3 digits): only unique within a state. `GEOID` includes the state, so use that.

**Facilities**
- `HCAI_ID`: missing on 38.7% of rows, and one value is shared by two Gentiva hospice records.
- `CCN`, `NPI`, `IQIES_FACID`: missing on many rows and repeated on others (for example, 778 `CCN` repeats).
- `FINAL_LICENSE_NUMBER`: unique where present, but missing on 22.3% of rows.
- Name + address: 145 rows share both with another row.

## Caveats

1. **Fire `OBJECTID` is only as stable as the hosting service.** It is unique in this download, but it is a row number, and it may change if CAL FIRE republishes the layer. To protect against that, the fire node should also store a **content fingerprint** built from `YEAR_`, `UNIT_ID`, `INC_NUM`, `FIRE_NAME`, `ALARM_DATE` and a hash of the geometry. That fingerprint is unique across all 18,047 fires. If the data is re-downloaded, compare fingerprints to detect changes before trusting `OBJECTID`.
2. **A tower can only be identified within this download's source.** The key is stable as long as the FCC licence and location number stay the same.
3. **Facility FIPS codes and counties.** `FIPS_COUNTY_CODE` equals the county `GEOID`, so it can link a facility to its county directly. The one exception is `41015`, which is Curry County in Oregon (the Brookings branch), and it will not match a California county. Per the profile, 22 facilities and 10 towers have a recorded county that differs from the polygon they fall in. Use the polygon for `LOCATED_IN`, and keep the recorded county as a property.
4. **Duplicate-looking facility rows.** Facilities that share a name and address have different `FACID` values and are separate licensed records, so they stay separate nodes.
5. **Relationship keys.** Derived relationships such as `EXPOSED_TO` and `NEAR` are identified by the pair of node IDs they connect (plus the rule used), so reloading never creates duplicates.
