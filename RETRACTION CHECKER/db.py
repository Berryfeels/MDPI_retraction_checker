#!/usr/bin/env python3
"""
Local SQLite database for the MDPI article validation project.

Design: Crossref stays the single source of truth for article metadata and is
queried on demand (REST API, DOI as the key). This database stores only what
Crossref cannot provide:

  - articles      : the MDPI articles being validated + our label (red/orange/green)
  - bibliography  : reference list of each article (from the MDPI JATS XML), keyed by DOI
  - retractions   : retraction records (Crossref update-type:retraction + details
                    copied from the Retraction Watch CSV)
  - meta_cache    : optional cache of Crossref /works responses (has TTL via fetched_at)
  - scan_state    : pipeline bookkeeping (e.g. last from-index-date)

Usage:
    python db.py                          # create/upgrade validate.db
    python db.py --load-csv mdpi_retracted.csv   # also import a check_retraction.py CSV
"""
import argparse
import csv
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path

DEFAULT_DB = str(Path(__file__).with_name("validate.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    doi          TEXT PRIMARY KEY,          -- lowercase, e.g. 10.3390/ijerph23121476
    mdpi_url     TEXT NOT NULL DEFAULT '',
    label        TEXT NOT NULL DEFAULT 'green' CHECK (label IN ('red', 'orange', 'green')),
    label_note   TEXT NOT NULL DEFAULT '',   -- e.g. "Not retrievable. Missing info on Retraction Watch CSV"
    last_checked TEXT NOT NULL DEFAULT '',   -- ISO date of last retraction scan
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

CREATE TABLE IF NOT EXISTS retractions (
    retracted_doi    TEXT NOT NULL,          -- lowercase DOI of the retracted paper
    notice_doi       TEXT NOT NULL DEFAULT '',-- DOI of the retraction notice
    type             TEXT NOT NULL DEFAULT 'retraction',
    retraction_date  TEXT NOT NULL DEFAULT '',
    source           TEXT NOT NULL DEFAULT '',  -- 'publisher' or 'retraction-watch'
    title            TEXT NOT NULL DEFAULT '',
    journal          TEXT NOT NULL DEFAULT '',
    year             TEXT NOT NULL DEFAULT '',
    reason           TEXT NOT NULL DEFAULT '',  -- filled from Retraction Watch CSV
    rw_url           TEXT NOT NULL DEFAULT '',
    fetched_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (retracted_doi, notice_doi)
);
CREATE INDEX IF NOT EXISTS idx_retractions_retracted ON retractions(retracted_doi);

CREATE TABLE IF NOT EXISTS meta_cache (
    doi        TEXT PRIMARY KEY,
    raw_json   TEXT NOT NULL,                -- raw Crossref "message" object
    fetched_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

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
        # migration: bibliography.reason (filled from the Retraction Watch CSV)
        cols = {r[1] for r in con.execute("PRAGMA table_info(bibliography)")}
        if "reason" not in cols:
            con.execute("ALTER TABLE bibliography ADD COLUMN reason TEXT NOT NULL DEFAULT ''")
    con.close()
    return path


def upsert_article(con, doi, mdpi_url="", label="green", label_note="", last_checked=""):
    doi = doi.lower()
    with con:
        con.execute(
            """INSERT INTO articles (doi, mdpi_url, label, label_note, last_checked)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(doi) DO UPDATE SET
                   mdpi_url     = excluded.mdpi_url,
                   label        = excluded.label,
                   label_note   = excluded.label_note,
                   last_checked = excluded.last_checked""",
            (doi, mdpi_url, label, label_note, last_checked),
        )


def upsert_retraction(con, retracted_doi, notice_doi="", type="retraction",
                     retraction_date="", source="", title="", journal="",
                     year="", reason="", rw_url=""):
    with con:
        con.execute(
            """INSERT INTO retractions
                   (retracted_doi, notice_doi, type, retraction_date, source,
                    title, journal, year, reason, rw_url, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(retracted_doi, notice_doi) DO UPDATE SET
                   type = excluded.type, retraction_date = excluded.retraction_date,
                   source = excluded.source, title = excluded.title,
                   journal = excluded.journal, year = excluded.year,
                   reason = excluded.reason, rw_url = excluded.rw_url,
                   fetched_at = excluded.fetched_at""",
            (retracted_doi.lower(), notice_doi.lower(), type, retraction_date,
             source, title, journal, str(year), reason, rw_url, utcnow()),
        )


def load_retractions_csv(con, csv_path):
    """Import a CSV produced by check_retraction.py into the retractions table."""
    n = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            upsert_retraction(
                con,
                retracted_doi=row.get("retracted_doi", ""),
                notice_doi=row.get("notice_doi", ""),
                type=row.get("type", "retraction"),
                retraction_date=row.get("retraction_date", ""),
                source=row.get("source", ""),
                title=row.get("title", ""),
                journal=row.get("journal", ""),
                year=row.get("year", ""),
            )
            n += 1
    return n


def upsert_bibliography(con, article_doi, refs):
    """Replace the reference list of an article.

    refs: iterable of dicts with keys ref_index, ref_doi, ref_title,
    ref_authors, ref_year. The article DOI is stored on every row
    (article_doi) so the connection to the article is never lost; each
    reference keeps its own DOI (ref_doi, lowercase) as the reference code.
    """
    with con:
        con.execute("DELETE FROM bibliography WHERE article_doi = ?", (article_doi.lower(),))
        for r in refs:
            con.execute(
                "INSERT INTO bibliography (article_doi, ref_index, ref_doi, ref_title, ref_authors, ref_year, reason) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (article_doi.lower(), int(r["ref_index"]), (r.get("ref_doi") or "").lower(),
                 r.get("ref_title", ""), r.get("ref_authors", ""), r.get("ref_year", ""),
                 r.get("reason", "")),
            )


def upsert_meta_cache(con, doi, raw_json):
    """Cache a raw Crossref "message" object for a DOI (TTL via fetched_at)."""
    with con:
        con.execute(
            """INSERT INTO meta_cache (doi, raw_json, fetched_at) VALUES (?, ?, ?)
               ON CONFLICT(doi) DO UPDATE SET
                   raw_json = excluded.raw_json, fetched_at = excluded.fetched_at""",
            (doi.lower(), raw_json, utcnow()),
        )


def relabel_articles(con, checked_date=""):
    """Set labels from the retractions table: red = article itself retracted,
    orange = a citation in its bibliography is retracted (kept if not red)."""
    with con:
        con.execute(
            "UPDATE articles SET label='red', last_checked=? "
            "WHERE doi IN (SELECT retracted_doi FROM retractions)",
            (checked_date,),
        )
        con.execute(
            "UPDATE articles SET label='orange', last_checked=? "
            "WHERE label<>'red' AND doi IN ("
            "  SELECT article_doi FROM bibliography"
            "  WHERE ref_doi IN (SELECT retracted_doi FROM retractions))",
            (checked_date,),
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
    ap.add_argument("--load-csv", default="", help="optional check_retraction.py CSV to import")
    args = ap.parse_args()

    init_db(args.db)
    print(f"database ready: {args.db}", file=sys.stderr)

    if args.load_csv:
        con = connect(args.db)
        n = load_retractions_csv(con, args.load_csv)
        total = con.execute("SELECT COUNT(*) c FROM retractions").fetchone()["c"]
        con.close()
        print(f"imported {n} rows from {args.load_csv}; retractions table now has {total} rows",
              file=sys.stderr)


if __name__ == "__main__":
    main()
