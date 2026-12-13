"""Executive Streamlit dashboard for Competitor Intelligence (India)."""

import json
import os
import sqlite3
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from core.storage import Storage
from core.summarizer import generate_weekly_digest

load_dotenv()

st.set_page_config(
    page_title="Competitor Intelligence | India OTT & Audio",
    page_icon="📊",
    layout="wide",
)

st.title("📊 Competitor Intelligence Dashboard")
st.caption("Automated pricing, newsroom, and mobile release monitoring across Netflix, Spotify & YouTube (India)")

DB_PATH = os.getenv("SQLITE_DB_PATH", "data/competitor_tracker.db")

if not Path(DB_PATH).exists():
    st.warning(f"Database not found at `{DB_PATH}`. Run `python main.py` first.")
    st.stop()


def load_table(query: str) -> pd.DataFrame:
    with sqlite3.connect(DB_PATH) as conn:
        return pd.read_sql_query(query, conn)


snapshots_df = load_table("SELECT * FROM snapshots ORDER BY company, signal_type, item_name")
observations_df = load_table("SELECT * FROM observations WHERE signal_type = 'pricing' ORDER BY observed_at ASC")
changes_df = load_table("SELECT * FROM changes WHERE is_simulated = 0 ORDER BY detected_at DESC")
logs_df = load_table("SELECT * FROM scrape_log ORDER BY logged_at DESC LIMIT 100")

# Sidebar filters
st.sidebar.header("Filters")
companies = sorted(snapshots_df["company"].unique().tolist()) if not snapshots_df.empty else []
selected_companies = st.sidebar.multiselect("Competitors", companies, default=companies)

severities = ["High", "Medium", "Low", "Alert"]
selected_severities = st.sidebar.multiselect("Severity", severities, default=severities)

if selected_companies and not snapshots_df.empty:
    snapshots_view = snapshots_df[snapshots_df["company"].isin(selected_companies)].copy()
else:
    snapshots_view = snapshots_df.copy()

if selected_companies and not changes_df.empty:
    changes_view = changes_df[changes_df["company"].isin(selected_companies)].copy()
else:
    changes_view = changes_df.copy()

if selected_severities and not changes_view.empty:
    changes_view = changes_view[changes_view["severity"].isin(selected_severities)].copy()

# Top Executive KPI Strip
pricing_df = snapshots_view[snapshots_view["signal_type"] == "pricing"].copy()
high_alert_count = (
    int(changes_view["severity"].isin(["High", "Alert"]).sum())
    if not changes_view.empty
    else 0
)
if not logs_df.empty:
    ok_runs = int((logs_df["status"] == "success").sum())
    total_runs = len(logs_df)
    health_pct = f"{(ok_runs / total_runs) * 100:.0f}% ({ok_runs}/{total_runs})"
else:
    health_pct = "N/A"

kpi1, kpi2, kpi3, kpi4 = st.columns(4)
kpi1.metric("Tracked Plans", len(pricing_df))
kpi2.metric("Competitors", len(selected_companies))
kpi3.metric("High / Alert Events", high_alert_count)
kpi4.metric("Collector Health", health_pct)

st.divider()

tab_pricing, tab_changes, tab_signals, tab_health = st.tabs(
    ["💰 Pricing Intelligence", "🕒 Change Timeline & AI Brief", "📰 News & App Releases", "🩺 Scrape Health"]
)

with tab_pricing:
    st.subheader("India Monthly Pricing Comparison")
    if pricing_df.empty:
        st.info("No pricing snapshots recorded yet.")
    else:
        pricing_df["price_num"] = pd.to_numeric(pricing_df["value"], errors="coerce")
        pricing_df["billing_period"] = pricing_df["metadata_json"].apply(
            lambda raw: json.loads(raw or "{}").get("billing_period", "month")
        )

        chart = (
            alt.Chart(pricing_df.dropna(subset=["price_num"]))
            .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
            .encode(
                x=alt.X("item_name:N", title="Plan Tier", sort="-y"),
                y=alt.Y("price_num:Q", title="Price (INR / month)"),
                color=alt.Color("company:N", title="Company"),
                column=alt.Column("company:N", title=None),
                tooltip=["company", "item_name", "price_num", "currency", "billing_period"],
            )
            .properties(height=280)
            .resolve_scale(x="independent")
        )
        st.altair_chart(chart, use_container_width=True)

        st.dataframe(
            pricing_df[
                ["company", "item_name", "value", "currency", "billing_period", "captured_at", "url"]
            ].rename(
                columns={
                    "company": "Company",
                    "item_name": "Plan",
                    "value": "Price",
                    "currency": "Currency",
                    "billing_period": "Billing",
                    "captured_at": "Last Captured",
                    "url": "Source URL",
                }
            ),
            use_container_width=True,
            hide_index=True,
            column_config={"Source URL": st.column_config.LinkColumn("Source URL")},
        )

        if not observations_df.empty:
            st.subheader("Price History Trend")
            obs_view = observations_df.copy()
            if selected_companies:
                obs_view = obs_view[obs_view["company"].isin(selected_companies)]
            obs_view["price_num"] = pd.to_numeric(obs_view["value"], errors="coerce")
            obs_view["plan_label"] = obs_view["company"] + " — " + obs_view["item_name"]
            hist_chart = (
                alt.Chart(obs_view.dropna(subset=["price_num"]))
                .mark_line(point=True)
                .encode(
                    x=alt.X("observed_at:T", title="Observed At"),
                    y=alt.Y("price_num:Q", title="Price (INR)"),
                    color=alt.Color("plan_label:N", title="Company / Plan"),
                    tooltip=["company", "item_name", "price_num", "observed_at"],
                )
                .properties(height=260)
            )
            st.altair_chart(hist_chart, use_container_width=True)

with tab_changes:
    col_left, col_right = st.columns([3, 1])
    with col_left:
        st.subheader("Detected Changes Timeline")
    with col_right:
        if not changes_view.empty:
            st.download_button(
                "⬇️ Export CSV",
                data=changes_view.to_csv(index=False).encode("utf-8"),
                file_name="competitor_changes.csv",
                mime="text/csv",
                use_container_width=True,
            )

    if st.button("✨ Generate AI Weekly Executive Brief"):
        with st.spinner("Generating weekly competitive summary..."):
            digest = generate_weekly_digest(Storage(DB_PATH))
        st.info(digest)

    if changes_view.empty:
        st.info("No changes match the selected filters.")
    else:
        st.dataframe(
            changes_view[
                [
                    "detected_at",
                    "severity",
                    "company",
                    "change_type",
                    "item_name",
                    "old_value",
                    "new_value",
                    "summary",
                    "why_it_matters",
                    "insight_source",
                    "url",
                ]
            ],
            use_container_width=True,
            hide_index=True,
            column_config={"url": st.column_config.LinkColumn("Source")},
        )

with tab_signals:
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("📱 Mobile App Releases & Ratings")
        app_df = snapshots_view[snapshots_view["signal_type"] == "app_release"].copy()
        if app_df.empty:
            st.info("No app release snapshots yet.")
        else:
            app_df["rating"] = app_df["metadata_json"].apply(
                lambda raw: json.loads(raw or "{}").get("rating")
            )
            app_df["release_date"] = app_df["metadata_json"].apply(
                lambda raw: json.loads(raw or "{}").get("release_date", "")
            )
            st.dataframe(
                app_df[["company", "item_name", "value", "rating", "release_date", "url"]].rename(
                    columns={
                        "company": "Company",
                        "item_name": "Platform",
                        "value": "Version",
                        "rating": "Rating",
                        "release_date": "Release Date",
                        "url": "Store Link",
                    }
                ),
                use_container_width=True,
                hide_index=True,
                column_config={"Store Link": st.column_config.LinkColumn("Store Link")},
            )

    with c2:
        st.subheader("📰 Latest Newsroom Headlines")
        news_df = snapshots_view[snapshots_view["signal_type"] == "news"].copy()
        if news_df.empty:
            st.info("No newsroom items yet.")
        else:
            news_df["published_at"] = news_df["metadata_json"].apply(
                lambda raw: json.loads(raw or "{}").get("published_at", "")
            )
            st.dataframe(
                news_df[["company", "item_name", "published_at", "url"]].head(20).rename(
                    columns={
                        "company": "Company",
                        "item_name": "Headline",
                        "published_at": "Published",
                        "url": "Article",
                    }
                ),
                use_container_width=True,
                hide_index=True,
                column_config={"Article": st.column_config.LinkColumn("Article")},
            )

with tab_health:
    st.subheader("Collector Execution Log")
    if logs_df.empty:
        st.info("No scrape logs recorded yet.")
    else:
        st.dataframe(
            logs_df[["logged_at", "company", "signal_type", "status", "items_count", "error_message", "url"]],
            use_container_width=True,
            hide_index=True,
        )
