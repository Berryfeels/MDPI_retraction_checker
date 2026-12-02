#!/usr/bin/env python3
"""
Streamlit dashboard for the MDPI article validation project.

Reads the local SQLite database (db.py / validate.db). Crossref metadata is
fetched by the pipeline and cached in meta_cache; this app only queries the DB.

Boards (per README, top to bottom):
  Board 1 — publications labeled red or orange (retracted article / retracted
            citation). A publication that is itself retracted AND cites retracted
            work is labeled red (red wins over orange) and appears exactly once.
            Orange rows also show the retracted citation title(s);
            the "retracted article" column links to the retracted paper's page
            on Crossref (https://doi.org/<ref DOI>).
  Rows show, in order: label, title, author/s, date of publication, DOI, link.
Below the boards: pipeline results (all MDPI retractions found by
check_retraction.py, prefix 10.3390).

Run:  streamlit run frontend.py                                  # uses validate.db
      streamlit run frontend.py -- --db ijerph_full_check.db     # full-journal results
      VALIDATE_DB=ijerph_full_check.db streamlit run frontend.py # env var instead
"""
import json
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

LABEL_COLORS = {"red": "#ff4b4b", "orange": "#ff9f1c", "green": "#2ca02c"}


@st.cache_data(ttl=300)
def load_publications(db_path):
    """All known publications: retracted papers (red) + tracked articles.

    Retracted papers come from the retractions table (filled by
    check_retraction.py); tracked articles from the articles table (added via
    the sidebar or the pipeline). Metadata is enriched from meta_cache.
    """
    con = connect(db_path)
    red = pd.read_sql_query(
        """
        SELECT r.retracted_doi AS doi, 'red' AS label, r.retraction_date, r.source,
               r.reason, r.rw_url, r.notice_doi, COALESCE(a.label_note, '') AS label_note,
               COALESCE(NULLIF(r.title, ''), json_extract(c.raw_json, '$.title[0]')) AS title,
               COALESCE(NULLIF(r.journal, ''), json_extract(c.raw_json, '$.container-title[0]')) AS journal,
               CAST(COALESCE(NULLIF(r.year, ''), json_extract(c.raw_json, '$.issued.date-parts[0][0]')) AS TEXT) AS pub_year,
               c.raw_json
        FROM (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY retracted_doi ORDER BY retraction_date DESC
            ) AS rn
            FROM retractions
            WHERE retracted_doi LIKE '10.3390/%'
        ) r
        LEFT JOIN meta_cache c ON c.doi = r.retracted_doi
        LEFT JOIN articles a ON a.doi = r.retracted_doi
        WHERE r.rn = 1
          AND r.retracted_doi NOT IN (SELECT doi FROM articles)
        """,
        con,
    )
    others = pd.read_sql_query(
        """
        SELECT a.doi, CASE WHEN a.doi IN (SELECT retracted_doi FROM retractions) THEN 'red'
                          WHEN EXISTS(
                   SELECT 1 FROM bibliography b JOIN retractions r
                     ON r.retracted_doi = b.ref_doi
                    WHERE b.article_doi = a.doi)
               THEN 'orange' ELSE a.label END AS label,
               a.label_note, a.last_checked, a.mdpi_url,
               (SELECT GROUP_CONCAT(b.ref_title, ' | ')
                  FROM bibliography b JOIN retractions r ON r.retracted_doi = b.ref_doi
                 WHERE b.article_doi = a.doi) AS retracted_refs,
               (SELECT GROUP_CONCAT(b.reason, ' | ')
                  FROM bibliography b JOIN retractions r ON r.retracted_doi = b.ref_doi
                 WHERE b.article_doi = a.doi AND b.reason <> '') AS retracted_reasons,
               (SELECT 'https://doi.org/' || b.ref_doi
                  FROM bibliography b JOIN retractions r ON r.retracted_doi = b.ref_doi
                 WHERE b.article_doi = a.doi ORDER BY b.ref_index LIMIT 1) AS retracted_ref_link,
               json_extract(c.raw_json, '$.title[0]') AS title,
               json_extract(c.raw_json, '$.container-title[0]') AS journal,
               CAST(json_extract(c.raw_json, '$.issued.date-parts[0][0]') AS TEXT) AS pub_year,
               rd.retraction_date,
               c.raw_json
        FROM articles a
        LEFT JOIN meta_cache c ON c.doi = a.doi
        LEFT JOIN (SELECT retracted_doi, MAX(retraction_date) AS retraction_date
                     FROM retractions GROUP BY retracted_doi) rd
          ON rd.retracted_doi = a.doi
        """,
        con,
    )
    con.close()
    df = pd.concat([red, others], ignore_index=True)
    # guarantee: one row per DOI — an article that is both retracted and has
    # retracted citations is labeled red (CASE above) and shown only once
    df = df.drop_duplicates(subset=["doi"], keep="first")
    if df.empty:
        return df
    df["authors"] = df["raw_json"].map(_authors_from_raw)
    df["link"] = df["doi"].map(lambda d: f"https://doi.org/{d}")
    df = df.drop(columns=["raw_json"])
    return df


def _authors_from_raw(raw):
    if not raw:
        return ""
    try:
        return "; ".join(
            f"{a.get('family', '')}, {a.get('given', '')}".strip(" ,")
            for a in json.loads(raw).get("author", [])
        )
    except (ValueError, AttributeError):
        return ""


@st.cache_data(ttl=300)
def load_retractions(db_path):
    """Everything the pipeline found (check_retraction.py, prefix 10.3390 = all MDPI)."""
    con = connect(db_path)
    df = pd.read_sql_query(
        "SELECT retracted_doi, notice_doi, type, retraction_date, source, title, "
        "journal, year, reason, rw_url, fetched_at "
        "FROM retractions WHERE retracted_doi LIKE '10.3390/%' "
        "ORDER BY retraction_date DESC",
        con,
    )
    con.close()
    df["retraction_date"] = pd.to_datetime(df["retraction_date"], errors="coerce")
    return df


def style_label(v):
    color = LABEL_COLORS.get(str(v).lower(), "#888888")
    return f"background-color: {color}; color: white; font-weight: bold; text-align: center"


# README column order: label, title, author/s, date of publication, DOI, link
BOARD_COLS = ["label", "title", "authors", "pub_year", "doi", "link"]


def board(df, title):
    st.subheader(title)
    if df.empty:
        st.info("Nothing here yet.")
        return
    extra = [c for c in ("journal", "retraction_date", "label_note", "retracted_refs",
                         "retracted_reasons", "retracted_ref_link")
             if c in df]
    show = df[BOARD_COLS + extra].rename(columns={
        "retracted_refs": "retracted citation(s)",
        "retracted_reasons": "retraction reason(s)",
        "retracted_ref_link": "retracted article",
    })
    st.dataframe(
        show.style.map(style_label, subset=["label"]),
        use_container_width=True,
        hide_index=True,
        column_config={
            "link": st.column_config.LinkColumn("link"),
            "retracted article": st.column_config.LinkColumn("retracted article"),
        },
    )


def main():
    st.set_page_config(page_title="MDPI ValidateArticle", layout="wide")
    st.title("MDPI article validation")

    pubs = load_publications(DB_PATH)
    retractions = load_retractions(DB_PATH)
    # unified date for filtering/sorting: retraction date when present, else pub year
    pubs["date"] = pd.to_datetime(pubs["retraction_date"], errors="coerce")
    pubs["date"] = pubs["date"].fillna(pd.to_datetime(pubs["pub_year"], format="%Y", errors="coerce"))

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
                upsert_article(con, doi, mdpi_url=f"https://www.mdpi.com/{doi.split('/', 1)[1]}")
                con.close()
                st.cache_data.clear()
                st.success(f"Added {doi} (label=green until the pipeline runs)")
                st.rerun()

    # apply ordering (Streamlit reruns this whole script on every widget change)
    df = pubs
    if order_name:
        df = df.sort_values("title", key=lambda s: s.str.lower(), na_position="last")
    elif order_date:
        df = df.sort_values("date", ascending=False, na_position="last")
    flagged = df[df["label"].isin(["red", "orange"])]

    c1, c2, c3 = st.columns(3)
    c1.metric("Publications tracked", len(pubs))
    c2.metric("Flagged (red/orange)", len(flagged))
    c3.metric("Retractions in DB", len(retractions))

    st.markdown("---")
    board(flagged, "Board 1 — flagged publications (red/orange)")

    st.markdown("---")
    st.subheader("Pipeline results — MDPI retractions, all journals (Crossref, prefix 10.3390)")
    if retractions.empty:
        st.info("retractions table is empty — run `python3 check_retraction.py`")
    else:
        since = st.date_input("From", retractions["retraction_date"].min(), key="pipeline_from")
        mask = retractions["retraction_date"] >= pd.Timestamp(since)
        st.bar_chart(retractions[mask].set_index("retraction_date").resample("ME").size())
        st.dataframe(retractions[mask].sort_values("retraction_date", ascending=False),
                     use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
