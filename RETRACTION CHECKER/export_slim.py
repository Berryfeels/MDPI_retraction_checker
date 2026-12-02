#!/usr/bin/env python3
"""
Export a GitHub-sized slim DB from the full-check DB.

Keeps ONLY identifiers and check results — no titles, authors, journals,
raw JSON or URLs:

  articles(doi, label, last_checked, reason)   -- reason for retracted (red) articles
  retracted_refs(article_doi, ref_index, ref_doi, reason)

Usage:
    python export_slim.py                        # ijerph_full_check.db -> ijerph_slim.db
    python export_slim.py --src big.db --out slim.db
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db

SLIM_SCHEMA = """
CREATE TABLE articles (
    doi          TEXT PRIMARY KEY,
    label        TEXT NOT NULL,
    last_checked TEXT NOT NULL DEFAULT '',
    reason       TEXT NOT NULL DEFAULT ''   -- Retraction Watch reason (red articles)
);
CREATE TABLE retracted_refs (
    article_doi  TEXT NOT NULL,               -- the IJERPH article citing it
    ref_index    INTEGER NOT NULL,            -- position in the reference list
    ref_doi      TEXT NOT NULL,               -- the retracted reference (DOI)
    reason       TEXT NOT NULL DEFAULT '',    -- Retraction Watch reason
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
            "INSERT INTO articles (doi, label, last_checked, reason) VALUES (?, ?, ?, ?)",
            ((r["doi"], r["label"], r["last_checked"], r["reason"]) for r in src.execute(
                """SELECT a.doi, a.label, a.last_checked,
                          COALESCE((SELECT r.reason FROM retractions r
                                    WHERE r.retracted_doi = a.doi AND r.reason <> '' LIMIT 1), '') AS reason
                   FROM articles a""")),
        )
        out.executemany(
            "INSERT INTO retracted_refs (article_doi, ref_index, ref_doi, reason) VALUES (?, ?, ?, ?)",
            ((r["article_doi"], r["ref_index"], r["ref_doi"], r["reason"]) for r in src.execute(
                "SELECT article_doi, ref_index, ref_doi, reason FROM bibliography")),
        )
    n_a = out.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    n_r = out.execute("SELECT COUNT(*) FROM retracted_refs").fetchone()[0]
    labels = {r[0]: r[1] for r in out.execute("SELECT label, COUNT(*) FROM articles GROUP BY label")}
    out.close()
    src.close()
    size = Path(args.out).stat().st_size
    print(f"slim DB written: {args.out} ({size/1e6:.1f} MB) — articles: {n_a} {labels}, retracted_refs: {n_r}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
