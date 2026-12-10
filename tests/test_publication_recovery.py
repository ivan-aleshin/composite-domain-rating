"""Regression checks for source migration and historical release lineage."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from scripts import archive_to_release as archive
from scripts import download_sources as sources
import domain_utils
import tldextract


class PublicationRecoveryTests(unittest.TestCase):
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
