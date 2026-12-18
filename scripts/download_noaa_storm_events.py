"""Download the latest NOAA Storm Events details files from 2000 onward."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from noaa_storm_events import NOAA_CSV_DIRECTORY, select_latest_details_files

ROOT = Path(__file__).resolve().parents[1]
DATA_DIRECTORY = ROOT / "data" / "raw" / "noaa_storm_events"
MANIFEST_PATH = DATA_DIRECTORY / "manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_manifest() -> dict[str, Any]:
    if not MANIFEST_PATH.is_file():
        return {}
    try:
        value = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read NOAA manifest: {error}") from error
    if not isinstance(value, dict):
        raise RuntimeError("The NOAA manifest must contain a JSON object.")
    return value


def _download_file(url: str, destination: Path) -> None:
    temporary_path = destination.with_suffix(destination.suffix + ".part")
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            with temporary_path.open("wb") as target:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
        with gzip.open(temporary_path, "rb") as compressed:
            while compressed.read(1024 * 1024):
                pass
        os.replace(temporary_path, destination)
    except Exception:
        if temporary_path.exists():
            temporary_path.unlink()
        raise


def download_latest_files() -> dict[str, Any]:
    DATA_DIRECTORY.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(NOAA_CSV_DIRECTORY, timeout=60) as response:
        listing = response.read().decode("utf-8", errors="replace")
    files = select_latest_details_files(listing)
    previous_manifest = _read_manifest()
    previous_files = {
        entry.get("filename"): entry
        for entry in previous_manifest.get("files", [])
        if isinstance(entry, dict)
    }
    downloaded: list[dict[str, Any]] = []

    for source in files:
        path = DATA_DIRECTORY / source["filename"]
        previous = previous_files.get(source["filename"], {})
        existing_hash = None
        if path.is_file() and previous.get("sha256"):
            existing_hash = sha256_file(path)
        if existing_hash and existing_hash == previous["sha256"]:
            file_hash = existing_hash
        else:
            _download_file(source["url"], path)
            file_hash = sha256_file(path)

        downloaded.append(
            {
                **source,
                "path": str(path.relative_to(ROOT)),
                "bytes": path.stat().st_size,
                "sha256": file_hash,
            }
        )

    manifest = {
        "source": "NOAA Storm Events Database, bulk CSV details files",
        "source_url": NOAA_CSV_DIRECTORY,
        "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "coverage_start_year": 2000,
        "latest_data_year": downloaded[-1]["year"],
        "location_scope": "California records explicitly coded as county-level",
        "files": downloaded,
    }
    MANIFEST_PATH.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    manifest = download_latest_files()
    print(
        f"Verified {len(manifest['files'])} NOAA details files "
        f"for {manifest['coverage_start_year']}-{manifest['latest_data_year']}."
    )
    print(f"Manifest: {MANIFEST_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
