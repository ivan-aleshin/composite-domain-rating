"""Telegram alerts cover failed sources without leaking bot credentials."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_source_health import SourceHealth
import notify_source_failure as notify


class SourceNotificationTests(unittest.TestCase):
    def test_healthy_sources_do_not_send_message(self):
        self.assertIsNone(notify.alert_text([
            SourceHealth("tranco", "fresh", 100, 0, None),
        ], "2026-12-13", "https://example.com/run", False))

    def test_missing_stale_and_unlogged_sources_share_one_message(self):
        text = notify.alert_text([
            SourceHealth("opr", "missing", 0, None, "Invalid ZIP"),
            SourceHealth("urlhaus", "stale", 100, 7, "HTTP 503"),
            SourceHealth("phishtank", "not_logged", None, None, None),
            SourceHealth("tranco", "fresh", 100, 0, None),
        ], "2026-12-13", "https://example.com/run", True)
        for expected in ("opr: missing", "Invalid ZIP", "urlhaus: stale", "HTTP 503",
                         "phishtank: not_logged", "crux:", "https://example.com/run"):
            self.assertIn(expected, text)
        self.assertNotIn("tranco:", text)

    def test_http_errors_do_not_expose_token(self):
        with patch.object(notify.requests, "post", side_effect=requests.ConnectionError(
            "https://api.telegram.org/botsecret-token/sendMessage"
        )):
            with self.assertRaises(RuntimeError) as caught:
                notify.send_alert("secret-token", "123", "source failed")
        self.assertNotIn("secret-token", str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_telegram_rejection_is_reported_even_with_http_200(self):
        response = Mock()
        response.json.return_value = {"ok": False}
        with patch.object(notify.requests, "post", return_value=response):
            with self.assertRaises(RuntimeError):
                notify.send_alert("token", "123", "source failed")

    def test_missing_configuration_does_not_query_or_send(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(notify, "parse_args"), \
                patch.object(notify.bigquery, "Client") as client, \
                patch.object(notify, "send_alert") as send:
            self.assertEqual(notify.main(), 0)
            client.assert_not_called()
            send.assert_not_called()

    def test_query_failure_still_notifies(self):
        args = Mock(input_dir=None, project="project", location="US", sources=["opr"])
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "123"}), \
                patch.object(notify, "parse_args", return_value=args), \
                patch.object(notify.bigquery, "Client"), \
                patch.object(notify, "latest_source_health", side_effect=RuntimeError("query failed")), \
                patch.object(notify, "send_alert") as send:
            self.assertEqual(notify.main(), 0)
            self.assertIn("health check unavailable", send.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
