# Report spec

The JSON you pass to `scripts/render_report.py --spec`. Every field is optional except `title`; a
section appears only when its field has content. Fields ending in `_html` and every `html` value take
inline HTML (`<strong>`, `<code>`, `<a href>`); all other strings are plain text and are escaped.

## Fields

| Field | Shape | Renders as |
|---|---|---|
| `title` | string | Page title and `<h1>`: the research topic. |
| `short_title` | string | Sticky header label on small screens. |
| `deck` | string | One-line standfirst under the title. |
| `meta` | `[{label, value}]` | Fact strip under the title. Include `{"label": "Date", "value": "<YYYY-MM-DD>"}`. |
| `tldr` | `[html string]`, 3-6 items | TL;DR at the top and the recap at the bottom. |
| `verdict_heading` | string | Summary heading. |
| `verdict_html` | html | The verdict paragraph. |
| `summary_html` | html (`<p>`, `<ul>`) | Plain-language summary of the whole report, under the verdict. |
| `deltas_heading`, `deltas` | string, `[{tag, html}]` | Key-point cards; `tag` is a 1-2 word label. |
| `charts_heading`, `charts_intro`, `charts` | strings, `[{label, caption, rows, max?, ref_value?, ref_label?}]` | Bar charts. Each row is `{label, value, display?, note?, family?}`; `family` is `primary`, `secondary`, `tertiary` or `muted`. |
| `legend` | `[{label, family}]` | Chart legend. |
| `flow_heading`, `flow_intro`, `flow_stages`, `flow_note` | strings, `[{step?, title, lines: [html]}]` | Numbered how-it-works steps. |
| `matrix_heading`, `matrix_intro`, `matrix_columns`, `matrix_filters`, `matrix_rows` | strings, `[string]`, `[{id, label}]`, `[{tags: [filter id], cells: [{html}], search?}]` | Filterable, searchable comparison table. Make the first filter `{"id": "all", "label": "All"}` and tag every row `all`. |
| `stack_heading`, `stack_intro`, `stack_columns`, `stack_rows` | strings, `[string]`, `[[html, ...]]` | Plain table of tools and versions. |
| `drawers_heading`, `drawers_intro`, `drawers` | strings, `[{title, html, open?}]` | Expandable sections: counter-arguments, risks, evidence, reference sites. |
| `summary_nav`, `charts_nav`, `flow_nav`, `matrix_nav`, `stack_nav`, `drawers_nav` | string | Contents labels. |
| `model` | string | Name of the model that wrote the report. Defaults to the run's `--model`. |

## Filled from the raw JSON

With `--raw <run.json>` (comma-separate several runs) the renderer adds these itself; set a field in
the spec only to override it, and set it to `[]` to hide the section.

| Field | Source |
|---|---|
| `trusted_sources` | `[{site, region, tier, lang, title, url, date}]` from the worldwide sweep and regional feeds. |
| `related_reports` | `[{title, date, path, shared}]`: earlier library reports on overlapping topics. |
| `telemetry_trees` | The run's telemetry tree, shown under "Sources and method". |

## Layout guarantees

TL;DR, then summary, then numbered detail sections, then sources and method, then the TL;DR recap.
The page uses system fonts and inline CSS, works offline and without JavaScript, has no horizontal
scrolling from 320 px phones (tables become labeled cards) to wide desktops (sticky side contents),
follows light and dark themes, and prints to PDF.

## Minimal example

```json
{
  "title": "Postgres job queues: pgmq vs River vs Graphile Worker",
  "deck": "Which Postgres-backed queue to pick for a small team in 2026.",
  "meta": [{"label": "Date", "value": "2026-12-12"}, {"label": "Depth", "value": "standard"}],
  "tldr": ["Pick <strong>River</strong> for Go services.", "pgmq fits SQL-only stacks.", "All three need Postgres 14+."],
  "verdict_html": "River is the safest default for Go teams; the other two win on narrower ground.",
  "summary_html": "<p>All three store jobs in ordinary tables, so backups and transactions cover them.</p>",
  "matrix_columns": ["Tool", "Latest", "Language", "Best for"],
  "matrix_filters": [{"id": "all", "label": "All"}, {"id": "go", "label": "Go"}],
  "matrix_rows": [{"tags": ["all", "go"], "cells": [{"html": "River"}, {"html": "<code>0.26.0</code>"}, {"html": "Go"}, {"html": "Go services"}]}],
  "drawers": [{"title": "Counter-arguments", "html": "<ul><li>Table bloat under high churn.</li></ul>", "open": true}]
}
```
