"""Claude API insight layer for per-change analysis and weekly competitive digests."""

import json
import os
import re
from typing import Any, Dict, List

from anthropic import Anthropic

from core.schema import DetectedChange
from core.storage import Storage

DEFAULT_MODEL = "claude-sonnet-4-20250514"

CHANGE_SYSTEM_PROMPT = (
    "You are a competitive intelligence analyst. "
    "You will receive structured JSON describing a single competitor change. "
    "Rules:\n"
    "1. Never invent numbers; use only values passed in the JSON input.\n"
    "2. Keep your total insight concise (2 sentences max across summary + why_it_matters).\n"
    "3. Return valid JSON ONLY with keys: summary, why_it_matters, severity."
)


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL)
    if match:
        return match.group(1).strip()
    return cleaned


def _fallback_insight(change: DetectedChange) -> Dict[str, str]:
    """Deterministic fallback insight when ANTHROPIC_API_KEY is absent or fails."""
    curr = f" {change.currency}" if change.currency else ""
    if change.change_type == "price_change":
        summary = f"{change.company} changed {change.item_name} from {change.old_value}{curr} to {change.new_value}{curr}."
        why = "Direct pricing shift may alter competitive positioning in India."
    elif change.change_type == "new_plan":
        summary = f"{change.company} introduced {change.item_name} at {change.new_value}{curr}."
        why = "New tier expands packaging and customer segmentation options."
    elif change.change_type == "removed_plan":
        summary = f"{change.company} removed {change.item_name} (previously {change.old_value}{curr})."
        why = "Tier consolidation can push users toward higher-ARPU plans."
    elif change.change_type == "new_news_item":
        summary = f"{change.company} published: {change.item_name}."
        why = "Signals recent product, content, or strategic messaging."
    elif change.change_type == "new_app_version":
        summary = f"{change.company} {change.item_name} updated from {change.old_value or 'untracked'} to {change.new_value}."
        why = "Indicates active client release cadence or feature rollout."
    else:
        summary = f"Collector failure for {change.company} ({change.signal_type}): {change.new_value}."
        why = "Requires inspection of page markup or endpoint availability."
    return {
        "summary": summary,
        "why_it_matters": why,
        "severity": change.severity,
    }


def enrich_changes_with_insights(
    changes: List[DetectedChange],
    model: str = DEFAULT_MODEL,
) -> List[DetectedChange]:
    """Attach structured summary, why_it_matters, and severity to each change."""
    if not changes:
        return changes

    api_key = os.getenv("ANTHROPIC_API_KEY")
    client = Anthropic(api_key=api_key) if api_key else None

    for change in changes:
        if change.change_type == "scrape_failure" or client is None:
            fb = _fallback_insight(change)
            change.summary = fb["summary"]
            change.why_it_matters = fb["why_it_matters"]
            continue

        payload: Dict[str, Any] = {
            "company": change.company,
            "change_type": change.change_type,
            "old_value": change.old_value,
            "new_value": change.new_value,
            "currency": change.currency,
            "context": {
                "item_name": change.item_name,
                "signal_type": change.signal_type,
                "default_severity": change.severity,
                **change.context,
            },
        }
        try:
            response = client.messages.create(
                model=model,
                max_tokens=250,
                system=CHANGE_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": json.dumps(payload)}],
            )
            raw_text = response.content[0].text if response.content else "{}"
            parsed = json.loads(_strip_json_fences(raw_text))
            change.summary = str(parsed.get("summary") or "").strip()
            change.why_it_matters = str(parsed.get("why_it_matters") or "").strip()
            if parsed.get("severity") in {"High", "Medium", "Low", "Alert"}:
                change.severity = parsed["severity"]
        except Exception:
            fb = _fallback_insight(change)
            change.summary = fb["summary"]
            change.why_it_matters = fb["why_it_matters"]

    return changes


def generate_weekly_digest(
    storage: Storage,
    days: int = 7,
    model: str = DEFAULT_MODEL,
) -> str:
    """Summarize the past week's tracked changes into a concise competitive digest."""
    recent = storage.get_recent_changes(days=days)
    if not recent:
        return f"No competitor changes recorded in the last {days} days."

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        lines = [f"Weekly Competitor Digest (last {days} days, {len(recent)} changes):"]
        for item in recent[:15]:
            lines.append(
                f"- [{item['severity']}] {item['company']} ({item['change_type']}): "
                f"{item.get('summary') or item['item_name']}"
            )
        return "\n".join(lines)

    client = Anthropic(api_key=api_key)
    prompt = (
        "Summarize these competitor changes from the past week into a crisp 3-5 bullet "
        "executive competitive digest. Never invent numbers; use only the provided JSON.\n\n"
        f"{json.dumps(recent, default=str)}"
    )
    response = client.messages.create(
        model=model,
        max_tokens=450,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text.strip() if response.content else ""
