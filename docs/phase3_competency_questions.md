# Phase 3, Step 1: Knowledge Graph Questions

These are the questions the Knowledge Graph should be able to answer. They guide the schema and analysis. Tower-to-fire, tower-to-tower, and facility proximity relationships are loaded, and reusable Cypher queries are in [`docs/phase5_cypher_queries.md`](phase5_cypher_queries.md). The queries were exercised in Phase 5, and Phase 6 completed representative spatial and rerun validation.

## Scope and working assumptions

- Use the prepared California tower, fire perimeter, healthcare facility, and county data. Fires are from **2000 onward**.
- For a selected fire, **inside** means a point is within or on its perimeter. **Near a fire** means outside its perimeter and within a chosen distance. **Nearby towers** are within a chosen distance of the tower or facility being examined.
- The 3-mile threshold is approved for tower-to-fire and facility-to-fire `NEAR` relationships, and 5 miles is approved for tower-to-tower and facility-to-tower `NEAR` relationships.
- A tower described as **outside a selected fire perimeter** is not necessarily safe, operational, or outside other fires. A count of nearby towers is not a measure of cellular coverage or service availability.
- Tower and facility data are snapshots, not confirmed historical inventories. Comparing their locations with an older fire shows geographic overlap with the snapshot, not proof they existed at the time.

## Core questions

1. **For a selected fire, which towers are inside its perimeter or near it?**  
   Return the fire ID and year, tower IDs, counties, inside/near classifications, and distances to the perimeter in miles.

2. **For a selected fire, how many other towers are near each tower inside its perimeter?**  
   Return each inside tower, its county, and the number of distinct nearby tower records; include towers with zero neighbors and exclude the tower itself. This is a count of records, not necessarily distinct physical sites.

3. **For a selected fire, which healthcare facilities are inside its perimeter or near it?**  
   Return the fire ID and year, facility IDs, names, types, counties, inside/near classifications, and distances to the perimeter in miles.

4. **For a selected fire, which facilities inside or near it have few or no nearby towers outside that same fire perimeter?**  
   Return each facility and the count and IDs of distinct nearby tower records outside the selected perimeter, including a count of zero. Allow results to be sorted by count or filtered using a chosen maximum. This question combines facility-to-tower proximity and tower-to-fire location; it does not establish that any tower is operating.

5. **For a selected fire, how many towers and healthcare facilities inside its perimeter are in each county?**  
   Return the fire ID and year, county ID and name, and separate counts of distinct towers and facilities. Include counties with zero counts when displaying all California counties; do not add counts across different fires without accounting for entities exposed to multiple fires.

## Conditions for trustworthy answers

- Each answer should show the selected fire, relevant distances and thresholds, and source identifiers so results can be traced back to the data.
- Classify proximity with an explicit spatial calculation. A missing relationship alone must not be interpreted as outside a fire or as zero nearby towers unless the relevant calculations are complete and validated.
- Use the documented county assignment and note any nearest-county or source-county mismatch flags where relevant.
- Phase 6 validation is complete. Representative independent spatial comparisons, threshold cases, count reconciliation, and rerun checks are documented in the [Phase 6 validation records](phase6_spatial_validation.md).

NOAA storm questions are outside this core set and can be added if that optional dataset is incorporated later.
