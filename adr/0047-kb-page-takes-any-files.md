# ADR-0047: The KB page takes any files: check, decide, start, review

- **Status:** Accepted
- **Date:** 2026-12-23
- **Deciders:** project owner
- **Replaces:** decision 1 of ADR 0046 (the website loader and its picked pages). Decision 2 (Postgres + pgvector) stays.

## Context

- The website came in through a script with page rules written by us: 880 of 3,742 pages. The owner wants to choose, on the page,
  and to load the next crawl, a ZIP or a folder without a developer.
- The fear to design for: a file wrongly refused, wrongly read or wrongly cleaned.
- The office laptop and UAT have no GPU. Embedding thousands of pages there takes hours, next to live calls.

## Decision

**1. One way in, in four steps.** `/kb` takes files, a folder or a ZIP (PDF, Word, PowerPoint, Excel, CSV, HTML, text, Markdown,
JSON, vectors). Everything a person must decide comes before the start, never in the middle:

| Step | What happens |
|---|---|
| Check | Archives opened, every file read, cleaned and cut on trial. Nothing is added |
| Decide | Questions to answer, suggestions with reasons, files by kind and folder, passages and time. Nothing is chosen in advance |
| Start | Documents are added and embedded in the background; useful kinds first; goes on after a restart |
| Review | What failed or looks unusual. Optional: nothing is used for answers until "Put live" |

**2. Cleaning may only remove what stays somewhere else.** A line leaves a passage when it is a menu line on many files of one site
(it stays in one "home" file), a block said twice in the same section, or unreadable. Lines with a figure, table rows and full
sentences are never removed as repeats. Every removed line can be seen with its reason, and "keep the text exactly as it is" is
one click. The uploaded file is always kept.

**3. No kind of page is refused.** Articles, forms and offers get a lower weight in search (`content/knowledge.json`) instead.

**4. Ready-made vectors** are used only when they were made by our model: five samples are embedded and compared. "Export vectors"
gives a file that loads on another computer, so a GPU can do the work for a machine without one.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Our parsers plus the standard library (chosen)** | Nothing new for the bank to approve; 3,742 files checked in minutes on a CPU | Scans need another tool |
| Docling / Unstructured | Better at complex PDF layouts | Several more models and packages; seconds per page on a CPU |
| An LLM cleans each page | Reads anything | It can change a figure; cost per page; not repeatable |
| Smaller (int8) embedding model | Faster on a CPU | Reports on quality differ; needs a download and a test of its own |

## Consequences

- **Easier:** any crawl or folder is loaded, inspected and switched off by kind on the page.
- **Harder / costs:** all pages means seven times more passages than the picked set. Search quality on it is in the tracker.
- **Revisit when:** scanned documents matter (OCR), or `/kb` needs more than one worker.

## Links

ADR 0003, 0018, 0046; `brain/app/services/kbupload.py`, `kbclean.py`, `kbview.py`, `worker.py`; `brain/app/api/kb.py`; `ui/components/kb/`.
