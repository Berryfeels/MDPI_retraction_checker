# MDPI_ValidateArticle

Repository for the MDPI article validation project.

## Overview

This project contains tools and scripts for validating MDPI - IJERPH (international journal environmental research and public health) articles against: 
- Own retraction
- retraction of papers in the bibliography (to avoid post-publishing false citations).

## Structure

### Frontend
One pager with Streamlit Dashboard .
Frontend dashboard shows two tables:
- The frontend page shows 2 boards with lists of publications and their datas.
- Datas shown for each publication, on a row, are in the order: label, title, author/s, date of pubblication, DOI, link to article's page


- The first board hosts only publications labeled as orange or red.
- The second board hosts all publications. 
- The colored labels indicate the level of legitimacy of the article and its citations as tested by the verification pipeline: the article itself has been retracted (red), a citation from the bibliography has been retracted (orange label), nothing retracted (green). In the boards they are shown as colored dots. 
- Clicking with the mouse on a publication with yellow or red label opens a dropdown menu with the info about retraction provided by Retraction Watch as date of retraction, reason, journal ecc.. 


### Database (SQLite):
- every article is inside the database with following metadatas:
Label, Title, Author/s, Bibliograhy (all infos), its own DOI and the link to the article page on MDPI website and also a field that fills when articles of the bibliography are listed as retracted.
When an article of the bibliography is found as retracted, the metadatas about retraction published on https://gitlab.com/crossref/retraction-watch-data/-/blob/main/retraction_watch.csv, at the repo page https://gitlab.com/crossref/retraction-watch-data, are copied in our database, connected to the article they are refered by in the bibliography.
These data are necessery because, as explained at point 1 of Frontend paragraph, it should be possible to click on the article with a retracted paper in its bibliography (Table 1) to reveal the retraction infos. 

### Engine: Verification Pipeline (refresh every 24h)
*All MDPI articles are on Crossref
Engine uses Crossref as main source of datas.
Retraction Watch CSV on GitLabis used for retracted MDPI articles.


- Check on retraction of MDPI articles
- check on retraction of articles in the bibliography of MDPI articles

#### Retraction of MDPI articles
Rest API Crossref:
- Query Crossref with 'update-type:retraction' and using saved 'from-index-date' (last check time and date) to define the chronological boundary.
- update-type: retraction returns the retraction notice record, not the original paper. Inside the JSON response, look at the update-to array to find the DOI of the original retracted article.
- If a retraction involve an article of MVPI, a call to Retraction Watch CSV on GitLab is done to fetch all the infos. 
- The infos are copied in our database. 
If article is not present in the Retraction Watch database, it gets signaled with a message in the table ("Not retrievable. Missing info on Retraction Watch CSV").

#### Retraction of articles in the bibliography of a MDPI article
MDPI XML → full bibliography with DOIs → Crossref update-type:retraction for detection → Retraction Watch CSV → retraction details for the dashboard dropdown.
Note: if an article of the bibliography is not found, try searching by title and author. If ambiguation is present or article has not been found flag it as a note related to the MDPI article.


Wonder: add notification system each time a new retraction is found?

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
completo su GitHub.
Database in SQLite-> Github repo
Dashboard->Github pages
Refresh verification -> Github Actions