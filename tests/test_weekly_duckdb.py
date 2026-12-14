"""Regression coverage for the weekly DuckDB cutover."""

import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import duckdb
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import publish_consensus
from build_consensus import load_inputs
from check_source_health import local_source_health
from download_sources import NORMALIZED_CSV_NAMES
from weekly_source_cache import recover_source, save_source


class WeeklyInputsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.day = date(2026, 12, 13)
        self.key = Fernet.generate_key()
        self.cipher = Fernet(self.key)
        self.cache = self.root / "tranco.enc"

    def record(self, source, day, contents=None, count=1):
        folder = self.root / source / day.isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        meta = {
            "source": source, "snapshot_date": day.isoformat(), "status": "fresh" if contents else "missing",
            "downloaded_at": f"{day}T07:54:00+00:00", "valid_row_count": count if contents else 0,
            "duplicate_registered_domains": 0, "error": None if contents else "HTTP 503",
        }
        if contents:
            (folder / NORMALIZED_CSV_NAMES[source]).write_text(contents)
        (folder / "_meta.json").write_text(json.dumps(meta))
        return folder

    def seed(self):
        self.record("tranco", self.day, "registered_domain,tranco_rank\nexample.org,1\n")
        save_source(self.root, self.day, "tranco", self.cache, self.cipher)
        self.assertNotIn(b"example.org", self.cache.read_bytes())

    def test_stale_keeps_original_age_and_expires(self):
        self.seed()
        deadline = self.day + timedelta(days=30)
        folder = self.record("tranco", deadline)
        meta = recover_source(self.root, deadline, "tranco", self.cache, self.cipher)
        self.assertEqual((meta["status"], meta["source_snapshot_date"], meta["load_age_days"]),
                         ("stale", self.day.isoformat(), 30))
        self.assertIn("example.org", (folder / NORMALIZED_CSV_NAMES["tranco"]).read_text())
        health, = local_source_health(self.root, deadline, ("tranco",))
        self.assertEqual((health.status, health.age_days, health.error_message), ("stale", 30, "HTTP 503"))
        original = self.cache.read_bytes()
        save_source(self.root, deadline, "tranco", self.cache, self.cipher)
        self.assertEqual(self.cache.read_bytes(), original)
        day = deadline + timedelta(days=1)
        self.record("tranco", day)
        self.assertEqual(recover_source(self.root, day, "tranco", self.cache, self.cipher)["status"], "missing")

    def test_foreign_key_and_future_snapshot_leave_source_missing(self):
        self.seed()
        for day, key in [(self.day - timedelta(days=1), self.cipher),
                         (self.day + timedelta(days=1), Fernet(Fernet.generate_key()))]:
            meta = recover_source(self.root, day, "tranco", self.cache, key)
            self.assertEqual(meta["status"], "missing")
            self.assertFalse((self.root / "tranco" / day.isoformat() / NORMALIZED_CSV_NAMES["tranco"]).exists())

    def test_bad_fresh_row_count_recovers_without_mixing_observations(self):
        self.seed()
        day = self.day + timedelta(days=1)
        for source in NORMALIZED_CSV_NAMES:
            self.record(source, day)
        self.record("tranco", day, "registered_domain,tranco_rank\nwrong.org,3\n", count=2)
        self.record("majestic", day, "registered_domain,ref_subnets,subdomains_seen\nexample.org,10,1\n")
        self.record("cloudflare", day, "registered_domain,rank_bucket,buckets_seen\nexample.org,200,1\n")
        crux_path = self.root / "crux.parquet"
        with duckdb.connect() as con, patch.dict(os.environ, {"WEEKLY_SOURCE_CACHE_KEY": self.key.decode()}):
            con.execute("""COPY (SELECT 'example.org' registered_domain, 1000 crux_rank_bucket,
                          1 origins_seen, DATE '2026-11-01' snapshot_date) TO ?""", [str(crux_path)])
            statuses = load_inputs(con, self.root, day, crux_path, self.root)
            self.assertEqual(statuses["tranco"]["load_status"], "stale")
            self.assertEqual(con.execute("SELECT registered_domain,snapshot_date FROM raw.tranco_domains").fetchall(),
                             [("example.org", self.day)])
            self.assertEqual(statuses["opr"]["row_count"], 0)

    def test_publication_retries_weekly_before_updating_latest(self):
        csv = self.root / f"domain_consensus_{self.day}.csv.gz"
        csv.write_bytes(b"archive")
        meta = self.root / f"meta_{self.day}.json"
        meta.write_text(json.dumps({"snapshot_date": str(self.day), "row_count": 1,
                                    "release": {"tag": "data-2026-W50"}}))
        with patch.object(publish_consensus, "create_github_release", side_effect=[RuntimeError(), None]) as weekly, \
                patch.object(publish_consensus, "update_latest_github_release") as latest:
            with self.assertRaises(RuntimeError):
                publish_consensus.publish(self.root, self.day, "owner/name")
            latest.assert_not_called()
            publish_consensus.publish(self.root, self.day, "owner/name")
            weekly.assert_called_with("data-2026-W50", self.day, csv, meta, "owner/name")
            latest.assert_called_once_with("data-latest", self.day, csv, meta, "owner/name")
