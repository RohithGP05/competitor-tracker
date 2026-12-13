"""LLM insight layer with deterministic factual summaries, number validation, and source tracking."""

import json
import logging
import os
import re
from typing import Any, Dict, List, Set, Tuple

import requests
from anthropic import Anthropic

from core.schema import DetectedChange
from core.storage import Storage

logger = logging.getLogger(__name__)

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"

WHY_SYSTEM_PROMPT = (
    "You are a competitive intelligence analyst. "
    "You will receive structured JSON describing a single competitor change. "
    "Rules:\n"
    "1. Never invent numbers; use only numbers present in the input JSON (or none at all).\n"
    "2. Write exactly ONE concise sentence explaining why this change matters competitively.\n"
    "3. Return valid JSON ONLY: {\"why_it_matters\": \"...\"}."
)

NUMBER_RE = re.compile(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b")


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL)
    if match:
        return match.group(1).strip()
    return cleaned


def _extract_numbers(text: str) -> Set[str]:
    return {m.replace(",", "") for m in NUMBER_RE.findall(text or "")}


def _numbers_are_grounded(output_text: str, input_json: str) -> bool:
    """Verify every number in LLM output appears in the structured input payload."""
    allowed = _extract_numbers(input_json)
    found = _extract_numbers(output_text)
    return found.issubset(allowed)


def _deterministic_insight(change: DetectedChange) -> Tuple[str, str]:
    """Deterministic factual summary + fallback strategic rationale."""
    curr = f" {change.currency}" if change.currency else ""
    if change.change_type == "price_change":
        delta = change.context.get("delta_display")
        delta_note = f" ({delta})" if delta else ""
        summary = (
            f"{change.company} changed {change.item_name} from "
            f"{change.old_value}{curr} to {change.new_value}{curr}{delta_note}."
        )
        why = "Direct pricing shift may alter subscriber acquisition and competitive positioning."
    elif change.change_type == "promo_change":
        summary = (
            f"{change.company} updated {change.item_name} promo from "
            f"'{change.old_value}' to '{change.new_value}'."
        )
        why = "Promotional intro changes directly affect trial-to-paid conversion competitiveness."
    elif change.change_type == "new_plan":
        summary = f"{change.company} introduced {change.item_name} at {change.new_value}{curr}."
        why = "New tier expands packaging and customer segmentation options."
    elif change.change_type == "removed_plan":
        summary = f"{change.company} removed {change.item_name} (previously {change.old_value}{curr})."
        why = "Tier consolidation can steer subscribers toward higher-ARPU plans."
    elif change.change_type == "new_news_item":
        summary = f"{change.company} published: {change.item_name}."
        why = "Signals recent product, content, or strategic messaging."
    elif change.change_type == "new_app_version":
        summary = (
            f"{change.company} {change.item_name} updated from "
            f"{change.old_value or 'untracked'} to {change.new_value}."
        )
        why = "Indicates active client release cadence or feature rollout."
    elif change.change_type == "rating_shift":
        summary = (
            f"{change.company} {change.item_name} moved from "
            f"{change.old_value} to {change.new_value} (30-day rolling baseline)."
        )
        why = "Sustained store rating movement reflects user sentiment toward recent releases."
    else:
        summary = f"Collector failure for {change.company} ({change.signal_type}): {change.new_value}."
        why = "Requires inspection of page markup, region lock, or endpoint availability."
    return summary, why


def _call_gemini(system_prompt: str, user_prompt: str, max_tokens: int = 200) -> str:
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
    parts = resp.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts).strip()


def _call_groq(system_prompt: str, user_prompt: str, max_tokens: int = 200) -> str:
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
    max_tokens: int = 200,
) -> str:
    client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    model = os.getenv("ANTHROPIC_MODEL", DEFAULT_ANTHROPIC_MODEL)
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )
    return response.content[0].text.strip() if response.content else ""


def _active_provider() -> str:
    if os.getenv("GEMINI_API_KEY"):
        return "gemini"
    if os.getenv("GROQ_API_KEY"):
        return "groq"
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    return "fallback"


def _call_configured_llm(
    system_prompt: str, user_prompt: str, max_tokens: int = 200
) -> Tuple[str, str]:
    """Route to Gemini, Groq, or Anthropic and return (provider_name, response_text)."""
    provider = _active_provider()
    if provider == "gemini":
        return provider, _call_gemini(system_prompt, user_prompt, max_tokens=max_tokens)
    if provider == "groq":
        return provider, _call_groq(system_prompt, user_prompt, max_tokens=max_tokens)
    if provider == "anthropic":
        return provider, _call_anthropic(system_prompt, user_prompt, max_tokens=max_tokens)
    raise RuntimeError("No LLM API key configured.")


def enrich_changes_with_insights(
    changes: List[DetectedChange],
) -> List[DetectedChange]:
    """Attach deterministic factual summary + validated LLM why_it_matters and insight_source."""
    if not changes:
        return changes

    provider = _active_provider()

    for change in changes:
        factual_summary, fallback_why = _deterministic_insight(change)
        change.summary = factual_summary

        if change.change_type == "scrape_failure" or provider == "fallback":
            change.why_it_matters = fallback_why
            change.insight_source = "fallback"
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
                "severity": change.severity,
                **change.context,
            },
        }
        payload_json = json.dumps(payload, default=str)

        try:
            used_provider, raw_text = _call_configured_llm(
                WHY_SYSTEM_PROMPT, payload_json, max_tokens=200
            )
            parsed = json.loads(_strip_json_fences(raw_text))
            llm_why = str(parsed.get("why_it_matters") or "").strip()
            if not llm_why:
                raise ValueError("LLM returned empty why_it_matters")
            if not _numbers_are_grounded(llm_why, payload_json):
                logger.warning(
                    "Rejected ungrounded numbers in %s insight for %s/%s: %s",
                    used_provider,
                    change.company,
                    change.item_name,
                    llm_why,
                )
                change.why_it_matters = fallback_why
                change.insight_source = "fallback:rejected_hallucination"
                continue

            change.why_it_matters = llm_why
            change.insight_source = used_provider
        except Exception as exc:
            logger.warning(
                "LLM insight failed for %s/%s (%s): %s",
                change.company,
                change.item_name,
                provider,
                exc,
            )
            change.why_it_matters = fallback_why
            change.insight_source = "fallback:error"

    return changes


def generate_weekly_digest(storage: Storage, days: int = 7) -> str:
    """Summarize the past week's real changes into a concise competitive digest."""
    recent = storage.get_recent_changes(days=days)
    if not recent:
        return f"No competitor changes recorded in the last {days} days."

    if _active_provider() == "fallback":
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
    try:
        _, text = _call_configured_llm(system_prompt, user_prompt, max_tokens=450)
        return text
    except Exception as exc:
        logger.warning("Weekly digest LLM call failed: %s", exc)
        return f"Weekly Competitor Digest ({len(recent)} changes): LLM unavailable ({exc})."
