"""Telegram and Slack alerting for High-severity changes and system alerts."""

import os
from typing import List

import requests

from core.schema import DetectedChange

ALERT_SEVERITIES = {"High", "Alert"}


def format_alert_message(changes: List[DetectedChange]) -> str:
    """Format High/Alert changes with company, old -> new, insight, and link."""
    lines = ["Competitor Tracker Alert"]
    for c in changes:
        curr = f" {c.currency}" if c.currency else ""
        old_disp = f"{c.old_value}{curr}" if c.old_value is not None else "N/A"
        new_disp = f"{c.new_value}{curr}" if c.new_value is not None else "Removed"
        insight = " ".join(
            part for part in [c.summary, c.why_it_matters] if part
        ).strip()

        lines.append("")
        lines.append(f"[{c.severity}] {c.company} — {c.item_name} ({c.change_type})")
        lines.append(f"Change: {old_disp} -> {new_disp}")
        if insight:
            lines.append(f"Insight: {insight}")
        if c.url:
            lines.append(f"Source: {c.url}")
    return "\n".join(lines)


def send_telegram_alert(message: str) -> bool:
    """Send a message via Telegram Bot API if configured."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return False

    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": message, "disable_web_page_preview": True},
        timeout=15,
    )
    resp.raise_for_status()
    return True


def send_slack_alert(message: str) -> bool:
    """Send a message via Slack incoming webhook if configured."""
    webhook_url = os.getenv("SLACK_WEBHOOK_URL")
    if not webhook_url:
        return False

    resp = requests.post(webhook_url, json={"text": message}, timeout=15)
    resp.raise_for_status()
    return True


def send_alerts(
    changes: List[DetectedChange],
    severities: set = ALERT_SEVERITIES,
) -> str:
    """Dispatch alerts for qualifying changes and return the formatted message."""
    qualifying = [c for c in changes if c.severity in severities]
    if not qualifying:
        return ""

    message = format_alert_message(qualifying)
    send_telegram_alert(message)
    send_slack_alert(message)
    return message
