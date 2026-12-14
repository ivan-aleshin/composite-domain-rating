"""Publish the validated weekly archive and update the stable consensus assets."""

import argparse
import json
from datetime import date
from pathlib import Path

from archive_to_release import (
    DEFAULT_LATEST_RELEASE_TAG, create_github_release, iso_week_tag, update_latest_github_release,
)


def publish(directory: Path, day: date, repo: str) -> None:
    csv = directory / f"domain_consensus_{day}.csv.gz"
    metadata = directory / f"meta_{day}.json"
    payload = json.loads(metadata.read_text())
    tag = iso_week_tag(day)
    if (not csv.is_file() or not csv.stat().st_size or payload["row_count"] <= 0
            or payload["snapshot_date"] != day.isoformat() or payload["release"]["tag"] != tag):
        raise ValueError(f"Incomplete or mismatched consensus archive for {day}")
    create_github_release(tag, day, csv, metadata, repo)
    update_latest_github_release(DEFAULT_LATEST_RELEASE_TAG, day, csv, metadata, repo)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-date", type=date.fromisoformat, required=True)
    parser.add_argument("--archive-dir", type=Path, required=True)
    parser.add_argument("--repo", required=True)
    args = parser.parse_args()
    publish(args.archive_dir, args.snapshot_date, args.repo)
