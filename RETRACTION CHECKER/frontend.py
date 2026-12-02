#!/usr/bin/env python3
"""
Streamlit dashboard for the MDPI article validation project.

Reads the local SQLite database (db.py / validate.db). Crossref metadata is
fetched by the pipeline and cached in meta_cache; this app only queries the DB.

Board (per README):
  Board 1 — publications labeled orange, i.e. with at least one retracted
            reference in their bibliography. Orange rows show the retracted
            citation title(s) and retraction reason(s); the "retracted article"
            column links to the retracted paper's page on Crossref
            (https://doi.org/<ref DOI>).
  Rows show, in order: label, title, author/s, date of publication, DOI, link.

Only retracted bibliographies are tracked; whether an MDPI article is itself
retracted is out of scope.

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

LABEL_COLORS = {"orange": "#ff9f1c", "green": "#2ca02c"}


@st.cache_data(ttl=300)
def load_publications(db_path):
    """All tracked articles with their label: orange = a bibliography
    reference is retracted, otherwise the stored label (green).
    Metadata is enriched from meta_cache.
    """
    con = connect(db_path)
    df = pd.read_sql_query(
        """
        SELECT a.doi, CASE WHEN EXISTS(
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
               c.raw_json
        FROM articles a
        LEFT JOIN meta_cache c ON c.doi = a.doi
        """,
        con,
    )
    con.close()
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
def load_retracted_ref_count(db_path):
    """Number of retracted bibliography citations stored (bibliography hits)."""
    con = connect(db_path)
    n = con.execute(
        "SELECT COUNT(*) c FROM bibliography b "
        "WHERE b.ref_doi IN (SELECT retracted_doi FROM retractions)"
    ).fetchone()["c"]
    con.close()
    return n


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
    extra = [c for c in ("journal", "label_note", "retracted_refs",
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
    pubs["date"] = pd.to_datetime(pubs["pub_year"], format="%Y", errors="coerce")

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
    flagged = df[df["label"] == "orange"]

    c1, c2, c3 = st.columns(3)
    c1.metric("Publications tracked", len(pubs))
    c2.metric("Flagged (orange)", len(flagged))
    c3.metric("Retracted citations found", load_retracted_ref_count(DB_PATH))

    st.markdown("---")
    board(flagged, "Board 1 — publications with retracted bibliography (orange)")


if __name__ == "__main__":
    main()
