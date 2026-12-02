#!/usr/bin/env python3
"""
Export a GitHub-sized slim DB from a working DB.

Keeps ONLY what the dashboard shows — no raw JSON, no staging bibliography,
no retraction lookup table:

  articles(doi, title, authors, pub_year, language)
  retracted_refs(article_doi, ref_index, ref_doi, ref_title, retraction_date, reason)

Usage:
    python export_slim.py                        # ijerph_full_check.db -> ijerph_slim.db
    python export_slim.py --src big.db --out slim.db
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SLIM_SCHEMA = """
CREATE TABLE articles (
    doi      TEXT PRIMARY KEY,
    title    TEXT NOT NULL DEFAULT '',
    authors  TEXT NOT NULL DEFAULT '',
    pub_year TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT ''
);
CREATE TABLE retracted_refs (
    article_doi     TEXT NOT NULL,               -- the article citing it
    ref_index       INTEGER NOT NULL,            -- position in the reference list
    ref_doi         TEXT NOT NULL,               -- the retracted reference (DOI)
    ref_title       TEXT NOT NULL DEFAULT '',
    retraction_date TEXT NOT NULL DEFAULT '',    -- date of the retraction notice
    reason          TEXT NOT NULL DEFAULT '',    -- Retraction Watch reason
    PRIMARY KEY (article_doi, ref_index)
);
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default="ijerph_full_check.db")
    ap.add_argument("--out", default="ijerph_slim.db")
    args = ap.parse_args()

    src = sqlite3.connect(args.src)
    src.row_factory = sqlite3.Row
    if Path(args.out).exists():
        Path(args.out).unlink()
    out = sqlite3.connect(args.out)
    out.executescript(SLIM_SCHEMA)

    with out:
        out.executemany(
            "INSERT INTO articles (doi, title, authors, pub_year, language) VALUES (?, ?, ?, ?, ?)",
            ((r["doi"], r["title"], r["authors"], r["pub_year"], r["language"])
             for r in src.execute("SELECT doi, title, authors, pub_year, language FROM articles")),
        )
        out.executemany(
            "INSERT INTO retracted_refs (article_doi, ref_index, ref_doi, ref_title, retraction_date, reason) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ((r["article_doi"], r["ref_index"], r["ref_doi"], r["ref_title"], r["retraction_date"], r["reason"])
             for r in src.execute(
                 "SELECT article_doi, ref_index, ref_doi, ref_title, retraction_date, reason FROM retracted_refs")),
        )
    n_a = out.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    n_r = out.execute("SELECT COUNT(*) FROM retracted_refs").fetchone()[0]
    out.close()
    src.close()
    size = Path(args.out).stat().st_size
    print(f"slim DB written: {args.out} ({size/1e6:.1f} MB) — articles: {n_a}, retracted_refs: {n_r}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
