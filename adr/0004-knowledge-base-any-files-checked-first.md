# ADR-0004: The knowledge base takes any files: check, decide, start, review

- **Status:** Accepted
- **Date:** 2026-11-03, updated 2026-12-23
- **Deciders:** project owner
- **Was:** 0005, 0018, 0047, and decision 1 of 0046 (880 hand-picked website pages, dropped)

## Context

Cutting documents into fixed pieces breaks tables and mixes products, which gives wrong answers. Sources can disagree or be out
of date. The owner wants to load a new website crawl or a folder without a developer. The fear to design for: a file wrongly
refused, wrongly read or wrongly cleaned.

## Decision

1. **Cut by structure:** one section is the unit, up to about 180 words, and carries its path (Document › Product › Section).
   Table rows are written with their headers.
2. **`/kb` takes files, a folder or a ZIP**, in four steps:

   | Step | What happens |
   |---|---|
   | Check | Every file is read, cleaned and cut on trial. Nothing is added |
   | Decide | Questions and suggestions with reasons. Nothing is chosen in advance |
   | Start | Embedded in the background; goes on after a restart |
   | Review | What failed or looks unusual. Nothing is used in answers until "Put live" |

3. **Cleaning may only remove what stays somewhere else** (menus, repeats) or is unreadable. Lines with a figure, table rows and
   full sentences are never removed as repeats. Every removed line can be seen; the uploaded file is kept.
4. **No kind of page is refused.** Articles, forms and offers only weigh less in search.
5. **Which source wins is decided in code,** from document tags (product, variant, dates, authority). Expired documents are
   dropped. The LLM never chooses between two figures. Stale data is fixed at its source.
6. **Ready-made vectors** are accepted after five samples match our own model, so a GPU machine can do the slow part.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Our parsers + standard library** | Nothing new to approve; 3,742 files checked in minutes on a CPU | Scanned pages need another tool |
| Fixed-size pieces | Trivial | Breaks tables; loses the product |
| Docling, Unstructured | Better on complex PDFs | Several models and packages; seconds per page |
| An LLM cleans each page | Reads anything | It can change a figure; cost; not repeatable |
| A person or script picks pages | Small set | Someone's guess decides what callers can ask |

## Consequences

- **Harder:** loading every page means about seven times more passages than the picked set.
- **Revisit when:** scanned documents matter (OCR), or `/kb` needs more than one worker.
