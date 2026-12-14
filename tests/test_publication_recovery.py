"""Regression checks for source migration and historical release lineage."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from scripts import archive_to_release as archive
from scripts import download_sources as sources
import domain_utils
import tldextract


class PublicationRecoveryTests(unittest.TestCase):
    def test_opr_waits_between_three_rate_limited_attempts(self):
        response = sources.requests.Response()
        response.status_code = 429
        now = datetime(2026, 12, 14, 7, tzinfo=timezone.utc)
        delays = iter(['3600', 'Mon, 14 Dec 2026 07:30:00 GMT', '3600'])

        def rate_limited(*args, **kwargs):
            response.headers['Retry-After'] = next(delays)
            response.raise_for_status()

        with tempfile.TemporaryDirectory() as directory, patch.object(
            sources, 'download_file', side_effect=rate_limited
        ) as download, patch.object(sources, 'utc_now', return_value=now), patch.object(
            sources.time, 'sleep'
        ) as sleep:
            result = sources.download_opr(Path(directory), now.date())
        self.assertEqual(download.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(3600), call(1800)])
        self.assertEqual(result.status, 'missing')
        self.assertIn('429', result.error)

    def test_opr_uses_backoff_for_invalid_retry_after_and_stops_on_success(self):
        response = sources.requests.Response()
        response.status_code = 429
        response.headers['Retry-After'] = 'unknown'
        error = sources.requests.HTTPError(response=response)
        with patch.object(sources, 'download_file', side_effect=[error, None]) as download, patch.object(
            sources.time, 'sleep'
        ) as sleep:
            sources.download_file_with_retries(
                sources.OPENPAGERANK_TOP_10M_URL, Path('opr.zip'), 3, 1, respect_retry_after=True
            )
        self.assertEqual(download.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_opr_current_csv_schema_preserves_score_and_rank(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            with zipfile.ZipFile(path / 'opr.zip', 'w') as zipped:
                zipped.writestr('top10milliondomains.csv',
                                'Rank,Domain,Extension,Open Page Rank,Referring Domains\n'
                                '2,google.com,com,9.99,2713348\n')
            with patch.object(domain_utils, '_extractor', return_value=tldextract.TLDExtract(
                cache_dir=None, suffix_list_urls=()
            )):
                counts = sources.normalize_openpagerank_zip(path / 'opr.zip', path / 'out.csv')
            self.assertEqual(counts, (1, 1, 0))
            self.assertIn('google.com,9.99,,2', (path / 'out.csv').read_text())

    def test_urlhaus_shared_key_is_redacted_on_failure(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {'THREATFOX_AUTH_KEY': 'test-secret'}, clear=True
        ), patch.object(sources, 'download_file_with_retries') as download:
            download.side_effect = RuntimeError('failed URL /test-secret/recent.csv')
            result = sources.download_urlhaus(Path(directory), date(2026, 12, 6))
            self.assertEqual(result.status, 'missing')
            self.assertIn('/test-secret/recent.csv', download.call_args.args[0])
            self.assertNotIn('test-secret', json.dumps(result.__dict__))
            self.assertNotIn('test-secret', (Path(directory) / 'urlhaus/2026-12-06/_meta.json').read_text())

    def test_historical_lineage_filters_before_ranking(self):
        client = Mock()
        client.query.return_value.result.return_value = []
        with patch.object(archive, 'ensure_table_exists'):
            archive.latest_source_statuses(client, 'project', 'meta', 1000, date(2026, 11, 29))
        query = client.query.call_args.args[0]
        self.assertLess(query.index('WHERE @snapshot_date'), query.index('FROM ranked'))
        parameters = client.query.call_args.kwargs['job_config'].query_parameters
        self.assertEqual(parameters[0].value, date(2026, 11, 29))


if __name__ == '__main__':
    unittest.main()
