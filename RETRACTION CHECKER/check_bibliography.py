#!/usr/bin/env python3
"""
Cross-check the bibliography of tracked articles against Crossref, article by
article, for retractions.

Every unique ref_doi in the bibliography table is looked up in batches of 50
(GET /works?filter=doi:...&select=DOI,title,container-title,issued,updated-by,
update-to). A reference whose Crossref record carries an update of type
retraction/withdrawal is stored in the retractions table (with the notice DOI,
date and source) and its metadata in meta_cache. Afterwards
db.relabel_articles() marks every article whose bibliography contains a
retracted reference as ORANGE (articles retracted themselves stay red).

Usage:
    python check_bibliography.py                      # all refs, via the Crossref API
    python check_bibliography.py --doi 10.3390/ijerph23121476   # one article only
    python check_bibliography.py --offline            # only the local retractions table
    python check_bibliography.py --types retraction,withdrawal
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
import check_retraction as cr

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
            "select": "DOI,title,container-title,issued,updated-by,update-to,type",
        })
        for it in msg.get("items", []):
            doi = (it.get("DOI") or "").lower()
            if not doi:
                continue
            db.upsert_meta_cache(con, doi, json.dumps(it))
            for u in it.get("updated-by", []) or []:
                if (u.get("type") or "").lower() not in types:
                    continue
                d = cr.parts_to_date(u.get("updated", {}))
                year = (it.get("issued", {}).get("date-parts") or [[None]])[0][0]
                db.upsert_retraction(
                    con,
                    retracted_doi=doi,
                    notice_doi=(u.get("DOI") or "").lower(),
                    type=u.get("type") or "retraction",
                    retraction_date=d.isoformat() if d else "",
                    source=u.get("source", ""),
                    title=(it.get("title") or [""])[0],
                    journal=(it.get("container-title") or [""])[0],
                    year=str(year or ""),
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

    # red = article itself retracted, orange = a bibliography reference is retracted
    db.relabel_articles(con, checked_date=date.today().isoformat())

    rows = con.execute(
        """SELECT b.article_doi, COUNT(*) AS n_refs,
                  SUM(CASE WHEN r.retracted_doi IS NOT NULL THEN 1 ELSE 0 END) AS n_retracted,
                  GROUP_CONCAT(CASE WHEN r.retracted_doi IS NOT NULL THEN b.ref_title END, ' | ') AS retracted_titles
           FROM bibliography b LEFT JOIN retractions r ON r.retracted_doi = b.ref_doi
           GROUP BY b.article_doi HAVING n_retracted > 0"""
    ).fetchall()
    for row in rows:
        print(f"ORANGE {row['article_doi']}: {row['n_retracted']}/{row['n_refs']} references retracted",
              file=sys.stderr)
        print(f"    {row['retracted_titles']}", file=sys.stderr)
    labels = {r["label"]: r["c"] for r in con.execute("SELECT label, COUNT(*) c FROM articles GROUP BY label")}
    print("article labels now:", labels, file=sys.stderr)
    con.close()


if __name__ == "__main__":
    main()
