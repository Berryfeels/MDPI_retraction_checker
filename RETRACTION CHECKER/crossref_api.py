#!/usr/bin/env python3
"""
Shared Crossref REST API helpers, used by retrieve_bibliography.py,
check_bibliography.py and full_journal_check.py.
"""
import time
from datetime import date

import requests

API = "https://api.crossref.org/works"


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
