"""Build and test a local consensus archive from normalized weekly source downloads."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import duckdb
import google.auth
import pyarrow.parquet as pq
from google.cloud import bigquery, bigquery_storage_v1

from archive_to_release import PUBLIC_COLUMNS, iso_week_tag, write_lineage_json
from download_sources import DEFAULT_ALL_SOURCES, RISK_SOURCES
from load_to_bigquery import SOURCE_LOAD_CONFIGS, read_local_meta

ROOT = Path(__file__).resolve().parents[1]
TYPES = {"STRING": "VARCHAR", "INT64": "BIGINT", "FLOAT64": "DOUBLE", "DATE": "DATE"}


def crux_month(day: date) -> date:
    previous = day.replace(day=1) - timedelta(days=1)
    if day.day < 14:
        previous = previous.replace(day=1) - timedelta(days=1)
    return previous.replace(day=1)


def fetch_crux(month: date, project: str, destination: Path) -> None:
    """Only query the public monthly partition. Keep the grouped rows on local disk."""
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if hasattr(credentials, "with_quota_project"):
        credentials = credentials.with_quota_project(project)
    client = bigquery.Client(project=project, location="US", credentials=credentials)
    config = bigquery.QueryJobConfig(
        maximum_bytes_billed=20 << 30,
        query_parameters=[bigquery.ScalarQueryParameter("month", "DATE", month)],
    )
    rows = client.query("""
        SELECT LOWER(NET.REG_DOMAIN(NET.HOST(origin))) AS registered_domain,
               MIN(experimental.popularity.rank) AS crux_rank_bucket,
               COUNT(DISTINCT origin) AS origins_seen, @month AS snapshot_date
        FROM `chrome-ux-report.experimental.global`
        WHERE yyyymm = CAST(FORMAT_DATE('%Y%m', @month) AS INT64)
          AND experimental.popularity.rank IS NOT NULL
        GROUP BY registered_domain
        HAVING registered_domain IS NOT NULL
    """, job_config=config).result()
    if not rows.total_rows:
        raise ValueError(f"Empty CrUX partition for {month}")
    with bigquery_storage_v1.BigQueryReadClient(credentials=credentials) as reader:
        batches = rows.to_arrow_iterable(bqstorage_client=reader, max_stream_count=2, max_queue_size=2)
        writer = None
        try:
            for batch in batches:
                if writer is None:
                    writer = pq.ParquetWriter(destination, batch.schema, compression="zstd")
                writer.write_batch(batch)
        finally:
            if writer:
                writer.close()
    if pq.ParquetFile(destination).metadata.num_rows != rows.total_rows:
        raise ValueError("Incomplete CrUX download")


def load_inputs(con: duckdb.DuckDBPyConnection, root: Path, day: date, crux_path: Path) -> dict:
    con.execute("CREATE SCHEMA raw")
    statuses = {}
    missing = []
    for name, config in SOURCE_LOAD_CONFIGS.items():
        meta = read_local_meta(root, name, day)
        if meta["source"] != name or meta["snapshot_date"] != day.isoformat():
            raise ValueError(f"{name}: source metadata does not match the requested snapshot")
        columns = {field.name: TYPES[field.field_type] for field in config.load_schema}
        schema = ", ".join(f"{key} {kind}" for key, kind in columns.items())
        con.execute(f"CREATE TABLE raw.{config.raw_table} ({schema}, snapshot_date DATE, ingested_at TIMESTAMPTZ)")
        if meta["status"] == "missing":
            missing.append(name)
            count = 0
        elif meta["status"] == "fresh":
            path = root / name / day.isoformat() / config.normalized_csv_name
            csv_rows = con.read_csv(str(path), header=True, all_varchar=True)
            if csv_rows.columns != list(columns):
                raise ValueError(f"{name}: unexpected CSV columns")
            csv_rows.create_view("input_rows", replace=True)
            count = con.execute(f"INSERT INTO raw.{config.raw_table} SELECT *, ?, ? FROM input_rows",
                                [day, meta["downloaded_at"]]).fetchone()[0]
            expected = meta["valid_row_count"]
            if name == "opr":
                # The OPR normalizer preserves individual observations until dbt deduplicates them.
                expected += meta["duplicate_registered_domains"]
            if not count or count != expected:
                raise ValueError(f"{name}: expected {expected} normalized rows, loaded {count}")
        else:
            raise ValueError(f"{name}: unsupported trial input status {meta['status']}")
        statuses[name] = {
            "status": meta["status"],
            "load_status": "success" if count else "missing",
            "row_count": count,
            "load_age_days": 0 if count else None,
            "source_metadata": meta,
            "update_completed_at": meta.get("downloaded_at"),
            "error_message": meta.get("error"),
        }
    if len(set(DEFAULT_ALL_SOURCES).intersection(missing)) > 1:
        raise ValueError(f"Too many unavailable ranking inputs: {missing}")
    con.execute("CREATE TABLE raw.crux_domains AS SELECT * FROM read_parquet(?)", [str(crux_path)])
    count, invalid = con.execute("""
        SELECT count(*), count(*) FILTER (WHERE snapshot_date IS DISTINCT FROM ?
                                        OR registered_domain IS NULL OR crux_rank_bucket IS NULL)
        FROM raw.crux_domains
    """, [crux_month(day)]).fetchone()
    if not count or invalid:
        raise ValueError("Empty CrUX input or unexpected month/domain/bucket")
    statuses["crux"] = dict(status="fresh", load_status="public_bigquery_dataset", row_count=count,
                            source_metadata=dict(source_table="chrome-ux-report.experimental.global",
                                                 crux_yyyymm=crux_month(day).strftime("%Y%m")))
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
            statuses = load_inputs(con, args.input_dir, day, crux)
        shutil.copyfile(ROOT / "dbt/profiles.yml.example", work / "profiles.yml")
        env = dict(os.environ, CDR_DUCKDB_PATH=str(path), DBT_SEND_ANONYMOUS_USAGE_STATS="false")
        variables = {"snapshot_date": day.isoformat(), "crux_yyyymm": crux_month(day).strftime("%Y%m")}
        subprocess.run(
            [
                str(Path(sys.executable).with_name("dbt")), "build", "--target", "duckdb",
                "--profiles-dir", str(work), "--target-path", str(work / "target"),
                "--select", "+mart_domain_consensus_score", "--exclude", "no_source_silent_failure",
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-date", type=date.fromisoformat, required=True)
    parser.add_argument("--input-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--project", default="composite-domain-rating")
    parser.add_argument("--crux-parquet", type=Path, help="Reuse a local copy of the grouped monthly CrUX input")
    build(parser.parse_args())
