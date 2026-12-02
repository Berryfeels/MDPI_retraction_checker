#!/usr/bin/env python3
"""
Cross-check the bibliography of tracked articles against Crossref, article by
article, for retractions.

Every unique ref_doi in the bibliography table is looked up in batches of 50
(GET /works?filter=doi:...&select=DOI,updated-by,update-to). A reference whose
Crossref record carries an update of type retraction/withdrawal is stored in
the retractions lookup table (notice DOI, date, source). Afterwards every
bibliography hit is written to retracted_refs (with retraction date and
Retraction Watch reason) — that table is all the dashboard shows.

Usage:
    python check_bibliography.py                      # all refs, via the Crossref API
    python check_bibliography.py --doi 10.3390/ijerph23121476   # one article only
    python check_bibliography.py --offline            # only the local retractions table
    python check_bibliography.py --types retraction,withdrawal
"""
import argparse
import sys
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
import crossref_api as cr

MAILTO_DEFAULT = "berryfeels@gmail.com"


def collect_ref_dois(con, article_doi=""):
    """All unique reference DOIs in the bibliography (optionally one article)."""
    if article_doi:
        rows = con.execute(
            "SELECT DISTINCT ref_doi FROM bibliography WHERE ref_doi <> '' AND article_doi = ?",
            (article_doi.lower(),),
        ).fetchall()
    else:
        rows = con.execute("SELECT DISTINCT ref_doi FROM bibliography WHERE ref_doi <> ''").fetchall()
    return sorted(r["ref_doi"] for r in rows)


def check_refs_api(session, mailto, dois, types, con):
    """Fetch Crossref records in batches of 50 and upsert the retracted ones.

    Returns the set of retracted ref DOIs found. DOIs already present in the
    retractions table are skipped (resume-friendly).
    """
    known = {r[0] for r in con.execute("SELECT retracted_doi FROM retractions")}
    todo = [d for d in dois if d not in known]
    retracted = set()
    print(f"  {len(todo)} ref DOIs to check via Crossref ({len(known)} already known retracted)",
          file=sys.stderr)
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        msg = cr.get(session, {
            "filter": ",".join(f"doi:{d}" for d in batch),
            "rows": 50,
            "mailto": mailto,
            "select": "DOI,updated-by,update-to,type",
        })
        for it in msg.get("items", []):
            doi = (it.get("DOI") or "").lower()
            if not doi:
                continue
            for u in it.get("updated-by", []) or []:
                if (u.get("type") or "").lower() not in types:
                    continue
                d = cr.parts_to_date(u.get("updated", {}))
                db.upsert_retraction(
                    con,
                    retracted_doi=doi,
                    notice_doi=(u.get("DOI") or "").lower(),
                    type=u.get("type") or "retraction",
                    retraction_date=d.isoformat() if d else "",
                    source=u.get("source", ""),
                )
                retracted.add(doi)
        print(f"  checked {min(i + 50, len(todo))}/{len(todo)} ref DOIs, "
              f"{len(retracted)} retracted so far", file=sys.stderr)
    return retracted


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=db.DEFAULT_DB, help=f"SQLite DB (default {db.DEFAULT_DB})")
    ap.add_argument("--doi", default="", help="check only this article's references")
    ap.add_argument("--offline", action="store_true",
                    help="no API calls: only use the local retractions table")
    ap.add_argument("--types", default="retraction",
                    help="comma-separated update types to treat as retraction (default: retraction)")
    ap.add_argument("--mailto", default=MAILTO_DEFAULT)
    args = ap.parse_args()

    db.init_db(args.db)
    con = db.connect(args.db)
    types = {t.strip().lower() for t in args.types.split(",")}

    dois = collect_ref_dois(con, args.doi)
    print(f"{len(dois)} unique reference DOIs to check", file=sys.stderr)
    if not args.offline:
        session = requests.Session()
        session.headers["User-Agent"] = f"mdpi-biblio-check/1.0 (mailto:{args.mailto})"
        check_refs_api(session, args.mailto, dois, types, con)

    # store the hits: bibliography refs whose DOI is in the retractions lookup,
    # with retraction date + Retraction Watch reason attached
    hits = con.execute(
        """SELECT b.article_doi, b.ref_index, b.ref_doi, b.ref_title,
                  COALESCE((SELECT MAX(r.retraction_date) FROM retractions r
                            WHERE r.retracted_doi = b.ref_doi), '') AS retraction_date,
                  COALESCE((SELECT r.reason FROM retractions r
                            WHERE r.retracted_doi = b.ref_doi AND r.reason <> '' LIMIT 1), '') AS reason
           FROM bibliography b
           WHERE b.ref_doi IN (SELECT retracted_doi FROM retractions)"""
    ).fetchall()
    by_article = {}
    for h in hits:
        by_article.setdefault(h["article_doi"], []).append(dict(h))
    today = date.today().isoformat()
    with con:
        con.execute("UPDATE articles SET last_checked=? WHERE doi IN "
                    "(SELECT DISTINCT article_doi FROM bibliography)", (today,))
    for article_doi, hs in by_article.items():
        db.upsert_retracted_refs(con, article_doi, hs)
        titles = " | ".join(h["ref_title"] for h in hs)
        print(f"{article_doi}: {len(hs)} retracted reference(s)", file=sys.stderr)
        print(f"    {titles}", file=sys.stderr)
    n_articles = con.execute("SELECT COUNT(DISTINCT article_doi) c FROM retracted_refs").fetchone()["c"]
    n_refs = con.execute("SELECT COUNT(*) c FROM retracted_refs").fetchone()["c"]
    print(f"retracted_refs now: {n_refs} hits across {n_articles} articles", file=sys.stderr)
    con.close()


if __name__ == "__main__":
    main()
