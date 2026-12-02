# MDPI_ValidateArticle

Repository for the MDPI article validation project.

## Overview

This project contains tools and scripts for validating MDPI - IJERPH (international journal environmental research and public health) articles against retraction of papers in their bibliography (to avoid post-publishing false citations). Whether an article is itself retracted is out of scope.

## Structure

### Frontend
One Streamlit page (`frontend.py`, reads `ijerph_full_check.db` by default; `--db` / `VALIDATE_DB` to override):
- Board 1 — a native `st.dataframe` (sortable, multi-row selectable, usable for graphs/filters), one row per (article, retracted reference), exactly 6 columns: Title (clickable link to https://doi.org/<article DOI>, title shown as link text), Authors, Year, Retracted citation (clickable link to https://doi.org/<ref DOI>), Retraction date, Reason (Retraction Watch CSV). No labels, no other columns. Requires a recent Streamlit (tested on 1.68 — `python3 -m pip install -U streamlit`), because `LinkColumn(display_text=...)` needs >= 1.31.

### Pipeline
Crossref is the main data source; the Retraction Watch CSV (Crossref mirror on GitLab: https://gitlab.com/crossref/retraction-watch-data) provides the retraction reason.

- `full_journal_check.py` — bulk check of ALL IJERPH articles (~66,906): pulls the global retracted-DOI set from Crossref (`update-type:retraction`) and the journal records incl. reference lists, intersects them locally (no per-reference API calls). Retracted articles are subtracted in memory (never stored); each remaining article is stored with flattened fields (title, authors, year) and only its retracted-reference hits (ref DOI/title, retraction date, RW reason) go to `retracted_refs` in `ijerph_full_check.db`. Resumable via `scan_state`; `--apply-reasons-only` backfills reasons from the RW CSV without rescanning.
- `export_slim.py` — exports `ijerph_slim.db`, the GitHub-sized result DB containing exactly what Board 1 shows (see below) — no raw JSON, no staging tables.
- `retrieve_bibliography.py` / `check_bibliography.py` — per-article pipeline (default DB `ijerph_full_check.db`, `--doi` for a single article): fetch the article metadata + reference list from Crossref, cross-check each ref DOI for retractions, write the hits to `retracted_refs`.
- `crossref_api.py` — shared Crossref HTTP helper (`get`, `parts_to_date`) used by the scripts above.
- `db.py` — SQLite schema + helpers. The `retractions` table is kept only as the retracted-DOI lookup for the bibliography cross-check.

### Database (SQLite)
- `ijerph_slim.db` (in this repo): the shareable result — `articles(doi, title, authors, pub_year)` and `retracted_refs(article_doi, ref_index, ref_doi, ref_title, retraction_date, reason)`. Nothing else is stored.
- `ijerph_full_check.db` (local, gitignored): the working DB — all non-retracted IJERPH articles (flattened fields), retracted-ref hits, staging bibliographies, retracted-DOI lookup. The dashboard and the pipeline default to it.

## Sources (both used and not)
### CROSSREF
What it is: the agency that registers DOIs. Publishers deposit the metadata of their articles there (MDPI says it does so within about 24 hours of publication).
What it provides: title, authors, journal, volume, pages, dates, license, link to the PDF, number of citations received and, when the publisher deposits them, the reference list (open by default since March 2022). Retraction status is also available in the Retraction Watch data downloaded through Crossref, but the MDPI record I opened had no retraction fields, so don't count on it as your only source.
Limits: references are incomplete (in that record only 25 out of 48 had a DOI), and there is no reliable abstract or full text.

### OPENALEX
What it is: an open catalogue of articles, authors, institutions and journals, built from Crossref and other sources.
What it provides: disambiguated author IDs, affiliations, references and citations received, open access status, abstracts, topics, and the is_retracted field (the one RefChecker uses).
Limits: author disambiguation is automatic and makes mistakes; the retraction flag depends on upstream data.

### ORCID
What it is: a persistent identifier for researchers (a scientific "tax code") with a registry where each person manages their own profile.
What it provides: it links the different spellings of a name, affiliations and works to one person, if the researcher has declared them.
Limits: not everyone has an ORCID, profiles are filled in by the authors themselves, and bibliography entries don't contain it.

### OPENCITATION
What it is: an open infrastructure that publishes citation links (who cites whom) as indexes that can be queried via API or downloaded.
What it provides: "citing work → cited work" pairs, with dates; it serves both "what does this article cite" and "who cites this article".
Limits: coverage depends on the references deposited; links require known identifiers on both sides.

### SEMANTIC SCHOLAR
What it is: the academic graph of the Allen Institute for AI.
What it provides: articles, authors, citations (with the context and intent of the citation), short summaries, title search, and recommendations of similar works based on embeddings.
Limits: coverage is stronger in computer science and biomedicine; with an API key requests are much faster (RefChecker's documentation mentions 1-2 seconds versus 5-10 per reference).

### UNPAYWALL
What it is: a service that, given a DOI, finds the legal open access copies.
What it provides: whether the article is open access, of what type (gold, green, etc.), and the best URL, including the PDF. RefChecker uses it precisely to download the text.
Limits: it gives you the link, not the text; the copy may be a preprint or an accepted manuscript, and links can break.

### PUBMED and PMC
PubMed indexes abstracts and metadata for biomedicine (with the PMID identifier).
PMC (PubMed Central) is the free archive of the full text of many biomedical articles, partly also in XML.
Limits: only what journals have deposited; the license varies by article. I haven't verified whether MDPI/IJERPH is in PMC and in what form. Europe PMC is a related service with its own API.

#### Which service for which question
- Does the DOI exist and are the metadata correct? ------------------ Crossref
- Is the article retracted?						   ------------------ OpenAlex (and retraction data via Crossref)                     
- Who is that author really?					   ------------------ OpenAlex (author ID), ORCID as a bonus                            
- Who cites this work, or what does it cite?       ------------------ OpenCitations, OpenAlex, Semantic Scholar
- Is the title similar to another work?			   ------------------ Semantic Scholar (and string comparison)
- Where is the full text?					       ------------------ Unpaywall, PMC  

## Deployment
Code and the slim result DB (`ijerph_slim.db`) live in this GitHub repo.
The dashboard runs locally: `streamlit run frontend.py` (uses the local, gitignored `ijerph_full_check.db`).
