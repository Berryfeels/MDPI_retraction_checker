#!/usr/bin/env python3
"""
List MDPI articles (DOI prefix 10.3390) retracted from a given date until today,
using the Crossref REST API.

Usage:
    python check_retraction.py                        # scan since last run, write to validate.db
    python check_retraction.py --since 2025-01-01     # force the start date
    python check_retraction.py --db my.db --mailto other@example.com

How it works:
  1. Pages through all Crossref records with prefix 10.3390 that carry a retraction
     update (filter: update-type:retraction). Crossref exposes this in two ways:
       - a retraction NOTICE record has an "update-to" field pointing to the retracted paper
       - a RETRACTED paper may have an "updated-by" field pointing to the notice
         (this is also how Retraction Watch data appears)
     The script reads both fields.
  2. Keeps only entries whose update date is >= --since (default: the date of the
     previous run, stored in the DB scan_state; first run falls back to 2025-01-01).
  3. Looks up title / journal / publication year of each retracted paper.
  4. Upserts everything into the local SQLite DB (db.py): retractions table,
     meta_cache for the papers, relabeled articles, updated scan_state.

Note: the date used is the date of the update recorded by Crossref (the retraction
notice / Retraction Watch date), not the publication date of the paper.
"""
import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db

API = "https://api.crossref.org/works"
PREFIX = "10.3390"  # MDPI


def parts_to_date(obj):
    """Convert Crossref {'date-parts': [[Y, M, D]]} (possibly partial) to a date."""
    try:
        p = obj["date-parts"][0]
        return date(p[0], p[1] if len(p) > 1 else 1, p[2] if len(p) > 2 else 1)
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def get(session, params, retries=10):
    """GET with simple backoff on rate limits / server errors / dropped connections."""
    for attempt in range(retries):
        try:
            r = session.get(API, params=params, timeout=90)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            time.sleep(2 ** attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        return r.json()["message"]
    raise RuntimeError("Crossref API kept failing; try again later.")


def collect_retractions(session, mailto, since, types):
    """Return {(retracted_doi, notice_doi): record} for updates dated >= since."""
    found = {}
    params = {
        "filter": f"prefix:{PREFIX},update-type:retraction",
        "rows": 1000,
        "cursor": "*",
        "mailto": mailto,
        # Fewer fields = much lighter responses. Remove this line if the API rejects it.
        "select": "DOI,title,container-title,update-to,updated-by",
    }
    scanned = 0
    while True:
        msg = get(session, params)
        items = msg.get("items", [])
        if not items:
            break
        scanned += len(items)
        for it in items:
            doi = it.get("DOI", "").lower()
            # Case 1: this record is a notice -> update-to points at the retracted paper
            for u in it.get("update-to", []) or []:
                add(found, u, retracted=u.get("DOI"), notice=doi, since=since, types=types)
            # Case 2: this record is the retracted paper -> updated-by points at the notice
            for u in it.get("updated-by", []) or []:
                add(found, u, retracted=doi, notice=u.get("DOI"), since=since, types=types)
        print(f"  scanned {scanned} records, {len(found)} matching so far", file=sys.stderr)
        params["cursor"] = msg.get("next-cursor")
        if not params["cursor"]:
            break
    return found


def add(found, u, retracted, notice, since, types):
    if (u.get("type") or "").lower() not in types:
        return
    d = parts_to_date(u.get("updated", {}))
    if d is None or d < since:
        return
    retracted = (retracted or "").lower()
    if not retracted.startswith(PREFIX + "/"):
        return
    key = (retracted, (notice or "").lower())
    found[key] = {
        "retracted_doi": retracted,
        "notice_doi": (notice or "").lower(),
        "type": u.get("type"),
        "retraction_date": d.isoformat(),
        "source": u.get("source", ""),  # 'publisher' or 'retraction-watch'
    }


def enrich(session, mailto, records):
    """Add title, journal and year of the retracted papers (50 DOIs per request).
    Returns {doi: raw Crossref item} so the caller can fill meta_cache."""
    dois = sorted({r["retracted_doi"] for r in records})
    meta = {}
    for i in range(0, len(dois), 50):
        batch = dois[i:i + 50]
        msg = get(session, {
            "filter": ",".join(f"doi:{d}" for d in batch),
            "rows": 50,
            "mailto": mailto,
            "select": "DOI,title,container-title,issued",
        })
        for it in msg.get("items", []):
            meta[it["DOI"].lower()] = it
    for r in records:
        it = meta.get(r["retracted_doi"], {})
        r.update({
            "title": (it.get("title") or [""])[0],
            "journal": (it.get("container-title") or [""])[0],
            "year": ((it.get("issued", {}).get("date-parts") or [[None]])[0] or [None])[0],
        })
    return meta


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mailto", default="berryfeels@gmail.com",
                    help="your email (Crossref 'polite pool'); defaults to berryfeels@gmail.com")
    ap.add_argument("--since", default=None,
                    help="start date YYYY-MM-DD; default: last scan date stored in the DB, else 2025-01-01")
    ap.add_argument("--types", default="retraction",
                    help="comma-separated update types to keep, e.g. retraction,withdrawal")
    ap.add_argument("--db", default=db.DEFAULT_DB, help=f"SQLite DB to write (default {db.DEFAULT_DB})")
    args = ap.parse_args()

    db.init_db(args.db)
    con = db.connect(args.db)

    if args.since:
        since = date.fromisoformat(args.since)
    else:
        since = date.fromisoformat(db.get_scan_state(con, "last_scan_date", "2025-01-01"))
    types = {t.strip().lower() for t in args.types.split(",")}

    session = requests.Session()
    session.headers["User-Agent"] = f"mdpi-retraction-check/1.0 (mailto:{args.mailto})"

    print(f"Querying Crossref for MDPI ({PREFIX}) retractions from {since} to {date.today()}...", file=sys.stderr)
    found = collect_retractions(session, args.mailto, since, types)
    records = sorted(found.values(), key=lambda r: r["retraction_date"])
    meta = enrich(session, args.mailto, records)

    for r in records:
        db.upsert_retraction(
            con,
            retracted_doi=r["retracted_doi"],
            notice_doi=r["notice_doi"],
            type=r["type"] or "retraction",
            retraction_date=r["retraction_date"],
            source=r["source"],
            title=r.get("title", ""),
            journal=r.get("journal", ""),
            year=r.get("year", ""),
        )
    for doi, item in meta.items():
        db.upsert_meta_cache(con, doi, json.dumps(item))
    today = date.today().isoformat()
    db.relabel_articles(con, checked_date=today)
    db.set_scan_state(con, "last_scan_date", today)
    con.close()

    print(f"{len(records)} retraction records upserted into {args.db}", file=sys.stderr)
    by_journal = {}
    for r in records:
        by_journal[r["journal"]] = by_journal.get(r["journal"], 0) + 1
    for j, n in sorted(by_journal.items(), key=lambda x: -x[1])[:10]:
        print(f"  {n:5d}  {j or '(unknown)'}", file=sys.stderr)


if __name__ == "__main__":
    main()