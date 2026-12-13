"""Pricing page collector with currency validation, promo capture, and Playwright fallback."""

import json
import re
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup

from collectors.common import fetch_url, polite_delay, save_raw_snapshot
from core.schema import (
    CollectorResult,
    CompetitorRecord,
    ScrapeLogEntry,
    compute_raw_hash,
)

PRICE_NUMBER_RE = re.compile(r"[\d,]+(?:\.\d+)?")
NETFLIX_PLAN_RE = re.compile(
    r"^(Mobile|Basic|Standard|Premium)\s*:\s*([₹$€£])\s*([\d,]+(?:\.\d+)?)\s*(INR|USD|EUR|GBP)?\s*/\s*(month|year)",
    re.IGNORECASE,
)

CURRENCY_SYMBOLS = {
    "₹": "INR",
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
}


class CurrencyMismatchError(ValueError):
    """Raised when scraped pricing currency does not match configured region currency."""


def _extract_numeric_price(text: str) -> Optional[str]:
    match = PRICE_NUMBER_RE.search(text or "")
    if not match:
        return None
    raw = match.group(0).replace(",", "")
    if raw.endswith(".00"):
        raw = raw[:-3]
    return raw


def _detect_currency(text: str) -> Optional[str]:
    if "₹" in text or re.search(r"\bINR\b", text, re.IGNORECASE):
        return "INR"
    if "$" in text or re.search(r"\bUSD\b", text, re.IGNORECASE):
        return "USD"
    if "€" in text or re.search(r"\bEUR\b", text, re.IGNORECASE):
        return "EUR"
    if "£" in text or re.search(r"\bGBP\b", text, re.IGNORECASE):
        return "GBP"
    return None


def _validate_currency(price_text: str, expected_currency: str) -> str:
    detected = _detect_currency(price_text)
    if detected is None:
        raise CurrencyMismatchError(
            f"Missing currency symbol in '{price_text}'; expected {expected_currency}."
        )
    if detected != expected_currency:
        raise CurrencyMismatchError(
            f"Currency mismatch: expected {expected_currency}, got {detected} in '{price_text}'."
        )
    return detected


def _parse_netflix_help(
    html: str, company: str, url: str, expected_currency: str, billing_period: str
) -> List[CompetitorRecord]:
    soup = BeautifulSoup(html, "html.parser")
    seen: Dict[str, CompetitorRecord] = {}
    for tag in soup.find_all(["li", "p"]):
        text = " ".join(tag.get_text(" ", strip=True).split())
        match = NETFLIX_PLAN_RE.match(text)
        if not match:
            continue
        plan_name = match.group(1).title()
        detected_currency = _validate_currency(text, expected_currency)
        price = match.group(3).replace(",", "")
        if price.endswith(".00"):
            price = price[:-3]
        period = match.group(5).lower()
        seen[plan_name] = CompetitorRecord(
            company=company,
            signal_type="pricing",
            item_name=plan_name,
            value=price,
            currency=detected_currency,
            url=url,
            raw_hash=compute_raw_hash(text),
            metadata={"billing_period": period or billing_period, "raw_text": text},
        )
    return list(seen.values())


def _find_spotify_plans_in_obj(obj: Any) -> List[Dict[str, Any]]:
    if isinstance(obj, dict):
        if isinstance(obj.get("plans"), list) and obj["plans"]:
            first = obj["plans"][0]
            if isinstance(first, dict) and ("planId" in first or "header" in first):
                return obj["plans"]
        for val in obj.values():
            found = _find_spotify_plans_in_obj(val)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_spotify_plans_in_obj(item)
            if found:
                return found
    return []


def _parse_spotify_next_data(
    html: str, company: str, url: str, expected_currency: str, billing_period: str
) -> List[CompetitorRecord]:
    soup = BeautifulSoup(html, "html.parser")
    next_data = soup.find("script", id="__NEXT_DATA__")
    if not next_data or not next_data.string:
        return []

    data = json.loads(next_data.string)
    plans = _find_spotify_plans_in_obj(data)
    records: List[CompetitorRecord] = []

    for plan in plans:
        name = str(plan.get("header") or plan.get("shortPlanName") or "").strip()
        if not name:
            continue
        primary = str(plan.get("primaryPriceDescription") or "").strip()
        secondary = str(plan.get("secondaryPriceDescription") or "").strip()
        recurring_source = secondary or primary
        detected_currency = _validate_currency(recurring_source, expected_currency)
        price = _extract_numeric_price(recurring_source)
        if not price:
            continue

        promo_offer = primary if secondary and primary != secondary else ""
        records.append(
            CompetitorRecord(
                company=company,
                signal_type="pricing",
                item_name=name,
                value=price,
                currency=detected_currency,
                url=url,
                raw_hash=compute_raw_hash(json.dumps(plan, sort_keys=True)),
                metadata={
                    "billing_period": billing_period,
                    "primary_price_text": primary,
                    "secondary_price_text": secondary,
                    "promo_offer": promo_offer,
                    "plan_id": plan.get("planId"),
                },
            )
        )
    return records


def _find_youtube_offer_cards(obj: Any) -> List[Dict[str, Any]]:
    if isinstance(obj, dict):
        sec = obj.get("lpOfferCardSectionViewModel")
        if isinstance(sec, dict) and isinstance(sec.get("offerCards"), list):
            return sec["offerCards"]
        for val in obj.values():
            found = _find_youtube_offer_cards(val)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_youtube_offer_cards(item)
            if found:
                return found
    return []


def _parse_youtube_premium(
    html: str, company: str, url: str, expected_currency: str, billing_period: str
) -> List[CompetitorRecord]:
    match = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.DOTALL)
    if not match:
        return []
    data = json.loads(match.group(1))
    cards = _find_youtube_offer_cards(data)
    records: List[CompetitorRecord] = []

    for card in cards:
        vm = card.get("lpOfferCardViewModel") or {}
        name = str((vm.get("title") or {}).get("content") or "").strip()
        options = vm.get("offerOptions") or []
        if not name or not options:
            continue
        opt_vm = options[0].get("lpOfferCardOptionViewModel") or {}
        price_text = str((opt_vm.get("title") or {}).get("content") or "").strip()
        subtitle_text = str((opt_vm.get("subtitle") or {}).get("content") or "").strip()
        detected_currency = _validate_currency(price_text, expected_currency)
        price = _extract_numeric_price(price_text)
        if not price:
            continue

        records.append(
            CompetitorRecord(
                company=company,
                signal_type="pricing",
                item_name=name,
                value=price,
                currency=detected_currency,
                url=url,
                raw_hash=compute_raw_hash(f"{name}|{price_text}|{subtitle_text}"),
                metadata={
                    "billing_period": billing_period,
                    "raw_text": price_text,
                    "promo_offer": subtitle_text,
                },
            )
        )
    return records


def _parse_css_selectors(
    html: str,
    company: str,
    url: str,
    expected_currency: str,
    billing_period: str,
    selectors: Dict[str, str],
) -> List[CompetitorRecord]:
    soup = BeautifulSoup(html, "html.parser")
    card_sel = selectors.get("tier_cards")
    name_sel = selectors.get("tier_name")
    price_sel = selectors.get("price")
    period_sel = selectors.get("billing_period")
    if not (card_sel and name_sel and price_sel):
        return []

    records: List[CompetitorRecord] = []
    for card in soup.select(card_sel):
        name_el = card.select_one(name_sel)
        price_el = card.select_one(price_sel)
        if not name_el or not price_el:
            continue
        plan_name = " ".join(name_el.get_text(" ", strip=True).split())
        price_text = " ".join(price_el.get_text(" ", strip=True).split())
        detected_currency = _validate_currency(price_text, expected_currency)
        price = _extract_numeric_price(price_text)
        if not plan_name or not price:
            continue
        period = billing_period
        if period_sel:
            p_el = card.select_one(period_sel)
            if p_el:
                period = " ".join(p_el.get_text(" ", strip=True).split())

        records.append(
            CompetitorRecord(
                company=company,
                signal_type="pricing",
                item_name=plan_name,
                value=price,
                currency=detected_currency,
                url=url,
                raw_hash=compute_raw_hash(f"{plan_name}|{price_text}"),
                metadata={"billing_period": period, "raw_text": price_text},
            )
        )
    return records


def parse_pricing_html(html: str, company_cfg: Dict[str, Any]) -> List[CompetitorRecord]:
    """Dispatch HTML parsing according to the company's configured parser strategy."""
    pricing_cfg = company_cfg.get("pricing") or {}
    company = company_cfg["name"]
    url = pricing_cfg["url"]
    expected_currency = pricing_cfg.get("currency", "INR")
    billing_period = pricing_cfg.get("billing_period", "month")
    parser_name = pricing_cfg.get("parser", "css")

    if parser_name == "netflix_help":
        return _parse_netflix_help(html, company, url, expected_currency, billing_period)
    if parser_name == "spotify_next_data":
        return _parse_spotify_next_data(html, company, url, expected_currency, billing_period)
    if parser_name == "youtube_premium":
        return _parse_youtube_premium(html, company, url, expected_currency, billing_period)
    return _parse_css_selectors(
        html,
        company,
        url,
        expected_currency,
        billing_period,
        pricing_cfg.get("selectors") or {},
    )


def _fetch_with_playwright(
    url: str, settings: Optional[Dict[str, Any]] = None
) -> str:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url, wait_until="networkidle", timeout=30000)
        html = page.content()
        browser.close()
    polite_delay(settings)
    return html


def collect_pricing(
    company_cfg: Dict[str, Any],
    settings: Optional[Dict[str, Any]] = None,
) -> CollectorResult:
    """Collect pricing tiers via requests+BS4 with optional Playwright fallback."""
    result = CollectorResult()
    pricing_cfg = company_cfg.get("pricing") or {}
    url = pricing_cfg.get("url")
    if not url:
        return result

    company = company_cfg["name"]
    slug = company_cfg.get("slug", company.lower())

    try:
        if pricing_cfg.get("use_playwright"):
            html = _fetch_with_playwright(url, settings=settings)
        else:
            html = fetch_url(url, settings=settings).text

        records = parse_pricing_html(html, company_cfg)
        if (
            not records
            and pricing_cfg.get("playwright_fallback")
            and not pricing_cfg.get("use_playwright")
        ):
            html = _fetch_with_playwright(url, settings=settings)
            records = parse_pricing_html(html, company_cfg)

        snapshot_path = save_raw_snapshot(
            slug, "pricing", html, ext="html", settings=settings
        )

        if not records:
            result.logs.append(
                ScrapeLogEntry(
                    company=company,
                    signal_type="pricing",
                    url=url,
                    status="failure",
                    items_count=0,
                    error_message="Pricing page parsed zero plans (sanity guard triggered)",
                    snapshot_path=snapshot_path,
                )
            )
            return result

        result.records.extend(records)
        result.logs.append(
            ScrapeLogEntry(
                company=company,
                signal_type="pricing",
                url=url,
                status="success",
                items_count=len(records),
                snapshot_path=snapshot_path,
            )
        )
    except Exception as exc:
        result.logs.append(
            ScrapeLogEntry(
                company=company,
                signal_type="pricing",
                url=url,
                status="failure",
                items_count=0,
                error_message=str(exc),
            )
        )

    return result
