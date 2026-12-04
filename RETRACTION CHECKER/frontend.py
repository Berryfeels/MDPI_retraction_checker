#!/usr/bin/env python3
"""
Streamlit dashboard for the MDPI references-retraction checker.

The project checks whether the references of MDPI articles contains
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

Filters (top of page) cover every board field except Title / Retracted
citation: Authors and Reason are free-text finders, Year of retraction is a
range slider over the retraction date. The chart title names the active
filters; the chart (x-axis = publication year of the citing article, y-axis
in %, hover shows the count next to the annual total) and the board below
quantify the filtered rows.

Below the board, two top-5 ranks: MDPI authors whose publications carry the
most retracted citations, and the most retracted authors among the cited
papers (authors resolved via the Retraction Watch database; RW_CSV env var
overrides its URL). The page foot states the data sources. Styling (gradient
banner, metric cards, gradient dividers) is injected by inject_css().

Run:  streamlit run frontend.py                                  # uses ijerph_full_check.db
      streamlit run frontend.py -- --db ijerph_slim.db          # the GitHub slim DB also works
      VALIDATE_DB=other.db streamlit run frontend.py             # env var to override
"""
import csv
import os
import sys
import tempfile
from pathlib import Path

import altair as alt
import pandas as pd
import requests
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

# Retraction Watch database (Crossref mirror on GitLab) — the full retraction
# database; its Author column gives the authors of each retracted paper.
RW_CSV = os.environ.get(
    "RW_CSV", "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv")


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


@st.cache_data(persist="disk", show_spinner="Downloading the Retraction Watch database (~70 MB, one-time) ...")
def load_rw_authors(dois, src):
    """Stream the Retraction Watch CSV and return {original_paper_doi: Author}
    restricted to `dois`. Disk-cached, so the download happens once per machine."""
    wanted = set(dois)
    out = {}
    tmp = None
    if src.startswith("http://") or src.startswith("https://"):
        tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False)
        with requests.get(src, stream=True, timeout=300) as r:
            r.raise_for_status()
            for chunk in r.iter_content(1 << 20):
                tmp.write(chunk)
        tmp.close()
        path = tmp.name
    else:
        path = src
    try:
        with open(path, newline="", encoding="utf-8", errors="replace") as f:
            for row in csv.DictReader(f):
                doi = (row.get("OriginalPaperDOI") or "").strip().lower()
                if doi in wanted and doi not in out:
                    out[doi] = (row.get("Author") or "").strip()
    finally:
        if tmp:
            os.unlink(tmp.name)
    return out


def _doi_link(doi, text):
    """doi.org URL with the display text in the fragment; the LinkColumn
    display_text regex extracts it, so the cell shows `text` as the link."""
    base = f"https://doi.org/{doi}"
    text = (text or "").replace("#", " ").strip()
    return f"{base}#{text}" if text else base


def filter_bar(df):
    """Top-of-page filters: every board field except Title / Retracted citation
    / Retraction date.

    Authors and Reason are free-text finders (case-insensitive substring,
    regex off), Year of retraction is a range slider over the retraction
    date. Returns (filtered dataframe, labels of the active filters); the
    chart title uses the labels.
    """
    st.subheader("Filters")
    if df.empty:
        st.info("Nothing to filter yet.")
        return df, []

    ryears = pd.to_datetime(df["retraction_date"], errors="coerce").dt.year

    c1, c2, c3 = st.columns(3)
    with c1:
        author_q = st.text_input("Find in Authors", placeholder="part of an author name, e.g. Tchounwou")
    with c2:
        reason_q = st.text_input("Find in Reason", placeholder="part of the reason, e.g. Paper Mill")
    with c3:
        y_sel = None
        y = ryears.dropna()
        if not y.empty:
            y_min, y_max = int(y.min()), int(y.max())
            y_sel = st.slider("Year of retraction", y_min, y_max, (y_min, y_max))

    mask = pd.Series(True, index=df.index)
    active = []
    if author_q.strip():
        mask &= df["authors"].str.contains(author_q.strip(), case=False, na=False, regex=False)
        active.append("Authors")
    if reason_q.strip():
        mask &= df["reason"].str.contains(reason_q.strip(), case=False, na=False, regex=False)
        active.append("Reason")
    if y_sel is not None:
        mask &= ryears.isna() | ryears.between(y_sel[0], y_sel[1])
        if tuple(y_sel) != (y_min, y_max):
            active.append("Retraction year")

    out = df[mask]
    st.caption(f"Showing {len(out)} of {len(df)} rows after filters")
    return out, active


def rank_authors(author_lists, n=5):
    """Rank ';'-separated author lists (one per row) by row count.
    Returns a Rank / Author / Retractions dataframe with ranks 1..n."""
    per_author = author_lists.dropna().str.split(";").explode().str.strip()
    per_author = per_author[per_author != ""]
    top = per_author.value_counts().head(n)
    out = top.rename_axis("Author").reset_index(name="Retractions")
    out.insert(0, "Rank", range(1, len(out) + 1))
    return out


@st.cache_data(ttl=86400, show_spinner=False)
def author_profile_urls(names):
    """Resolve author names to official scholarly profile URLs via the OpenAlex
    API (the Retraction Watch CSV has no author-profile links). Returns
    {name: url}; names that cannot be resolved are simply absent."""
    urls = {}
    for name in names:
        name = (name or "").strip()
        if not name:
            continue
        try:
            r = requests.get(
                "https://api.openalex.org/authors",
                params={"search": name, "per-page": 1},
                timeout=15,
            )
            r.raise_for_status()
            results = r.json().get("results") or []
            if results:
                urls[name] = results[0]["id"]  # e.g. https://openalex.org/A50...
        except Exception:
            continue
    return urls


def _profile_link(name, urls):
    """Profile URL with the author name in the fragment; the LinkColumn
    display_text regex extracts it, so the cell shows the name as the link
    (same trick as _doi_link). Falls back to a web search for the profile."""
    url = urls.get(name)
    if not url:
        url = "https://duckduckgo.com/?q=" + requests.utils.quote(f"{name} professor profile")
    text = name.replace("#", " ").strip()
    return f"{url}#{text}"


def linkify_authors(rank_df):
    """Turn the Author column of a ranking dataframe into profile links."""
    out = rank_df.copy()
    urls = author_profile_urls(sorted(out["Author"].unique()))
    out["Author"] = [_profile_link(n, urls) for n in out["Author"]]
    return out


def year_chart(fdf, df_all, title):
    """Retracted citations per PUBLICATION year of the citing MDPI article (the
    board's Year field) on the FILTERED rows. The y axis is the percentage of
    the filtered total; hovering a column shows the count next to the annual
    total over all (unfiltered) rows."""
    st.subheader(title)
    years = pd.to_numeric(fdf["pub_year"], errors="coerce").dropna().astype(int)
    if years.empty:
        st.info("No publication years available.")
        return
    counts = years.value_counts().sort_index()
    annual = (pd.to_numeric(df_all["pub_year"], errors="coerce")
              .dropna().astype(int).value_counts())
    data = pd.DataFrame({
        "year": counts.index,
        "count": counts.values,
        "annual_total": [int(annual.get(y, 0)) for y in counts.index],
    })
    data["pct"] = data["count"] / data["count"].sum()
    chart = (
        alt.Chart(data)
        .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
        .encode(
            x=alt.X("year:O", title="Year of publication", sort="ascending",
                    axis=alt.Axis(labelAngle=0)),
            y=alt.Y("pct:Q", title="% of retracted citations", axis=alt.Axis(format=".0%")),
            color=alt.Color("count:Q", scale=alt.Scale(scheme="oranges"), legend=None),
            tooltip=[
                alt.Tooltip("count:Q", title="Retracted citations"),
                alt.Tooltip("annual_total:Q", title="Annual total (all rows)"),
                alt.Tooltip("pct:Q", title="% of total", format=".1%"),
            ],
        )
        .properties(height=360)
    )
    st.altair_chart(chart, width="stretch")


def author_ranks(df):
    """Two top-5 ranks side by side, computed on the full (unfiltered) board:
    MDPI authors with the most retracted citations, and the most retracted
    authors among the cited papers (authors from the Retraction Watch DB)."""
    st.markdown("---")
    r1, r2 = st.columns(2)
    cfg = {
        "Rank": st.column_config.NumberColumn("Rank"),
        "Author": st.column_config.LinkColumn("Author", display_text=r"#(.+)$", width=220),
        "Retractions": st.column_config.NumberColumn("Retractions"),
    }
    with r1:
        st.subheader("Top 5 MDPI authors using retracted citations")
        st.dataframe(linkify_authors(rank_authors(df["authors"])),
                     width="stretch", hide_index=True, column_config=cfg)
    with r2:
        st.subheader("Top 5 retracted authors in citations")
        try:
            rw = load_rw_authors(sorted(df["ref_doi"].unique()), RW_CSV)
        except Exception as e:
            st.info(f"Retraction Watch database unavailable ({e}).")
            return
        ref_lists = df["ref_doi"].map(rw)
        if ref_lists.notna().any():
            st.dataframe(linkify_authors(rank_authors(ref_lists)),
                         width="stretch", hide_index=True, column_config=cfg)
        else:
            st.info("No author data for the retracted citations in the Retraction Watch DB.")


def _filter_summary(df, active_filters, total_hits):
    """Below the table, right-aligned: filtered row count and its share of all
    retracted citations. Shown only when at least one filter is active."""
    if active_filters and total_hits:
        _, right = st.columns([3, 2])
        with right:
            pct = len(df) / total_hits * 100
            st.caption(f"Filtered rows: **{len(df)}**")
            st.caption(f"**{pct:.1f}%** of all {total_hits} retracted citations")


def board(df, title, active_filters=(), total_hits=0):
    st.subheader(title)
    if df.empty:
        st.info("Nothing here yet.")
        _filter_summary(df, active_filters, total_hits)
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
            # Pixel widths sized for a max 1280px window: total 1120px, so the
            # table never overflows (wide layout leaves ~1180px usable).
            "Title": st.column_config.LinkColumn("Title", display_text=r"#(.+)$", width=280),
            "Authors": st.column_config.TextColumn("Authors", width=180),
            "Year": st.column_config.NumberColumn("Year", width=70),
            "Retracted citation": st.column_config.LinkColumn(
                "Retracted citation", display_text=r"#(.+)$", width=280),
            "Retraction date": st.column_config.DateColumn("Retraction date", width=110),
            "Reason": st.column_config.TextColumn("Reason", width=200),
        },
    )
    _filter_summary(df, active_filters, total_hits)


def inject_css():
    """Page styling: gradient banner, metric cards, gradient dividers, accent
    colors for widgets and tables. Injected once per run."""
    st.markdown(
        """
        <style>
        .banner {
          background: linear-gradient(90deg, #3b0764, #6d28d9 45%, #a855f7 80%, #e879f9);
          color: #ffffff;
          font-size: 1.9rem;
          font-weight: 700;
          text-align: center;
          padding: 0.9rem 1.4rem;
          border-radius: 0.9rem;
          box-shadow: 0 4px 14px rgba(124, 58, 237, 0.35);
          margin-bottom: 0.4rem;
        }
        .tagline { opacity: 0.75; font-style: italic; text-align: center; margin-bottom: 1.8rem; }
        [data-testid="stMetric"] {
          background: rgba(148, 163, 184, 0.10);
          border: 1px solid rgba(148, 163, 184, 0.35);
          border-left: 5px solid #7c3aed;
          text-align: center;
          border-radius: 0.75rem;
          padding: 0.6rem 1rem;
          box-shadow: 0 1px 4px rgba(15, 23, 42, 0.08);
        }
        [data-testid="stMetricLabel"] { opacity: 0.8; font-weight: 600; }
        [data-testid="stMetricValue"] { font-size: 1.7rem; }
        h3 { color: #7c3aed; }
        hr {
          border: none;
          height: 2px;
          background: linear-gradient(90deg, transparent, #c084fc, transparent);
          margin: 1.4rem 0;
        }
        [data-testid="stDataFrame"] {
          border-radius: 0.6rem;
          box-shadow: 0 1px 4px rgba(15, 23, 42, 0.10);
        }
        [data-testid="stSlider"] { accent-color: #7c3aed; }
        a { color: #9333ea; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def main():
    st.set_page_config(page_title="MDPI retracted citation scanner", layout="wide")
    inject_css()
    st.markdown('<div class="banner">References citing retracted papers in IJERPH publications</div>',
                unsafe_allow_html=True)
    st.markdown('<div class="tagline">filtered by year, author and reason — '
                'and ranking of most retracted authors.</div>', unsafe_allow_html=True)

    tracked, flagged, hits = load_counts(DB_PATH)
    c1, c2, c3 = st.columns(3)
    c1.metric("Publications tracked", tracked)
    pct = flagged / tracked * 100 if tracked else 0.0
    c2.metric("With retracted references", f"{flagged} ({pct:.1f}%)")
    c3.metric("Retracted citations found", hits)

    df = load_board(DB_PATH)
    with st.container(border=True):
        fdf, active = filter_bar(df)

    st.markdown("---")
    chart_title = "Retracted citations by year of publication"
    if active:
        chart_title += " filtered by " + ", ".join(active)
    with st.container(border=True):
        year_chart(fdf, df, chart_title)

    st.markdown("---")
    board(fdf, "Articles citing retracted papers", active, hits)

    author_ranks(df)

    st.markdown("---")
    st.caption(
        f"Data sources: article metadata, references and "
        "retraction notices from the Crossref API; retraction reasons and retracted-paper authors from the "
        "Retraction Watch database (Crossref mirror on GitLab)."
    )

if __name__ == "__main__":
    main()
