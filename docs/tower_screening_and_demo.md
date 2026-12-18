# Historical tower screening and presentation demo

## What the screening does

The two read-only queries in [`queries/tower_screening.cypher`](../queries/tower_screening.cypher) use a selected historical fire and the existing spatial graph. They add no nodes, edges, outage events, or changes to existing queries.

1. The ranking lists tower records inside/on the selected fire first, then records outside but within 3 miles. Within each group, it lists records with fewer nearby tower records **outside that same fire's 3-mile screen** first. Remaining ties are sorted by fire distance and tower ID. This is a transparent geographic screening order, **not** a probability of failure or a measure of which tower was most damaged.
2. The graph view treats one selected tower as **assumed unavailable** and returns it, the fire, its `EXPOSED_TO` or `NEAR` fire relationship, and every other tower record within 5 miles, connected by existing `NEAR` relationships. Candidate-to-fire links are shown when present. The table labels candidates as inside/on the fire, within 3 miles outside it, or outside that 3-mile screen. The selected tower is not actually switched off.

Both queries require completed tower/fire and tower-neighbor calculations and return no rows if either calculation is missing or marked `running`. No rows can also mean the fire or selected tower ID is invalid, or the selected fire has no linked tower records. Check the calculation status and IDs before interpreting an empty result.

To inspect calculation states in Neo4j Browser:

```cypher
MATCH (c:Calculation)
WHERE c.method IN ['tower_fire_exposure_and_proximity', 'tower_neighbor_count']
RETURN c.method AS method, c.status AS status, c.calculation_id AS calculation_id
ORDER BY method, status;
```

The `NEAR` edge is geographic proximity, not a network connection. A record outside the fire screen is not necessarily safe, operational, compatible, or capable of carrying traffic. Some tower records share coordinates and do not necessarily represent separate physical sites. Tower locations are snapshots: their existence at the date of the historical fire is not established. The data does not model coverage, capacity, radio propagation, network topology, backup power, damage, or service recovery. NOAA events remain county-level and are not used in this tower/fire screening.

## Checked example: 2022 Camino Fire

For `CALFIRE-1543`, the current snapshot has two tower records inside/on the fire. The first, `12208-117`, has two nearby tower records:

| Candidate | Distance from selected tower | Relationship to Camino fire |
| --- | ---: | --- |
| `12208-112` | about 3.74 miles | outside the fire's 3-mile screen |
| `12208-118` | about 0.05 miles | inside/on the fire perimeter |

This example shows one candidate outside the screen, **not** a confirmed replacement. Another example is Thomas Fire `CALFIRE-3293`, tower `11877-6`: its graph view retains the tower and fire even though no other tower record is within 5 miles. Counts and IDs can change if the data snapshot or calculations are refreshed.

The Camino example was also checked in Neo4j Browser: query 1 displayed two ranking rows and query 2 rendered four nodes (one fire and three towers), two `EXPOSED_TO` edges, and two tower-to-tower `NEAR` edges. Tower captions can default to a property other than the ID; click a node and inspect `tower_id` to distinguish records.

## Presentation: overview and approach (about 2 minutes)

> Natural disasters can threaten cell towers and the communication services people depend on. The problem is that information about towers, past fires, and healthcare facilities comes from separate datasets, so it isn't easy to look at those locations together.
>
> My project brings those datasets together in a California-focused knowledge graph. I used Python to clean the data and GeoPandas and Shapely to calculate geographic relationships. Then I loaded towers, fire perimeters, healthcare facilities, and counties into Neo4j and used Cypher to query their connections.
>
> The core datasets are HIFLD tower records, CAL FIRE historical fire perimeters, CDPH healthcare facilities, and U.S. Census county boundaries. I also added NOAA storm events at the county level. The graph contains 1,079 tower records and 8,878 fire-perimeter records from 2000 onward.
>
> For wildfires, a tower inside or on a perimeter is marked exposed; one within 3 miles outside it is marked near. Towers within 5 miles of each other also have a nearby relationship. A new screening query lets me choose a historical fire, rank towers by their location relative to it and their nearby candidates, and explore a what-if case where one tower is assumed unavailable.
>
> One lesson I learned is that Python's geospatial libraries are useful for calculating distances and checking data, while Neo4j is useful for exploring relationships. Another is that nearby doesn't necessarily mean available: I don't have outage, coverage, or capacity data, so the project can't say whether a tower failed or whether another one could take over. An extension would be to add those datasets and study actual coverage or outages.

## Two-minute code demonstration: terminal and Neo4j

Practice once before presenting. These steps use the existing populated database and matching source snapshot; they do not download data, rebuild the graph, or call an LLM.

### Before the timed demo

1. Open PowerShell in the project folder. Start Neo4j and leave that window open:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start_neo4j.ps1
   ```

   Wait for `Started`. Open a **second** PowerShell window in the same project folder for the commands below. If Neo4j is already running, do not start a second instance.
2. Open `http://localhost:7474/browser/` and sign in with the locally stored credentials described in [Neo4j setup](neo4j_setup.md). Keep the password private and do not show it during the demo. Wait until the Browser shows the active `neo4j` database before running parameters or queries; immediately after connecting, the database may briefly show as unavailable.
3. Open [`tower_screening.cypher`](../queries/tower_screening.cypher) in VS Code. In Neo4j Browser, enter the following one at a time:

   ```cypher
   :param fire_id => 'CALFIRE-1543'
   ```

   ```cypher
   :param tower_id => '12208-117'
   ```

### During the demo

**Terminal — about 45 seconds.** In the second PowerShell window:

```powershell
Get-Content .\queries\tower_screening.cypher
$env:RUN_NEO4J_SCREENING_TESTS = '1'
python -m unittest discover -s tests -p test_tower_screening.py -v
```

Point out the `MATCH` and `OPTIONAL MATCH` patterns in the query file. The tests should show **four tests and `OK`**. Say: “These queries read the existing spatial relationships. The tests check candidate fire classifications, a tower with no neighbors, and invalid IDs.” The test uses the documented local snapshot; it requires Neo4j to be running. If the Python command fails because the packages are missing, use the Python environment described in the [run guide](phase7_run_guide.md).

**Neo4j Browser — about 75 seconds.** Copy and run **query 1 only** from the Cypher file. In table view, point out that Camino has two inside/on tower records and that each has one nearby record outside this fire's 3-mile screen. The ordering is a screening rule, not a predicted failure ranking.

Copy and run **query 2 only**. Select the Graph result view if needed. Click nodes to inspect `tower_id`, and relationships to inspect their type and distance. Point to `12208-117` as the assumed-unavailable tower, the Camino fire, and candidate `12208-112` about 3.74 miles away. Switch to the table view to show that `12208-112` is outside the 3-mile screen while `12208-118` is inside the perimeter. Say: “The NEAR edge means these records are geographically close. It doesn't mean the network can switch traffic to the other tower.”

If there is time, set `:param fire_id => 'CALFIRE-3293'` and `:param tower_id => '11877-6'`, then rerun query 2 to show a tower with no nearby tower record. The selected tower and fire should still appear. If a query returns no rows, check the IDs and calculation status rather than interpreting an empty result as an outage or zero risk.

Afterward, stop the Neo4j window you started with **Ctrl+C**. The graph remains saved.
