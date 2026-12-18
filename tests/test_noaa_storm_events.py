import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from noaa_storm_events import prepare_county_events, select_latest_details_files
from import_noaa_storm_events import _read_manifest


def event_row(
    event_id="1001",
    state="CALIFORNIA",
    state_fips="6",
    county_type="C",
    county_fips="83",
    year="2024",
    begin="16-NOV-24 02:30:00",
    end="16-NOV-24 03:30:00",
):
    return {
        "BEGIN_DATE_TIME": begin,
        "CZ_FIPS": county_fips,
        "CZ_NAME": "SANTA BARBARA",
        "CZ_TIMEZONE": "PST-8",
        "CZ_TYPE": county_type,
        "END_DATE_TIME": end,
        "EVENT_ID": event_id,
        "EVENT_TYPE": "Flash Flood",
        "EPISODE_ID": "2002",
        "STATE": state,
        "STATE_FIPS": state_fips,
        "YEAR": year,
    }


class SelectLatestDetailsFilesTests(unittest.TestCase):
    def test_selects_latest_correction_for_each_data_year(self):
        listing = "\n".join(
            [
                "StormEvents_details-ftp_v1.0_d1999_c20260323.csv.gz",
                "StormEvents_details-ftp_v1.0_d2000_c20260323.csv.gz",
                "StormEvents_details-ftp_v1.0_d2000_c20261001.csv.gz",
                "StormEvents_details-ftp_v1.0_d2001_c20260323.csv.gz",
                *[
                    f"StormEvents_details-ftp_v1.0_d{year}_c20260323.csv.gz"
                    for year in range(2002, 2025)
                ],
                "StormEvents_details-ftp_v1.0_d2025_c20261119.csv.gz",
                "StormEvents_details-ftp_v1.0_d2026_c20261119.csv.gz",
                "StormEvents_fatalities-ftp_v1.0_d2026_c20261119.csv.gz",
            ]
        )

        selected = select_latest_details_files(listing, start_year=2000, end_year=2026)

        self.assertEqual(
            [(item["year"], item["filename"]) for item in selected],
            [
                (2000, "StormEvents_details-ftp_v1.0_d2000_c20261001.csv.gz"),
                (2001, "StormEvents_details-ftp_v1.0_d2001_c20260323.csv.gz"),
                *[
                    (year, f"StormEvents_details-ftp_v1.0_d{year}_c20260323.csv.gz")
                    for year in range(2002, 2025)
                ],
                (2025, "StormEvents_details-ftp_v1.0_d2025_c20261119.csv.gz"),
                (2026, "StormEvents_details-ftp_v1.0_d2026_c20261119.csv.gz"),
            ],
        )

    def test_rejects_missing_intermediate_data_years(self):
        listing = "\n".join(
            [
                "StormEvents_details-ftp_v1.0_d2000_c20260323.csv.gz",
                "StormEvents_details-ftp_v1.0_d2002_c20260323.csv.gz",
            ]
        )

        with self.assertRaisesRegex(ValueError, "2001"):
            select_latest_details_files(listing, start_year=2000, end_year=2026)


class PrepareCountyEventsTests(unittest.TestCase):
    def test_keeps_california_county_records_and_pads_county_fips(self):
        frame = pd.DataFrame([event_row()])

        events, counts = prepare_county_events(
            frame,
            {"06083"},
            "data/raw/noaa_storm_events/details.csv.gz",
            "a" * 64,
        )

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_id"], "NOAA-1001")
        self.assertEqual(events[0]["county_geoid"], "06083")
        self.assertEqual(events[0]["properties"]["event_type"], "Flash Flood")
        self.assertEqual(events[0]["properties"]["event_year"], 2024)
        self.assertEqual(events[0]["properties"]["begin_date_time"], "2024-11-16T02:30:00")
        self.assertEqual(events[0]["properties"]["location_precision"], "county")
        self.assertEqual(events[0]["properties"]["source_cz_type"], "C")
        self.assertEqual(events[0]["relationship_properties"]["source_county_fips"], "083")
        self.assertEqual(counts["california_county_rows"], 1)

    def test_excludes_zone_and_non_california_rows_without_county_mapping(self):
        frame = pd.DataFrame(
            [
                event_row(event_id="1001", county_type="Z", county_fips="73"),
                event_row(
                    event_id="1002",
                    state="NEVADA",
                    state_fips="32",
                    county_fips="3",
                ),
            ]
        )

        events, counts = prepare_county_events(frame, {"06083"}, "source.gz", "b" * 64)

        self.assertEqual(events, [])
        self.assertEqual(counts["california_rows"], 1)
        self.assertEqual(counts["california_non_county_rows"], 1)
        self.assertEqual(counts["non_california_rows"], 1)

    def test_rejects_unknown_county_fips(self):
        frame = pd.DataFrame([event_row(county_fips="999")])

        with self.assertRaisesRegex(ValueError, "06999"):
            prepare_county_events(frame, {"06083"}, "source.gz", "c" * 64)

    def test_rejects_inconsistent_state_name_and_fips(self):
        frame = pd.DataFrame([event_row(state_fips="32")])

        with self.assertRaisesRegex(ValueError, "state name/FIPS mismatch"):
            prepare_county_events(frame, {"06083"}, "source.gz", "d" * 64)

    def test_rejects_malformed_event_datetime(self):
        frame = pd.DataFrame([event_row(begin="not a date")])

        with self.assertRaisesRegex(ValueError, "invalid BEGIN_DATE_TIME"):
            prepare_county_events(frame, {"06083"}, "source.gz", "e" * 64)


class ReadNoaaManifestTests(unittest.TestCase):
    def test_hashes_exact_manifest_file_before_adding_runtime_paths(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_directory = root / "data" / "raw" / "noaa_storm_events"
            data_directory.mkdir(parents=True)
            source_path = data_directory / "source.csv.gz"
            source_path.write_bytes(b"source bytes")
            source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
            manifest = {
                "files": [
                    {
                        "path": "data/raw/noaa_storm_events/source.csv.gz",
                        "sha256": source_hash,
                    }
                ]
            }
            manifest_bytes = (json.dumps(manifest) + "\n").encode("utf-8")
            (data_directory / "manifest.json").write_bytes(manifest_bytes)

            loaded, manifest_hash = _read_manifest(root)

        self.assertEqual(manifest_hash, hashlib.sha256(manifest_bytes).hexdigest())
        self.assertEqual(loaded["files"][0]["absolute_path"], source_path.resolve())


if __name__ == "__main__":
    unittest.main()
