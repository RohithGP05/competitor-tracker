"""LLM insight layer supporting Gemini (free tier), Groq (free tier), Anthropic, and deterministic fallback."""

import json
import os
import re
from typing import Any, Dict, List

import requests
from anthropic import Anthropic

from core.schema import DetectedChange
from core.storage import Storage

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-20250514"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"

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
    """Deterministic fallback insight when no LLM API key is configured or a call fails."""
    curr = f" {change.currency}" if change.currency else ""
    if change.change_type == "price_change":
        delta = change.context.get("delta_display")
        delta_note = f" ({delta})" if delta else ""
        summary = f"{change.company} changed {change.item_name} from {change.old_value}{curr} to {change.new_value}{curr}{delta_note}."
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
    elif change.change_type == "rating_shift":
        summary = f"{change.company} {change.item_name} moved from {change.old_value} to {change.new_value}."
        why = "Notable store rating shift may reflect user reaction to recent updates."
    else:
        summary = f"Collector failure for {change.company} ({change.signal_type}): {change.new_value}."
        why = "Requires inspection of page markup or endpoint availability."
    return {
        "summary": summary,
        "why_it_matters": why,
        "severity": change.severity,
    }


def _call_gemini(system_prompt: str, user_prompt: str, max_tokens: int = 250) -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    resp = requests.post(
        url,
        params={"key": api_key},
        json={
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
        },
        timeout=25,
    )
    resp.raise_for_status()
    data = resp.json()
    parts = data["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts).strip()


def _call_groq(system_prompt: str, user_prompt: str, max_tokens: int = 250) -> str:
    api_key = os.getenv("GROQ_API_KEY")
    model = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL)
    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=25,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def _call_anthropic(
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 250,
    model: str = DEFAULT_ANTHROPIC_MODEL,
) -> str:
    client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )
    return response.content[0].text.strip() if response.content else ""


def _call_configured_llm(
    system_prompt: str, user_prompt: str, max_tokens: int = 250
) -> str:
    """Route to Gemini (free), Groq (free), or Anthropic based on configured env keys."""
    if os.getenv("GEMINI_API_KEY"):
        return _call_gemini(system_prompt, user_prompt, max_tokens=max_tokens)
    if os.getenv("GROQ_API_KEY"):
        return _call_groq(system_prompt, user_prompt, max_tokens=max_tokens)
    if os.getenv("ANTHROPIC_API_KEY"):
        return _call_anthropic(system_prompt, user_prompt, max_tokens=max_tokens)
    raise RuntimeError("No LLM API key configured.")


def enrich_changes_with_insights(
    changes: List[DetectedChange],
) -> List[DetectedChange]:
    """Attach structured summary, why_it_matters, and severity to each change."""
    if not changes:
        return changes

    has_llm = any(
        os.getenv(k) for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY")
    )

    for change in changes:
        if change.change_type == "scrape_failure" or not has_llm:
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
            raw_text = _call_configured_llm(
                CHANGE_SYSTEM_PROMPT, json.dumps(payload), max_tokens=250
            )
            parsed = json.loads(_strip_json_fences(raw_text))
            change.summary = str(parsed.get("summary") or "").strip()
            change.why_it_matters = str(parsed.get("why_it_matters") or "").strip()
            llm_sev = str(parsed.get("severity") or "").strip().title()
            if (
                change.change_type not in {"price_change", "new_plan", "removed_plan", "scrape_failure"}
                and llm_sev in {"High", "Medium", "Low"}
            ):
                change.severity = llm_sev
        except Exception:
            fb = _fallback_insight(change)
            change.summary = fb["summary"]
            change.why_it_matters = fb["why_it_matters"]

    return changes


def generate_weekly_digest(storage: Storage, days: int = 7) -> str:
    """Summarize the past week's tracked changes into a concise competitive digest."""
    recent = storage.get_recent_changes(days=days)
    if not recent:
        return f"No competitor changes recorded in the last {days} days."

    has_llm = any(
        os.getenv(k) for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY")
    )
    if not has_llm:
        lines = [f"Weekly Competitor Digest (last {days} days, {len(recent)} changes):"]
        for item in recent[:15]:
            lines.append(
                f"- [{item['severity']}] {item['company']} ({item['change_type']}): "
                f"{item.get('summary') or item['item_name']}"
            )
        return "\n".join(lines)

    system_prompt = (
        "You are a competitive intelligence analyst. "
        "Never invent numbers; use only the provided JSON."
    )
    user_prompt = (
        "Summarize these competitor changes from the past week into a crisp 3-5 bullet "
        f"executive competitive digest:\n\n{json.dumps(recent, default=str)}"
    )
    return _call_configured_llm(system_prompt, user_prompt, max_tokens=450)
