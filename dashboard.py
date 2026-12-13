"""Streamlit dashboard for competitor pricing comparison, change timeline, and severity filtering."""

import os
import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="Competitor Tracker", layout="wide")
st.title("Competitor Intelligence Dashboard (India)")

DB_PATH = os.getenv("SQLITE_DB_PATH", "data/competitor_tracker.db")

if not Path(DB_PATH).exists():
    st.warning(f"Database not found at `{DB_PATH}`. Run `python main.py` first.")
    st.stop()


def load_table(query: str) -> pd.DataFrame:
    with sqlite3.connect(DB_PATH) as conn:
        return pd.read_sql_query(query, conn)


snapshots_df = load_table("SELECT * FROM snapshots ORDER BY company, signal_type, item_name")
changes_df = load_table("SELECT * FROM changes ORDER BY detected_at DESC")
logs_df = load_table("SELECT * FROM scrape_log ORDER BY logged_at DESC LIMIT 50")

# Sidebar filters
st.sidebar.header("Filters")
companies = sorted(snapshots_df["company"].unique().tolist()) if not snapshots_df.empty else []
selected_companies = st.sidebar.multiselect("Companies", companies, default=companies)

severities = ["High", "Medium", "Low", "Alert"]
selected_severities = st.sidebar.multiselect("Severity", severities, default=severities)

# 1. Pricing Comparison Table
st.subheader("Current Pricing Comparison (Netflix vs Spotify)")
pricing_df = snapshots_df[snapshots_df["signal_type"] == "pricing"].copy()
if selected_companies:
    pricing_df = pricing_df[pricing_df["company"].isin(selected_companies)]

if pricing_df.empty:
    st.info("No pricing snapshots recorded yet.")
else:
    st.dataframe(
        pricing_df[["company", "item_name", "value", "currency", "captured_at", "url"]].rename(
            columns={
                "company": "Company",
                "item_name": "Plan",
                "value": "Price",
                "currency": "Currency",
                "captured_at": "Captured At",
                "url": "Source URL",
            }
        ),
        use_container_width=True,
        hide_index=True,
    )

# 2. Timeline of Changes with Severity Filter
st.subheader("Change Timeline")
filtered_changes = changes_df.copy()
if selected_companies and not filtered_changes.empty:
    filtered_changes = filtered_changes[filtered_changes["company"].isin(selected_companies)]
if selected_severities and not filtered_changes.empty:
    filtered_changes = filtered_changes[filtered_changes["severity"].isin(selected_severities)]

if filtered_changes.empty:
    st.info("No changes match the selected filters.")
else:
    st.dataframe(
        filtered_changes[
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
                "url",
            ]
        ],
        use_container_width=True,
        hide_index=True,
    )

# 3. App Releases & News
col1, col2 = st.columns(2)
with col1:
    st.subheader("Latest App Releases")
    app_df = snapshots_df[snapshots_df["signal_type"] == "app_release"]
    if not app_df.empty:
        st.dataframe(app_df[["company", "item_name", "value", "captured_at"]], use_container_width=True, hide_index=True)

with col2:
    st.subheader("Recent Scrape Health")
    if not logs_df.empty:
        st.dataframe(logs_df[["logged_at", "company", "signal_type", "status", "items_count", "error_message"]], use_container_width=True, hide_index=True)

