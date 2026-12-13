"""Comprehensive unit tests for parsers, baseline mode, guards, currency, ratings, LLM validation, and alerts."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from collectors.pricing import CurrencyMismatchError, parse_pricing_html
from core.diff import detect_changes
from core.schema import CompetitorRecord, DetectedChange, ScrapeLogEntry
from core.storage import Storage
from core.summarizer import _numbers_are_grounded, enrich_changes_with_insights
from outputs.alerts import format_alert_message, format_telegram_html
from outputs.sheets import _normalize_spreadsheet_id


def test_module_imports() -> None:
    import collectors.appstore  # noqa: F401
    import collectors.rss  # noqa: F401
    import main  # noqa: F401
    import outputs.sheets  # noqa: F401


def test_netflix_spotify_youtube_and_css_parsers() -> None:
    netflix_html = """
    <html><body><ul>
      <li><p>Mobile: ₹149 INR/month</p></li>
      <li><p>Basic : ₹199 INR/month</p></li>
      <li><p>Standard : ₹499 INR/month</p></li>
      <li><p>Premium : ₹649 INR/month</p></li>
    </ul></body></html>
    """
    netflix_cfg = {
        "name": "Netflix",
        "pricing": {
            "url": "https://help.netflix.com/en/node/24926",
            "parser": "netflix_help",
            "currency": "INR",
            "billing_period": "month",
        },
    }
    assert {(r.item_name, r.value, r.currency) for r in parse_pricing_html(netflix_html, netflix_cfg)} == {
        ("Mobile", "149", "INR"),
        ("Basic", "199", "INR"),
        ("Standard", "499", "INR"),
        ("Premium", "649", "INR"),
    }

    spotify_payload = {
        "props": {
            "pageProps": {
                "components": [
                    {
                        "attributes": {
                            "plans": [
                                {
                                    "planId": "PREMIUM_STANDARD",
                                    "header": "Premium Standard",
                                    "primaryPriceDescription": "₹99 for 3 months",
                                    "secondaryPriceDescription": "₹139/month after",
                                },
                                {
                                    "planId": "PLATINUM",
                                    "header": "Premium Platinum",
                                    "primaryPriceDescription": "₹299 / month",
                                    "secondaryPriceDescription": None,
                                },
                            ]
                        }
                    }
                ]
            }
        }
    }
    spotify_html = (
        '<script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(spotify_payload)
        + "</script>"
    )
    spotify_cfg = {
        "name": "Spotify",
        "pricing": {
            "url": "https://www.spotify.com/in-en/premium/",
            "parser": "spotify_next_data",
            "currency": "INR",
            "billing_period": "month",
        },
    }
    sp_records = parse_pricing_html(spotify_html, spotify_cfg)
    assert {(r.item_name, r.value) for r in sp_records} == {
        ("Premium Standard", "139"),
        ("Premium Platinum", "299"),
    }
    std = next(r for r in sp_records if r.item_name == "Premium Standard")
    assert std.metadata["promo_offer"] == "₹99 for 3 months"

    yt_payload = {
        "contents": {
            "section": {
                "lpOfferCardSectionViewModel": {
                    "offerCards": [
                        {
                            "lpOfferCardViewModel": {
                                "title": {"content": "Individual"},
                                "offerOptions": [
                                    {"lpOfferCardOptionViewModel": {"title": {"content": "Starts at ₹149.00/month"}}}
                                ],
                            }
                        }
                    ]
                }
            }
        }
    }
    yt_cfg = {
        "name": "YouTube",
        "pricing": {
            "url": "https://www.youtube.com/premium?gl=IN&hl=en",
            "parser": "youtube_premium",
            "currency": "INR",
            "billing_period": "month",
        },
    }
    yt_records = parse_pricing_html(f"<script>var ytInitialData = {json.dumps(yt_payload)};</script>", yt_cfg)
    assert [(r.item_name, r.value, r.currency) for r in yt_records] == [("Individual", "149", "INR")]

    css_html = '<div class="tier"><h3>Starter</h3><span class="amt">₹99</span></div>'
    css_cfg = {
        "name": "NewCo",
        "pricing": {
            "url": "https://newco.example/pricing",
            "parser": "css",
            "currency": "INR",
            "selectors": {"tier_cards": ".tier", "tier_name": "h3", "price": ".amt"},
        },
    }
    assert [(r.item_name, r.value) for r in parse_pricing_html(css_html, css_cfg)] == [("Starter", "99")]


def test_currency_validation_rejects_usd_when_inr_expected() -> None:
    us_html = '<div class="tier"><h3>Individual</h3><span class="amt">$11.99</span></div>'
    cfg = {
        "name": "Spotify",
        "pricing": {
            "url": "https://www.spotify.com/us/premium/",
            "parser": "css",
            "currency": "INR",
            "selectors": {"tier_cards": ".tier", "tier_name": "h3", "price": ".amt"},
        },
    }
    with pytest.raises(CurrencyMismatchError):
        parse_pricing_html(us_html, cfg)


def test_baseline_mode_produces_zero_first_run_changes(tmp_path: Path) -> None:
    storage = Storage(str(tmp_path / "baseline.db"))
    incoming = [
        CompetitorRecord("Netflix", "pricing", "Mobile", "149", "INR", "https://netflix.com"),
        CompetitorRecord("Netflix", "news", "New Film", "2026-12-13", None, "https://about.netflix.com/1"),
        CompetitorRecord("Netflix", "app_release", "iOS (App Store)", "26.9.0", None, "https://apps.apple.com/1"),
    ]
    assert detect_changes(incoming, [], storage) == []


def test_float_equality_partial_parse_word_boundaries_and_promos(tmp_path: Path) -> None:
    storage = Storage(str(tmp_path / "diff.db"))
    for rec in [
        CompetitorRecord("Netflix", "pricing", "Mobile", "149", "INR", "https://netflix.com"),
        CompetitorRecord("Netflix", "pricing", "Basic", "199", "INR", "https://netflix.com"),
        CompetitorRecord("Netflix", "pricing", "Standard", "499", "INR", "https://netflix.com"),
        CompetitorRecord("Netflix", "pricing", "Premium", "649", "INR", "https://netflix.com"),
        CompetitorRecord(
            "Spotify",
            "pricing",
            "Premium Standard",
            "139",
            "INR",
            "https://spotify.com",
            metadata={"promo_offer": "₹99 for 3 months"},
        ),
        CompetitorRecord("Spotify", "app_release", "iOS (App Store)", "9.2.7", None, "https://apps.apple.com/s"),
    ]:
        storage.upsert_snapshot(rec)

    # 1. Partial parse (>50% drop: 1 of 4 Netflix plans) -> Alert scrape_failure, NOT 3 removed_plan
    partial_changes = detect_changes(
        [CompetitorRecord("Netflix", "pricing", "Mobile", "149", "INR", "https://netflix.com")],
        [],
        storage,
    )
    assert len(partial_changes) == 1
    assert partial_changes[0].change_type == "scrape_failure"
    assert partial_changes[0].severity == "Alert"

    # 2. Numeric equality ("199.00" == "199"), promo change, and word-boundary app notes
    incoming = [
        CompetitorRecord("Netflix", "pricing", "Mobile", "149", "INR", "https://netflix.com"),
        CompetitorRecord("Netflix", "pricing", "Basic", "199.00", "INR", "https://netflix.com"),
        CompetitorRecord("Netflix", "pricing", "Standard", "499", "INR", "https://netflix.com"),
        CompetitorRecord("Netflix", "pricing", "Premium", "649", "INR", "https://netflix.com"),
        CompetitorRecord(
            "Spotify",
            "pricing",
            "Premium Standard",
            "139.00",
            "INR",
            "https://spotify.com",
            metadata={"promo_offer": "₹59 for 2 months"},
        ),
        CompetitorRecord(
            "Spotify",
            "app_release",
            "iOS (App Store)",
            "9.2.8",
            None,
            "https://apps.apple.com/s",
            metadata={"release_notes": "Maintain your session and renewal flow smoothly."},
        ),
    ]
    changes = detect_changes(incoming, [], storage)
    by_key = {(c.company, c.change_type, c.item_name): c for c in changes}

    assert ("Netflix", "price_change", "Basic") not in by_key
    assert ("Spotify", "price_change", "Premium Standard") not in by_key
    assert by_key[("Spotify", "promo_change", "Premium Standard (Promo)")].severity == "Medium"
    # "maintain" and "renewal" must NOT false-trigger Medium
    assert by_key[("Spotify", "new_app_version", "iOS (App Store)")].severity == "Low"


def test_rolling_30_day_rating_baseline_and_alerted_at(tmp_path: Path) -> None:
    storage = Storage(str(tmp_path / "rolling.db"))
    ten_days_ago = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()

    storage.append_observation(
        CompetitorRecord(
            "YouTube",
            "app_release",
            "iOS (App Store)",
            "21.48.0",
            None,
            "https://apps.apple.com/y",
            captured_at=ten_days_ago,
            metadata={"rating": 4.50},
        )
    )
    storage.upsert_snapshot(
        CompetitorRecord(
            "YouTube",
            "app_release",
            "iOS (App Store)",
            "21.49.5",
            None,
            "https://apps.apple.com/y",
            captured_at=yesterday,
            metadata={"rating": 4.35},
        )
    )

    # Today drops to 4.20: only 0.15 below yesterday, but 0.30 below 10-day rolling baseline
    today_rec = CompetitorRecord(
        "YouTube",
        "app_release",
        "iOS (App Store)",
        "21.49.5",
        None,
        "https://apps.apple.com/y",
        metadata={"store": "Apple App Store", "rating": 4.20},
    )
    changes = detect_changes([today_rec], [], storage)
    assert len(changes) == 1
    assert changes[0].change_type == "rating_shift"
    assert changes[0].old_value == "4.50"
    assert changes[0].new_value == "4.20"

    # Saving that rating_shift enforces 7-day cooldown (no daily repeat alerts)
    storage.save_change(changes[0])
    assert detect_changes([today_rec], [], storage) == []

    # Verify alerted_at + simulated filtering
    real_high = DetectedChange("Spotify", "pricing", "Premium Standard", "price_change", "119", "139", "INR", "https://s.com", "High")
    sim_high = DetectedChange("Spotify", "pricing", "Premium Standard", "price_change", "119", "139", "INR", "https://s.com", "High", is_simulated=True)
    real_id = storage.save_change(real_high)
    storage.save_change(sim_high)

    pending = storage.get_unalerted_changes(("High", "Alert"))
    assert [c.db_id for c in pending] == [real_id]
    storage.mark_changes_alerted([real_id])
    assert storage.get_unalerted_changes(("High", "Alert")) == []


def test_consecutive_failures_chunking_and_demo_promo_preservation(tmp_path: Path) -> None:
    from main import seed_demo_snapshot
    from outputs.alerts import chunk_telegram_messages

    storage = Storage(str(tmp_path / "fail.db"))
    fail_log = ScrapeLogEntry("Netflix", "news", "https://about.netflix.com/en/feed.xml", "failure", 0, "Empty feed")

    # 1st transient failure does NOT emit Alert
    assert detect_changes([], [fail_log], storage) == []
    storage.log_scrape(fail_log)

    # 2nd consecutive failure emits Alert
    second_changes = detect_changes([], [fail_log], storage)
    assert len(second_changes) == 1
    assert second_changes[0].change_type == "scrape_failure"
    assert second_changes[0].severity == "Alert"

    # Demo snapshot preserves live promo_offer so no fake promo_change occurs
    storage.upsert_snapshot(
        CompetitorRecord(
            "Spotify",
            "pricing",
            "Premium Standard",
            "139",
            "INR",
            "https://www.spotify.com/in-en/premium/",
            metadata={"promo_offer": "₹99 for 3 months"},
        )
    )
    seed_demo_snapshot(storage)
    demo_changes = detect_changes(
        [
            CompetitorRecord(
                "Spotify",
                "pricing",
                "Premium Standard",
                "139",
                "INR",
                "https://www.spotify.com/in-en/premium/",
                metadata={"promo_offer": "₹99 for 3 months"},
            )
        ],
        [],
        storage,
    )
    assert [c.change_type for c in demo_changes] == ["price_change"]

    # Telegram chunking keeps every chunk <= 3500 chars
    many_changes = [
        DetectedChange(
            "Spotify",
            "pricing",
            f"Plan {i}",
            "price_change",
            "100",
            "120",
            "INR",
            "https://example.com/very-long-url-for-testing-chunk-boundaries",
            "High",
            summary="A" * 180,
            why_it_matters="B" * 180,
        )
        for i in range(15)
    ]
    chunks = chunk_telegram_messages(many_changes)
    assert len(chunks) > 1
    assert all(len(ch) <= 3500 for ch in chunks)


def test_llm_number_grounding_and_helpers() -> None:
    input_json = json.dumps({"old_value": "119", "new_value": "139", "delta_pct": "+16.8%"})
    assert _numbers_are_grounded("A 16.8% hike from 119 to 139 may increase churn.", input_json) is True
    assert _numbers_are_grounded("A 25% hike may hurt retention.", input_json) is False
    assert _normalize_spreadsheet_id("https://docs.google.com/spreadsheets/d/1AbC_dEf123/edit") == "1AbC_dEf123"
    html_msg = format_telegram_html([DetectedChange("Netflix", "pricing", "Mobile", "new_plan", None, "149", "INR", "https://n.com", "High")])
    assert "<b>" in html_msg and "View Source" in html_msg
    plain = format_alert_message([DetectedChange("Netflix", "pricing", "Mobile", "price_change", "149", "199", "INR", "https://n.com", "High", context={"delta_display": "+50 INR (+33.6%)"})])
    assert "149 INR -> 199 INR (+50 INR (+33.6%))" in plain
