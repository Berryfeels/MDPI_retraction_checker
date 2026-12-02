#!/usr/bin/env python3
"""
Retrieve the bibliography (reference list) of each tracked article, store the
article's display fields (title, authors, year, language) flattened in the
articles table, and stage the reference list in the bibliography table for
check_bibliography.py.

Source: publishers deposit their reference list on the Crossref work record
(GET /works?filter=doi:... -> message.reference[]); MDPI deposits its full
JATS bibliography there. Each reference keeps its DOI (ref_doi, lowercase) as
the reference code; the article DOI (article_doi) is stored on every row, so
the connection to the article is never lost. (The MDPI JATS XML full text is
the alternative source per README; Crossref is used here because it is the
project's single source of truth and works for any publisher.)

Usage:
    python retrieve_bibliography.py                        # all articles in the articles table
    python retrieve_bibliography.py --doi 10.3390/ijerph23121476
    python retrieve_bibliography.py --limit 10             # first N articles (testing)
    python retrieve_bibliography.py --db validate.db --force   # refetch even if done
"""
import argparse
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
import crossref_api as cr

MAILTO_DEFAULT = "berryfeels@gmail.com"


def fetch_bibliography(session, mailto, doi):
    """Return (refs, crossref_item) for one article DOI.

    refs: [{ref_index, ref_doi, ref_title, ref_authors, ref_year}, ...] with
    ref_index = 1-based position in the deposited reference list.
    """
    msg = cr.get(session, {
        "filter": f"doi:{doi}",
        "rows": 1,
        "mailto": mailto,
    })
    items = msg.get("items", [])
    if not items:
        return [], None
    item = items[0]
    refs = []
    for i, ref in enumerate(item.get("reference", []) or [], 1):
        raw_authors = ref.get("author") or []
        if isinstance(raw_authors, str):
            authors = raw_authors
        else:
            authors = "; ".join(
                f"{a.get('family', '')}, {a.get('given', '')}".strip(" ,")
                for a in raw_authors if isinstance(a, dict)
            )
        refs.append({
            "ref_index": i,
            "ref_doi": (ref.get("DOI") or "").lower(),
            "ref_title": ref.get("article-title") or ref.get("unstructured") or "",
            "ref_authors": authors,
            "ref_year": str(ref.get("year") or "")[:4],
        })
    return refs, item


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=db.DEFAULT_DB, help=f"SQLite DB (default {db.DEFAULT_DB})")
    ap.add_argument("--doi", default="", help="retrieve only this article's bibliography")
    ap.add_argument("--limit", type=int, default=0, help="only the first N articles (0 = all)")
    ap.add_argument("--mailto", default=MAILTO_DEFAULT)
    ap.add_argument("--force", action="store_true", help="refetch even if marked done")
    args = ap.parse_args()

    db.init_db(args.db)
    con = db.connect(args.db)
    session = requests.Session()
    session.headers["User-Agent"] = f"mdpi-biblio-retrieve/1.0 (mailto:{args.mailto})"

    if args.doi:
        rows = [(args.doi.lower(), "")]
    else:
        q = "SELECT doi, mdpi_url FROM articles ORDER BY created_at"
        if args.limit:
            q += f" LIMIT {args.limit}"
        rows = con.execute(q).fetchall()

    n_articles = n_refs = n_dois = 0
    for doi, _url in rows:
        key = f"bibliography:{doi}"
        if not args.force and db.get_scan_state(con, key) == "done":
            print(f"skip {doi} (done)", file=sys.stderr)
            continue
        try:
            refs, item = fetch_bibliography(session, args.mailto, doi)
        except Exception as e:
            print(f"ERROR {doi}: {e}", file=sys.stderr)
            continue
        db.upsert_bibliography(con, doi, refs)
        if item:
            db.upsert_article(
                con, doi,
                title=(item.get("title") or [""])[0],
                authors=db.format_authors(item.get("author")),
                pub_year=(item.get("issued", {}).get("date-parts") or [[None]])[0][0] or "",
                language=item.get("language") or "",
            )
        db.set_scan_state(con, key, "done")
        with_doi = sum(1 for r in refs if r["ref_doi"])
        n_articles += 1
        n_refs += len(refs)
        n_dois += with_doi
        print(f"{doi}: {len(refs)} refs, {with_doi} with DOI", file=sys.stderr)

    total = con.execute("SELECT COUNT(*) c FROM bibliography").fetchone()["c"]
    con.close()
    print(f"done: {n_articles} articles fetched this run, {n_refs} refs ({n_dois} with DOI); "
          f"bibliography table now holds {total} rows", file=sys.stderr)


if __name__ == "__main__":
    main()
