"""Unit tests for schema, collectors, diff rules, sanity guards, storage, and alerts."""

import json
from pathlib import Path

from collectors.pricing import parse_pricing_html
from core.diff import detect_changes
from core.schema import CompetitorRecord, ScrapeLogEntry
from core.storage import Storage
from core.summarizer import enrich_changes_with_insights
from outputs.alerts import format_alert_message


def test_module_imports() -> None:
    import collectors.appstore  # noqa: F401
    import collectors.rss  # noqa: F401
    import main  # noqa: F401
    import outputs.sheets  # noqa: F401


def test_netflix_and_spotify_parsers() -> None:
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
    netflix_records = parse_pricing_html(netflix_html, netflix_cfg)
    assert {(r.item_name, r.value, r.currency) for r in netflix_records} == {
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
        '<html><body><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(spotify_payload)
        + "</script></body></html>"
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
    spotify_records = parse_pricing_html(spotify_html, spotify_cfg)
    assert {(r.item_name, r.value) for r in spotify_records} == {
        ("Premium Standard", "139"),
        ("Premium Platinum", "299"),
    }


def test_generic_css_parser() -> None:
    html = """
    <div class="tier"><h3>Starter</h3><span class="amt">₹99</span></div>
    <div class="tier"><h3>Pro</h3><span class="amt">₹299</span></div>
    """
    cfg = {
        "name": "NewCo",
        "pricing": {
            "url": "https://newco.example/pricing",
            "parser": "css",
            "currency": "INR",
            "selectors": {
                "tier_cards": ".tier",
                "tier_name": "h3",
                "price": ".amt",
            },
        },
    }
    records = parse_pricing_html(html, cfg)
    assert [(r.item_name, r.value) for r in records] == [
        ("Starter", "99"),
        ("Pro", "299"),
    ]


def test_diff_rules_and_zero_plan_sanity_guard(tmp_path: Path) -> None:
    storage = Storage(str(tmp_path / "tracker.db"))

    baseline = [
        CompetitorRecord("Spotify", "pricing", "Premium Standard", "119", "INR", "https://spotify.com"),
        CompetitorRecord("Spotify", "pricing", "Premium Platinum", "299", "INR", "https://spotify.com"),
    ]
    for rec in baseline:
        storage.upsert_snapshot(rec)

    fail_logs = [
        ScrapeLogEntry("Spotify", "pricing", "https://spotify.com", "failure", 0, "Empty parse")
    ]
    fail_changes = detect_changes([], fail_logs, storage)
    assert len(fail_changes) == 1
    assert fail_changes[0].change_type == "scrape_failure"
    assert fail_changes[0].severity == "Alert"

    incoming = [
        CompetitorRecord("Spotify", "pricing", "Premium Standard", "139", "INR", "https://spotify.com"),
        CompetitorRecord("Spotify", "pricing", "Premium Student", "69", "INR", "https://spotify.com"),
        CompetitorRecord("Spotify", "news", "Spotify launches lossless", "2026-12-13", None, "https://newsroom.spotify.com/1"),
        CompetitorRecord(
            "Spotify",
            "app_release",
            "iOS (App Store)",
            "9.2.8",
            None,
            "https://apps.apple.com/in/app/id324684580",
            metadata={"release_notes": "Bug fixes and stability improvements."},
        ),
        CompetitorRecord(
            "Netflix",
            "app_release",
            "iOS (App Store)",
            "26.9.0",
            None,
            "https://apps.apple.com/in/app/id363590051",
            metadata={"release_notes": "Introducing a new spatial audio feature for iPad."},
        ),
    ]
    changes = detect_changes(incoming, [], storage)
    by_type = {(c.company, c.change_type, c.item_name): c for c in changes}

    assert by_type[("Spotify", "price_change", "Premium Standard")].severity == "High"
    assert by_type[("Spotify", "new_plan", "Premium Student")].severity == "High"
    assert by_type[("Spotify", "removed_plan", "Premium Platinum")].severity == "High"
    assert by_type[("Spotify", "new_news_item", "Spotify launches lossless")].severity == "Medium"
    assert by_type[("Spotify", "new_app_version", "iOS (App Store)")].severity == "Low"
    assert by_type[("Netflix", "new_app_version", "iOS (App Store)")].severity == "Medium"

    enriched = enrich_changes_with_insights(changes)
    assert all(c.summary and c.why_it_matters for c in enriched)
    price_change = by_type[("Spotify", "price_change", "Premium Standard")]
    assert price_change.context.get("delta_display") == "+20 INR (+16.8%)"
    alert_text = format_alert_message([c for c in enriched if c.severity == "High"])
    assert "Spotify" in alert_text and "119 INR -> 139 INR (+20 INR (+16.8%))" in alert_text


def test_youtube_parser_and_rating_shift(tmp_path: Path) -> None:
    from outputs.alerts import format_telegram_html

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
                        },
                        {
                            "lpOfferCardViewModel": {
                                "title": {"content": "Family"},
                                "offerOptions": [
                                    {"lpOfferCardOptionViewModel": {"title": {"content": "₹299.00/month"}}}
                                ],
                            }
                        },
                    ]
                }
            }
        }
    }
    yt_html = f"<script>var ytInitialData = {json.dumps(yt_payload)};</script>"
    yt_cfg = {
        "name": "YouTube",
        "pricing": {
            "url": "https://www.youtube.com/premium",
            "parser": "youtube_premium",
            "currency": "INR",
            "billing_period": "month",
        },
    }
    yt_records = parse_pricing_html(yt_html, yt_cfg)
    assert [(r.item_name, r.value) for r in yt_records] == [
        ("Individual", "149"),
        ("Family", "299"),
    ]

    storage = Storage(str(tmp_path / "ratings.db"))
    storage.upsert_snapshot(
        CompetitorRecord(
            "YouTube",
            "app_release",
            "iOS (App Store)",
            "21.49.5",
            None,
            "https://apps.apple.com/in/app/id544007664",
            metadata={"store": "Apple App Store", "rating": 4.6},
        )
    )
    new_rec = CompetitorRecord(
        "YouTube",
        "app_release",
        "iOS (App Store)",
        "21.49.5",
        None,
        "https://apps.apple.com/in/app/id544007664",
        metadata={"store": "Apple App Store", "rating": 4.2, "rating_count": 1000},
    )
    rating_changes = detect_changes([new_rec], [], storage)
    assert len(rating_changes) == 1
    assert rating_changes[0].change_type == "rating_shift"
    assert rating_changes[0].severity == "Medium"

    html_msg = format_telegram_html(rating_changes)
    assert "<b>" in html_msg and "View Source" in html_msg


def test_normalize_spreadsheet_id() -> None:
    from outputs.sheets import _normalize_spreadsheet_id

    assert _normalize_spreadsheet_id("1AbC_dEf123") == "1AbC_dEf123"
    assert (
        _normalize_spreadsheet_id(
            "https://docs.google.com/spreadsheets/d/1AbC_dEf123/edit?usp=sharing"
        )
        == "1AbC_dEf123"
    )
