"""Build and test a local consensus archive from normalized weekly source downloads."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
from cryptography.fernet import Fernet

from archive_to_release import PUBLIC_COLUMNS, iso_week_tag, write_lineage_json
from download_sources import DEFAULT_ALL_SOURCES, RISK_SOURCES
from fetch_crux import crux_month, fetch_crux
from load_to_bigquery import SOURCE_LOAD_CONFIGS, read_local_meta

from weekly_source_cache import recover_source

ROOT = Path(__file__).resolve().parents[1]
TYPES = {"STRING": "VARCHAR", "INT64": "BIGINT", "FLOAT64": "DOUBLE", "DATE": "DATE"}


def load_csv(con, path, config, meta, columns):
    csv_rows = con.read_csv(str(path), header=True, all_varchar=True)
    if csv_rows.columns != list(columns):
        raise ValueError(f"{config.source}: unexpected CSV columns")
    csv_rows.create_view("input_rows", replace=True)
    observed = date.fromisoformat(meta.get("source_snapshot_date", meta["snapshot_date"]))
    count = con.execute(
        f"INSERT INTO raw.{config.raw_table} SELECT *, ?, ? FROM input_rows",
        [observed, meta["downloaded_at"]],
    ).fetchone()[0]
    expected = meta["valid_row_count"]
    if config.source == "opr":
        # OPR retains individual observations until dbt deduplicates them.
        expected += meta["duplicate_registered_domains"]
    if not count or count != expected:
        raise ValueError(f"{config.source}: expected {expected} normalized rows, loaded {count}")
    return count


def load_inputs(con: duckdb.DuckDBPyConnection, root: Path, day: date, crux_path: Path,
                cache_dir: Path | None = None) -> dict:
    con.execute("CREATE SCHEMA raw")
    statuses = {}
    missing = []
    marker = os.getenv("SOURCE_LOAD_MARKER")
    for name, config in SOURCE_LOAD_CONFIGS.items():
        if marker:
            Path(marker).write_text(name)
        meta = read_local_meta(root, name, day)
        if meta["source"] != name or meta["snapshot_date"] != day.isoformat():
            raise ValueError(f"{name}: source metadata does not match the requested snapshot")
        columns = {field.name: TYPES[field.field_type] for field in config.load_schema}
        schema = ", ".join(f"{key} {kind}" for key, kind in columns.items())
        con.execute(f"CREATE TABLE raw.{config.raw_table} ({schema}, snapshot_date DATE, ingested_at TIMESTAMPTZ)")
        count = 0
        while meta["status"] in {"fresh", "stale"}:
            path = root / name / day.isoformat() / config.normalized_csv_name
            try:
                count = load_csv(con, path, config, meta, columns)
                break
            except (duckdb.InvalidInputException, duckdb.ConversionException, duckdb.IOException, ValueError) as exc:
                if cache_dir is None:
                    raise
                con.execute(f"DELETE FROM raw.{config.raw_table}")
                reason = f"Normalized {name} input failed validation ({type(exc).__name__})"
                print(f"::warning::{reason}")
                key = os.getenv("WEEKLY_SOURCE_CACHE_KEY")
                # Retry a failed fresh load once with a previously validated snapshot.
                cipher = Fernet(key.encode()) if key and meta["status"] == "fresh" else None
                meta = recover_source(root, day, name, cache_dir / f"{name}.enc", cipher, failure=reason)
        if meta["status"] == "missing":
            missing.append(name)
        elif meta["status"] not in {"fresh", "stale"}:
            raise ValueError(f"{name}: unsupported input status {meta['status']}")
        statuses[name] = {
            "status": meta["status"],
            "load_status": "success" if meta["status"] == "fresh" else meta["status"],
            "row_count": count,
            "load_age_days": meta.get("load_age_days", 0) if count else None,
            "age_days": (datetime.now(timezone.utc) - datetime.fromisoformat(meta["downloaded_at"])).days,
            "update_started_at": meta.get("downloaded_at"),
            "source_metadata": meta,
            "update_completed_at": meta.get("downloaded_at"),
            "error_message": meta.get("error"),
        }
    if marker:
        Path(marker).unlink()
    if len(set(DEFAULT_ALL_SOURCES).intersection(missing)) > 1:
        raise ValueError(f"Too many unavailable ranking inputs: {missing}")
    con.execute("CREATE TABLE raw.crux_domains AS SELECT * FROM read_parquet(?)", [str(crux_path)])
    count, invalid, best, worst = con.execute("""
        SELECT count(*), count(*) FILTER (WHERE snapshot_date IS DISTINCT FROM ?
                                        OR registered_domain IS NULL OR crux_rank_bucket IS NULL),
               min(crux_rank_bucket), max(crux_rank_bucket)
        FROM raw.crux_domains
    """, [crux_month(day)]).fetchone()
    if not count or invalid:
        raise ValueError("Empty CrUX input or unexpected month/domain/bucket")
    month = crux_month(day)
    statuses["crux"] = {
        "status": "fresh", "load_status": "public_bigquery_dataset", "row_count": count,
        "update_started_at": None, "update_completed_at": month.isoformat(),
        "age_days": (datetime.now(timezone.utc).date() - month).days, "age_basis": "crux_month_start",
        "load_age_days": None, "error_message": None,
        "source_metadata": {
            "source_type": "bigquery_public_dataset", "source_table": "chrome-ux-report.experimental.global",
            "snapshot_date": month.isoformat(), "crux_yyyymm": month.strftime("%Y%m"),
            "best_rank_bucket": best, "worst_rank_bucket": worst,
        },
    }
    return statuses


def build(args):
    day = args.snapshot_date
    output = args.output_dir.resolve()
    if output.exists():
        raise FileExistsError(f"Choose a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        work = Path(temporary)
        path = work / "consensus.duckdb"
        crux = args.crux_parquet
        if crux is None:
            crux = work / "crux.parquet"
            fetch_crux(crux_month(day), args.project, crux)
        with duckdb.connect(str(path)) as con:
            con.execute("SET threads=4")
            statuses = load_inputs(con, args.input_dir, day, crux, args.cache_dir)
        shutil.copyfile(ROOT / "dbt/profiles.yml.example", work / "profiles.yml")
        env = dict(os.environ, CDR_DUCKDB_PATH=str(path), DBT_SEND_ANONYMOUS_USAGE_STATS="false")
        variables = {"snapshot_date": day.isoformat(), "crux_yyyymm": crux_month(day).strftime("%Y%m")}
        subprocess.run(
            [
                str(Path(sys.executable).with_name("dbt")), "build", "--target", "duckdb",
                "--profiles-dir", str(work), "--target-path", str(work / "target"),
                "--select", "+mart_domain_consensus_score",
                "--vars", json.dumps(variables),
            ],
            cwd=ROOT / "dbt", env=env, check=True,
        )
        artifacts = work / "archive"
        artifacts.mkdir()
        csv = artifacts / f"domain_consensus_{day}.csv.gz"
        meta = artifacts / f"meta_{day}.json"
        mart = "local_marts.mart_domain_consensus_score"
        expressions = {"threat_types": "array_to_string(threat_types, '|') AS threat_types"}
        risk_available = any(statuses[name]["row_count"] for name in RISK_SOURCES)
        if not risk_available:
            for column in ("security_flags_observed", "risk_sources_count", "threat_types"):
                expressions[column] = f"NULL AS {column}"
        columns = [expressions.get(column, column) for column in PUBLIC_COLUMNS]
        with duckdb.connect(str(path), read_only=True) as con:
            select = f"SELECT {', '.join(columns)} FROM {mart} WHERE sources_count >= 2"
            count, version = con.execute(f"SELECT count(*), min(methodology_version) FROM ({select})").fetchone()
            if not count:
                raise ValueError("Empty public archive")
            con.execute(f"COPY ({select} ORDER BY consensus_score DESC NULLS LAST, sources_count DESC, "
                        "registered_domain) TO ? (FORMAT CSV, HEADER, COMPRESSION GZIP)", [str(csv)])
        write_lineage_json(meta, "duckdb", "local_marts", "mart_domain_consensus_score", day, count,
                           {version}, statuses, Path(csv.name), iso_week_tag(day))
        payload = json.loads(meta.read_text())
        payload["engine"] = "DuckDB"
        payload["mart_table"] = f"consensus.{mart}"
        payload["risk_layer_available"] = risk_available
        payload["dbt_invocation_id"] = json.loads((work / "target/run_results.json").read_text())["metadata"]["invocation_id"]
        payload["files"]["metadata"] = meta.name
        meta.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        artifacts.rename(output)
        print(f"Verified {count:,} public rows for {day} in {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-date", type=date.fromisoformat, required=True)
    parser.add_argument("--input-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--project", default="composite-domain-rating")
    parser.add_argument("--cache-dir", type=Path, help="Validated fallback inputs for weekly source loads")
    parser.add_argument("--crux-parquet", type=Path, help="Reuse a local copy of the grouped monthly CrUX input")
    build(parser.parse_args())


if __name__ == "__main__":
    main()
