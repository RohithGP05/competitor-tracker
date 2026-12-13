"""Resilient Telegram (HTML) and Slack alerting for High-severity and Alert items."""

import html
import logging
import os
from typing import List, Optional, Tuple

import requests

from core.schema import DetectedChange

logger = logging.getLogger(__name__)

ALERT_SEVERITIES = {"High", "Alert"}

SEVERITY_BADGE = {
    "High": "🔴 HIGH",
    "Medium": "🟡 MEDIUM",
    "Low": "🔵 LOW",
    "Alert": "⚠️ ALERT",
}


def _change_transition(c: DetectedChange) -> str:
    curr = f" {c.currency}" if c.currency else ""
    old_disp = f"{c.old_value}{curr}" if c.old_value is not None else "N/A"
    new_disp = f"{c.new_value}{curr}" if c.new_value is not None else "Removed"
    delta = c.context.get("delta_display")
    delta_suffix = f" ({delta})" if delta else ""
    return f"{old_disp} -> {new_disp}{delta_suffix}"


def format_alert_message(changes: List[DetectedChange]) -> str:
    """Format High/Alert changes as clean plain text (console + Slack)."""
    lines = ["Competitor Tracker Alert"]
    for c in changes:
        insight = " ".join(
            part for part in [c.summary, c.why_it_matters] if part
        ).strip()
        badge = SEVERITY_BADGE.get(c.severity, c.severity)

        lines.append("")
        lines.append(f"[{badge}] {c.company} — {c.item_name} ({c.change_type})")
        lines.append(f"Change: {_change_transition(c)}")
        if insight:
            lines.append(f"Insight: {insight}")
        if c.url:
            lines.append(f"Source: {c.url}")
    return "\n".join(lines)


def format_telegram_html(changes: List[DetectedChange]) -> str:
    """Format High/Alert changes as rich Telegram HTML."""
    lines = ["<b>📊 Competitor Tracker Alert</b>"]
    for c in changes:
        badge = html.escape(SEVERITY_BADGE.get(c.severity, c.severity))
        company = html.escape(c.company)
        item_name = html.escape(c.item_name)
        change_type = html.escape(c.change_type)
        transition = html.escape(_change_transition(c))
        insight = html.escape(
            " ".join(part for part in [c.summary, c.why_it_matters] if part).strip()
        )

        lines.append("")
        lines.append(
            f"<b>[{badge}] {company} — {item_name}</b> (<code>{change_type}</code>)"
        )
        lines.append(f"<b>Change:</b> {transition}")
        if insight:
            lines.append(f"<b>Insight:</b> {insight}")
        if c.url:
            safe_url = html.escape(c.url, quote=True)
            lines.append(f'<a href="{safe_url}">View Source</a>')
    return "\n".join(lines)


def send_telegram_alert(message: str, parse_mode: Optional[str] = None) -> bool:
    """Send a message via Telegram Bot API with try/except safety."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return False

    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode

    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json=payload,
            timeout=15,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:
        logger.error("Telegram alert failed: %s", exc)
        return False


def send_slack_alert(message: str) -> bool:
    """Send a message via Slack incoming webhook with try/except safety."""
    webhook_url = os.getenv("SLACK_WEBHOOK_URL")
    if not webhook_url:
        return False

    try:
        resp = requests.post(webhook_url, json={"text": message}, timeout=15)
        resp.raise_for_status()
        return True
    except Exception as exc:
        logger.error("Slack alert failed: %s", exc)
        return False


def send_alerts(
    changes: List[DetectedChange],
    severities: set = ALERT_SEVERITIES,
) -> Tuple[bool, str]:
    """Dispatch alerts for qualifying changes and return (delivered_ok, plain_message)."""
    qualifying = [c for c in changes if c.severity in severities]
    if not qualifying:
        return False, ""

    plain_message = format_alert_message(qualifying)
    telegram_html = format_telegram_html(qualifying)
    tg_ok = send_telegram_alert(telegram_html, parse_mode="HTML")
    slack_ok = send_slack_alert(plain_message)
    return (tg_ok or slack_ok), plain_message
