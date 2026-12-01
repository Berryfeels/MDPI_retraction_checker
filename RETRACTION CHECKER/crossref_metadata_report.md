# Crossref article metadata: complete field list and consistency flags

Generated: 2026-12-01
Project: MDPI retraction checker (IJERPH, ISSN 1660-4601 / 1661-7827)

## Sources analyzed

1. **Full Crossref API records** — 34 random IJERPH DOIs fetched live from
   `https://api.crossref.org/works/{doi}` without `select=`, i.e. the *complete* schema
   the API can return for a work (107 nested key paths, 41 top-level fields).
2. **Stored cache `ijerph_cache.db` → `meta_cache`** — snapshot of 66906 articles
   (fields limited by the `select=` used in `scan_journal.py`:
   `DOI,title,author,issued,published,container-title,volume,issue,page,article-number,type,ISSN,URL`).
3. **`validate.db` → `meta_cache`** — 730 records, of which 695 were fetched by
   `check_retraction.py` with a 4-field `select=` (`DOI,title,container-title,issued`)
   and 35 with the full 12-field set.

A field is flagged **INCONSISTENT** when it is not present in *all* articles.
(The `ijerph_cache.db` scan was still running while this report was generated; counts refer
to the snapshot above.)

## 1. All possible metadata fields of a Crossref work (top level)

Consistency measured over the 34 full API records.

| Field | Type | Present | Consistent? |
|---|---|---|---|
| DOI, URL, prefix, member, source, type, language, publisher, score, update-policy, abstract | str | 34/34 | yes |
| title, subtitle, original-title, short-title, container-title, short-container-title | list[str] | 34/34 | yes |
| author | list[obj] (see nested table) | 34/34 | yes |
| issued, published, published-online, created, deposited, indexed | date obj (`date-parts`, `date-time`, `timestamp`) | 34/34 | yes |
| volume, issue, page | str | 34/34 | yes |
| ISSN, issn-type, alternative-id | list | 34/34 | yes |
| reference | list[obj] | 34/34 | yes |
| reference-count, references-count, is-referenced-by-count | int | 34/34 | yes |
| license, link | list[obj] | 34/34 | yes |
| journal-issue, content-domain, resource, relation | obj | 34/34 | yes (relation empty on normal articles) |
| **funder** (+ name, DOI, id.*, award*, doi-asserted-by) | list[obj] | 7/34 | **NO — only funded papers (~21%)** |

Retraction-related fields `update-to`, `updated-by`, `relation.is-update-to` are **absent
from all normal articles by design** — they appear only on retraction notices and retracted
papers (this is what `check_retraction.py` queries with `update-type:retraction`).
`article-number`, `published-print`, `assertion`, `event`, `archive`, `ISBN`,
`clinical-trial-number` did not occur in any sampled IJERPH record.

## 2. Fields flagged INCONSISTENT in the full API records (not in all articles)

| Path | Present (of 34) | Note |
|---|---|---|
| funder, funder.name, funder.award, funder.award-info, funder.award-info.award-number | 7/34 | only funded papers |
| funder.DOI, funder.doi-asserted-by, funder.id, funder.id.id, funder.id.id-type, funder.id.asserted-by | 6/34 | only funded papers with funder DOI |
| author.ORCID, author.authenticated-orcid | 12/34 | only authors with ORCID (~35%) |
| reference.unstructured | 33/34 | one reference lacked it |
| author.name | 0/34 (rare in stored cache too) | corporate authors only |
| author.suffix | 0/34 (rare in stored cache too) | name suffixes |

## 3. Fields flagged INCONSISTENT in the stored cache (ijerph_cache.db, 66906 articles)

| Path | Count | % | Missing |
|---|---|---|---|
| `author.ORCID` | 56845 | 85.0% | 10061 |
| `author.affiliation.name` | 66871 | 99.9% | 35 |
| `author.authenticated-orcid` | 56845 | 85.0% | 10061 |
| `author.family` | 66889 | 100.0% | 17 |
| `author.given` | 66886 | 100.0% | 20 |
| `author.name` | 365 | 0.5% | 66541 |
| `author.suffix` | 199 | 0.3% | 66707 |
| `article-number` | 0 | 0% | all — in `select=` but never returned by MDPI; the article number is in `page` |

All other stored fields are present in **100%** of the 66906 cached articles:
DOI, ISSN, URL, author, author.affiliation, author.role.*, author.sequence,
container-title, issue, issued.date-parts, page, published.date-parts, title, type, volume.

## 4. Note on validate.db

`validate.db` meta_cache mixes two `select=` sets: 695 records with only
`DOI, title, container-title, issued` (from the `enrich()` call in `check_retraction.py`)
and 35 with the full 12-field journal-scan set. Inside that DB only the 4 fields are 100%
present; the others look "inconsistent" purely because of the partial select, not because
Crossref omits them.

## 5. Full nested key-path table (all 107 paths, all three sources)

| Path | Type | API (of 34) | ijerph_cache (of 66906) | validate.db (of 730) | Consistent in API? |
|---|---|---|---|---|---|
| `DOI` | str | 34 | 66906 | 730 | yes |
| `ISSN` | list | 34 | 66906 | 35 | yes |
| `URL` | str | 34 | 66906 | 35 | yes |
| `abstract` | str | 34 | 0 | 0 | yes |
| `alternative-id` | list | 34 | 0 | 0 | yes |
| `author` | list | 34 | 66906 | 35 | yes |
| `author.ORCID` | str | 12 | 56845 | 33 | **NO (missing 22)** |
| `author.affiliation` | list | 34 | 66906 | 35 | yes |
| `author.affiliation.name` | str | 34 | 66871 | 35 | yes |
| `author.authenticated-orcid` | bool | 12 | 56845 | 33 | **NO (missing 22)** |
| `author.family` | str | 34 | 66889 | 35 | yes |
| `author.given` | str | 34 | 66886 | 35 | yes |
| `author.name` | - | 0 | 365 | 0 | **NO (missing 34)** |
| `author.role` | list | 34 | 66906 | 35 | yes |
| `author.role.role` | str | 34 | 66906 | 35 | yes |
| `author.role.vocabulary` | str | 34 | 66906 | 35 | yes |
| `author.sequence` | str | 34 | 66906 | 35 | yes |
| `author.suffix` | - | 0 | 199 | 1 | **NO (missing 34)** |
| `container-title` | list | 34 | 66906 | 730 | yes |
| `content-domain` | dict | 34 | 0 | 0 | yes |
| `content-domain.crossmark-restriction` | bool | 34 | 0 | 0 | yes |
| `content-domain.domain` | list | 34 | 0 | 0 | yes |
| `created` | dict | 34 | 0 | 0 | yes |
| `created.date-parts` | list | 34 | 0 | 0 | yes |
| `created.date-time` | str | 34 | 0 | 0 | yes |
| `created.timestamp` | int | 34 | 0 | 0 | yes |
| `deposited` | dict | 34 | 0 | 0 | yes |
| `deposited.date-parts` | list | 34 | 0 | 0 | yes |
| `deposited.date-time` | str | 34 | 0 | 0 | yes |
| `deposited.timestamp` | int | 34 | 0 | 0 | yes |
| `funder` | list | 7 | 0 | 0 | **NO (missing 27)** |
| `funder.DOI` | str | 6 | 0 | 0 | **NO (missing 28)** |
| `funder.award` | list | 7 | 0 | 0 | **NO (missing 27)** |
| `funder.award-info` | list | 7 | 0 | 0 | **NO (missing 27)** |
| `funder.award-info.award-number` | list | 7 | 0 | 0 | **NO (missing 27)** |
| `funder.doi-asserted-by` | str | 6 | 0 | 0 | **NO (missing 28)** |
| `funder.id` | list | 6 | 0 | 0 | **NO (missing 28)** |
| `funder.id.asserted-by` | str | 6 | 0 | 0 | **NO (missing 28)** |
| `funder.id.id` | str | 6 | 0 | 0 | **NO (missing 28)** |
| `funder.id.id-type` | str | 6 | 0 | 0 | **NO (missing 28)** |
| `funder.name` | str | 7 | 0 | 0 | **NO (missing 27)** |
| `indexed` | dict | 34 | 0 | 0 | yes |
| `indexed.date-parts` | list | 34 | 0 | 0 | yes |
| `indexed.date-time` | str | 34 | 0 | 0 | yes |
| `indexed.timestamp` | int | 34 | 0 | 0 | yes |
| `indexed.version` | str | 34 | 0 | 0 | yes |
| `is-referenced-by-count` | int | 34 | 0 | 0 | yes |
| `issn-type` | list | 34 | 0 | 0 | yes |
| `issn-type.type` | str | 34 | 0 | 0 | yes |
| `issn-type.value` | str | 34 | 0 | 0 | yes |
| `issue` | str | 34 | 66906 | 35 | yes |
| `issued` | dict | 34 | 66906 | 730 | yes |
| `issued.date-parts` | list | 34 | 66906 | 730 | yes |
| `journal-issue` | dict | 34 | 0 | 0 | yes |
| `journal-issue.issue` | str | 34 | 0 | 0 | yes |
| `journal-issue.published-online` | dict | 34 | 0 | 0 | yes |
| `journal-issue.published-online.date-parts` | list | 34 | 0 | 0 | yes |
| `language` | str | 34 | 0 | 0 | yes |
| `license` | list | 34 | 0 | 0 | yes |
| `license.URL` | str | 34 | 0 | 0 | yes |
| `license.content-version` | str | 34 | 0 | 0 | yes |
| `license.delay-in-days` | int | 34 | 0 | 0 | yes |
| `license.start` | dict | 34 | 0 | 0 | yes |
| `license.start.date-parts` | list | 34 | 0 | 0 | yes |
| `license.start.date-time` | str | 34 | 0 | 0 | yes |
| `license.start.timestamp` | int | 34 | 0 | 0 | yes |
| `link` | list | 34 | 0 | 0 | yes |
| `link.URL` | str | 34 | 0 | 0 | yes |
| `link.content-type` | str | 34 | 0 | 0 | yes |
| `link.content-version` | str | 34 | 0 | 0 | yes |
| `link.intended-application` | str | 34 | 0 | 0 | yes |
| `member` | str | 34 | 0 | 0 | yes |
| `original-title` | list | 34 | 0 | 0 | yes |
| `page` | str | 34 | 66906 | 35 | yes |
| `prefix` | str | 34 | 0 | 0 | yes |
| `published` | dict | 34 | 66906 | 35 | yes |
| `published-online` | dict | 34 | 0 | 0 | yes |
| `published-online.date-parts` | list | 34 | 0 | 0 | yes |
| `published.date-parts` | list | 34 | 66906 | 35 | yes |
| `publisher` | str | 34 | 0 | 0 | yes |
| `reference` | list | 34 | 0 | 0 | yes |
| `reference-count` | int | 34 | 0 | 0 | yes |
| `reference.DOI` | str | 34 | 0 | 0 | yes |
| `reference.article-title` | str | 34 | 0 | 0 | yes |
| `reference.author` | str | 34 | 0 | 0 | yes |
| `reference.doi-asserted-by` | str | 34 | 0 | 0 | yes |
| `reference.first-page` | str | 34 | 0 | 0 | yes |
| `reference.journal-title` | str | 34 | 0 | 0 | yes |
| `reference.key` | str | 34 | 0 | 0 | yes |
| `reference.unstructured` | str | 33 | 0 | 0 | **NO (missing 1)** |
| `reference.volume` | str | 34 | 0 | 0 | yes |
| `reference.year` | str | 34 | 0 | 0 | yes |
| `references-count` | int | 34 | 0 | 0 | yes |
| `relation` | dict | 34 | 0 | 0 | yes |
| `resource` | dict | 34 | 0 | 0 | yes |
| `resource.primary` | dict | 34 | 0 | 0 | yes |
| `resource.primary.URL` | str | 34 | 0 | 0 | yes |
| `score` | int | 34 | 0 | 0 | yes |
| `short-container-title` | list | 34 | 0 | 0 | yes |
| `short-title` | list | 34 | 0 | 0 | yes |
| `source` | str | 34 | 0 | 0 | yes |
| `subject` | list | 34 | 0 | 0 | yes |
| `subtitle` | list | 34 | 0 | 0 | yes |
| `title` | list | 34 | 66906 | 730 | yes |
| `type` | str | 34 | 66906 | 35 | yes |
| `update-policy` | str | 34 | 0 | 0 | yes |
| `volume` | str | 34 | 66906 | 35 | yes |

## 6. Implications for statistics / graphics

- Treat `funder.*`, `author.ORCID`, `author.authenticated-orcid`, `author.name`,
  `author.suffix`, `reference.unstructured` as **optional**: count presence/absence as its
  own statistic instead of assuming the field exists.
- Never assume `article-number` for MDPI — read the article number from `page`.
- Core fields (DOI, title, author, container-title, issued, published, volume, issue, page,
  type, ISSN, URL) are safe to use in 100% of articles.
- `update-to` / `updated-by` exist only on retraction records — keep the retraction logic
  separate from the article-metadata logic.

## Reproduction

Scripts (kept in the session scratchpad): `analyze_meta.py`, `full_analysis.py`,
`stored_analysis.py`, `make_report.py`, `refresh_report.py`; raw data: `full40.json`,
`metadata_report.csv`, `stored_report.csv`, `api_full_table.txt`. The API part fetches full
records with curl; the stored-cache part reads `meta_cache.raw_json` from both SQLite DBs
and counts key-path presence per article.
