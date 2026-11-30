#!/usr/bin/env python3
"""
Scan ALL articles of a journal (default: IJERPH, e-ISSN 1660-4601) via the Crossref
REST API and store each record in the local DB (meta_cache), keyed by DOI.

Structural limits of the Crossref API this works around:
  - rows are capped at 1000 per request            -> always rows=1000
  - cursor deep-paging is unreliable for large sets -> slice by publication-date
    windows (from-pub-date/until-pub-date, one year per window by default) and use
    a fresh cursor inside each window
  - a paper may be deposited under the print ISSN (1661-7827) instead of the
    electronic one                                  -> scan both ISSNs, dedupe by DOI
  - rate limits (429)                               -> mailto polite pool + backoff
  - response size                                   -> select= only stored fields
  - memory                                          -> every page is upserted into
    SQLite immediately; nothing accumulates in RAM

Usage:
    python scan_journal.py                    # IJERPH, all years, resumes via scan_state
    python scan_journal.py --from-date 2026-11-01 --until-date 2026-11-30   # one window
    python scan_journal.py --issn 1661-7827   # print ISSN pass
    python scan_journal.py --force            # redo windows already marked done
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
import check_retraction as cr  # reuses cr.get (backoff) and cr.API

MAILTO_DEFAULT = "berryfeels@gmail.com"
E_ISSN = "1660-4601"   # IJERPH electronic
P_ISSN = "1661-7827"   # IJERPH print
# note: reference-count / is-referenced-by-count are computed fields and are
# rejected by select= (HTTP 400) — fetch them per-DOI later if needed.
SELECT = ("DOI,title,author,issued,published,container-title,volume,issue,"
          "page,article-number,type,ISSN,URL")


def scan_window(session, mailto, issn, from_date, until_date, con, stats):
    """Page through one date window; upsert every record into meta_cache."""
    params = {
        "filter": f"issn:{issn},type:journal-article,from-pub-date:{from_date},until-pub-date:{until_date}",
        "rows": 1000,
        "cursor": "*",
        "mailto": mailto,
        "select": SELECT,
    }
    total = None
    while True:
        msg = cr.get(session, params)
        if total is None:
            total = msg.get("total-results", 0)
            print(f"  window {from_date}..{until_date} issn:{issn}: {total} records", file=sys.stderr)
        items = msg.get("items", [])
        if not items:
            break
        for it in items:
            doi = (it.get("DOI") or "").lower()
            if doi:
                db.upsert_meta_cache(con, doi, json.dumps(it))
        stats["scanned"] += len(items)
        print(f"    scanned {stats['scanned']} (window total {total})", file=sys.stderr)
        params["cursor"] = msg.get("next-cursor")
        if not params["cursor"]:
            break
    return total or 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--issn", default=E_ISSN, help=f"journal ISSN (default {E_ISSN}; print ISSN {P_ISSN})")
    ap.add_argument("--scan-both-issn", action="store_true",
                    help=f"scan e-ISSN {E_ISSN} and print ISSN {P_ISSN} (dedup by DOI)")
    ap.add_argument("--from-year", type=int, default=2004, help="first publication year (default 2004)")
    ap.add_argument("--until-year", type=int, default=date.today().year, help="last publication year (default this year)")
    ap.add_argument("--from-date", default="", help="override: single window start YYYY-MM-DD")
    ap.add_argument("--until-date", default="", help="override: single window end YYYY-MM-DD")
    ap.add_argument("--mailto", default=MAILTO_DEFAULT)
    ap.add_argument("--db", default=db.DEFAULT_DB)
    ap.add_argument("--force", action="store_true", help="rescan windows already marked done")
    args = ap.parse_args()

    db.init_db(args.db)
    con = db.connect(args.db)
    session = requests.Session()
    session.headers["User-Agent"] = f"mdpi-journal-scan/1.0 (mailto:{args.mailto})"

    issns = [args.issn]
    if args.scan_both_issn:
        issns = [E_ISSN, P_ISSN]

    stats = {"scanned": 0}
    if args.from_date and args.until_date:
        windows = [(args.from_date, args.until_date)]
    else:
        windows = [(f"{y}-01-01", f"{y}-12-31") for y in range(args.from_year, args.until_year + 1)]

    for issn in issns:
        for w_from, w_until in windows:
            key = f"scan_journal:{issn}:{w_from}:{w_until}"
            if not args.force and db.get_scan_state(con, key) == "done":
                print(f"skip {key} (done)", file=sys.stderr)
                continue
            scan_window(session, args.mailto, issn, w_from, w_until, con, stats)
            db.set_scan_state(con, key, "done")

    n = con.execute("SELECT COUNT(*) c FROM meta_cache").fetchone()["c"]
    con.close()
    print(f"done: {stats['scanned']} records scanned this run; meta_cache now holds {n} DOIs",
          file=sys.stderr)


if __name__ == "__main__":
    main()
