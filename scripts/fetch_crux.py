"""Read the monthly public CrUX input into a local Parquet file."""

import argparse
from datetime import date, timedelta
from pathlib import Path

import google.auth
import pyarrow.parquet as pq
from google.cloud import bigquery, bigquery_storage_v1

from check_crux_schema import validate_schema, validate_data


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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-date", type=date.fromisoformat, required=True)
    parser.add_argument("--project", default="composite-domain-rating")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    month = crux_month(args.snapshot_date)
    client = bigquery.Client(project=args.project, location="US")
    validate_schema(client)
    check = validate_data(client, int(month.strftime("%Y%m")), 20 << 30, False)
    for warning in check.warnings:
        print(f"::warning::{warning}")
    fetch_crux(month, args.project, args.output)
