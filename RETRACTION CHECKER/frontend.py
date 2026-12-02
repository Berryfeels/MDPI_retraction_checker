#!/usr/bin/env python3
"""
Streamlit dashboard for the MDPI bibliography-retraction checker.

The project checks whether the bibliography of MDPI articles contains
retracted papers (own retraction is out of scope: retracted articles are
subtracted at scan time and never stored). This app only queries the local
SQLite DB (db.py); Crossref is queried by the pipeline scripts.

Board 1 — a native st.dataframe (sortable columns, usable for graphs and
filters), one row per (article, retracted reference), 6 columns:
  1 Title — clickable link to https://doi.org/<article DOI> (the title is the
    link text: it rides in the URL fragment, extracted via LinkColumn
    display_text regex)
  2 Authors
  3 Year
  4 Retracted citation — clickable link to https://doi.org/<ref DOI>
  5 Retraction date (of the reference)
  6 Reason (Retraction Watch CSV)

Run:  streamlit run frontend.py                                  # uses ijerph_full_check.db
      streamlit run frontend.py -- --db ijerph_slim.db          # the GitHub slim DB also works
      VALIDATE_DB=other.db streamlit run frontend.py             # env var to override
"""
import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from db import connect, init_db


def _db_path():
    args = sys.argv[1:]
    if "--db" in args:
        return args[args.index("--db") + 1]
    if os.environ.get("VALIDATE_DB"):
        return os.environ["VALIDATE_DB"]
    here = Path(__file__).resolve().parent
    full = here / "ijerph_full_check.db"
    if full.exists():
        return str(full)
    # deployed (e.g. Streamlit Cloud): only the slim DB is in the repo
    return str(here / "ijerph_slim.db")


DB_PATH = _db_path()
init_db(DB_PATH)


@st.cache_data(ttl=300)
def load_board(db_path):
    """One row per (article, retracted reference) — the only data the board shows."""
    con = connect(db_path)
    df = pd.read_sql_query(
        """
        SELECT a.doi, a.title, a.authors, a.pub_year,
               rr.ref_index, rr.ref_doi, rr.ref_title, rr.retraction_date, rr.reason
        FROM articles a
        JOIN retracted_refs rr ON rr.article_doi = a.doi
        """,
        con,
    )
    con.close()
    return df


@st.cache_data(ttl=300)
def load_counts(db_path):
    con = connect(db_path)
    tracked = con.execute("SELECT COUNT(*) c FROM articles").fetchone()["c"]
    flagged = con.execute("SELECT COUNT(DISTINCT article_doi) c FROM retracted_refs").fetchone()["c"]
    hits = con.execute("SELECT COUNT(*) c FROM retracted_refs").fetchone()["c"]
    con.close()
    return tracked, flagged, hits


def _doi_link(doi, text):
    """doi.org URL with the display text in the fragment; the LinkColumn
    display_text regex extracts it, so the cell shows `text` as the link."""
    base = f"https://doi.org/{doi}"
    text = (text or "").replace("#", " ").strip()
    return f"{base}#{text}" if text else base


def board(df, title):
    st.subheader(title)
    if df.empty:
        st.info("Nothing here yet.")
        return
    out = df.copy()
    out["Title"] = [_doi_link(d, t) for d, t in zip(out["doi"], out["title"].fillna(""))]
    out["Retracted citation"] = [_doi_link(d, t) for d, t in zip(out["ref_doi"], out["ref_title"].fillna(""))]
    show = out.rename(columns={
        "authors": "Authors",
        "pub_year": "Year",
        "retraction_date": "Retraction date",
        "reason": "Reason",
    })[["Title", "Authors", "Year", "Retracted citation", "Retraction date", "Reason"]]
    show["Retraction date"] = pd.to_datetime(show["Retraction date"], errors="coerce").dt.date
    st.dataframe(
        show,
        width="stretch",
        hide_index=True,
        column_config={
            "Title": st.column_config.LinkColumn("Title", display_text=r"#(.+)$", width="large"),
            "Retracted citation": st.column_config.LinkColumn(
                "Retracted citation", display_text=r"#(.+)$", width="large"),
            "Year": st.column_config.NumberColumn("Year"),
            "Retraction date": st.column_config.DateColumn("Retraction date"),
        },
    )


def main():
    st.set_page_config(page_title="MDPI ValidateArticle", layout="wide")
    st.title("MDPI article validation — retracted bibliographies")

    df = load_board(DB_PATH)

    tracked, flagged, hits = load_counts(DB_PATH)
    c1, c2, c3 = st.columns(3)
    c1.metric("Publications tracked", tracked)
    c2.metric("With retracted bibliography", flagged)
    c3.metric("Retracted citations found", hits)


    st.markdown("---")
    st.subheader("Retracted citations by year of retraction")
    years = pd.to_datetime(df["retraction_date"], errors="coerce").dt.year
    by_year = years.dropna().astype(int).value_counts().sort_index()
    by_year.index.name = "year"
    if by_year.empty:
        st.info("No retraction dates available.")
    else:
        st.bar_chart(by_year)

    st.markdown("---")
    board(df, "Articles citing retracted papers")

if __name__ == "__main__":
    main()
