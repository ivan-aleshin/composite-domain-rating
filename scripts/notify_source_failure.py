"""Send one Telegram alert for source problems in the current refresh run."""

from __future__ import annotations

import os
import sys

import requests
from google.cloud import bigquery

from check_source_health import SourceHealth, latest_source_health, local_source_health, parse_args


def alert_text(results: list[SourceHealth], snapshot_date: str, run_url: str, crux_failed: bool) -> str | None:
    problems = [result for result in results if result.is_unhealthy or result.status == "stale"]
    if not problems and not crux_failed:
        return None
    lines = [f"Source problems: composite-domain-rating ({snapshot_date})"]
    for result in problems:
        reason = (result.error_message or "No successful source update in this run").replace("\n", " ")[:300]
        lines.append(f"- {result.source}: {result.status}. {reason}")
    if crux_failed:
        lines.append("- crux: source check or download failed. See the workflow log.")
    lines.append(run_url)
    return "\n".join(lines)


def send_alert(token: str, chat_id: str, text: str) -> None:
    # Do not log HTTP exceptions: Telegram embeds the bot token in the URL.
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True}},
            timeout=20,
        )
        response.raise_for_status()
        if response.json().get("ok") is not True:
            raise ValueError("Telegram rejected the message")
    except (requests.RequestException, ValueError):
        raise RuntimeError("Telegram notification failed; check bot credentials and chat access") from None


def main() -> int:
    args = parse_args()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("::warning::Telegram alerts are disabled: configure TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
        return 0
    run_url = (
        f"{os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/"
        f"{os.getenv('GITHUB_REPOSITORY', '')}/actions/runs/{os.getenv('GITHUB_RUN_ID', '')}"
    )
    try:
        if args.input_dir:
            results = local_source_health(args.input_dir, args.snapshot_date, tuple(args.sources))
        else:
            client = bigquery.Client(project=args.project, location=args.location)
            results = latest_source_health(
                client=client,
                project=args.project or client.project,
                meta_dataset=args.meta_dataset,
                sources=tuple(args.sources),
                min_started_at=args.min_started_at,
                maximum_bytes_billed=args.maximum_bytes_billed,
            )
    except Exception:
        # A failed health query should not silently suppress the alert.
        text = f"Source health check unavailable: composite-domain-rating\n{run_url}"
    else:
        text = alert_text(
            results, os.getenv("SNAPSHOT_DATE", "unknown"), run_url,
            os.getenv("CRUX_CHECK_OUTCOME") == "failure",
        )
    if text is None:
        print("All sources are healthy; no Telegram message sent.")
        return 0
    try:
        send_alert(token, chat_id, text)
    except RuntimeError as error:
        print(f"::warning::{error}")
        return 1
    print("Telegram source alert sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
