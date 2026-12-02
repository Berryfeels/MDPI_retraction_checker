#!/usr/bin/env python3
"""
Streamlit dashboard for the MDPI bibliography-retraction checker.

The project checks whether the bibliography of MDPI articles contains
retracted papers (own retraction is out of scope: retracted articles are
subtracted at scan time and never stored). This app only queries the local
SQLite DB (db.py); Crossref is queried by the pipeline scripts.

Board 1 — one row per (article, retracted reference), exactly 6 columns:
  1 title of the article, linked to its page (https://doi.org/<article DOI>)
  2 author(s)
  3 publication year
  4 retracted citation from the bibliography, linked to the retracted
    paper's page (https://doi.org/<ref DOI>)
  5 date of retraction (of the reference)
  6 reason of retraction (Retraction Watch CSV)

Run:  streamlit run frontend.py                                  # uses ijerph_full_check.db
      streamlit run frontend.py -- --db ijerph_slim.db          # the GitHub slim DB also works
      VALIDATE_DB=validate.db streamlit run frontend.py          # env var to override
"""
import html
import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from db import DEFAULT_DB, connect, init_db


def _db_path():
    args = sys.argv[1:]
    if "--db" in args:
        return args[args.index("--db") + 1]
    if os.environ.get("VALIDATE_DB"):
        return os.environ["VALIDATE_DB"]
    full = Path(__file__).with_name("ijerph_full_check.db")
    return str(full) if full.exists() else DEFAULT_DB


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


def _link(doi, text):
    text = html.escape(text or doi)
    return f'<a href="https://doi.org/{html.escape(doi)}">{text}</a>'


def board(df, title):
    st.subheader(title)
    if df.empty:
        st.info("Nothing here yet.")
        return
    out = df.copy()
    out["Title"] = [_link(d, t) for d, t in zip(out["doi"], out["title"])]
    out["Retracted citation"] = [_link(d, t) for d, t in zip(out["ref_doi"], out["ref_title"])]
    show = out.rename(columns={
        "authors": "Authors",
        "pub_year": "Year",
        "retraction_date": "Retraction date",
        "reason": "Reason",
    })[["Title", "Authors", "Year", "Retracted citation", "Retraction date", "Reason"]]
    # HTML table so the title / citation cells render as real links with their
    # text (st.dataframe LinkColumn would show the raw URL)
    st.markdown(show.to_html(index=False, escape=False), unsafe_allow_html=True)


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
    board(df, "Board 1 — articles citing retracted papers")


if __name__ == "__main__":
    main()
