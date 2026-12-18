"""Minimal fire-exposure dashboard. Run: streamlit run app.py."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pydeck as pdk
import streamlit as st
from neo4j import GraphDatabase
from neo4j.exceptions import Neo4jError, ServiceUnavailable

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))

from dashboard_data import FIRE_PATH, fire_results, list_fires, load_fire_geometry, map_view
from import_graph import load_config

st.set_page_config(page_title="Disaster network resilience", layout="wide")
st.title("Historical fire exposure")
st.warning(
    "Geographic screening only: overlap or proximity does not establish damage, "
    "outage, coverage, or available service. Infrastructure snapshots may postdate the fire."
)
st.markdown(
    "**Exposure:** inside or on the mapped fire perimeter. **Near:** outside the "
    "perimeter and within the relationship's recorded threshold (normally 3 miles). "
    "Distances are straight-line distances to the perimeter area."
)


@st.cache_data(show_spinner=False)
def cached_geometry(fire_id: str, dataset_id: str, file_size: int, modified_ns: int):
    return load_fire_geometry(fire_id, dataset_id)


def fire_label(fire: dict) -> str:
    return f"{fire['year']} — {fire['fire_name'] or 'Unnamed fire'} ({fire['fire_id']})"


try:
    uri, username, password, database = load_config()
    with GraphDatabase.driver(uri, auth=(username, password)) as driver:
        driver.verify_connectivity()
        with driver.session(database=database) as session:
            fires = list_fires(session)
            if not fires:
                st.error("No fire records are in Neo4j. Import the core graph first.")
                st.stop()
            fire_ids = [fire["fire_id"] for fire in fires]
            by_id = {fire["fire_id"]: fire for fire in fires}
            default_index = fire_ids.index("CALFIRE-3293") if "CALFIRE-3293" in by_id else 0
            selected = st.selectbox(
                "Select a fire",
                fire_ids,
                index=default_index,
                format_func=lambda fire_id: fire_label(by_id[fire_id]),
            )
            rows = fire_results(session, selected)

    file_stat = FIRE_PATH.stat()
    geometry, bounds = cached_geometry(
        selected,
        by_id[selected]["geometry_dataset_id"],
        file_stat.st_size,
        file_stat.st_mtime_ns,
    )
except (Neo4jError, ServiceUnavailable, OSError, RuntimeError, ValueError) as error:
    st.error(f"Cannot display fire results: {error}")
    st.info("Start Neo4j and verify the prepared data and spatial calculations. See the run guide.")
    st.stop()

results = pd.DataFrame(
    rows,
    columns=[
        "asset_type", "asset_id", "name", "county", "classification",
        "distance_mi", "threshold_mi", "latitude", "longitude",
    ],
)
counts = results.groupby(["asset_type", "classification"]).size()
columns = st.columns(4)
for column, asset, relationship, label in [
    (columns[0], "Tower", "EXPOSED_TO", "Towers inside/on"),
    (columns[1], "Tower", "NEAR", "Towers near"),
    (columns[2], "Healthcare facility", "EXPOSED_TO", "Facilities inside/on"),
    (columns[3], "Healthcare facility", "NEAR", "Facilities near"),
]:
    column.metric(label, int(counts.get((asset, relationship), 0)))

st.subheader("Fire perimeter and linked infrastructure")
st.caption(
    "Red shaded area: fire perimeter. Blue: tower inside/on; orange: tower near. "
    "Purple: facility inside/on; teal: facility near. "
    "Markers show records, not service areas. Basemap requires an internet connection."
)
colors = {
    ("Tower", "EXPOSED_TO"): [30, 95, 220, 220],
    ("Tower", "NEAR"): [240, 145, 0, 220],
    ("Healthcare facility", "EXPOSED_TO"): [135, 55, 190, 220],
    ("Healthcare facility", "NEAR"): [0, 145, 135, 220],
}
map_rows = [
    {**row, "color": colors[(row["asset_type"], row["classification"])]}
    for row in rows
]
latitude, longitude, zoom = map_view(bounds)
layers = [
    pdk.Layer(
        "GeoJsonLayer",
        geometry,
        filled=True,
        stroked=True,
        get_fill_color=[220, 45, 45, 65],
        get_line_color=[180, 30, 30, 240],
        get_line_width=2,
        line_width_min_pixels=2,
        pickable=False,
    ),
    pdk.Layer(
        "ScatterplotLayer",
        map_rows,
        get_position="[longitude, latitude]",
        get_fill_color="color",
        get_radius=90,
        radius_min_pixels=5,
        radius_max_pixels=12,
        pickable=True,
    ),
]
st.pydeck_chart(
    pdk.Deck(
        layers=layers,
        initial_view_state=pdk.ViewState(latitude=latitude, longitude=longitude, zoom=zoom),
        map_style="light",
        tooltip={
            "text": "{asset_type}: {asset_id}\n{name}\n{classification}\nDistance: {distance_mi} miles"
        },
    ),
    width="stretch",
)

st.subheader("Linked records")
if results.empty:
    st.info("No tower or facility links were found for this fire in the completed calculations.")
else:
    st.dataframe(
        results.drop(columns=["latitude", "longitude"]),
        hide_index=True,
        width="stretch",
    )
    st.caption("EXPOSED_TO means inside/on; NEAR means outside within its recorded threshold.")
