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
     select= includes 'reference'. Each article's ref DOIs are intersected in
     memory with the retracted set; only HITS are stored in bibliography, and
     the article label is set: red = article itself retracted,
     orange = >=1 retracted reference, green = clean.

Result DB (default ijerph_full_check.db):
  meta_cache   article records with trimmed reference lists (DOI + title)
  retractions  global retracted set with notice DOI / date / source
  bibliography only retracted hits (article_doi, ref_index, ref_doi, ref_title)
  articles     all IJERPH articles with their label
  scan_state   resume bookkeeping

Usage:
    python full_journal_check.py                    # full run, resumes via scan_state
    python full_journal_check.py --db my.db --force
"""
import argparse
import csv
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
import check_retraction as cr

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
SELECT_ART = ("DOI,title,author,issued,published,container-title,volume,issue,"
              "page,article-number,type,URL,reference")
RET_TYPES = ("retraction", "withdrawal")


def pull_retracted_set(session, mailto, con, rw):
    """Page all update-type:retraction records once; fill the retractions table
    (reason/rw_url from the Retraction Watch CSV) and return the retracted DOIs."""
    key = "fullcheck:retracted_set"
    if db.get_scan_state(con, key) == "done":
        print("retracted set already pulled; loading from DB", file=sys.stderr)
        return {r[0] for r in con.execute("SELECT DISTINCT retracted_doi FROM retractions")}
    retracted = set()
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
                        retracted.add(rd)
                        d = cr.parts_to_date(u.get("updated", {}))
                        reason, rw_url = rw.get(rd, ("", ""))
                        db.upsert_retraction(con, retracted_doi=rd, notice_doi=doi,
                                             type=u.get("type") or "retraction",
                                             retraction_date=d.isoformat() if d else "",
                                             source=u.get("source", ""),
                                             reason=reason, rw_url=rw_url)
            for u in it.get("updated-by", []) or []:
                if (u.get("type") or "").lower() in RET_TYPES and doi:
                    retracted.add(doi)
                    d = cr.parts_to_date(u.get("updated", {}))
                    reason, rw_url = rw.get(doi, ("", ""))
                    db.upsert_retraction(con, retracted_doi=doi,
                                         notice_doi=(u.get("DOI") or "").lower(),
                                         type=u.get("type") or "retraction",
                                         retraction_date=d.isoformat() if d else "",
                                         source=u.get("source", ""),
                                         reason=reason, rw_url=rw_url)
        print(f"  retraction records {n}/{total}, retracted DOIs so far {len(retracted)}",
              file=sys.stderr)
        params["cursor"] = msg.get("next-cursor")
        if not params["cursor"]:
            break
    db.set_scan_state(con, key, "done")
    return retracted


def scan_window(session, mailto, issn, from_date, until_date, con, retracted, rw, stats):
    """Page one year window of the journal; cache each article (trimmed refs),
    cross-check its ref DOIs in memory, store only retracted hits, set label."""
    params = {
        "filter": f"issn:{issn},type:journal-article,from-pub-date:{from_date},until-pub-date:{until_date}",
        "rows": 1000, "cursor": "*", "mailto": mailto, "select": SELECT_ART,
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
            refs = it.get("reference") or []
            # cache a trimmed reference list (DOI + title only) to keep the DB small
            it["reference"] = [{"DOI": r.get("DOI"), "article-title": r.get("article-title")}
                               for r in refs if isinstance(r, dict) and r.get("DOI")]
            db.upsert_meta_cache(con, doi, json.dumps(it))
            # in-memory cross-check: only retracted hits are stored
            hits = [(i, (r.get("DOI") or "").lower(), r.get("article-title") or "",
                     rw.get((r.get("DOI") or "").lower(), ("", ""))[0])
                    for i, r in enumerate(refs, 1)
                    if isinstance(r, dict) and (r.get("DOI") or "").lower() in retracted]
            label = "red" if doi in retracted else ("orange" if hits else "green")
            db.upsert_article(con, doi, label=label, last_checked=date.today().isoformat())
            db.upsert_bibliography(con, doi, [
                {"ref_index": i, "ref_doi": rd, "ref_title": t, "ref_authors": "",
                 "ref_year": "", "reason": reason}
                for i, rd, t, reason in hits])
            stats[label] += 1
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
                con.execute("UPDATE bibliography SET reason=? WHERE ref_doi=?", (reason, doi))
        n_ret = con.execute("SELECT COUNT(*) c FROM retractions WHERE reason<>''").fetchone()["c"]
        n_bib = con.execute("SELECT COUNT(*) c FROM bibliography WHERE reason<>''").fetchone()["c"]
        con.close()
        print(f"reasons applied: {n_ret} retraction rows, {n_bib} bibliography hits", file=sys.stderr)
        return

    session = requests.Session()
    session.headers["User-Agent"] = f"mdpi-full-check/1.0 (mailto:{args.mailto})"

    retracted = pull_retracted_set(session, args.mailto, con, rw)
    print(f"retracted DOI set ready: {len(retracted)} DOIs", file=sys.stderr)

    stats = {"scanned": 0, "red": 0, "orange": 0, "green": 0, "hits": 0}
    for y in range(args.from_year, args.until_year + 1):
        key = f"fullcheck:{args.issn}:{y}"
        if not args.force and db.get_scan_state(con, key) == "done":
            print(f"skip {key} (done)", file=sys.stderr)
            continue
        scan_window(session, args.mailto, args.issn, f"{y}-01-01", f"{y}-12-31", con, retracted, rw, stats)
        db.set_scan_state(con, key, "done")

    labels = {r["label"]: r["c"] for r in con.execute("SELECT label, COUNT(*) c FROM articles GROUP BY label")}
    n_bib = con.execute("SELECT COUNT(*) c FROM bibliography").fetchone()["c"]
    print(f"done: {stats['scanned']} articles scanned this run; retracted ref hits stored: {n_bib}",
          file=sys.stderr)
    print(f"article labels in {args.db}: {labels}", file=sys.stderr)
    con.close()


if __name__ == "__main__":
    main()
