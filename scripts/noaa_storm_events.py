"""Shared NOAA Storm Events download and county-level preparation helpers."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

import pandas as pd

NOAA_CSV_DIRECTORY = (
    "https://www.ncei.noaa.gov/pub/data/swdi/stormevents/csvfiles/"
)
NOAA_DETAILS_PATTERN = re.compile(
    r"StormEvents_details-ftp_v1\.0_d(?P<year>\d{4})_c(?P<created>\d{8})\.csv\.gz"
)
NOAA_REQUIRED_COLUMNS = {
    "BEGIN_DATE_TIME",
    "CZ_FIPS",
    "CZ_NAME",
    "CZ_TIMEZONE",
    "CZ_TYPE",
    "END_DATE_TIME",
    "EVENT_ID",
    "EVENT_TYPE",
    "EPISODE_ID",
    "STATE",
    "STATE_FIPS",
    "YEAR",
}


def select_latest_details_files(
    directory_listing: str,
    start_year: int = 2000,
    end_year: int | None = None,
) -> list[dict[str, Any]]:
    """Return the newest NOAA correction for each available data year."""
    current_year = datetime.now().year if end_year is None else end_year
    latest: dict[int, str] = {}
    for match in NOAA_DETAILS_PATTERN.finditer(directory_listing):
        year = int(match.group("year"))
        if start_year <= year <= current_year:
            filename = match.group(0)
            if year not in latest or filename > latest[year]:
                latest[year] = filename

    if not latest:
        raise ValueError(f"No NOAA details files found for {start_year}-{current_year}.")

    available_years = sorted(latest)
    missing_years = sorted(set(range(start_year, available_years[-1] + 1)) - set(latest))
    if missing_years:
        raise ValueError(
            "The NOAA directory is missing details files for data years: "
            + ", ".join(str(year) for year in missing_years)
        )

    return [
        {
            "year": year,
            "filename": latest[year],
            "url": NOAA_CSV_DIRECTORY + latest[year],
        }
        for year in available_years
    ]


def _text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _iso_event_datetime(value: Any, event_id: str, column: str) -> str | None:
    text = _text(value)
    if not text:
        return None
    try:
        parsed = datetime.strptime(text.title(), "%d-%b-%y %H:%M:%S")
    except ValueError as error:
        raise ValueError(
            f"NOAA event {event_id} has an invalid {column}: {text!r}"
        ) from error
    return parsed.isoformat(timespec="seconds")


def prepare_county_events(
    frame: pd.DataFrame,
    county_geoids: set[str],
    source_file: str,
    source_sha256: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Keep only California records whose NOAA location type is a county."""
    missing_columns = NOAA_REQUIRED_COLUMNS.difference(frame.columns)
    if missing_columns:
        raise ValueError(
            "NOAA details file is missing required columns: "
            + ", ".join(sorted(missing_columns))
        )

    counts = {
        "rows_read": len(frame),
        "california_rows": 0,
        "california_county_rows": 0,
        "california_non_county_rows": 0,
        "non_california_rows": 0,
    }
    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for record in frame.to_dict(orient="records"):
        state = _text(record["STATE"]).upper()
        state_fips = _text(record["STATE_FIPS"]).zfill(2)
        if state != "CALIFORNIA" and state_fips != "06":
            counts["non_california_rows"] += 1
            continue
        if state != "CALIFORNIA" or state_fips != "06":
            raise ValueError(
                "NOAA state name/FIPS mismatch for event "
                f"{_text(record['EVENT_ID'])!r}: {state!r}, {state_fips!r}"
            )
        counts["california_rows"] += 1

        if _text(record["CZ_TYPE"]).upper() != "C":
            counts["california_non_county_rows"] += 1
            continue

        source_event_id = _text(record["EVENT_ID"])
        if not source_event_id or not source_event_id.isdigit():
            raise ValueError(f"NOAA county record has invalid EVENT_ID {source_event_id!r}.")
        event_id = f"NOAA-{source_event_id}"
        if event_id in seen_ids:
            raise ValueError(f"Duplicate NOAA EVENT_ID across input records: {event_id}")
        seen_ids.add(event_id)

        county_fips = _text(record["CZ_FIPS"])
        if not county_fips.isdigit() or len(county_fips) > 3:
            raise ValueError(
                f"NOAA event {event_id} has invalid county CZ_FIPS {county_fips!r}."
            )
        county_geoid = f"06{county_fips.zfill(3)}"
        if county_geoid not in county_geoids:
            raise ValueError(
                f"NOAA event {event_id} references unknown California county "
                f"{county_geoid} ({_text(record['CZ_NAME'])})."
            )

        event_year_text = _text(record["YEAR"])
        if not event_year_text.isdigit() or int(event_year_text) < 2000:
            raise ValueError(f"NOAA event {event_id} has invalid YEAR {event_year_text!r}.")
        begin_datetime = _iso_event_datetime(
            record["BEGIN_DATE_TIME"], event_id, "BEGIN_DATE_TIME"
        )
        if begin_datetime is None:
            raise ValueError(f"NOAA county event {event_id} has no BEGIN_DATE_TIME.")

        counts["california_county_rows"] += 1
        events.append(
            {
                "event_id": event_id,
                "county_geoid": county_geoid,
                "properties": {
                    "event_id": event_id,
                    "noaa_event_id": source_event_id,
                    "episode_id": _text(record["EPISODE_ID"]) or None,
                    "event_type": _text(record["EVENT_TYPE"]),
                    "event_year": int(event_year_text),
                    "begin_date_time": begin_datetime,
                    "end_date_time": _iso_event_datetime(
                        record["END_DATE_TIME"], event_id, "END_DATE_TIME"
                    ),
                    "county_name_source": _text(record["CZ_NAME"]),
                    "county_timezone": _text(record["CZ_TIMEZONE"]) or None,
                    "source_cz_type": _text(record["CZ_TYPE"]).upper(),
                    "source_state": _text(record["STATE"]),
                    "source_state_fips": _text(record["STATE_FIPS"]),
                    "location_precision": "county",
                    "source_file": source_file,
                    "source_sha256": source_sha256,
                },
                "relationship_properties": {
                    "method": "noaa_county_location",
                    "source_event_id": source_event_id,
                    "source_county_fips": county_fips.zfill(3),
                    "source_county_name": _text(record["CZ_NAME"]),
                    "source_cz_type": _text(record["CZ_TYPE"]).upper(),
                    "location_precision": "county",
                },
            }
        )

    return events, counts
