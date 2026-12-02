#!/usr/bin/env python3
"""
Streamlit dashboard for the MDPI bibliography-retraction checker.

The project checks whether the bibliography of MDPI articles contains
retracted papers (own retraction is out of scope: retracted articles are
subtracted at scan time and never stored). This app only queries the local
SQLite DB (db.py); Crossref is queried by the pipeline scripts.

Board 1 — one row per (article, retracted reference), exactly 7 columns:
  1 title of the article, linked to its page (https://doi.org/<article DOI>)
  2 author(s)
  3 publication year
  4 language
  5 retracted citation(s) from the bibliography, linked to the retracted
    paper's page (https://doi.org/<ref DOI>)
  6 date of retraction (of the reference)
  7 reason of retraction (Retraction Watch CSV)

Run:  streamlit run frontend.py                                  # uses validate.db
      streamlit run frontend.py -- --db ijerph_full_check.db     # full-journal results
      VALIDATE_DB=ijerph_full_check.db streamlit run frontend.py # env var instead
"""
import html
import os
import re
import sys

import pandas as pd
import streamlit as st

from db import DEFAULT_DB, connect, init_db, upsert_article


def _db_path():
    args = sys.argv[1:]
    if "--db" in args:
        return args[args.index("--db") + 1]
    return os.environ.get("VALIDATE_DB", DEFAULT_DB)


DB_PATH = _db_path()
init_db(DB_PATH)

MDPI_DOI_RE = re.compile(r"10\.3390/[^\s\"'<>]+", re.IGNORECASE)


@st.cache_data(ttl=300)
def load_board(db_path):
    """One row per (article, retracted reference) — the only data the board shows."""
    con = connect(db_path)
    df = pd.read_sql_query(
        """
        SELECT a.doi, a.title, a.authors, a.pub_year, a.language,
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
        "language": "Language",
        "retraction_date": "Retraction date",
        "reason": "Reason",
    })[["Title", "Authors", "Year", "Language", "Retracted citation", "Retraction date", "Reason"]]
    # HTML table so the title / citation cells render as real links with their
    # text (st.dataframe LinkColumn would show the raw URL)
    st.markdown(show.to_html(index=False, escape=False), unsafe_allow_html=True)


def main():
    st.set_page_config(page_title="MDPI ValidateArticle", layout="wide")
    st.title("MDPI article validation — retracted bibliographies")

    df = load_board(DB_PATH)
    df["date"] = pd.to_datetime(df["retraction_date"], errors="coerce")
    df["date"] = df["date"].fillna(pd.to_datetime(df["pub_year"], format="%Y", errors="coerce"))

    left, right = st.columns([2, 1])
    with left:
        st.header("Order")
        order_name = st.checkbox("Order by name (A–Z)")
        order_date = st.checkbox("Order by date (newest first)")
    with right:
        raw = st.text_input("Add article MDPI URL or DOI",
                            placeholder="https://www.mdpi.com/1660-4601/23/12/1476")
        if st.button("Validate / add"):
            doi = None
            m = MDPI_DOI_RE.search(raw)
            if m:
                doi = m.group(0).lower().rstrip(".,);")
            else:
                mu = re.search(r"mdpi\.com/([^\s\"'<>?#]+)", raw, re.IGNORECASE)
                if mu:
                    doi = ("10.3390/" + mu.group(1)).lower().rstrip(".,);")
            if not doi:
                st.error("No DOI 10.3390/... or mdpi.com URL found in the input.")
            else:
                con = connect(DB_PATH)
                upsert_article(con, doi)
                con.close()
                st.cache_data.clear()
                st.success(f"Added {doi} — run retrieve_bibliography.py and check_bibliography.py "
                           f"to fetch and check its bibliography")
                st.rerun()

    if order_name:
        df = df.sort_values("title", key=lambda s: s.str.lower(), na_position="last")
    elif order_date:
        df = df.sort_values("date", ascending=False, na_position="last")

    tracked, flagged, hits = load_counts(DB_PATH)
    c1, c2, c3 = st.columns(3)
    c1.metric("Publications tracked", tracked)
    c2.metric("With retracted bibliography", flagged)
    c3.metric("Retracted citations found", hits)

    st.markdown("---")
    board(df, "Board 1 — articles citing retracted papers")


if __name__ == "__main__":
    main()
