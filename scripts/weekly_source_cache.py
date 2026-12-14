"""Keep the last validated normalized CSV for each weekly source, encrypted at rest."""

import argparse
import io
import json
import os
import shutil
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from download_sources import NORMALIZED_CSV_NAMES
from load_to_bigquery import STALE_TTL_DAYS, read_local_meta


def recover_source(root, day, name, cache, cipher, failure=None):
    folder = root / name / day.isoformat()
    try:
        meta = read_local_meta(root, name, day)
        if meta["source"] != name or meta["snapshot_date"] != day.isoformat():
            raise ValueError("Source or snapshot mismatch")
    except (FileNotFoundError, ValueError, KeyError):
        folder.mkdir(parents=True, exist_ok=True)
        meta = {"source": name, "snapshot_date": day.isoformat(), "status": "missing",
                "downloaded_at": datetime.now(timezone.utc).isoformat(), "error": "No valid download record"}
    filename = NORMALIZED_CSV_NAMES[name]
    if not failure and meta["status"] == "fresh" and meta.get("valid_row_count") and (folder / filename).is_file():
        return meta
    error = failure or meta.get("error") or "Fresh download is empty or its normalized CSV is unavailable"
    meta.update(status="missing", error=error, valid_row_count=0)
    if cache.is_file() and cipher:
        try:
            with zipfile.ZipFile(io.BytesIO(cipher.decrypt(cache.read_bytes()))) as archive:
                old = json.loads(archive.read("_meta.json"))
                observed = date.fromisoformat(old["snapshot_date"])
                age = (day - datetime.fromisoformat(old["downloaded_at"]).date()).days
                if (old["source"] == name and old["status"] == "fresh" and observed <= day
                        and 0 <= age <= STALE_TTL_DAYS[name]):
                    temporary = folder / (filename + ".partial")
                    with archive.open(filename) as source, temporary.open("wb") as dest:
                        shutil.copyfileobj(source, dest)
                    temporary.replace(folder / filename)
                    meta = dict(old, status="stale", snapshot_date=day.isoformat(),
                                source_snapshot_date=observed.isoformat(), load_age_days=age,
                                normalized_csv_path=str(folder / filename), error=error)
        except (InvalidToken, zipfile.BadZipFile, KeyError, ValueError):
            print(f"::warning::Cannot use cached {name} snapshot")
    (folder / "_meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def save_source(root, day, name, cache, cipher):
    meta = read_local_meta(root, name, day)
    if meta["status"] != "fresh" or not meta["valid_row_count"]:
        return
    filename = NORMALIZED_CSV_NAMES[name]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr("_meta.json", json.dumps(meta))
        archive.write(root / name / day.isoformat() / filename, arcname=filename)
    cache.write_bytes(cipher.encrypt(buffer.getvalue()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["recover", "save"])
    parser.add_argument("--snapshot-date", type=date.fromisoformat, required=True)
    parser.add_argument("--input-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--cache-dir", type=Path, required=True)
    args = parser.parse_args()
    key = os.getenv("WEEKLY_SOURCE_CACHE_KEY")
    cipher = Fernet(key.encode()) if key else None
    if not cipher and args.action == "save":
        print("::warning::Weekly fallback cache disabled: missing WEEKLY_SOURCE_CACHE_KEY")
        return
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    for name in NORMALIZED_CSV_NAMES:
        path = args.cache_dir / f"{name}.enc"
        if args.action == "recover":
            recover_source(args.input_dir, args.snapshot_date, name, path, cipher)
        else:
            save_source(args.input_dir, args.snapshot_date, name, path, cipher)


if __name__ == "__main__":
    main()
