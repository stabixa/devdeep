#!/usr/bin/env python3
"""
devdeep Visual Report Renderer — Zero-Dependency Responsive HTML & Local Library Builder.

Turns either:
  1. Raw devdeep_engine.py JSON (`--raw <data.json>`)
  2. Agent-synthesized report spec (`--spec <spec.json>`, optionally merged with `--raw <a.json,b.json>`)
into a single self-contained, offline-ready, fully responsive HTML report (320px mobile -> 4K desktop + print PDF)
and updates the local zero-server library browser (`index.html`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def esc(v: Any) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def fmt_num(n: Any) -> str:
    try:
        return f"{int(n):,}"
    except Exception:
        return str(n)


def safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def build_default_spec_from_raw(raw: dict[str, Any]) -> dict[str, Any]:
    """Build a clean, structured report spec automatically from devdeep_engine.py raw JSON."""
    topic = raw.get("topic") or "Software Deep Research"
    date_s = raw.get("date") or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    depth = raw.get("depth") or "standard"
    elapsed = raw.get("elapsed_s") or 0
    freshness = raw.get("freshness") or {}
    pkgs = raw.get("packages") or []
    eols = raw.get("eol") or []
    eol_alerts = raw.get("eol_alerts") or []
    advs = raw.get("advisories") or []
    gh_repos = (raw.get("github") or {}).get("similar_tools") or (raw.get("github") or {}).get("repos") or []
    comm = raw.get("community") or {}
    web_items = raw.get("web") or []
    fc_pages = raw.get("firecrawl_pages") or []
    arxiv = raw.get("arxiv") or []
    engines = raw.get("engines") or {}

    ok_engines = sum(1 for v in engines.values() if isinstance(v, dict) and v.get("ok"))
    total_engines = max(1, len(engines))

    # Executive summary text
    verdict_parts = [
        f"Automated <strong>devdeep</strong> multi-engine sweep completed in <code>{elapsed}s</code> at <strong>$0.00</strong> ({ok_engines}/{total_engines} free local &amp; keyless engines returned live evidence)."
    ]
    if pkgs:
        latest_txt = ", ".join(f"<code>{esc(p['name'])}@{esc(p['latest_version'])}</code>" for p in pkgs[:5])
        verdict_parts.append(f"Live registry probes confirmed: {latest_txt}.")
    if advs:
        verdict_parts.append(f"<strong>Security alert:</strong> OSV.dev flagged <strong>{len(advs)} active advisories</strong> on checked versions.")
    elif pkgs:
        verdict_parts.append("<strong>Security (OSV.dev):</strong> 0 active advisories on checked latest versions.")
    if eol_alerts:
        verdict_parts.append(f"<strong>Lifecycle warning:</strong> EOL detected on {', '.join(esc(a) for a in eol_alerts[:3])}.")

    # Highlights / deltas
    deltas: list[dict[str, str]] = []
    for p in pkgs[:6]:
        dl = p.get("monthly_downloads") or p.get("recent_downloads") or ""
        dl_note = f" ({fmt_num(dl)}/mo)" if isinstance(dl, int) and dl > 0 else ""
        deltas.append({
            "tag": f"{p.get('ecosystem', 'pkg')} latest",
            "html": f"<strong><code>{esc(p['name'])}@{esc(p['latest_version'])}</code></strong> published {esc(p.get('release_date') or 'n/a')}{dl_note} — license <code>{esc(p.get('license') or '-')}</code>. <a href=\"{esc(p.get('url', ''))}\" target=\"_blank\" rel=\"noopener\">Registry</a>",
        })
    for e in eols[:4]:
        cyc_bits = []
        for c in (e.get("cycles") or [])[:4]:
            st = (c.get("status") or "").upper()
            lts = " LTS" if c.get("lts") else ""
            cyc_bits.append(f"<code>{esc(c['cycle'])}{lts}</code> ({esc(c['latest'])}, EOL {esc(c['eol'])} [{st}])")
        deltas.append({
            "tag": f"EOL: {e['product']}",
            "html": " · ".join(cyc_bits) + f" — <a href=\"{esc(e.get('url', ''))}\" target=\"_blank\" rel=\"noopener\">endoflife.date</a>",
        })
    for a in advs[:5]:
        deltas.append({
            "tag": f"CVE: {a['id']}",
            "html": f"<strong>{esc(a['package'])}@{esc(a['version_checked'])}</strong> — {esc(a.get('summary') or '')} (<a href=\"{esc(a.get('url', ''))}\" target=\"_blank\" rel=\"noopener\">OSV</a>)",
        })

    # Interactive Charts: (1) GitHub Similar Tools Stars, (2) Source Freshness & Engine Yield
    charts: list[dict[str, Any]] = []
    if gh_repos:
        max_stars = max((int(r.get("stars") or 0) for r in gh_repos[:8]), default=1) or 1
        charts.append({
            "id": "gh_stars",
            "label": "GitHub Peers (Stars)",
            "unit": "★",
            "max": max_stars,
            "caption": "<strong>Ecosystem traction:</strong> Live star counts across primary and peer repositories discovered via authenticated <code>gh api</code>.",
            "rows": [
                {
                    "label": r["repo"],
                    "family": "primary" if idx == 0 else "secondary",
                    "value": int(r.get("stars") or 0),
                    "display": f"{int(r.get('stars') or 0):,}★",
                    "note": r.get("latest_release") or r.get("pushed_at") or "",
                }
                for idx, r in enumerate(gh_repos[:8])
            ],
        })

    if freshness.get("total_dated"):
        tot = max(1, int(freshness["total_dated"]))
        w7 = int(freshness.get("within_7d") or 0)
        w30 = int(freshness.get("within_30d") or 0)
        w90 = int(freshness.get("within_90d") or 0)
        older = int(freshness.get("older_90d") or 0)
        charts.append({
            "id": "freshness",
            "label": "Evidence Freshness",
            "unit": "items",
            "max": tot,
            "caption": f"<strong>Recency distribution ({tot} dated items):</strong> {w30} items within last 30 days ({w7} within 7 days); {older} items older than 90 days.",
            "rows": [
                {"label": "Last 7 days", "family": "primary", "value": w7, "display": f"{w7} ({round(100*w7/tot)}%)"},
                {"label": "Last 30 days (cumulative)", "family": "secondary", "value": w30, "display": f"{w30} ({round(100*w30/tot)}%)"},
                {"label": "Last 90 days (cumulative)", "family": "tertiary", "value": w90, "display": f"{w90} ({round(100*w90/tot)}%)"},
                {"label": "Older than 90 days", "family": "muted", "value": older, "display": f"{older} ({round(100*older/tot)}%)"},
            ],
        })

    eng_rows = []
    for ename, info in engines.items():
        if not isinstance(info, dict):
            continue
        cnt = int(info.get("count") or info.get("packages") or (1 if info.get("ok") else 0))
        eng_rows.append({
            "label": ename,
            "family": "primary" if info.get("ok") else "danger",
            "value": max(0, cnt),
            "display": f"{cnt} ({info.get('elapsed_s', 0)}s)" if info.get("ok") else f"0 (err)",
        })
    if eng_rows:
        eng_rows.sort(key=lambda r: r["value"], reverse=True)
        charts.append({
            "id": "engine_yield",
            "label": "Engine Yield & Timing",
            "unit": "hits",
            "max": max((r["value"] for r in eng_rows), default=1) or 1,
            "caption": f"<strong>Parallel $0 engine health:</strong> {ok_engines}/{total_engines} backends returned results in {elapsed}s total wall-clock time.",
            "rows": eng_rows,
        })

    # Matrix: Similar Tools / GitHub Peers
    matrix_columns = ["Repository", "Stars / Issues", "Latest Release", "License", "Updated", "Summary & Docs"]
    matrix_filters = [
        {"id": "all", "label": f"All ({len(gh_repos)})"},
        {"id": "recent", "label": "Pushed 30d"},
        {"id": "released", "label": "Has Release"},
        {"id": "permissive", "label": "MIT / Apache-2.0"},
    ]
    cutoff_30_str = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).strftime("%Y-%m-%d")
    matrix_rows = []
    for r in gh_repos:
        tags = ["all"]
        if (r.get("pushed_at") or "") >= cutoff_30_str:
            tags.append("recent")
        if r.get("latest_release"):
            tags.append("released")
        if (r.get("license") or "").upper() in ("MIT", "APACHE-2.0", "BSD-3-CLAUSE", "ISC"):
            tags.append("permissive")
        rel_txt = f"{r['latest_release']} ({r['latest_release_date']})" if r.get("latest_release") else "—"
        hp = r.get("homepage") or r.get("url") or ""
        matrix_rows.append({
            "tags": tags,
            "search": f"{r['repo']} {r.get('license','')} {r.get('language','')} {r.get('description','')} {' '.join(r.get('topics',[]))}".lower(),
            "cells": [
                {"html": f"<a href=\"{esc(r['url'])}\" target=\"_blank\" rel=\"noopener\"><strong><code>{esc(r['repo'])}</code></strong></a><span class=\"sub-note\">{esc(r.get('language') or '-')}</span>"},
                {"html": f"<strong>{fmt_num(r.get('stars', 0))}★</strong><span class=\"sub-note\">{fmt_num(r.get('open_issues', 0))} open issues</span>"},
                {"html": f"<span class=\"badge b-neutral\">{esc(rel_txt)}</span>"},
                {"html": f"<span class=\"badge {'b-ok' if 'permissive' in tags else 'b-neutral'}\">{esc(r.get('license') or '-')}</span>"},
                {"html": f"<code>{esc(r.get('pushed_at') or '-')}</code>"},
                {"html": f"{esc(r.get('description') or '-')}" + (f" · <a href=\"{esc(hp)}\" target=\"_blank\" rel=\"noopener\">Docs</a>" if hp and hp != r.get("url") else "")},
            ],
        })

    # Community + Web + Firecrawl Drawers
    drawers: list[dict[str, Any]] = []
    comm_items_html: list[str] = []
    for q in (comm.get("quotes") or [])[:6]:
        comm_items_html.append(f"<li>{esc(q.lstrip('- '))}</li>")
    for it in (comm.get("hn") or [])[:8]:
        comm_items_html.append(
            f"<li><span class=\"badge b-neutral\">HN · {it.get('points',0)} pts</span> "
            f"<a href=\"{esc(it['url'])}\" target=\"_blank\" rel=\"noopener\"><strong>{esc(it['title'])}</strong></a> "
            f"<span class=\"muted\">({esc(it.get('date',''))}, {it.get('comments',0)} cmts)</span></li>"
        )
    for it in (comm.get("lobsters") or [])[:5]:
        comm_items_html.append(
            f"<li><span class=\"badge b-neutral\">Lobste.rs · {it.get('score',0)}</span> "
            f"<a href=\"{esc(it['url'])}\" target=\"_blank\" rel=\"noopener\"><strong>{esc(it['title'])}</strong></a> "
            f"<span class=\"muted\">({esc(it.get('date',''))})</span></li>"
        )
    for it in (comm.get("stackoverflow") or [])[:5]:
        comm_items_html.append(
            f"<li><span class=\"badge b-neutral\">SO · {it.get('score',0)}</span> "
            f"<a href=\"{esc(it['url'])}\" target=\"_blank\" rel=\"noopener\"><strong>{esc(it['title'])}</strong></a> "
            f"<span class=\"muted\">({it.get('answers',0)} ans, {esc(it.get('date',''))})</span></li>"
        )
    for it in (comm.get("reddit") or [])[:5]:
        comm_items_html.append(
            f"<li><span class=\"badge b-neutral\">Reddit</span> "
            f"<a href=\"{esc(it['url'])}\" target=\"_blank\" rel=\"noopener\"><strong>{esc(it['title'])}</strong></a> "
            f"<span class=\"muted\">({esc(it.get('date',''))})</span></li>"
        )
    if comm_items_html:
        drawers.append({
            "title": f"Community Engineering Signal ({len(comm_items_html)} highlights across HN, Reddit, SO, Lobste.rs)",
            "open": True,
            "html": f"<ul class=\"clean-list\">{''.join(comm_items_html)}</ul>",
        })

    if web_items or arxiv:
        web_li = []
        for it in web_items[:14]:
            d = f" ({esc(it['date'])})" if it.get("date") else ""
            web_li.append(
                f"<li><span class=\"badge b-neutral\">{esc(it['source'])}</span> "
                f"<a href=\"{esc(it['url'])}\" target=\"_blank\" rel=\"noopener\"><strong>{esc(it['title'])}</strong></a>"
                f"<span class=\"muted\">{d}</span><br><span class=\"sub-note\">{esc(it.get('snippet',''))}</span></li>"
            )
        for it in arxiv[:5]:
            web_li.append(
                f"<li><span class=\"badge b-primary\">arXiv</span> "
                f"<a href=\"{esc(it['url'])}\" target=\"_blank\" rel=\"noopener\"><strong>{esc(it['title'])}</strong></a> "
                f"<span class=\"muted\">({esc(it.get('date',''))})</span><br><span class=\"sub-note\">{esc(it.get('summary',''))}</span></li>"
            )
        drawers.append({
            "title": f"Open Web & arXiv Sources ({len(web_li)} deduplicated links)",
            "open": False,
            "html": f"<ul class=\"clean-list\">{''.join(web_li)}</ul>",
        })

    if fc_pages:
        fc_blocks = []
        for p in fc_pages:
            fc_blocks.append(
                f"<div class=\"excerpt-block\">"
                f"<p><strong><a href=\"{esc(p['url'])}\" target=\"_blank\" rel=\"noopener\">{esc(p.get('title') or p.get('domain'))}</a></strong> "
                f"<span class=\"badge b-neutral\">{esc(p.get('backend','local'))} · {fmt_num(p.get('chars',0))} chars</span></p>"
                f"<pre class=\"excerpt\">{esc((p.get('excerpt') or '')[:950])}</pre>"
                f"</div>"
            )
        drawers.append({
            "title": f"Full-Page Local Firecrawl Extractions ({len(fc_pages)} JS-rendered pages, $0)",
            "open": False,
            "html": "".join(fc_blocks),
        })

    tldr: list[str] = [
        f"{ok_engines} of {total_engines} free engines returned evidence in {elapsed}s at $0.00."
    ]
    if pkgs:
        tldr.append("Latest verified: " + ", ".join(f"<code>{esc(p['name'])}@{esc(p['latest_version'])}</code>" for p in pkgs[:4]) + ".")
    if pkgs:
        tldr.append(f"<strong>{len(advs)}</strong> active OSV advisories on checked versions.")
    if eol_alerts:
        tldr.append("End-of-life warning: " + ", ".join(esc(a) for a in eol_alerts[:3]) + ".")
    if gh_repos:
        top = gh_repos[0]
        tldr.append(f"Most-starred related repo: <code>{esc(top['repo'])}</code> ({fmt_num(top.get('stars', 0))}★).")
    if freshness.get("total_dated"):
        tldr.append(f"{freshness.get('within_30d', 0)} of {freshness.get('total_dated', 0)} dated sources are from the last 30 days.")
    if raw.get("degraded"):
        n_deg = len(raw['degraded'])
        tldr.append(f"{n_deg} engine{'s' if n_deg != 1 else ''} degraded this run; see Sources and method.")

    return {
        "tldr": tldr,
        "model": raw.get("synthesis_model") or "",
        "title": f"{topic} — devdeep Research Report",
        "short_title": topic[:36],
        "deck": f"Live multi-engine software engineering sweep gathered on {date_s} across free local and keyless sources worldwide ($0.00).",
        "meta": [
            {"label": "Date", "value": date_s},
            {"label": "Depth", "value": depth},
            {"label": "Cost", "value": "$0.00 (local + keyless)"},
            {"label": "Engines", "value": f"{ok_engines}/{total_engines} active"},
            {"label": "OSV CVEs", "value": f"{len(advs)} active"},
            {"label": "Freshness", "value": f"{freshness.get('within_30d', 0)}/{freshness.get('total_dated', 0)} in 30d"},
        ],
        "verdict_heading": "Executive Summary & Update-Sensitive Telemetry",
        "verdict_html": " ".join(verdict_parts),
        "deltas_heading": "Verified Package Versions, Lifecycle (EOL) & Advisories",
        "deltas": deltas,
        "charts_heading": "Live Quantitative Telemetry",
        "charts_intro": "Switch slices below to inspect ecosystem stars, evidence recency, and parallel engine yield.",
        "charts": charts,
        "legend": [
            {"label": "Primary / Active", "family": "primary"},
            {"label": "Peer / Secondary", "family": "secondary"},
            {"label": "90-Day Band", "family": "tertiary"},
            {"label": "Older / Baseline", "family": "muted"},
        ],
        "flow_heading": "",
        "flow_stages": [],
        "matrix_heading": "Discovered Repositories & Similar Tools",
        "matrix_intro": "Filter or search discovered GitHub tools, licenses, and release cadence.",
        "matrix_columns": matrix_columns,
        "matrix_filters": matrix_filters,
        "matrix_rows": matrix_rows,
        "drawers_heading": "Corroborated Community & Primary Evidence",
        "drawers_intro": "Expand drawers below for community threads, deduplicated open-web sources, and JS-rendered page excerpts.",
        "drawers": drawers,
        "telemetry_trees": [
            {"label": f"devdeep Run Telemetry ({elapsed}s, $0.00)", "tree": raw.get("telemetry_tree") or ""}
        ] if raw.get("telemetry_tree") else [],
        "raw_links": [
            {"label": "Raw Markdown Dossier", "path": (raw.get("paths") or {}).get("raw_md", "")},
            {"label": "Structured JSON", "path": (raw.get("paths") or {}).get("json", "")},
        ],
    }


REGION_NAMES = {"global": "Global", "na": "North America", "eu": "Europe", "asia": "Asia", "africa": "Africa",
                "oceania": "Oceania", "latam": "Latin America", "mena": "Middle East"}
TIER_NAMES = {1: "Primary", 2: "Engineering", 3: "Community"}


def attach_raw_sections(spec: dict[str, Any], raw_objs: list[dict[str, Any]]) -> dict[str, Any]:
    """Copy the engine's worldwide-source and related-report evidence into the spec unless the spec sets them."""
    if "trusted_sources" not in spec:
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in raw_objs:
            for it in (raw.get("trusted") or {}).get("items") or []:
                rows.append({"site": it.get("site", ""), "region": it.get("region", ""), "tier": it.get("tier", 2),
                             "lang": it.get("lang", "en"), "title": it.get("title", ""), "url": it.get("url", ""), "date": it.get("date", "")})
            for it in (raw.get("feeds") or {}).get("items") or []:
                rows.append({"site": it.get("source", ""), "region": it.get("region", ""), "tier": 3,
                             "lang": it.get("lang", "en"), "title": it.get("title", ""), "url": it.get("url", ""), "date": it.get("date", "")})
        spec["trusted_sources"] = [r for r in rows if r["url"] and not (r["url"] in seen or seen.add(r["url"]))]
    if "related_reports" not in spec:
        rel: list[dict[str, Any]] = []
        for raw in raw_objs:
            rel.extend(r for r in raw.get("related_reports") or [] if r.get("path") not in {x.get("path") for x in rel})
        spec["related_reports"] = rel
    return spec


_TAG_RE = re.compile(r"<[^>]+>")


def strip_tags(h: Any) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", str(h or "")))).strip()


def first_sentence(text: str, limit: int = 190) -> str:
    m = re.match(r"(.+?[.!?])(?:\s|$)", text)
    s = m.group(1) if m else text
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return s


def derive_tldr(spec: dict[str, Any]) -> list[str]:
    """TL;DR bullets (HTML). Uses spec['tldr'] when the agent wrote one, else derives from verdict + deltas."""
    given = spec.get("tldr")
    if isinstance(given, str) and given.strip():
        return [given]
    if isinstance(given, list) and given:
        return [str(x) for x in given if str(x).strip()]
    items: list[str] = []
    verdict = strip_tags(spec.get("verdict_html"))
    if verdict:
        items.append(esc(first_sentence(verdict, 230)))
    for d in (spec.get("deltas") or [])[:5]:
        body = first_sentence(strip_tags(d.get("html")))
        if body:
            items.append(f"<strong>{esc(d.get('tag') or '')}:</strong> {esc(body)}")
    return items


REPORT_CSS = r"""
:root{
  --bg:#f6f5f2;--surface:#ffffff;--surface-2:#efede8;--ink:#1b1a18;--ink-2:#45423d;--ink-3:#6b675f;--line:#e2dfd8;
  --accent:#0f766e;--accent-ink:#0b5f58;--accent-soft:#e2f1ee;--accent-line:#b7dcd5;
  --fam-primary:#0f766e;--fam-secondary:#3a6db3;--fam-tertiary:#b4761c;--fam-muted:#a39e96;--fam-danger:#c2410c;
  --ok-bg:#e4f3e8;--ok-ink:#1d6a39;--warn-bg:#fcefd9;--warn-ink:#87490a;--danger-bg:#fce6e0;--danger-ink:#9c2810;--neutral-bg:#eeece7;--neutral-ink:#45423d;
  --radius:14px;--radius-sm:10px;--shadow:0 1px 2px rgba(27,26,24,.04),0 6px 20px rgba(27,26,24,.05);
  --sans:"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,BlinkMacSystemFont,"Inter","Roboto","Helvetica Neue",Arial,sans-serif;
  --display:"Segoe UI Variable Display","Segoe UI",system-ui,-apple-system,BlinkMacSystemFont,"Inter","Roboto","Helvetica Neue",Arial,sans-serif;
  --mono:ui-monospace,"Cascadia Code","JetBrains Mono",SFMono-Regular,Menlo,Consolas,monospace;
  --bar-h:56px;color-scheme:light;
}
[data-theme="dark"]{
  --bg:#111413;--surface:#181c1b;--surface-2:#202524;--ink:#ecebe7;--ink-2:#c6c3bc;--ink-3:#9b978f;--line:#2b302f;
  --accent:#4fd1c0;--accent-ink:#7ee6d8;--accent-soft:#14302c;--accent-line:#22524b;
  --fam-primary:#2cc5b2;--fam-secondary:#7ba7e6;--fam-tertiary:#e0a948;--fam-muted:#5f5c57;--fam-danger:#f08a5d;
  --ok-bg:#16301f;--ok-ink:#93dcae;--warn-bg:#36280f;--warn-ink:#f1c27b;--danger-bg:#3a1b13;--danger-ink:#f6a88c;--neutral-bg:#252a29;--neutral-ink:#c6c3bc;
  --shadow:0 1px 2px rgba(0,0,0,.3),0 6px 20px rgba(0,0,0,.25);color-scheme:dark;
}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;text-size-adjust:100%;scroll-behavior:smooth;scroll-padding-top:calc(var(--bar-h) + 20px)}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}*{transition:none!important}}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.65 var(--sans);overflow-wrap:break-word;overflow-x:clip;-webkit-font-smoothing:antialiased}
@media (min-width:900px){body{font-size:17px}}
img,svg{max-width:100%;height:auto}
a{color:var(--accent-ink);text-decoration-thickness:1px;text-underline-offset:2px}
a:hover{text-decoration-thickness:2px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
code{font-family:var(--mono);font-size:.86em;background:var(--surface-2);padding:.1em .35em;border-radius:5px;overflow-wrap:anywhere;word-break:break-word}
strong{font-weight:650}
p{margin:0 0 1em}
ul,ol{padding-left:1.25em;margin:0 0 1em}
li+li{margin-top:.35em}
h1,h2,h3{font-family:var(--display);color:var(--ink);text-wrap:balance;overflow-wrap:anywhere}
.skip{position:absolute;left:-9999px;top:8px;z-index:100;background:var(--surface);padding:8px 14px;border-radius:8px}
.skip:focus{left:12px}

/* Top bar */
.topbar{position:sticky;top:0;z-index:50;height:var(--bar-h);display:flex;align-items:center;gap:10px;
  padding:0 max(16px,env(safe-area-inset-right)) 0 max(16px,env(safe-area-inset-left));
  background:color-mix(in srgb,var(--bg) 86%,transparent);-webkit-backdrop-filter:saturate(1.5) blur(12px);backdrop-filter:saturate(1.5) blur(12px);
  border-bottom:1px solid var(--line)}
.brand{flex:1;min-width:0;display:flex;align-items:center;gap:10px;font-weight:600;font-size:.95rem;color:var(--ink);text-decoration:none}
.brand-mark{flex:none;width:26px;height:26px;border-radius:8px;background:var(--accent);color:var(--bg);display:grid;place-items:center;font:700 .8rem/1 var(--display)}
.brand-text{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.icon-btn{flex:none;display:inline-flex;align-items:center;gap:6px;height:36px;padding:0 12px;border:1px solid var(--line);border-radius:999px;
  background:var(--surface);color:var(--ink-2);font:500 .85rem/1 var(--sans);cursor:pointer;list-style:none}
.icon-btn:hover{border-color:var(--accent-line);color:var(--ink)}
.icon-btn svg{width:16px;height:16px}
.progress{position:absolute;left:0;bottom:-1px;height:2px;width:100%;background:var(--accent);transform-origin:0 50%;transform:scaleX(0)}
.toc-menu{position:relative}
.toc-menu>summary::-webkit-details-marker{display:none}
.toc-menu .panel{position:absolute;right:0;top:calc(100% + 10px);width:min(300px,calc(100vw - 24px));max-height:calc(100vh - var(--bar-h) - 24px);overflow:auto;
  background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:8px}
.toc-menu .panel a{display:block;padding:9px 12px;border-radius:8px;color:var(--ink-2);text-decoration:none;font-size:.92rem}
.toc-menu .panel a:hover,.toc-menu .panel a.active{background:var(--accent-soft);color:var(--accent-ink)}
@media (min-width:1100px){.toc-menu{display:none}}
@media (max-width:420px){.btn-label{display:none}.icon-btn{padding:0 10px}}

/* Shell */
.shell{max-width:1220px;margin:0 auto;padding:0 20px;display:grid;grid-template-columns:minmax(0,1fr);column-gap:56px}
@media (min-width:640px){.shell{padding:0 32px}}
@media (min-width:1100px){.shell{grid-template-columns:200px minmax(0,1fr)}}
.rail{display:none}
@media (min-width:1100px){.rail{display:block;position:sticky;top:calc(var(--bar-h) + 40px);align-self:start;max-height:calc(100vh - var(--bar-h) - 64px);overflow:auto;padding-top:48px}}
.rail p{font:600 .76rem/1 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--ink-3);margin:0 0 12px}
.rail ol{list-style:none;padding:0;margin:0;border-left:1px solid var(--line)}
.rail li{margin:0}
.rail a{display:block;padding:6px 0 6px 14px;margin-left:-1px;border-left:2px solid transparent;color:var(--ink-3);text-decoration:none;font-size:.88rem;line-height:1.35}
.rail a:hover{color:var(--ink)}
.rail a.active{color:var(--accent-ink);border-left-color:var(--accent);font-weight:600}
main{min-width:0;max-width:860px;padding:8px 0 72px}

/* Hero */
.hero{padding:44px 0 4px}
.eyebrow{display:flex;flex-wrap:wrap;gap:6px 14px;font:600 .75rem/1.3 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--accent-ink);margin:0 0 14px}
h1{font-size:clamp(1.8rem,1.15rem + 2.6vw,2.85rem);line-height:1.12;letter-spacing:-.022em;font-weight:700;margin:0 0 16px}
.deck{font-size:clamp(1.05rem,1rem + .3vw,1.2rem);line-height:1.55;color:var(--ink-2);max-width:62ch;margin:0}
.meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,170px),1fr));gap:1px;margin:28px 0 0;padding:0;
  background:var(--line);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden}
.meta div{background:var(--surface);padding:12px 16px;min-width:0}
.meta dt{font:600 .76rem/1.2 var(--sans);letter-spacing:.08em;text-transform:uppercase;color:var(--ink-3);margin:0 0 4px}
.meta dd{margin:0;font-size:.92rem;line-height:1.4;color:var(--ink);overflow-wrap:anywhere}

/* TL;DR */
.tldr{margin:28px 0 0;padding:22px 24px 20px;background:var(--accent-soft);border:1px solid var(--accent-line);border-radius:var(--radius);scroll-margin-top:calc(var(--bar-h) + 20px)}
.tldr-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:0 0 10px}
.tldr h2{font:700 .8rem/1.2 var(--sans);letter-spacing:.1em;text-transform:uppercase;color:var(--accent-ink);margin:0}
.tldr-head span{font-size:.8rem;color:var(--ink-3)}
.tldr ul{margin:0;padding-left:1.15em}
.tldr li{padding-left:.2em}
.tldr li::marker{color:var(--accent)}
.tldr .top-link{display:inline-block;margin-top:14px;font-size:.88rem}

/* Sections */
.part{display:flex;align-items:center;gap:14px;margin:64px 0 0;font:600 .75rem/1 var(--sans);letter-spacing:.1em;text-transform:uppercase;color:var(--ink-3)}
.part::after{content:"";flex:1;height:1px;background:var(--line)}
section.block{padding-top:44px;scroll-margin-top:calc(var(--bar-h) + 12px)}
section.block>h2{font-size:clamp(1.35rem,1.15rem + .8vw,1.7rem);line-height:1.25;letter-spacing:-.012em;margin:0 0 10px;display:flex;align-items:baseline;gap:12px}
.num{flex:none;font:600 .8rem/1 var(--mono);color:var(--accent-ink);background:var(--accent-soft);border-radius:6px;padding:5px 7px;transform:translateY(-3px)}
.intro{color:var(--ink-2);max-width:68ch;margin:0 0 20px}
h3{font-size:1.05rem;line-height:1.35;margin:28px 0 12px}
.prose{max-width:70ch}
.prose p{font-size:1.04em}
.muted{color:var(--ink-3)}
.sub-note{display:block;font-size:.85em;color:var(--ink-3);margin-top:2px}

/* Key points */
.points{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px;list-style:none;padding:0;margin:20px 0 0}
.points li{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-sm);padding:16px 18px;min-width:0;font-size:.95rem;line-height:1.55}
.tag{display:inline-block;font:600 .76rem/1 var(--sans);letter-spacing:.06em;text-transform:uppercase;color:var(--accent-ink);background:var(--accent-soft);border-radius:999px;padding:5px 9px;margin:0 0 8px}

/* Badges */
.badge{display:inline-block;font:600 .78rem/1.3 var(--sans);padding:3px 9px;border-radius:999px;background:var(--neutral-bg);color:var(--neutral-ink);white-space:normal;overflow-wrap:anywhere}
.b-ok{background:var(--ok-bg);color:var(--ok-ink)}.b-warn{background:var(--warn-bg);color:var(--warn-ink)}
.b-danger,.b-bad{background:var(--danger-bg);color:var(--danger-ink)}.b-primary{background:var(--accent-soft);color:var(--accent-ink)}.b-neutral{background:var(--neutral-bg);color:var(--neutral-ink)}

/* Charts */
.legend{display:flex;flex-wrap:wrap;gap:8px 18px;margin:0 0 14px;font-size:.85rem;color:var(--ink-2)}
.legend span{display:inline-flex;align-items:center;gap:7px}
.swatch{width:12px;height:12px;border-radius:4px;flex:none}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:14px}
.chart{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:18px 20px;min-width:0;margin:0}
.chart.wide{grid-column:1/-1}
.chart h3{margin:0 0 6px;font-size:1rem}
.bar{margin:14px 0 0}
.bar-top{display:flex;justify-content:space-between;align-items:baseline;gap:12px;font-size:.9rem}
.bar-label{min-width:0;color:var(--ink-2);overflow-wrap:anywhere}
.bar-val{flex:none;font-weight:650;font-variant-numeric:tabular-nums;color:var(--ink);text-align:right;max-width:55%;overflow-wrap:anywhere}
.track{position:relative;height:10px;margin-top:6px;border-radius:999px;background:var(--surface-2)}
.fill{height:100%;border-radius:999px;min-width:4px}
.ref{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--ink-2);border-radius:2px}
.chart figcaption{margin-top:14px;padding-top:12px;border-top:1px solid var(--line);font-size:.86rem;line-height:1.55;color:var(--ink-2)}
.fam-primary{background:var(--fam-primary)}.fam-secondary{background:var(--fam-secondary)}.fam-tertiary{background:var(--fam-tertiary)}
.fam-muted{background:var(--fam-muted)}.fam-danger{background:var(--fam-danger)}

/* Flow */
.flow{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr));gap:12px}
.flow li{margin:0;position:relative;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-sm);padding:16px 16px 14px;min-width:0}
.flow li::before{content:"";position:absolute;left:16px;right:16px;top:0;height:3px;border-radius:0 0 3px 3px;background:var(--accent)}
.flow .step{display:inline-block;font:600 .78rem/1 var(--mono);color:var(--accent-ink);background:var(--accent-soft);border-radius:6px;padding:5px 7px;margin:4px 0 10px}
.flow strong{display:block;font-size:.95rem;line-height:1.35;margin-bottom:6px}
.flow ul{margin:0;padding-left:1.05em;font-size:.88rem;color:var(--ink-2);line-height:1.5}
.note{margin:14px 0 0;padding:12px 16px;border-left:3px solid var(--accent-line);background:var(--surface);border-radius:0 var(--radius-sm) var(--radius-sm) 0;font-size:.92rem;color:var(--ink-2)}

/* Tables */
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;margin:0 0 14px}
.pills{display:flex;flex-wrap:wrap;gap:6px}
.pill{font:500 .85rem/1 var(--sans);padding:8px 13px;border-radius:999px;border:1px solid var(--line);background:var(--surface);color:var(--ink-2);cursor:pointer}
.pill:hover{border-color:var(--accent-line)}
.pill[aria-pressed="true"]{background:var(--ink);border-color:var(--ink);color:var(--bg)}
.search{flex:1 1 200px;max-width:280px;min-width:0;height:38px;padding:0 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font:inherit;font-size:.9rem}
@media (max-width:640px){.search{max-width:none}}
.table-wrap{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden}
table{width:100%;border-collapse:collapse;font-size:.9rem;line-height:1.5}
th{text-align:left;font:600 .76rem/1.3 var(--sans);letter-spacing:.07em;text-transform:uppercase;color:var(--ink-3);background:var(--surface-2);padding:12px 14px;vertical-align:bottom}
td{padding:14px;border-top:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere;min-width:0}
tbody tr:hover td{background:color-mix(in srgb,var(--accent-soft) 45%,transparent)}
.empty{padding:20px;text-align:center;color:var(--ink-3)}
@media (max-width:760px){
  table,thead,tbody,tr,td{display:block;width:100%}
  thead{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
  tr{padding:14px 16px;border-top:1px solid var(--line)}
  tbody tr:first-child{border-top:0}
  tbody tr:hover td{background:none}
  td{border:0;padding:5px 0;display:grid;grid-template-columns:minmax(84px,32%) minmax(0,1fr);gap:12px}
  td::before{content:attr(data-label);font:600 .7rem/1.6 var(--sans);letter-spacing:.06em;text-transform:uppercase;color:var(--ink-3);overflow-wrap:anywhere}
  td:first-child{display:block;font-size:1rem;padding-bottom:8px}
  td:first-child::before{display:none}
}
@media (max-width:380px){td{grid-template-columns:minmax(0,1fr);gap:2px}}
@media (max-width:480px){.tldr{padding:18px 16px 16px}}
@media (max-width:560px){.toc-menu .panel{position:fixed;left:12px;right:12px;top:calc(var(--bar-h) + 8px);width:auto}}
.chart figcaption code{font-size:.95em}

/* Drawers */
details.drawer{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-sm);margin:0 0 10px}
details.drawer>summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 18px;font-weight:600;line-height:1.4}
details.drawer>summary::-webkit-details-marker{display:none}
details.drawer>summary::after{content:"";flex:none;width:9px;height:9px;border-right:2px solid var(--ink-3);border-bottom:2px solid var(--ink-3);transform:rotate(45deg) translateY(-3px);transition:transform .2s}
details.drawer[open]>summary::after{transform:rotate(-135deg) translateY(-1px)}
details.drawer[open]>summary{border-bottom:1px solid var(--line)}
.drawer-body{padding:16px 18px 6px;font-size:.95rem;min-width:0}
.clean-list{list-style:none;padding:0}
.clean-list li{padding:8px 0;border-top:1px solid var(--line);margin:0}
.clean-list li:first-child{border-top:0}
.excerpt-block{margin:0 0 14px}
pre{font:.8rem/1.6 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;background:var(--surface-2);border-radius:var(--radius-sm);padding:14px 16px;margin:0 0 12px;max-width:100%}

/* Footer */
.foot{margin:56px 0 0;padding:20px 0 0;border-top:1px solid var(--line);font-size:.85rem;color:var(--ink-3);display:flex;flex-wrap:wrap;gap:6px 18px}
.foot span{overflow-wrap:anywhere;min-width:0}

@media print{
  .topbar,.rail,.controls,.skip,.top-link{display:none!important}
  .shell{display:block;padding:0}
  main{max-width:none;padding:0}
  body{background:#fff;font-size:11pt}
  .chart,.points li,.flow li,details.drawer,.table-wrap,.tldr,.meta div{break-inside:avoid;box-shadow:none}
  a{color:inherit}
  section.block{padding-top:20px}
}
"""

REPORT_JS = r"""
(function(){
  var root=document.documentElement;
  function setTheme(t){root.dataset.theme=t;try{localStorage.setItem('devdeep-theme',t)}catch(e){}
    var l=document.getElementById('themeLabel');if(l)l.textContent=t==='dark'?'Light':'Dark';}
  setTheme(root.dataset.theme||'light');
  var tb=document.getElementById('themeToggle');
  if(tb)tb.addEventListener('click',function(){setTheme(root.dataset.theme==='dark'?'light':'dark')});

  // Matrix filters + search (rows are server-rendered; JS only hides/shows)
  var body=document.getElementById('matrixBody');
  if(body){
    var rows=[].slice.call(body.querySelectorAll('tr')),active='all',q='';
    var empty=document.getElementById('matrixEmpty'),search=document.getElementById('matrixSearch');
    function apply(){var shown=0;rows.forEach(function(r){
      var tags=(r.dataset.tags||'').split(' '),ok=(active==='all'||tags.indexOf(active)>-1)&&(!q||(r.dataset.search||'').indexOf(q)>-1);
      r.hidden=!ok;if(ok)shown++;});if(empty)empty.hidden=shown>0;}
    [].forEach.call(document.querySelectorAll('#matrixFilters .pill'),function(b,_,all){
      b.addEventListener('click',function(){active=b.dataset.filter;[].forEach.call(document.querySelectorAll('#matrixFilters .pill'),function(x){x.setAttribute('aria-pressed',String(x===b))});apply();});});
    if(search)search.addEventListener('input',function(){q=search.value.trim().toLowerCase();apply();});
  }

  // Contents menu: close after choosing a section
  var menu=document.getElementById('tocMenu');
  if(menu)[].forEach.call(menu.querySelectorAll('a'),function(a){a.addEventListener('click',function(){menu.open=false})});
  document.addEventListener('click',function(e){if(menu&&menu.open&&!menu.contains(e.target))menu.open=false;});
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&menu&&menu.open){menu.open=false;menu.querySelector('summary').focus();}});

  // Scroll spy + reading progress
  var links=[].slice.call(document.querySelectorAll('.rail a,#tocMenu .panel a'));
  var ids=links.map(function(a){return a.getAttribute('href').slice(1)}).filter(function(v,i,s){return s.indexOf(v)===i});
  var secs=ids.map(function(id){return document.getElementById(id)}).filter(Boolean);
  var bar=document.getElementById('progress');
  function onScroll(){
    var y=window.scrollY,h=document.documentElement.scrollHeight-window.innerHeight;
    if(bar)bar.style.transform='scaleX('+(h>0?Math.min(1,y/h):0)+')';
    var cur=secs.length?secs[0].id:'';var line=y+window.innerHeight*0.3;
    secs.forEach(function(s){if(s.getBoundingClientRect().top+y<=line)cur=s.id});
    if(h>0&&y>=h-2&&secs.length)cur=secs[secs.length-1].id;
    links.forEach(function(a){a.classList.toggle('active',a.getAttribute('href')==='#'+cur)});
  }
  window.addEventListener('scroll',onScroll,{passive:true});window.addEventListener('resize',onScroll);onScroll();

  // Print: open every drawer
  window.addEventListener('beforeprint',function(){[].forEach.call(document.querySelectorAll('details.drawer'),function(d){d.dataset.was=d.open?'1':'0';d.open=true})});
  window.addEventListener('afterprint',function(){[].forEach.call(document.querySelectorAll('details.drawer'),function(d){if(d.dataset.was==='0')d.open=false})});
})();
"""

THEME_BOOT_JS = (
    "(function(){var t;try{t=localStorage.getItem('devdeep-theme')}catch(e){}"
    "if(!t)t=window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';"
    "document.documentElement.dataset.theme=t;})();"
)


def _num(v: Any) -> float:
    try:
        return float(v)
    except Exception:
        return 0.0


def render_html(spec: dict[str, Any]) -> str:
    title = spec.get("title") or "devdeep Research Report"
    short_title = spec.get("short_title") or title[:40]
    deck = spec.get("deck") or ""
    meta = list(spec.get("meta") or [])
    deltas = spec.get("deltas") or []
    charts = spec.get("charts") or []
    legend = spec.get("legend") or []
    flow_stages = spec.get("flow_stages") or []
    matrix_columns = spec.get("matrix_columns") or []
    matrix_filters = spec.get("matrix_filters") or []
    matrix_rows = spec.get("matrix_rows") or []
    drawers = spec.get("drawers") or []
    stack_rows = spec.get("stack_rows") or []
    telemetry_trees = spec.get("telemetry_trees") or []
    raw_links = [r for r in (spec.get("raw_links") or []) if r.get("path")]
    tldr = derive_tldr(spec)
    model = spec.get("model") or ""
    date_s = next((m.get("value") for m in meta if str(m.get("label", "")).lower() == "date"), "") or spec.get("date", "")

    # ---------- Overview ----------
    toc: list[tuple[str, str]] = []
    if tldr:
        toc.append(("tldr", "TL;DR"))
    toc.append(("summary", spec.get("summary_nav") or "Summary"))

    detail: list[tuple[str, str, str]] = []  # (id, nav label, html)

    def sec(sid: str, heading: str, intro: str, inner: str) -> str:
        n = len(detail) + 1
        intro_html = f'<p class="intro">{intro}</p>' if intro else ""
        return (
            f'<section class="block" id="{sid}" aria-labelledby="{sid}-h">'
            f'<h2 id="{sid}-h"><span class="num">{n:02d}</span><span>{esc(heading)}</span></h2>{intro_html}{inner}</section>'
        )

    if charts:
        legend_html = "".join(
            f'<span><i class="swatch fam-{esc(l.get("family", "primary"))}"></i>{esc(l.get("label", ""))}</span>' for l in legend
        )
        cards = []
        for c in charts:
            rows = c.get("rows") or []
            max_v = max([_num(c.get("max"))] + [_num(r.get("value")) for r in rows] + [1.0])
            ref_v = c.get("ref_value")
            ref_html = ""
            bars = []
            for r in rows:
                pct = max(0.0, min(100.0, _num(r.get("value")) / max_v * 100))
                if isinstance(ref_v, (int, float)):
                    rp = max(0.0, min(100.0, ref_v / max_v * 100))
                    ref_html = f'<span class="ref" style="left:calc({rp:.1f}% - 1px)" title="{esc(c.get("ref_label") or "Reference")}"></span>'
                note = f'<span class="sub-note">{esc(r["note"])}</span>' if r.get("note") else ""
                bars.append(
                    f'<div class="bar"><div class="bar-top"><span class="bar-label">{esc(r.get("label", ""))}{note}</span>'
                    f'<span class="bar-val">{esc(r.get("display", r.get("value", "")))}</span></div>'
                    f'<div class="track" role="img" aria-label="{esc(r.get("label", ""))}: {esc(r.get("display", r.get("value", "")))}">'
                    f'<div class="fill fam-{esc(r.get("family") or "primary")}" style="width:{pct:.1f}%"></div>{ref_html}</div></div>'
                )
            wide = " wide" if len(rows) > 5 else ""
            cap = f'<figcaption>{c.get("caption")}</figcaption>' if c.get("caption") else ""
            cards.append(f'<figure class="chart{wide}"><h3>{esc(c.get("label", ""))}</h3>{"".join(bars)}{cap}</figure>')
        inner = (f'<div class="legend">{legend_html}</div>' if legend_html else "") + f'<div class="charts">{"".join(cards)}</div>'
        detail.append(("charts", spec.get("charts_nav") or "Data", sec("charts", spec.get("charts_heading") or "Key numbers", esc(spec.get("charts_intro") or ""), inner)))

    if flow_stages:
        items = []
        for i, st in enumerate(flow_stages):
            lines = "".join(f"<li>{ln}</li>" for ln in (st.get("lines") or []))
            items.append(
                f'<li><span class="step">{esc(st.get("step") or i + 1)}</span><strong>{esc(st.get("title", ""))}</strong>'
                + (f"<ul>{lines}</ul>" if lines else "") + "</li>"
            )
        note = f'<p class="note">{esc(spec.get("flow_note"))}</p>' if spec.get("flow_note") else ""
        detail.append(("flow", spec.get("flow_nav") or "How it works", sec("flow", spec.get("flow_heading") or "How it works", esc(spec.get("flow_intro") or ""), f'<ol class="flow">{"".join(items)}</ol>{note}')))

    if matrix_rows:
        f_btns = "".join(
            f'<button class="pill" type="button" data-filter="{esc(f["id"])}" aria-pressed="{"true" if i == 0 else "false"}">{esc(f["label"])}</button>'
            for i, f in enumerate(matrix_filters)
        )
        controls = (
            f'<div class="controls"><div class="pills" id="matrixFilters" role="group" aria-label="Filter rows">{f_btns}</div>'
            f'<input class="search" id="matrixSearch" type="search" placeholder="Search rows" aria-label="Search rows"></div>'
        )
        th = "".join(f'<th scope="col">{esc(c)}</th>' for c in matrix_columns)
        trs = []
        for r in matrix_rows:
            tds = "".join(
                f'<td data-label="{esc(matrix_columns[i] if i < len(matrix_columns) else "")}">{c.get("html", "")}</td>'
                for i, c in enumerate(r.get("cells") or [])
            )
            search_txt = strip_tags(r.get("search") or " ".join(c.get("html", "") for c in r.get("cells") or [])).lower()
            trs.append(f'<tr data-tags="{esc(" ".join(r.get("tags") or ["all"]))}" data-search="{esc(search_txt)}">{tds}</tr>')
        inner = (
            controls
            + f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody id="matrixBody">{"".join(trs)}</tbody></table>'
            + '<p class="empty" id="matrixEmpty" hidden>No rows match this filter.</p></div>'
        )
        detail.append(("matrix", spec.get("matrix_nav") or "Comparison", sec("matrix", spec.get("matrix_heading") or "Comparison", esc(spec.get("matrix_intro") or ""), inner)))

    if stack_rows:
        cols = spec.get("stack_columns") or ["Component", "Latest verified", "License / status", "Notes"]
        th = "".join(f'<th scope="col">{esc(c)}</th>' for c in cols)
        trs = "".join(
            "<tr>" + "".join(f'<td data-label="{esc(cols[i] if i < len(cols) else "")}">{cell}</td>' for i, cell in enumerate(row)) + "</tr>"
            for row in stack_rows
        )
        detail.append(("stack", spec.get("stack_nav") or "Tools", sec("stack", spec.get("stack_heading") or "Tools and versions", esc(spec.get("stack_intro") or ""), f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>')))

    if drawers:
        d_html = "".join(
            f'<details class="drawer"{" open" if d.get("open") else ""}><summary>{esc(d.get("title", ""))}</summary><div class="drawer-body">{d.get("html", "")}</div></details>'
            for d in drawers
        )
        detail.append(("evidence", spec.get("drawers_nav") or "Evidence & limits", sec("evidence", spec.get("drawers_heading") or "Evidence, limits and risks", esc(spec.get("drawers_intro") or ""), d_html)))

    trusted = [t for t in spec.get("trusted_sources") or [] if t.get("url")]
    if trusted:
        spread: dict[str, int] = {}
        for t in trusted:
            spread[t.get("region", "")] = spread.get(t.get("region", ""), 0) + 1
        spread_txt = ", ".join(f"{REGION_NAMES.get(r, r or 'Unknown')} {n}" for r, n in sorted(spread.items(), key=lambda kv: -kv[1]))
        cols = ["Source", "Region", "Kind", "Page", "Date"]
        th = "".join(f'<th scope="col">{c}</th>' for c in cols)
        trs = []
        for t in trusted:
            lang = f' <span class="badge">{esc(t["lang"])}</span>' if t.get("lang") not in ("", "en", None) else ""
            cells = [esc(t.get("site", "")), esc(REGION_NAMES.get(t.get("region", ""), t.get("region", ""))),
                     esc(TIER_NAMES.get(t.get("tier"), "Community")),
                     f'<a href="{esc(t["url"])}" rel="noopener">{esc(t.get("title") or t["url"])}</a>{lang}', esc(t.get("date") or "—")]
            trs.append("<tr>" + "".join(f'<td data-label="{cols[i]}">{c}</td>' for i, c in enumerate(cells)) + "</tr>")
        intro = (f"{len(trusted)} pages from the trusted-source registry and regional developer communities. "
                 f"By region: {spread_txt}. Titles keep their original language.")
        detail.append(("worldwide", "Worldwide sources", sec("worldwide", spec.get("trusted_heading") or "Trusted sources worldwide", esc(intro),
                       f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>')))

    related = spec.get("related_reports") or []
    if related:
        lis = "".join(
            f'<li><a href="{esc(Path(str(r.get("path", ""))).name)}">{esc(r.get("title", ""))}</a>'
            + "".join(f' <span class="muted">· {esc(bit)}</span>' for bit in (
                r.get("date") or "", f'{round(float(r["score"]) * 100)}% topic overlap' if r.get("score") else "") if bit)
            + "</li>"
            for r in related
        )
        detail.append(("related", "Related reports", sec("related", "Related reports in this library",
                       "Earlier research on overlapping topics, saved next to this report.", f'<ul class="clean-list">{lis}</ul>')))

    if telemetry_trees or raw_links:
        t_html = "".join(
            f'<details class="drawer"><summary>{esc(t.get("label", "Run telemetry"))}</summary><div class="drawer-body"><pre>{esc(t.get("tree", ""))}</pre></div></details>'
            for t in telemetry_trees
        )
        links = "".join(f'<li>{esc(r["label"])}: <code>{esc(r["path"])}</code></li>' for r in raw_links)
        method = (
            "Evidence was gathered by the devdeep engine using only free local and keyless sources "
            "(local SearXNG and Firecrawl in Docker, public registries and APIs). Paid and AI credentials are removed "
            "before every engine runs, so the engine makes no AI calls and costs $0."
            + (f" The analysis and writing were done by <strong>{esc(model)}</strong>, the model selected in the research session." if model
               else " The analysis and writing were done by the AI model selected in the research session.")
        )
        inner = f'<div class="prose"><p>{method}</p></div>' + t_html + (f'<ul class="clean-list">{links}</ul>' if links else "")
        detail.append(("telemetry", "Sources & method", sec("telemetry", "Sources and method", "", inner)))

    for sid, lbl, _ in detail:
        toc.append((sid, lbl))
    if tldr:
        toc.append(("recap", "TL;DR recap"))

    meta_html = "".join(
        f'<div><dt>{esc(m.get("label", ""))}</dt><dd>{esc(m.get("value", ""))}</dd></div>' for m in meta
    )
    tldr_lis = "".join(f"<li>{t}</li>" for t in tldr)
    tldr_top = (
        f'<aside class="tldr" id="tldr" aria-labelledby="tldr-h"><div class="tldr-head"><h2 id="tldr-h">TL;DR</h2>'
        f'<span>{len(tldr)} key points</span></div><ul>{tldr_lis}</ul></aside>'
    ) if tldr else ""
    tldr_end = (
        f'<aside class="tldr" id="recap" aria-labelledby="recap-h"><div class="tldr-head"><h2 id="recap-h">TL;DR recap</h2>'
        f'<span>Too long; didn&rsquo;t read</span></div><ul>{tldr_lis}</ul><a class="top-link" href="#top">Back to top &uarr;</a></aside>'
    ) if tldr else ""

    deltas_html = ""
    if deltas:
        deltas_html = (
            f'<h3>{esc(spec.get("deltas_heading") or "Key points")}</h3><ul class="points">'
            + "".join(f'<li><span class="tag">{esc(d.get("tag", ""))}</span><div>{d.get("html", "")}</div></li>' for d in deltas)
            + "</ul>"
        )
    summary_extra = spec.get("summary_html") or ""
    summary_section = (
        f'<section class="block" id="summary" aria-labelledby="summary-h"><h2 id="summary-h">{esc(spec.get("verdict_heading") or "Summary")}</h2>'
        f'<div class="prose"><p>{spec.get("verdict_html") or ""}</p>{summary_extra}</div>{deltas_html}</section>'
    )

    rail = "".join(f'<li><a href="#{sid}">{esc(lbl)}</a></li>' for sid, lbl in toc)
    menu = "".join(f'<a href="#{sid}">{esc(lbl)}</a>' for sid, lbl in toc)
    eyebrow = "".join(
        f"<span>{esc(x)}</span>" for x in ("Deep research", date_s, "$0 local engines") if x
    )
    foot_bits = [f"<span>Generated by devdeep{(' · ' + esc(date_s)) if date_s else ''}</span>", "<span>Engine cost $0.00</span>"]
    if model:
        foot_bits.append(f"<span>Written by {esc(model)}</span>")

    sun = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
    lines_icon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10"/></svg>'

    return f'''<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<meta name="description" content="{esc(strip_tags(deck)[:300])}">
<title>{esc(title)}</title>
<script>{THEME_BOOT_JS}</script>
<style>{REPORT_CSS}</style>
</head>
<body id="top">
<a class="skip" href="#main">Skip to content</a>
<header class="topbar">
  <a class="brand" href="#top"><span class="brand-mark" aria-hidden="true">dd</span><span class="brand-text">{esc(short_title)}</span></a>
  <details class="toc-menu" id="tocMenu"><summary class="icon-btn" aria-label="Contents">{lines_icon}<span class="btn-label">Contents</span></summary><nav class="panel" aria-label="Contents">{menu}</nav></details>
  <button class="icon-btn" id="themeToggle" type="button" aria-label="Toggle dark mode">{sun}<span class="btn-label" id="themeLabel">Dark</span></button>
  <span class="progress" id="progress" aria-hidden="true"></span>
</header>
<div class="shell">
  <nav class="rail" aria-label="On this page"><p>On this page</p><ol>{rail}</ol></nav>
  <main id="main">
    <header class="hero">
      <p class="eyebrow">{eyebrow}</p>
      <h1>{esc(title)}</h1>
      {f'<p class="deck">{esc(deck)}</p>' if deck else ''}
      {f'<dl class="meta">{meta_html}</dl>' if meta_html else ''}
    </header>
    {tldr_top}
    {summary_section}
    {'<div class="part">Full detail</div>' if detail else ''}
    {"".join(h for _, _, h in detail)}
    {tldr_end}
    <footer class="foot">{"".join(foot_bits)}</footer>
  </main>
</div>
<script>{REPORT_JS}</script>
</body>
</html>
'''


def update_library_index(report_dir: Path) -> Path:
    """Build ~/Documents/DeepResearch/index.html listing every devdeep report."""
    report_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    seen_html: set[str] = set()

    for jf in sorted(report_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            d = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, dict) or not (d.get("topic") or d.get("title")):
            continue
        html_cand = jf.with_suffix(".html")
        raw_cand = jf.with_name(jf.stem + "-raw.md")
        if not raw_cand.exists():
            raw_cand = jf.with_suffix(".md")
        if html_cand.exists():
            seen_html.add(html_cand.name)
        fresh = d.get("freshness") or {}
        adv_cnt = len(d.get("advisories") or [])
        eol_cnt = len(d.get("eol_alerts") or [])
        entries.append({
            "title": d.get("title") or d.get("topic") or jf.stem,
            "date": d.get("date") or (d.get("generated_utc") or "")[:10],
            "depth": d.get("depth") or "standard",
            "html": html_cand.name if html_cand.exists() else "",
            "raw": raw_cand.name if raw_cand.exists() else "",
            "json": jf.name,
            "freshness": f"{fresh.get('within_30d', 0)}/{fresh.get('total_dated', 0)} in 30d" if fresh.get("total_dated") else "—",
            "cves": adv_cnt,
            "eol_alerts": eol_cnt,
        })

    for hf in sorted(report_dir.glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True):
        if hf.name == "index.html" or hf.name in seen_html:
            continue
        mtime = dt.datetime.fromtimestamp(hf.stat().st_mtime).strftime("%Y-%m-%d")
        entries.append({
            "title": hf.stem.replace("-", " ").title(),
            "date": mtime,
            "depth": "visual",
            "html": hf.name,
            "raw": "",
            "json": "",
            "freshness": "—",
            "cves": 0,
            "eol_alerts": 0,
        })

    rows_js = safe_json_for_script(entries)
    index_html = f'''<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>devdeep — Local Deep Research Report Library</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Newsreader:opsz,wght@6..72,500;6..72,600&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  :root {{
    --bg: #faf8f4; --surface: #ffffff; --subtle: #f3efe7; --ink: #16191d; --sec: #454e59; --muted: #65707f;
    --rule: #e2dcd0; --rule-s: #c6bfb1; --accent: #0f5c4e; --ok: #13653f; --ok-bg: #eaf6ef; --danger: #a61e22; --danger-bg: #fdeeee;
    --font-serif: 'Newsreader', Georgia, serif; --font-sans: 'Plus Jakarta Sans', system-ui, sans-serif; --font-mono: 'JetBrains Mono', monospace;
  }}
  [data-theme="dark"] {{
    --bg: #101317; --surface: #171c22; --subtle: #1e242d; --ink: #eceff4; --sec: #b9c2ce; --muted: #8a95a5;
    --rule: #28303b; --rule-s: #3a4554; --accent: #44b89e; --ok: #52c78c; --ok-bg: #12291f; --danger: #f27478; --danger-bg: #2e1719;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--bg); color: var(--ink); font-family: var(--font-sans); line-height: 1.55; font-variant-numeric: tabular-nums; }}
  .wrap {{ max-width: 1020px; margin: 0 auto; padding: clamp(20px, 4vw, 48px) clamp(14px, 3vw, 28px) 72px; }}
  header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 16px; padding-bottom: 18px; border-bottom: 1px solid var(--rule-s); margin-bottom: 22px; }}
  h1 {{ font-family: var(--font-serif); font-size: clamp(1.6rem, 3vw, 2.2rem); margin: 0 0 6px; font-weight: 500; letter-spacing: -0.02em; }}
  .sub {{ margin: 0; color: var(--sec); font-size: 14px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }}
  input {{ flex: 1 1 240px; min-height: 38px; padding: 8px 12px; border-radius: 8px; border: 1px solid var(--rule-s); background: var(--surface); color: var(--ink); font: inherit; font-size: 13.5px; }}
  button {{ min-height: 38px; padding: 8px 14px; border-radius: 8px; border: 1px solid var(--rule-s); background: var(--surface); color: var(--ink); font: inherit; font-size: 12.5px; font-weight: 600; cursor: pointer; }}
  .list {{ display: flex; flex-direction: column; gap: 10px; }}
  .item {{ background: var(--surface); border: 1px solid var(--rule); border-radius: 10px; padding: 15px 18px; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; }}
  .item-main {{ min-width: 0; flex: 1 1 320px; }}
  .item-title {{ font-weight: 600; font-size: 15px; color: var(--ink); text-decoration: none; }}
  .item-title:hover {{ color: var(--accent); }}
  .meta {{ display: flex; flex-wrap: wrap; gap: 8px 14px; margin-top: 6px; font-size: 12px; color: var(--muted); font-family: var(--font-mono); }}
  .badge {{ padding: 2px 7px; border-radius: 5px; font-size: 11px; font-weight: 600; }}
  .b-ok {{ background: var(--ok-bg); color: var(--ok); }}
  .b-danger {{ background: var(--danger-bg); color: var(--danger); }}
  .b-neutral {{ background: var(--subtle); color: var(--sec); }}
  .links {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .lnk {{ padding: 6px 11px; border-radius: 7px; border: 1px solid var(--rule-s); color: var(--ink); text-decoration: none; font-size: 12.5px; font-weight: 600; }}
  .lnk.primary {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
  [data-theme="dark"] .lnk.primary {{ color: #091c18; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>devdeep Research Library</h1>
      <p class="sub">Local $0 software deep-research archive · updated {dt.datetime.now().strftime("%Y-%m-%d %H:%M")}</p>
    </div>
    <button id="tbtn" type="button">Dark mode</button>
  </header>
  <div class="controls">
    <input id="q" type="search" placeholder="Search saved reports by topic, date, or depth...">
  </div>
  <div class="list" id="list"></div>
</div>
<script>
const ITEMS = {rows_js};
const saved = localStorage.getItem('devdeep-theme');
if (saved) document.documentElement.dataset.theme = saved;
document.getElementById('tbtn').addEventListener('click', () => {{
  const n = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = n;
  localStorage.setItem('devdeep-theme', n);
}});
function render() {{
  const q = (document.getElementById('q').value || '').trim().toLowerCase();
  const rows = ITEMS.filter(x => !q || (x.title + ' ' + x.date + ' ' + x.depth).toLowerCase().includes(q));
  document.getElementById('list').innerHTML = rows.map(x => {{
    const sec = x.cves > 0 ? `<span class="badge b-danger">${{x.cves}} CVE</span>` : `<span class="badge b-ok">0 CVE</span>`;
    const primary = x.html ? `<a class="lnk primary" href="${{x.html}}">Open Visual Report</a>` : '';
    const raw = x.raw ? `<a class="lnk" href="${{x.raw}}">Raw MD</a>` : '';
    return `<div class="item">
      <div class="item-main">
        <a class="item-title" href="${{x.html || x.raw || x.json}}">${{x.title}}</a>
        <div class="meta"><span>${{x.date}}</span><span class="badge b-neutral">${{x.depth}}</span><span>Fresh: ${{x.freshness}}</span>${{sec}}</div>
      </div>
      <div class="links">${{primary}}${{raw}}</div>
    </div>`;
  }}).join('') || '<p class="sub">No matching reports.</p>';
}}
document.getElementById('q').addEventListener('input', render);
render();
</script>
</body>
</html>'''
    idx_path = report_dir / "index.html"
    idx_path.write_text(index_html, encoding="utf-8")
    return idx_path


def main() -> int:
    ap = argparse.ArgumentParser(description="devdeep responsive visual HTML report renderer")
    ap.add_argument("--raw", default="", help="Comma-separated devdeep_engine.py JSON file(s)")
    ap.add_argument("--spec", default="", help="Agent-synthesized report spec JSON file")
    ap.add_argument("--out", required=True, help="Output HTML file path")
    ap.add_argument("--update-index", action="store_true", help="Also refresh index.html in output directory")
    args = ap.parse_args()

    raw_objs: list[dict[str, Any]] = []
    if args.raw:
        for rp in [p.strip() for p in args.raw.split(",") if p.strip()]:
            p = Path(rp).expanduser()
            if p.exists():
                raw_objs.append(json.loads(p.read_text(encoding="utf-8")))

    if args.spec:
        spec = json.loads(Path(args.spec).expanduser().read_text(encoding="utf-8"))
        # Auto-attach verbatim telemetry trees from --raw files if spec did not include them
        if raw_objs and not spec.get("telemetry_trees"):
            spec["telemetry_trees"] = [
                {
                    "label": f"{r.get('topic', 'Run')} ({r.get('elapsed_s', 0)}s, $0.00)",
                    "tree": r.get("telemetry_tree", ""),
                }
                for r in raw_objs
                if r.get("telemetry_tree")
            ]
        if raw_objs and not spec.get("model"):
            spec["model"] = next((r.get("synthesis_model") for r in raw_objs if r.get("synthesis_model")), "")
        attach_raw_sections(spec, raw_objs)
    elif raw_objs:
        spec = attach_raw_sections(build_default_spec_from_raw(raw_objs[0]), raw_objs[:1])
    else:
        print("ERROR: provide --raw and/or --spec", file=sys.stderr)
        return 1

    out_path = Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_html(spec), encoding="utf-8")
    print(f"[devdeep] Rendered responsive visual report -> {out_path}")

    if args.update_index:
        idx = update_library_index(out_path.parent)
        print(f"[devdeep] Updated report library index -> {idx}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
