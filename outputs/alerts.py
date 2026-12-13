"""Send competitor change alerts via Telegram, Slack, or email."""

import os
from typing import List

import requests

from core.schema import DetectedChange


def format_alert_message(changes: List[DetectedChange]) -> str:
    """Format detected changes into a concise human-readable digest."""
    lines = ["Competitor Tracker Update:"]
    for change in changes:
        summary = change.summary or change.title
        lines.append(
            f"- [{change.company} | {change.source_type}] {change.title}\n  {summary}"
        )
        if change.url:
            lines.append(f"  {change.url}")
    return "\n".join(lines)


def send_telegram_alert(message: str) -> None:
    """Send an alert message via Telegram Bot API if configured."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return

    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": message},
        timeout=15,
    )
    resp.raise_for_status()


def send_slack_alert(message: str) -> None:
    """Send an alert message via Slack incoming webhook if configured."""
    webhook_url = os.getenv("SLACK_WEBHOOK_URL")
    if not webhook_url:
        return

    resp = requests.post(webhook_url, json={"text": message}, timeout=15)
    resp.raise_for_status()


def send_alerts(changes: List[DetectedChange]) -> None:
    """Dispatch notifications for detected changes to configured channels."""
    if not changes:
        return

    message = format_alert_message(changes)
    send_telegram_alert(message)
    send_slack_alert(message)

