#!/usr/bin/env python3
"""
Full-journal bibliography retraction check for IJERPH (all ~66,906 articles).

Most efficient shape: bulk-pull both datasets from Crossref, then intersect
locally — no per-article or per-reference API calls for the checking itself.

  1. Global retracted-DOI set: filter=update-type:retraction, rows=1000,
     cursor-paged (~83 requests for ~82k records). Retracted paper DOIs come
     from update-to (notice -> paper) and updated-by (paper <- notice).
  2. IJERPH scan with reference lists: issn:1660-4601, type:journal-article,
     sliced into calendar-year windows with a fresh cursor each (~80 requests).
     select= includes 'reference' and 'language'.

Subtraction of retracted articles happens in memory at scan time: any article
whose own DOI is in the retracted set is skipped and never stored, so the
articles table only ever contains non-retracted articles. Each remaining
article's ref DOIs are intersected with the retracted set; only HITS are
stored in retracted_refs (ref DOI/title + retraction date + RW reason), and
the article's display fields (title, authors, year, language) are stored
flattened in articles — no raw JSON is cached.

Result DB (default ijerph_full_check.db):
  articles       non-retracted IJERPH articles (doi, title, authors, pub_year, language)
  retracted_refs only retracted hits (article_doi, ref_index, ref_doi, ref_title,
                 retraction_date, reason)
  retractions    global retracted-DOI lookup (reason/rw_url from the RW CSV)
  scan_state     resume bookkeeping

Usage:
    python full_journal_check.py                    # full run, resumes via scan_state
    python full_journal_check.py --db my.db --force
"""
import argparse
import csv
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
import crossref_api as cr

MAILTO_DEFAULT = "berryfeels@gmail.com"
E_ISSN = "1660-4601"   # IJERPH electronic ISSN (print ISSN 1661-7827 has 0 records)
# Retraction Watch database (Crossref mirror on GitLab) — provides Reason per
# retracted paper (OriginalPaperDOI). Used ONLY for the retraction reason/URL.
RW_CSV_DEFAULT = "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"


def load_rw_reasons(src):
    """Stream the Retraction Watch CSV (URL or local path) and return
    {original_paper_doi_lower: (reason, rw_url)}. Used only for the reason."""
    tmp = None
    if src.startswith("http://") or src.startswith("https://"):
        tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False)
        print(f"downloading Retraction Watch CSV ({src}) ...", file=sys.stderr)
        with requests.get(src, stream=True, timeout=300) as r:
            r.raise_for_status()
            for chunk in r.iter_content(1 << 20):
                tmp.write(chunk)
        tmp.close()
        src = tmp.name
    rw = {}
    with open(src, newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            doi = (row.get("OriginalPaperDOI") or "").strip().lower()
            if doi:
                rw[doi] = ((row.get("Reason") or "").strip(), (row.get("URLS") or "").strip())
    if tmp:
        os.unlink(tmp.name)
    print(f"RW reasons loaded: {len(rw)} retracted DOIs with reason info", file=sys.stderr)
    return rw

SELECT_RET = "DOI,update-to,updated-by,type"
# NB: no `select` on the article scan — 'language' is not a valid select field,
# and the full record (which includes the reference list anyway) is fetched.
RET_TYPES = ("retraction", "withdrawal")


def pull_retracted_set(session, mailto, con, rw):
    """Page all update-type:retraction records once; fill the retractions lookup
    (reason/rw_url from the Retraction Watch CSV) and return
    {retracted_doi: (retraction_date, reason)}."""
    key = "fullcheck:retracted_set"
    if db.get_scan_state(con, key) == "done":
        print("retracted set already pulled; loading from DB", file=sys.stderr)
        return {r["retracted_doi"]: (r["retraction_date"], r["reason"])
                for r in con.execute("SELECT retracted_doi, MAX(retraction_date) AS retraction_date, "
                                     "MAX(reason) AS reason FROM retractions GROUP BY retracted_doi")}
    retracted = {}
    params = {"filter": "update-type:retraction", "rows": 1000, "cursor": "*",
              "mailto": mailto, "select": SELECT_RET}
    n, total = 0, None
    while True:
        msg = cr.get(session, params)
        if total is None:
            total = msg.get("total-results", 0)
            print(f"retraction update records in Crossref: {total}", file=sys.stderr)
        items = msg.get("items", [])
        if not items:
            break
        for it in items:
            n += 1
            doi = (it.get("DOI") or "").lower()
            for u in it.get("update-to", []) or []:
                if (u.get("type") or "").lower() in RET_TYPES:
                    rd = (u.get("DOI") or "").lower()
                    if rd:
                        _add_retracted(con, retracted, rd, doi, u, rw)
            for u in it.get("updated-by", []) or []:
                if (u.get("type") or "").lower() in RET_TYPES and doi:
                    _add_retracted(con, retracted, doi, (u.get("DOI") or "").lower(), u, rw)
        print(f"  retraction records {n}/{total}, retracted DOIs so far {len(retracted)}",
              file=sys.stderr)
        params["cursor"] = msg.get("next-cursor")
        if not params["cursor"]:
            break
    db.set_scan_state(con, key, "done")
    return retracted


def _add_retracted(con, retracted, retracted_doi, notice_doi, u, rw):
    d = cr.parts_to_date(u.get("updated", {}))
    date_iso = d.isoformat() if d else ""
    reason, rw_url = rw.get(retracted_doi, ("", ""))
    db.upsert_retraction(con, retracted_doi=retracted_doi, notice_doi=notice_doi,
                         type=u.get("type") or "retraction", retraction_date=date_iso,
                         source=u.get("source", ""), reason=reason, rw_url=rw_url)
    if retracted_doi not in retracted or date_iso > retracted[retracted_doi][0]:
        retracted[retracted_doi] = (date_iso, reason)


def scan_window(session, mailto, issn, from_date, until_date, con, retracted, stats):
    """Page one year window of the journal; store each non-retracted article
    (flattened fields) and only its retracted-reference hits."""
    params = {
        "filter": f"issn:{issn},type:journal-article,from-pub-date:{from_date},until-pub-date:{until_date}",
        "rows": 1000, "cursor": "*", "mailto": mailto,
    }
    total = None
    while True:
        msg = cr.get(session, params)
        if total is None:
            total = msg.get("total-results", 0)
            print(f"  window {from_date}..{until_date}: {total} articles", file=sys.stderr)
        items = msg.get("items", [])
        if not items:
            break
        for it in items:
            doi = (it.get("DOI") or "").lower()
            if not doi:
                continue
            stats["scanned"] += 1
            if doi in retracted:
                # subtraction of retracted articles: never stored
                stats["skipped_retracted"] += 1
                continue
            refs = it.get("reference") or []
            db.upsert_article(
                con, doi,
                title=(it.get("title") or [""])[0],
                authors=db.format_authors(it.get("author")),
                pub_year=(it.get("issued", {}).get("date-parts") or [[None]])[0][0] or "",
                language=it.get("language") or "",
                last_checked=date.today().isoformat(),
            )
            # in-memory cross-check: only retracted hits are stored
            hits = [{"ref_index": i, "ref_doi": rd, "ref_title": r.get("article-title") or "",
                     "retraction_date": retracted[rd][0], "reason": retracted[rd][1]}
                    for i, r in enumerate(refs, 1)
                    if isinstance(r, dict) and (rd := (r.get("DOI") or "").lower()) in retracted]
            db.upsert_retracted_refs(con, doi, hits)
            stats["hits"] += len(hits)
        print(f"    scanned {stats['scanned']} articles (window total {total})", file=sys.stderr)
        params["cursor"] = msg.get("next-cursor")
        if not params["cursor"]:
            break
    return total or 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="ijerph_full_check.db", help="result DB (default ijerph_full_check.db)")
    ap.add_argument("--issn", default=E_ISSN)
    ap.add_argument("--from-year", type=int, default=2004)
    ap.add_argument("--until-year", type=int, default=date.today().year)
    ap.add_argument("--mailto", default=MAILTO_DEFAULT)
    ap.add_argument("--rw-csv", default=RW_CSV_DEFAULT,
                    help="Retraction Watch CSV (URL or local path) used ONLY for the retraction reason")
    ap.add_argument("--force", action="store_true", help="redo even windows marked done")
    ap.add_argument("--apply-reasons-only", action="store_true",
                    help="skip scanning; just fill reason/rw_url from the RW CSV into existing rows")
    args = ap.parse_args()

    db.init_db(args.db)
    con = db.connect(args.db)
    rw = load_rw_reasons(args.rw_csv)

    if args.apply_reasons_only:
        with con:
            for doi, (reason, url) in rw.items():
                con.execute("UPDATE retractions SET reason=?, rw_url=? WHERE retracted_doi=?",
                            (reason, url, doi))
                con.execute("UPDATE retracted_refs SET reason=? WHERE ref_doi=?", (reason, doi))
        n_ret = con.execute("SELECT COUNT(*) c FROM retractions WHERE reason<>''").fetchone()["c"]
        n_ref = con.execute("SELECT COUNT(*) c FROM retracted_refs WHERE reason<>''").fetchone()["c"]
        con.close()
        print(f"reasons applied: {n_ret} retraction rows, {n_ref} retracted-ref hits", file=sys.stderr)
        return

    session = requests.Session()
    session.headers["User-Agent"] = f"mdpi-full-check/1.0 (mailto:{args.mailto})"

    retracted = pull_retracted_set(session, args.mailto, con, rw)
    print(f"retracted DOI set ready: {len(retracted)} DOIs", file=sys.stderr)

    stats = {"scanned": 0, "skipped_retracted": 0, "hits": 0}
    for y in range(args.from_year, args.until_year + 1):
        key = f"fullcheck:{args.issn}:{y}"
        if not args.force and db.get_scan_state(con, key) == "done":
            print(f"skip {key} (done)", file=sys.stderr)
            continue
        scan_window(session, args.mailto, args.issn, f"{y}-01-01", f"{y}-12-31", con, retracted, stats)
        db.set_scan_state(con, key, "done")

    n_a = con.execute("SELECT COUNT(*) c FROM articles").fetchone()["c"]
    n_ref = con.execute("SELECT COUNT(*) c FROM retracted_refs").fetchone()["c"]
    n_flag = con.execute("SELECT COUNT(DISTINCT article_doi) c FROM retracted_refs").fetchone()["c"]
    print(f"done: {stats['scanned']} scanned this run, {stats['skipped_retracted']} retracted articles skipped",
          file=sys.stderr)
    print(f"{args.db}: articles {n_a}, articles with retracted refs {n_flag}, retracted-ref hits {n_ref}",
          file=sys.stderr)
    con.close()


if __name__ == "__main__":
    main()
