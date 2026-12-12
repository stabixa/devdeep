---
name: devdeep
description: Deep research for software and technology topics. Runs free local and keyless research engines in parallel over trust-ranked developer sources worldwide (official docs, standards bodies, engineering blogs and developer communities across Europe, Asia, Africa, Oceania, Latin America, the Middle East and North America), verifies live versions, end-of-life dates and CVEs, recalls related earlier reports, and renders a responsive HTML report. Use when the user says "devdeep" or "deep research", asks to go deeper on a technical question, to compare, benchmark or choose between tools, frameworks, libraries, APIs, runtimes or services, to audit versions, security advisories or end-of-life status, or to find what changed recently in a technology.
license: MIT
compatibility: Python 3.10+ (standard library only) and network access. Optional backends are auto-detected and reported when absent - a SearXNG instance, a self-hosted Firecrawl, and the gh, last30days, agent-reach and argo-search CLIs.
metadata:
  version: "3.0"
---

# devdeep

devdeep is a meta-research skill: one engine run combines every free research backend on the machine
into a single evidence dossier, and you, the model running this session, read that evidence and write
the report. The engine makes no model calls, so the skill works the same with any model or agent.

Paths below are relative to this skill's directory. Run the scripts from there, or prefix the paths
with its location. Set `PYTHONUTF8=1` on Windows.

## Rules

1. **Free only.** Every backend is local, self-hosted or keyless. The engine strips paid and model
   credentials from each subprocess; keep any extra lookups you add to free tools too.
2. **Evidence-backed.** Every number, version, date, EOL status and CVE in the report comes verbatim
   from the dossier or from a page you read this session, with its URL.
3. **Fresh.** State today's date, prefer the newest source for anything version-sensitive, and flag
   EOL cycles and sources older than 90 days.
4. **Worldwide.** Weigh sources by trust tier, then by fit: tier 1 (official docs, standards,
   national security agencies) over tier 2 (engineering blogs, respected editorial) over tier 3
   (community). Cite at least three regions when the dossier offers them.
5. **One language out.** Write the report in the user's language. Translate titles and quotes from
   sources in other languages (the dossier labels them `ja`, `zh`, `ru`, ...) and keep the original
   link.

## Steps

### 1. Scope the run

Turn the request into engine flags:

| Flag | Value |
|---|---|
| `--topic` | The technical question as a short search phrase, without words like "deep research". |
| `--packages` | `ecosystem:name` pairs to version-check and scan for CVEs. Ecosystems: `npm`, `pypi`, `cargo`, `go`, `gem`, `pub`, `packagist`, `hex`, `nuget`, `maven`. |
| `--repos` | `owner/repo` GitHub targets, when known. |
| `--products` | `endoflife.date` slugs, e.g. `nodejs,python,postgresql,kubernetes`. |
| `--depth` | `quick` (about 90 s), `standard` (default, 2-3 min) or `deep` (about 4 min, most sources). |
| `--model` | The name of the model you are, so the report records who wrote it. |
| `--packs` | Leave unset; the engine classifies the topic into source packs. Set it only to override a wrong classification (names are the `packs` keys in `scripts/sources.json`). |

Done when every package, repo and product the question names has a flag value.

### 2. Run the engine

```
python scripts/devdeep_engine.py --topic "<topic>" --packages "<eco:pkg,...>" --repos "<owner/repo,...>" --products "<slug,...>" --depth standard --model "<model name>"
```

Add `--open` to open the baseline report in a browser, `--out-dir` to change the library folder
(default `~/Documents/DeepResearch`, or `DEVDEEP_SAVE_DIR`).

Done when the command exits 0 and prints the telemetry tree, which names the baseline HTML report
and the raw dossier (`<slug>-<date>-raw.md`). The structured JSON (`<slug>-<date>.json`) and the
library `index.html` are written to the same folder.
A header of `🟡 ... degraded engine(s)` is still a finished run; note each `⚠️ Degraded:` line for the
brief. See [references/engines.md](references/engines.md) when a backend you need is degraded.

### 3. Read all the evidence

Read the raw dossier from top to bottom. Its sections are: versions, EOL and advisories (with EPSS
exploit probability and CISA KEV flags); GitHub telemetry, peer tools and OpenSSF Scorecards;
community threads; web sources; full-page extracts; papers; **trusted worldwide sources**;
**regional developer communities**; **related reports in the local library**; telemetry tree.

Open every report listed under "Related Reports in the Local Library" and carry forward what still
holds; where this run contradicts an earlier report, the new report says so and links it.

Done when you have read every section and opened every related report.

### 4. Close the gaps

For each claim the report needs that the dossier does not support, read a primary source with a free
tool you have: a documentation-lookup tool for current API signatures, a page reader or browser for a
tier 1 page, a transcript tool for a talk. Prefer registry sites (`scripts/sources.json`) over
unranked ones.

Done when every claim you plan to make has a source URL from the dossier or from a page read in this
step, and each counter-argument and failure mode you found is kept for the report.

### 5. Write and render the report

Write a synthesis spec as JSON and render it:

```
python scripts/render_report.py --spec "<spec.json>" --raw "<run.json>" --out "<library>/<slug>-<date>.html" --update-index
```

The spec fields are in [references/report-spec.md](references/report-spec.md). The report must hold:
a TL;DR (3-6 bullets), a plain-language summary and verdict, the full detail (findings,
update-sensitive status, similar tools compared, counter-arguments and risks, reference sites), and
the page title set to the topic. The renderer adds the worldwide-source table, related reports,
telemetry and a closing TL;DR from the raw JSON.

Done when the renderer prints the output path and the HTML opens with every section present.

### 6. Brief the user

Reply with, in order: the verdict and update-sensitive status (versions, release dates, EOL alerts,
CVEs); the core findings with inline URLs and the strongest counter-arguments; a comparison table of
at most 8 rows; links to the HTML report, the library `index.html` and the raw dossier; the telemetry
tree verbatim, degraded lines included.

## Tuning

- **What you work on.** `python scripts/build_profile.py` scans your local agent chat history and
  writes a private focus profile; topics that name no technology then fall back to your usual source
  packs and communities. Details: [references/sources.md](references/sources.md).
- **Which sites count as trusted.** The registry is `scripts/sources.json`; adding sites, regions and
  packs is described in [references/sources.md](references/sources.md).
- **Checking the sources.** `python scripts/verify_sources.py` probes every registry site and every
  keyless feed one by one and prints a table.
