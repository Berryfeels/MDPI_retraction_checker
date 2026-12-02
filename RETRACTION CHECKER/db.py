#!/usr/bin/env python3
"""
Local SQLite database for the MDPI bibliography-retraction checker.

The project checks whether the bibliography of MDPI-IJERPH articles contains
retracted papers. Whether an article is itself retracted is out of scope:
retracted articles are subtracted from the article set at scan time, so only
non-retracted articles are ever stored.

Crossref stays the source of truth and is queried by the pipeline; this DB
stores only what the dashboard needs:

  - articles       : non-retracted articles with flattened display fields
                     (doi, title, authors, pub_year, language)
  - retracted_refs : the hits — retracted references found in an article's
                     bibliography (ref DOI/title + retraction date + reason)
  - bibliography   : staging table with the full reference list of tracked
                     articles (working DB only, used by check_bibliography.py)
  - retractions    : lookup of retracted DOIs (Crossref update-type:retraction,
                     reason from the Retraction Watch CSV)
  - scan_state     : pipeline bookkeeping

Usage:
    python db.py                          # create/upgrade validate.db
"""
import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = str(Path(__file__).with_name("validate.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    doi          TEXT PRIMARY KEY,          -- lowercase, e.g. 10.3390/ijerph23121476
    title        TEXT NOT NULL DEFAULT '',
    authors      TEXT NOT NULL DEFAULT '',
    pub_year     TEXT NOT NULL DEFAULT '',
    language     TEXT NOT NULL DEFAULT '',
    last_checked TEXT NOT NULL DEFAULT '',   -- ISO date of last bibliography check
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS bibliography (
    article_doi  TEXT NOT NULL REFERENCES articles(doi) ON DELETE CASCADE,
    ref_index    INTEGER NOT NULL,           -- position in the reference list (1-based)
    ref_doi      TEXT NOT NULL DEFAULT '',   -- lowercase when present
    ref_title    TEXT NOT NULL DEFAULT '',
    ref_authors  TEXT NOT NULL DEFAULT '',
    ref_year     TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (article_doi, ref_index)
);
CREATE INDEX IF NOT EXISTS idx_bibliography_ref_doi ON bibliography(ref_doi);

CREATE TABLE IF NOT EXISTS retracted_refs (
    article_doi     TEXT NOT NULL REFERENCES articles(doi) ON DELETE CASCADE,
    ref_index       INTEGER NOT NULL,
    ref_doi         TEXT NOT NULL,           -- DOI of the retracted reference
    ref_title       TEXT NOT NULL DEFAULT '',
    retraction_date TEXT NOT NULL DEFAULT '',-- date of the retraction notice
    reason          TEXT NOT NULL DEFAULT '',-- Retraction Watch reason
    PRIMARY KEY (article_doi, ref_index)
);
CREATE INDEX IF NOT EXISTS idx_retracted_refs_doi ON retracted_refs(ref_doi);

CREATE TABLE IF NOT EXISTS retractions (
    retracted_doi   TEXT NOT NULL,           -- lowercase DOI of the retracted paper
    notice_doi      TEXT NOT NULL DEFAULT '',-- DOI of the retraction notice
    type            TEXT NOT NULL DEFAULT 'retraction',
    retraction_date TEXT NOT NULL DEFAULT '',
    source          TEXT NOT NULL DEFAULT '',-- 'publisher' or 'retraction-watch'
    reason          TEXT NOT NULL DEFAULT '',-- filled from Retraction Watch CSV
    rw_url          TEXT NOT NULL DEFAULT '',
    fetched_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (retracted_doi, notice_doi)
);
CREATE INDEX IF NOT EXISTS idx_retractions_retracted ON retractions(retracted_doi);

CREATE TABLE IF NOT EXISTS scan_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path=DEFAULT_DB):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db(path=DEFAULT_DB):
    con = connect(path)
    with con:
        con.executescript(SCHEMA)
    con.close()
    return path


def format_authors(author_list):
    """Crossref 'author' array -> 'family, given; family, given'."""
    if isinstance(author_list, str):
        return author_list
    return "; ".join(
        f"{a.get('family', '')}, {a.get('given', '')}".strip(" ,")
        for a in author_list or []
        if isinstance(a, dict)
    )


def upsert_article(con, doi, title="", authors="", pub_year="", language="", last_checked=""):
    """Insert/update an article. Empty fields never overwrite existing ones."""
    doi = doi.lower()
    with con:
        con.execute(
            """INSERT INTO articles (doi, title, authors, pub_year, language, last_checked)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(doi) DO UPDATE SET
                   title        = COALESCE(NULLIF(excluded.title, ''), articles.title),
                   authors      = COALESCE(NULLIF(excluded.authors, ''), articles.authors),
                   pub_year     = COALESCE(NULLIF(excluded.pub_year, ''), articles.pub_year),
                   language     = COALESCE(NULLIF(excluded.language, ''), articles.language),
                   last_checked = COALESCE(NULLIF(excluded.last_checked, ''), articles.last_checked)""",
            (doi, title, authors, str(pub_year), language, last_checked),
        )


def upsert_retraction(con, retracted_doi, notice_doi="", type="retraction",
                     retraction_date="", source="", reason="", rw_url=""):
    with con:
        con.execute(
            """INSERT INTO retractions
                   (retracted_doi, notice_doi, type, retraction_date, source,
                    reason, rw_url, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(retracted_doi, notice_doi) DO UPDATE SET
                   type = excluded.type, retraction_date = excluded.retraction_date,
                   source = excluded.source, reason = excluded.reason,
                   rw_url = excluded.rw_url, fetched_at = excluded.fetched_at""",
            (retracted_doi.lower(), notice_doi.lower(), type, retraction_date,
             source, reason, rw_url, utcnow()),
        )


def upsert_bibliography(con, article_doi, refs):
    """Replace the staging reference list of an article.

    refs: iterable of dicts with keys ref_index, ref_doi, ref_title,
    ref_authors, ref_year. The article DOI is stored on every row
    (article_doi) so the connection to the article is never lost; each
    reference keeps its own DOI (ref_doi, lowercase) as the reference code.
    """
    with con:
        con.execute("DELETE FROM bibliography WHERE article_doi = ?", (article_doi.lower(),))
        for r in refs:
            con.execute(
                "INSERT INTO bibliography (article_doi, ref_index, ref_doi, ref_title, ref_authors, ref_year) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (article_doi.lower(), int(r["ref_index"]), (r.get("ref_doi") or "").lower(),
                 r.get("ref_title", ""), r.get("ref_authors", ""), r.get("ref_year", "")),
            )


def upsert_retracted_refs(con, article_doi, hits):
    """Replace the retracted-reference hits of an article.

    hits: iterable of dicts with keys ref_index, ref_doi, ref_title,
    retraction_date, reason.
    """
    with con:
        con.execute("DELETE FROM retracted_refs WHERE article_doi = ?", (article_doi.lower(),))
        for h in hits:
            con.execute(
                "INSERT INTO retracted_refs (article_doi, ref_index, ref_doi, ref_title, retraction_date, reason) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (article_doi.lower(), int(h["ref_index"]), (h.get("ref_doi") or "").lower(),
                 h.get("ref_title", ""), h.get("retraction_date", ""), h.get("reason", "")),
            )


def set_scan_state(con, key, value):
    with con:
        con.execute(
            "INSERT INTO scan_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def get_scan_state(con, key, default=""):
    row = con.execute("SELECT value FROM scan_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB, help=f"SQLite file (default {DEFAULT_DB})")
    args = ap.parse_args()

    init_db(args.db)
    print(f"database ready: {args.db}", file=sys.stderr)


if __name__ == "__main__":
    main()
