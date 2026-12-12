#!/usr/bin/env python3
"""
devdeep engine: free, parallel, multi-backend research for software topics. No model calls.

Backends (each optional; a missing one is reported as degraded and the run continues):
last30days, Agent-Reach, Argo Search, SearXNG, Firecrawl (self-hosted), GitHub (gh), Hacker News,
Stack Overflow, Lobste.rs, package registries with endoflife.date, OSV.dev with arXiv, and the
worldwide layer in devdeep_sources.py (trusted-site sweep, regional feeds, EPSS/KEV, OpenSSF
Scorecards, related-report recall).

Writes into the report library (default ~/Documents/DeepResearch, or DEVDEEP_SAVE_DIR / --out-dir):
  <slug>-<YYYY-MM-DD>-raw.md   evidence dossier
  <slug>-<YYYY-MM-DD>.json     structured payload (schema devdeep.raw.v3)
  <slug>-<YYYY-MM-DD>.html     baseline responsive report
  index.html                   searchable report library

Paid API keys, model credentials and browser cookies are never used.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import gzip
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

NOW_UTC = dt.datetime.now(dt.timezone.utc)
TODAY_STR = NOW_UTC.strftime("%Y-%m-%d")
CUTOFF_7D = NOW_UTC - dt.timedelta(days=7)
CUTOFF_30D = NOW_UTC - dt.timedelta(days=30)
CUTOFF_90D = NOW_UTC - dt.timedelta(days=90)

SEARXNG_URL = os.environ.get("DEVDEEP_SEARXNG_URL") or os.environ.get("SDR_SEARXNG_URL") or "http://127.0.0.1:8888"
FIRECRAWL_LOCAL_URL = os.environ.get("DEVDEEP_FIRECRAWL_URL") or os.environ.get("SDR_FIRECRAWL_URL") or "http://127.0.0.1:3002"
LAST30DAYS_SCRIPT = Path(
    os.environ.get("DEVDEEP_LAST30DAYS_SCRIPT")
    or os.environ.get("SDR_LAST30DAYS_SCRIPT")
    or str(Path.home() / ".agents" / "skills" / "last30days" / "scripts" / "last30days.py")
)
SAVE_ROOT = Path(
    os.environ.get("DEVDEEP_SAVE_DIR")
    or os.environ.get("SDR_SAVE_DIR")
    or str(Path.home() / "Documents" / "DeepResearch")
)

USER_AGENT = "devdeep/3.0 (+local-free-orchestrator)"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devdeep_sources as ds  # noqa: E402  (trusted worldwide registry, feeds, recall)

STOP_WORDS = {
    "the", "and", "for", "with", "from", "into", "that", "this", "what", "when", "where",
    "how", "why", "best", "latest", "deep", "research", "compare", "comparison", "versus",
    "vs", "guide", "tutorial", "review", "2024", "2025", "2026", "2027", "use", "using",
}


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return s[:72] or "research"


def core_query(topic: str, max_words: int = 3) -> str:
    tokens = [t for t in re.findall(r"[A-Za-z0-9._+#/-]+", topic) if len(t) > 1]
    meaningful = [t for t in tokens if t.lower() not in STOP_WORDS]
    picked = meaningful[:max_words] if meaningful else tokens[:max_words]
    return " ".join(picked) or topic.strip()


def domain_of(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def canonical_url(url: str) -> str:
    try:
        p = urllib.parse.urlparse(url.strip())
        if p.scheme not in ("http", "https") or not p.netloc:
            return ""
        qs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
            if not k.lower().startswith(("utm_", "fbclid", "gclid", "mc_")) and k.lower() not in ("ref", "source")
        ]
        path = p.path.rstrip("/") or "/"
        return urllib.parse.urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", urllib.parse.urlencode(qs), ""))
    except Exception:
        return url.strip()


def parse_iso_date(val: Any) -> dt.datetime | None:
    if not val or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        try:
            return dt.datetime.fromtimestamp(float(val), tz=dt.timezone.utc)
        except Exception:
            return None
    s = str(val).strip()
    if not s or s.lower() in ("true", "false", "none", "null"):
        return None
    s = s.replace("Z", "+00:00")
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            d = dt.datetime.strptime(s[:26], fmt)
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            return d.astimezone(dt.timezone.utc)
        except Exception:
            pass
    try:
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except Exception:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
        if m:
            try:
                return dt.datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
            except Exception:
                return None
    return None


def http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> tuple[int, Any, str]:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                raw = gzip.decompress(raw)
            text = raw.decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(text), ""
            except Exception:
                return resp.status, text, ""
    except urllib.error.HTTPError as e:
        return e.code, None, f"HTTP {e.code}"
    except Exception as e:
        return 0, None, str(e)[:120]


def http_text(url: str, headers: dict[str, str] | None = None, timeout: int = 15) -> tuple[int, str, str]:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                raw = gzip.decompress(raw)
            return resp.status, raw.decode("utf-8", errors="replace"), ""
    except urllib.error.HTTPError as e:
        return e.code, "", f"HTTP {e.code}"
    except Exception as e:
        return 0, "", str(e)[:120]


_SECRET_ENV_RE = re.compile(
    r"(API_KEY|APIKEY|_TOKEN|TOKEN_|SECRET|PASSWORD|PASSWD|COOKIE|SESSION|_BASE_URL|API_BASE|"
    r"ACCESS_KEY|PRIVATE_KEY|CREDENTIAL|BEARER|_DSN)",
    re.I,
)
_SECRET_ENV_EXACT = {"AUTH_TOKEN", "CT0", "BSKY_APP_PASSWORD", "BSKY_HANDLE", "LAST30DAYS_API_BASE"}
# Free, local-account credentials that do not spend money (gh: 5,000 req/hr on the user's own login).
GH_FREE_KEYS = ("GITHUB_TOKEN", "GH_TOKEN")


def clean_env(keep: tuple[str, ...] = (), **extra: str) -> dict[str, str]:
    """Subprocess env with every paid/secret credential removed (strict $0 + no hidden LLM calls).

    Denylist-by-pattern instead of a fixed list, so newly added keys (Gemini, Groq, OpenRouter,
    Jina, Exa, Firecrawl cloud, X cookies, proxy keys, ...) can never leak into an engine.
    """
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if k in keep:
            env[k] = v
            continue
        if ku in _SECRET_ENV_EXACT or _SECRET_ENV_RE.search(ku):
            continue
        env[k] = v
    env["PYTHONUTF8"] = "1"
    env.update(extra)
    return env


def stripped_credential_names() -> list[str]:
    base = set(os.environ)
    kept = set(clean_env(keep=GH_FREE_KEYS))
    return sorted(k for k in base - kept)


def find_cmd(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def safe_future(fut: concurrent.futures.Future | None, fallback: dict[str, Any]) -> dict[str, Any]:
    if fut is None:
        return fallback
    try:
        return fut.result()
    except Exception as e:
        res = dict(fallback)
        res["error"] = f"executor error: {str(e)[:140]}"
        return res


def run_last30days(
    topic: str,
    subreddits: list[str],
    repos: list[str],
    depth: str,
    save_dir: Path,
) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {
        "engine": "last30days",
        "ok": False,
        "elapsed_s": 0.0,
        "error": "",
        "stats": {},
        "quotes": [],
        "clusters_excerpt": "",
        "raw_file": "",
        "footer": "",
    }
    if not LAST30DAYS_SCRIPT.exists():
        out["error"] = f"script missing: {LAST30DAYS_SCRIPT}"
        return out

    # Strictly $0 clean mode: blank LAST30DAYS_CONFIG_DIR prevents reading paid keys
    # gh token kept: GitHub source runs on the user's free authenticated quota.
    env = clean_env(
        keep=GH_FREE_KEYS,
        LAST30DAYS_CONFIG_DIR="",
        LAST30DAYS_SKIP_KEYCHAIN="1",
        LAST30DAYS_NO_BROWSER_COOKIES="1",
        LAST30DAYS_SEARXNG_URL=SEARXNG_URL,
    )

    sources = ["reddit", "hackernews", "youtube", "github", "devto", "arxiv"]
    plan = {
        "intent": "opinion",
        "freshness_mode": "balanced_recent",
        "cluster_mode": "debate",
        "subqueries": [
            {
                "label": "primary",
                "search_query": topic,
                "ranking_query": f"What are software engineers saying about {topic}, including latest versions, benchmarks, issues, and alternatives?",
                "sources": sources,
                "weight": 1.0,
            }
        ],
    }

    cmd = [
        sys.executable,
        str(LAST30DAYS_SCRIPT),
        topic,
        "--emit=compact",
        "--register=dev",
        "--web-backend=keyless",
        "--no-browser-cookies",
        f"--save-dir={save_dir}",
        "--save-suffix=l30d",
        "--search=" + ",".join(sources),
    ]
    if depth == "quick":
        cmd.append("--quick")
    elif depth == "deep":
        cmd.append("--deep")
    if subreddits:
        cmd.append("--subreddits=" + ",".join(subreddits[:6]))
    if repos:
        cmd.append("--github-repo=" + ",".join(repos[:5]))
    cmd += ["--plan", "-"]

    timeout = 95 if depth == "quick" else (180 if depth == "standard" else 240)
    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(plan).encode("utf-8"),
            capture_output=True,
            env=env,
            timeout=timeout,
        )
        stdout = proc.stdout.decode("utf-8", errors="replace")
        stderr = proc.stderr.decode("utf-8", errors="replace")
        combined = stdout + "\n" + stderr
        out["elapsed_s"] = round(time.time() - t0, 1)

        m_save = re.search(r"Saved output to (.+\.md)", combined)
        if m_save:
            out["raw_file"] = m_save.group(1).strip()

        m_footer = re.search(r"```text\s*(.*?✅ All agents reported back!.*?)```", stdout, re.S)
        if m_footer:
            out["footer"] = m_footer.group(1).strip()

        stats: dict[str, Any] = {}
        m_red = re.search(r"Reddit:\s*(\d+)\s*threads?\s*[│|]\s*([\d,]+)\s*upvotes?\s*(?:[│|]\s*([\d,]+)\s*comments?)?", stdout)
        if m_red:
            stats["reddit_threads"] = int(m_red.group(1))
            stats["reddit_upvotes"] = int(m_red.group(2).replace(",", ""))
            stats["reddit_comments"] = int((m_red.group(3) or "0").replace(",", ""))
        m_yt = re.search(r"YouTube:\s*(\d+)\s*videos?\s*[│|]\s*([\d,]+)\s*views?(?:\s*[│|]\s*(\d+)/(\d+)\s*with transcripts)?", stdout)
        if m_yt:
            stats["youtube_videos"] = int(m_yt.group(1))
            stats["youtube_views"] = int(m_yt.group(2).replace(",", ""))
            stats["youtube_transcripts"] = int(m_yt.group(3) or "0")
        m_hn = re.search(r"HN:\s*(\d+)\s*stories?\s*[│|]\s*([\d,]+)\s*points?\s*(?:[│|]\s*([\d,]+)\s*comments?)?", stdout)
        if m_hn:
            stats["hn_stories"] = int(m_hn.group(1))
            stats["hn_points"] = int(m_hn.group(2).replace(",", ""))
            stats["hn_comments"] = int((m_hn.group(3) or "0").replace(",", ""))
        m_dev = re.search(r"dev\.to:\s*(\d+)\s*articles?\s*[│|]\s*([\d,]+)\s*reactions?(?:\s*[│|]\s*([\d,]+)\s*comments?)?", stdout)
        if m_dev:
            stats["devto_articles"] = int(m_dev.group(1))
            stats["devto_reactions"] = int(m_dev.group(2).replace(",", ""))
            stats["devto_comments"] = int((m_dev.group(3) or "0").replace(",", ""))
        m_arx = re.search(r"arXiv:\s*(\d+)\s*papers?", stdout)
        if m_arx:
            stats["arxiv_papers"] = int(m_arx.group(1))
        m_voices = re.search(r"Top voices:\s*(.+)", stdout)
        if m_voices:
            stats["top_voices"] = [v.strip() for v in m_voices.group(1).split(",") if v.strip()]

        m_comm = re.search(r"## Top Community Comments\s*\n(.*?)(?:\n## |\n<!-- END)", stdout, re.S)
        if m_comm:
            out["quotes"] = [ln.strip() for ln in m_comm.group(1).splitlines() if ln.strip().startswith("- ")][:8]

        m_cl = re.search(r"## Ranked Evidence Clusters\s*\n(.*?)(?:\n## Stats|\n<!-- END)", stdout, re.S)
        if m_cl:
            out["clusters_excerpt"] = m_cl.group(1).strip()[:5000]

        out["stats"] = stats
        out["ok"] = proc.returncode == 0
        if not out["ok"]:
            out["error"] = (stderr.strip() or stdout.strip())[-300:]
    except subprocess.TimeoutExpired:
        out["elapsed_s"] = round(time.time() - t0, 1)
        out["error"] = f"timeout after {timeout}s"
    except Exception as e:
        out["elapsed_s"] = round(time.time() - t0, 1)
        out["error"] = str(e)[:200]
    return out


def run_argo_search(topic: str, depth: str) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {"engine": "argo", "ok": False, "elapsed_s": 0.0, "items": [], "engines_used": [], "error": ""}
    argo_bin = find_cmd("argo-search.cmd", "argo-search", "argo")
    if not argo_bin:
        out["error"] = "argo-search not found on PATH"
        return out
    payload = {"query": topic, "mode": "fast"}
    env = clean_env()
    try:
        proc = subprocess.run(
            [argo_bin, "call", "argo_search", json.dumps(payload)],
            capture_output=True,
            timeout=60,
            env=env,
        )
        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        idx = stdout.find("{")
        if idx != -1:
            envelope = json.loads(stdout[idx:])
            if isinstance(envelope.get("content"), list) and envelope["content"]:
                inner_txt = envelope["content"][0].get("text") or "{}"
                data = json.loads(inner_txt)
            else:
                data = envelope
            out["engines_used"] = data.get("engines_used", [])
            seen: set[str] = set()
            for r in data.get("results", [])[:12]:
                u = canonical_url(r.get("url") or "")
                if not u or u in seen:
                    continue
                seen.add(u)
                out["items"].append({
                    "title": (r.get("title") or "").strip(),
                    "url": u,
                    "domain": domain_of(u),
                    "snippet": (r.get("snippet") or "")[:240].strip(),
                    "source": r.get("source") or "argo",
                    "date": str(r.get("date") or r.get("published_at") or "")[:10],
                })
            out["ok"] = len(out["items"]) > 0
        else:
            out["error"] = (proc.stderr.decode("utf-8", errors="replace") or stdout)[:200]
    except Exception as e:
        out["error"] = str(e)[:200]
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def run_agent_reach(topic: str, depth: str) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {
        "engine": "agent-reach",
        "ok": False,
        "elapsed_s": 0.0,
        "youtube": [],
        "reddit": [],
        "web": [],
        "errors": [],
    }
    ar_bin = find_cmd("agent-reach.exe", "agent-reach")
    if not ar_bin:
        out["errors"].append("agent-reach not found")
        return out

    limit = "4" if depth == "quick" else "6"
    jobs = {
        "youtube": [ar_bin, "youtube", "search", topic, "--limit", limit],
        "reddit": [ar_bin, "reddit", "search", topic, "--limit", limit, "--backend", "public-web"],
        "web": [ar_bin, "web", "search", topic, "--limit", limit],
    }

    def _call(name: str, cmd: list[str]) -> tuple[str, list[dict[str, Any]], str]:
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=40, env=clean_env())
            txt = p.stdout.decode("utf-8", errors="replace").strip()
            idx = txt.find("{")
            if idx == -1:
                return name, [], "non-json output"
            d = json.loads(txt[idx:])
            if not d.get("ok"):
                err = (d.get("error") or {}).get("code", "failed")
                return name, [], str(err)
            items = []
            for it in d.get("items", []):
                raw = it.get("raw") or {}
                u = (it.get("url") or "").strip()
                items.append({
                    "title": (it.get("title") or "").strip(),
                    "url": u,
                    "domain": domain_of(u),
                    "author": it.get("author") or "",
                    "date": str(it.get("published_at") or "")[:10],
                    "text": (it.get("text") or "")[:320].strip(),
                    "views": int(raw.get("view_count") or 0),
                })
            return name, items, ""
        except Exception as e:
            return name, [], str(e)[:120]

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for f in [ex.submit(_call, k, v) for k, v in jobs.items()]:
            try:
                name, items, err = f.result()
                out[name] = items
                if err:
                    out["errors"].append(f"{name}:{err}")
            except Exception as e:
                out["errors"].append(str(e)[:120])

    out["ok"] = any(len(out[k]) > 0 for k in ("youtube", "reddit", "web"))
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def run_searxng(topic: str, depth: str, angle: str = "benchmark release migration") -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {"engine": "searxng", "ok": False, "elapsed_s": 0.0, "items": [], "domains": [], "error": ""}
    core = core_query(topic, max_words=3)
    queries = [
        {"q": topic, "format": "json"},
        {"q": f"{core} {angle}", "format": "json"},
    ]
    if depth == "deep":
        queries.append({"q": f"{core} alternatives comparison production", "format": "json"})

    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    errors: list[str] = []
    for idx_q, params in enumerate(queries):
        url = f"{SEARXNG_URL.rstrip('/')}/search?" + urllib.parse.urlencode(params)
        code, data, err = http_json(url, timeout=20)
        if code == 200 and isinstance(data, dict):
            for r in data.get("results", [])[:15]:
                u = canonical_url(r.get("url") or "")
                if not u or u in seen:
                    continue
                seen.add(u)
                items.append({
                    "title": (r.get("title") or "").strip(),
                    "url": u,
                    "domain": domain_of(u),
                    "snippet": (r.get("content") or "")[:260].strip(),
                    "date": str(r.get("publishedDate") or "")[:10],
                    "engines": r.get("engines") or [r.get("engine") or "searxng"],
                    "recent_query": idx_q == 1,
                })
        elif err:
            errors.append(err)

    out["items"] = items[:25]
    out["domains"] = [d for d, _ in Counter(i["domain"] for i in items if i["domain"]).most_common(10)]
    out["ok"] = len(items) > 0
    if not out["ok"] and errors:
        out["error"] = "; ".join(errors)
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def clean_markdown(md: str) -> str:
    md = re.sub(r"!\[[^\]]*\]\(data:image/[^)]+\)", "", md)
    md = re.sub(r"data:image/[a-zA-Z0-9+/=%;,._-]+", "", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


_DROP_BLOCKS_RE = re.compile(
    r"<(script|style|noscript|svg|nav|header|footer|form|aside|iframe)\b[^>]*>.*?</\1\s*>", re.I | re.S
)
_BLOCK_TAG_RE = re.compile(r"</?(p|div|section|article|li|ul|ol|h[1-6]|br|tr|table|blockquote|pre)\b[^>]*>", re.I)


def direct_fetch_text(url: str) -> tuple[str, str]:
    """Keyless GET + crude main-text extraction. Returns (title, text)."""
    code, body, _ = http_text(url, timeout=15)
    if code != 200 or not body or "<" not in body[:2000]:
        return "", ""
    m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    main = re.search(r"<(main|article)\b[^>]*>(.*?)</\1>", body, re.I | re.S)
    chunk = main.group(2) if main else body
    chunk = _DROP_BLOCKS_RE.sub(" ", chunk)
    chunk = _BLOCK_TAG_RE.sub("\n", chunk)
    chunk = re.sub(r"<[^>]+>", " ", chunk)
    text = html.unescape(chunk)
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if len(ln) > 40]  # drop menu crumbs
    return title, "\n".join(lines)


def run_local_firecrawl_scrape(candidate_urls: list[str], max_pages: int = 4) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {
        "engine": "firecrawl-local",
        "ok": False,
        "elapsed_s": 0.0,
        "pages": [],
        "fallback_pages": 0,
        "errors": [],
    }
    skip_domains = {
        "reddit.com", "old.reddit.com", "x.com", "twitter.com", "youtube.com",
        "youtu.be", "tiktok.com", "instagram.com", "facebook.com", "linkedin.com",
    }
    picked: list[str] = []
    seen_dom: set[str] = set()
    for raw_u in candidate_urls:
        u = canonical_url(raw_u)
        if not u:
            continue
        dom = domain_of(u)
        if not dom or dom in skip_domains or any(dom.endswith("." + s) for s in skip_domains):
            continue
        if dom in seen_dom:
            continue
        seen_dom.add(dom)
        picked.append(u)
        if len(picked) >= max_pages:
            break

    ar_bin = find_cmd("agent-reach.exe", "agent-reach")

    def _scrape_one(url: str) -> dict[str, Any] | None:
        code, data, err = http_json(
            f"{FIRECRAWL_LOCAL_URL.rstrip('/')}/v1/scrape",
            method="POST",
            # Local-only mode: never spend hosted Firecrawl credits. Playwright in the shared
            # container can hang ~30s before Firecrawl waterfalls to plain fetch, so allow 60s.
            payload={"url": url, "formats": ["markdown"], "onlyMainContent": True, "timeout": 50000},
            headers={"X-Firecrawl-Mode": "local"},
            timeout=60,
        )
        if code == 200 and isinstance(data, dict) and data.get("success"):
            md = clean_markdown(((data.get("data") or {}).get("markdown") or ""))
            meta = (data.get("data") or {}).get("metadata") or {}
            if len(md) >= 150:
                return {
                    "url": url,
                    "domain": domain_of(url),
                    "title": (meta.get("title") or "").strip(),
                    "backend": "firecrawl-docker-local",
                    "chars": len(md),
                    "excerpt": md[:1800],
                }
        if ar_bin:
            try:
                p = subprocess.run(
                    [ar_bin, "web", "read", url],
                    capture_output=True,
                    timeout=25,
                    env=clean_env(),
                )
                txt = p.stdout.decode("utf-8", errors="replace").strip()
                idx = txt.find("{")
                if idx != -1:
                    d = json.loads(txt[idx:])
                    items = d.get("items") or []
                    if d.get("ok") and items and len(items[0].get("text") or "") >= 200:
                        body = items[0]["text"]
                        return {
                            "url": url,
                            "domain": domain_of(url),
                            "title": (items[0].get("title") or "").strip(),
                            "backend": f"agent-reach/{d.get('backend', 'jina')}",
                            "chars": len(body),
                            "excerpt": body[:1800],
                        }
            except Exception:
                pass
        # Last resort: plain keyless HTTP GET + stdlib HTML-to-text (no JS rendering).
        title, body = direct_fetch_text(url)
        if len(body) >= 300:
            return {
                "url": url,
                "domain": domain_of(url),
                "title": title,
                "backend": "direct-fetch",
                "chars": len(body),
                "excerpt": body[:1800],
            }
        out["errors"].append(f"{domain_of(url)}:{err or f'HTTP {code}'}")
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for f in [ex.submit(_scrape_one, u) for u in picked]:
            try:
                res = f.result()
                if res:
                    if res["backend"] != "firecrawl-docker-local":
                        out["fallback_pages"] += 1
                    out["pages"].append(res)
            except Exception as e:
                out["errors"].append(str(e)[:120])

    out["ok"] = len(out["pages"]) > 0
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def run_github_telemetry(topic: str, explicit_repos: list[str]) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {
        "engine": "github",
        "ok": False,
        "elapsed_s": 0.0,
        "repos": [],
        "similar_tools": [],
        "total_stars": 0,
        "total_open_issues": 0,
        "error": "",
    }
    gh_bin = find_cmd("gh.exe", "gh")
    if not gh_bin:
        out["error"] = "gh CLI not found"
        return out

    def _gh(path: str, params: dict[str, str] | None = None) -> Any:
        cmd = [gh_bin, "api", path, "-X", "GET"]
        if params:
            for k, v in params.items():
                cmd += ["-f", f"{k}={v}"]
        try:
            p = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=20, env=clean_env(keep=GH_FREE_KEYS),
            )
            if p.returncode != 0:
                return None
            return json.loads(p.stdout)
        except Exception:
            return None

    def _enrich_repo(full_name: str, base_obj: dict[str, Any] | None = None) -> dict[str, Any] | None:
        meta = base_obj or _gh(f"repos/{full_name}")
        if not isinstance(meta, dict) or not meta.get("full_name"):
            return None
        rel = _gh(f"repos/{meta['full_name']}/releases/latest")
        latest_tag = rel.get("tag_name") if isinstance(rel, dict) else ""
        latest_date = (rel.get("published_at") or "")[:10] if isinstance(rel, dict) else ""
        rel_notes = (rel.get("body") or "")[:360].replace("\r", " ").replace("\n", " ").strip() if isinstance(rel, dict) else ""
        return {
            "repo": meta["full_name"],
            "url": meta.get("html_url") or f"https://github.com/{meta['full_name']}",
            "stars": int(meta.get("stargazers_count") or 0),
            "forks": int(meta.get("forks_count") or 0),
            "open_issues": int(meta.get("open_issues_count") or 0),
            "pushed_at": (meta.get("pushed_at") or "")[:10],
            "language": meta.get("language") or "-",
            "license": (meta.get("license") or {}).get("spdx_id") or "-",
            "topics": (meta.get("topics") or [])[:6],
            "homepage": (meta.get("homepage") or "").strip(),
            "description": (meta.get("description") or "")[:180].strip(),
            "latest_release": latest_tag,
            "latest_release_date": latest_date,
            "release_notes_excerpt": rel_notes,
        }

    q1 = core_query(topic, max_words=4)
    search_data = _gh("search/repositories", {"q": q1, "sort": "stars", "order": "desc", "per_page": "8"})
    discovered = search_data.get("items", []) if isinstance(search_data, dict) else []
    if len(discovered) < 4:
        q2 = core_query(topic, max_words=2)
        if q2 != q1:
            more = _gh("search/repositories", {"q": q2, "sort": "stars", "order": "desc", "per_page": "8"})
            if isinstance(more, dict):
                discovered.extend(more.get("items", []))

    seen: set[str] = set()
    targets: list[tuple[str, dict[str, Any] | None]] = []
    for rp in explicit_repos[:6]:
        if rp not in seen:
            seen.add(rp)
            targets.append((rp, None))
    for it in discovered:
        fn = it.get("full_name")
        if fn and fn not in seen:
            seen.add(fn)
            targets.append((fn, it))
        if len(targets) >= 8:
            break

    enriched: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        for f in [ex.submit(_enrich_repo, fn, obj) for fn, obj in targets]:
            try:
                r = f.result()
                if r:
                    enriched.append(r)
            except Exception:
                pass

    if len(enriched) < 6 and enriched:
        generic_topics = {"javascript", "typescript", "python", "rust", "go", "cli", "tool", "library", "framework", "open-source"}
        peer_topic = ""
        for r in enriched[:3]:
            for tp in r.get("topics", []):
                if tp.lower() not in generic_topics:
                    peer_topic = tp
                    break
            if peer_topic:
                break
        if peer_topic:
            peer_data = _gh("search/repositories", {"q": f"topic:{peer_topic}", "sort": "stars", "order": "desc", "per_page": "6"})
            if isinstance(peer_data, dict):
                peer_targets = []
                for it in peer_data.get("items", []):
                    fn = it.get("full_name")
                    if fn and fn not in seen:
                        seen.add(fn)
                        peer_targets.append((fn, it))
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                    for f in [ex.submit(_enrich_repo, fn, obj) for fn, obj in peer_targets[:4]]:
                        try:
                            r = f.result()
                            if r:
                                enriched.append(r)
                        except Exception:
                            pass

    enriched.sort(key=lambda x: x["stars"], reverse=True)
    out["repos"] = enriched[:6]
    out["similar_tools"] = enriched[:10]
    out["total_stars"] = sum(r["stars"] for r in out["repos"])
    out["total_open_issues"] = sum(r["open_issues"] for r in out["repos"])
    out["ok"] = len(enriched) > 0
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def run_hn_algolia(topic: str) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {"engine": "hackernews", "ok": False, "elapsed_s": 0.0, "items": [], "points": 0, "comments": 0}
    ts_30d = int(CUTOFF_30D.timestamp())
    q_primary = core_query(topic, max_words=3)
    q_fallback = core_query(topic, max_words=2)
    urls = [
        "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode({"query": q_primary, "tags": "story", "hitsPerPage": 12, "numericFilters": f"created_at_i>{ts_30d}"}),
        "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode({"query": q_primary, "tags": "story", "hitsPerPage": 10}),
    ]
    if q_fallback != q_primary:
        urls.append("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode({"query": q_fallback, "tags": "story", "hitsPerPage": 8}))
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for u in urls:
        code, data, _ = http_json(u, timeout=12)
        if code == 200 and isinstance(data, dict):
            for h in data.get("hits", []):
                oid = str(h.get("objectID") or "")
                if not oid or oid in seen:
                    continue
                seen.add(oid)
                pts = int(h.get("points") or 0)
                cmts = int(h.get("num_comments") or 0)
                items.append({
                    "title": (h.get("title") or "").strip(),
                    "url": f"https://news.ycombinator.com/item?id={oid}",
                    "external_url": h.get("url") or "",
                    "author": h.get("author") or "",
                    "points": pts,
                    "comments": cmts,
                    "date": (h.get("created_at") or "")[:10],
                })
        if len(items) >= 12 and u == urls[1]:
            break
    items.sort(key=lambda x: (x["date"] >= CUTOFF_30D.strftime("%Y-%m-%d"), x["points"]), reverse=True)
    out["items"] = items[:15]
    out["points"] = sum(i["points"] for i in out["items"])
    out["comments"] = sum(i["comments"] for i in out["items"])
    out["ok"] = len(out["items"]) > 0
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def run_stackoverflow(topic: str) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {"engine": "stackoverflow", "ok": False, "elapsed_s": 0.0, "items": [], "votes": 0}
    queries = [core_query(topic, max_words=3)]
    q2 = core_query(topic, max_words=2)
    if q2 not in queries:
        queries.append(q2)
    for q_try in queries:
        url = "https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode({
            "order": "desc",
            "sort": "relevance",
            "q": q_try,
            "site": "stackoverflow",
            "pagesize": 8,
        })
        code, data, _ = http_json(url, timeout=12)
        if code == 200 and isinstance(data, dict) and data.get("items"):
            for q in data.get("items", []):
                d_obj = parse_iso_date(q.get("last_activity_date"))
                out["items"].append({
                    "title": html.unescape(q.get("title") or ""),
                    "url": q.get("link") or "",
                    "score": int(q.get("score") or 0),
                    "answers": int(q.get("answer_count") or 0),
                    "answered": bool(q.get("is_answered")),
                    "tags": q.get("tags") or [],
                    "date": d_obj.strftime("%Y-%m-%d") if d_obj else "",
                })
            break
    out["votes"] = sum(i["score"] for i in out["items"])
    out["ok"] = len(out["items"]) > 0
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def run_lobsters(topic: str) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {"engine": "lobsters", "ok": False, "elapsed_s": 0.0, "items": [], "votes": 0}
    url = "https://lobste.rs/search?" + urllib.parse.urlencode({"q": core_query(topic, max_words=3), "what": "stories", "order": "relevance"})
    code, body, _ = http_text(url, timeout=12)
    if code == 200 and body:
        blocks = re.findall(r'<li[^>]*class="story[^"]*"[^>]*>(.*?)</li>', body, re.S)
        for b in blocks[:8]:
            m_title = re.search(r'<a[^>]*class="u-url"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
            m_cmt = re.search(r'href="(/s/[^"]+)"[^>]*>\s*(\d+)\s*comments?', b, re.S)
            m_score = re.search(r'class="upvoter"[^>]*>(\d+)</a>|<div class="score">(\d+)</div>', b, re.S)
            m_date = re.search(r'title="(\d{4}-\d{2}-\d{2})', b)
            if m_title:
                score = int((m_score.group(1) or m_score.group(2)) if m_score else 0)
                cmt_url = ("https://lobste.rs" + m_cmt.group(1)) if m_cmt else m_title.group(1)
                out["items"].append({
                    "title": html.unescape(re.sub(r"<[^>]+>", "", m_title.group(2))).strip(),
                    "url": cmt_url,
                    "external_url": m_title.group(1),
                    "score": score,
                    "comments": int(m_cmt.group(2)) if m_cmt else 0,
                    "date": m_date.group(1) if m_date else "",
                })
    out["votes"] = sum(i["score"] for i in out["items"])
    out["ok"] = len(out["items"]) > 0
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def compute_eol_status(eol_raw: Any) -> tuple[str, int | None]:
    if isinstance(eol_raw, bool):
        return ("eol" if eol_raw else "active"), None
    s = str(eol_raw or "").strip()
    if s.lower() == "true":
        return "eol", -1
    if s.lower() == "false":
        return "active", None
    d = parse_iso_date(s)
    if not d:
        return "unknown", None
    days = (d.date() - NOW_UTC.date()).days
    if days < 0:
        return "eol", days
    if days <= 180:
        return "expiring", days
    return "active", days


def run_registries_eol_osv(packages: list[str], products: list[str]) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {
        "engine": "registries-eol-osv",
        "ok": False,
        "elapsed_s": 0.0,
        "packages": [],
        "eol": [],
        "eol_alerts": [],
        "advisories": [],
    }

    def _check_pkg(spec: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        if ":" in spec:
            eco, name = spec.split(":", 1)
        else:
            eco, name = "npm", spec
        eco = eco.strip().lower()
        name = name.strip()
        if not name:
            return None, []

        pkg_info: dict[str, Any] | None = None
        osv_eco = ""

        if eco in ("npm", "node", "js", "ts"):
            osv_eco = "npm"
            code, data, _ = http_json(f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@/')}", timeout=12)
            if code == 200 and isinstance(data, dict):
                latest = (data.get("dist-tags") or {}).get("latest") or ""
                rel_date = ((data.get("time") or {}).get(latest) or "")[:10]
                _, dl_data, _ = http_json(f"https://api.npmjs.org/downloads/point/last-month/{urllib.parse.quote(name, safe='@/')}", timeout=8)
                downloads = int(dl_data.get("downloads") or 0) if isinstance(dl_data, dict) else 0
                pkg_info = {
                    "ecosystem": "npm",
                    "name": name,
                    "latest_version": latest,
                    "release_date": rel_date,
                    "monthly_downloads": downloads,
                    "license": str(data.get("license") or "-"),
                    "url": f"https://www.npmjs.com/package/{name}",
                }
        elif eco in ("pypi", "py", "python", "pip"):
            osv_eco = "PyPI"
            code, data, _ = http_json(f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json", timeout=12)
            if code == 200 and isinstance(data, dict):
                info = data.get("info") or {}
                ver = info.get("version") or ""
                files = (data.get("releases") or {}).get(ver) or []
                rel_date = (files[-1].get("upload_time_iso_8601") or "")[:10] if files else ""
                pkg_info = {
                    "ecosystem": "PyPI",
                    "name": name,
                    "latest_version": ver,
                    "release_date": rel_date,
                    "requires_python": info.get("requires_python") or "",
                    "license": (info.get("license_expression") or info.get("license") or "-")[:40],
                    "url": f"https://pypi.org/project/{name}/",
                }
        elif eco in ("cargo", "crates", "rust"):
            osv_eco = "crates.io"
            code, data, _ = http_json(f"https://crates.io/api/v1/crates/{urllib.parse.quote(name)}", timeout=12)
            if code == 200 and isinstance(data, dict):
                c = data.get("crate") or {}
                pkg_info = {
                    "ecosystem": "crates.io",
                    "name": name,
                    "latest_version": c.get("newest_version") or c.get("max_stable_version") or "",
                    "release_date": (c.get("updated_at") or "")[:10],
                    "recent_downloads": int(c.get("recent_downloads") or 0),
                    "url": f"https://crates.io/crates/{name}",
                }
        elif eco in ("go", "golang"):
            osv_eco = "Go"
            code, data, _ = http_json(f"https://proxy.golang.org/{name}/@latest", timeout=12)
            if code == 200 and isinstance(data, dict):
                pkg_info = {
                    "ecosystem": "Go",
                    "name": name,
                    "latest_version": data.get("Version") or "",
                    "release_date": (data.get("Time") or "")[:10],
                    "license": "-",
                    "url": f"https://pkg.go.dev/{name}",
                }

        elif eco in ("gem", "rubygems", "ruby"):
            osv_eco = "RubyGems"
            code, data, _ = http_json(f"https://rubygems.org/api/v1/gems/{urllib.parse.quote(name)}.json", timeout=12)
            if code == 200 and isinstance(data, dict):
                pkg_info = {
                    "ecosystem": "RubyGems",
                    "name": name,
                    "latest_version": data.get("version") or "",
                    "release_date": (data.get("version_created_at") or "")[:10],
                    "license": ", ".join(data.get("licenses") or []) or "-",
                    "url": f"https://rubygems.org/gems/{name}",
                }
        elif eco in ("pub", "dart", "flutter"):
            osv_eco = "Pub"
            code, data, _ = http_json(f"https://pub.dev/api/packages/{urllib.parse.quote(name)}", timeout=12)
            if code == 200 and isinstance(data, dict):
                latest = data.get("latest") or {}
                pkg_info = {
                    "ecosystem": "Pub",
                    "name": name,
                    "latest_version": latest.get("version") or "",
                    "release_date": (latest.get("published") or "")[:10],
                    "license": "-",
                    "url": f"https://pub.dev/packages/{name}",
                }
        elif eco in ("packagist", "composer", "php"):
            osv_eco = "Packagist"
            code, data, _ = http_json(f"https://repo.packagist.org/p2/{urllib.parse.quote(name, safe='/')}.json", timeout=12)
            if code == 200 and isinstance(data, dict):
                rels = (data.get("packages") or {}).get(name) or []
                if rels:
                    lic = rels[0].get("license") or []
                    pkg_info = {
                        "ecosystem": "Packagist",
                        "name": name,
                        "latest_version": str(rels[0].get("version") or "").lstrip("v"),
                        "release_date": (rels[0].get("time") or "")[:10],
                        "license": ", ".join(lic) if isinstance(lic, list) else str(lic or "-"),
                        "url": f"https://packagist.org/packages/{name}",
                    }
        elif eco in ("hex", "elixir", "erlang"):
            osv_eco = "Hex"
            code, data, _ = http_json(f"https://hex.pm/api/packages/{urllib.parse.quote(name)}", timeout=12)
            if code == 200 and isinstance(data, dict):
                rels = data.get("releases") or []
                latest = data.get("latest_stable_version") or data.get("latest_version") or ""
                rel_date = next((r.get("inserted_at") or "" for r in rels if r.get("version") == latest), "")[:10]
                pkg_info = {
                    "ecosystem": "Hex",
                    "name": name,
                    "latest_version": latest,
                    "release_date": rel_date,
                    "license": ", ".join((data.get("meta") or {}).get("licenses") or []) or "-",
                    "url": f"https://hex.pm/packages/{name}",
                }
        elif eco in ("nuget", "dotnet", "maven", "java", "gradle"):
            system, osv_eco = ("nuget", "NuGet") if eco in ("nuget", "dotnet") else ("maven", "Maven")
            code, data, _ = http_json(f"https://api.deps.dev/v3/systems/{system}/packages/{urllib.parse.quote(name, safe='')}", timeout=12)
            if code == 200 and isinstance(data, dict):
                vers = data.get("versions") or []
                cur = next((v for v in vers if v.get("isDefault")), vers[-1] if vers else None)
                if cur:
                    page = f"https://www.nuget.org/packages/{name}" if system == "nuget" else f"https://central.sonatype.com/artifact/{name.replace(':', '/')}"
                    pkg_info = {
                        "ecosystem": osv_eco,
                        "name": name,
                        "latest_version": (cur.get("versionKey") or {}).get("version") or "",
                        "release_date": (cur.get("publishedAt") or "")[:10],
                        "license": "-",
                        "url": page,
                    }

        advs: list[dict[str, Any]] = []
        if osv_eco:
            q_payload: dict[str, Any] = {"package": {"name": name, "ecosystem": osv_eco}}
            if pkg_info and pkg_info.get("latest_version"):
                q_payload["version"] = pkg_info["latest_version"]
            code, osv_data, _ = http_json("https://api.osv.dev/v1/query", method="POST", payload=q_payload, timeout=12)
            if code == 200 and isinstance(osv_data, dict):
                for v in (osv_data.get("vulns") or [])[:5]:
                    advs.append({
                        "package": f"{osv_eco}:{name}",
                        "version_checked": q_payload.get("version", "all"),
                        "id": v.get("id") or "",
                        "aliases": (v.get("aliases") or [])[:3],
                        "modified": (v.get("modified") or "")[:10],
                        "summary": (v.get("summary") or "")[:180],
                        "url": f"https://osv.dev/vulnerability/{v.get('id', '')}",
                    })
        return pkg_info, advs

    def _check_eol(product: str) -> dict[str, Any] | None:
        slug = product.strip().lower()
        if not slug:
            return None
        code, data, _ = http_json(f"https://endoflife.date/api/{urllib.parse.quote(slug)}.json", timeout=10)
        if code == 200 and isinstance(data, list) and data:
            cycles = []
            for cyc in data[:5]:
                eol_raw = cyc.get("eol", "")
                status, days_left = compute_eol_status(eol_raw)
                cycles.append({
                    "cycle": str(cyc.get("cycle", "")),
                    "latest": str(cyc.get("latest", "")),
                    "releaseDate": str(cyc.get("releaseDate", "")),
                    "eol": str(eol_raw),
                    "lts": bool(cyc.get("lts")),
                    "status": status,
                    "days_left": days_left,
                })
            return {"product": slug, "url": f"https://endoflife.date/{slug}", "cycles": cycles}
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        pkg_futs = [ex.submit(_check_pkg, p) for p in packages[:10]]
        eol_futs = [ex.submit(_check_eol, pr) for pr in products[:6]]
        for f in pkg_futs:
            try:
                info, advs = f.result()
                if info:
                    out["packages"].append(info)
                out["advisories"].extend(advs)
            except Exception:
                pass
        for f in eol_futs:
            try:
                e = f.result()
                if e:
                    out["eol"].append(e)
                    for c in e["cycles"]:
                        if c["status"] == "eol":
                            out["eol_alerts"].append(f"{e['product']} {c['cycle']} (EOL {c['eol']})")
            except Exception:
                pass

    out["ok"] = bool(out["packages"] or out["eol"] or packages)
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def run_arxiv_direct(topic: str) -> dict[str, Any]:
    t0 = time.time()
    out: dict[str, Any] = {"engine": "arxiv", "ok": False, "elapsed_s": 0.0, "items": []}
    # Bare space-separated terms in arXiv's API match ANY word, and date sorting then
    # surfaces unrelated new papers. Require every term (AND), rank by relevance, and
    # relax one trailing term at a time until something matches (min 2 terms).
    terms = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9.+#-]*", core_query(topic, max_words=4)) if len(w) > 1]
    ns = {"a": "http://www.w3.org/2005/Atom"}
    while terms and not out["items"]:
        url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({
            "search_query": " AND ".join(f"all:{w}" for w in terms),
            "sortBy": "relevance",
            "sortOrder": "descending",
            "max_results": 10,
        })
        code, xml_txt, _ = http_text(url, timeout=12)
        if code == 200 and xml_txt:
            out["reachable"] = True
            try:
                root = ET.fromstring(xml_txt)
                low_terms = [w.lower() for w in terms]
                for entry in root.findall("a:entry", ns):
                    title = (entry.findtext("a:title", default="", namespaces=ns) or "").replace("\n", " ").strip()
                    link = (entry.findtext("a:id", default="", namespaces=ns) or "").strip()
                    pub = (entry.findtext("a:published", default="", namespaces=ns) or "")[:10]
                    full = (entry.findtext("a:summary", default="", namespaces=ns) or "").replace("\n", " ").strip()
                    hay = f"{title} {full}".lower()
                    if title and link and sum(w in hay for w in low_terms) >= min(2, len(low_terms)):
                        out["items"].append({"title": title, "url": link, "date": pub, "summary": full[:240]})
            except Exception:
                pass
        out["query_terms"] = list(terms)
        if len(terms) <= 2:
            break
        terms = terms[:-1]
    out["items"] = sorted(out["items"][:5], key=lambda x: x.get("date", ""), reverse=True)
    out["ok"] = len(out["items"]) > 0
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def compute_freshness(all_dates: list[str]) -> dict[str, int]:
    total_dated = within_7d = within_30d = within_90d = 0
    for raw in all_dates:
        d = parse_iso_date(raw)
        if not d:
            continue
        total_dated += 1
        if d >= CUTOFF_90D:
            within_90d += 1
        if d >= CUTOFF_30D:
            within_30d += 1
        if d >= CUTOFF_7D:
            within_7d += 1
    return {
        "within_7d": within_7d,
        "within_30d": within_30d,
        "within_90d": within_90d,
        "older_90d": max(0, total_dated - within_90d),
        "total_dated": total_dated,
    }


def build_telemetry_tree(
    l30: dict[str, Any],
    ar: dict[str, Any],
    argo: dict[str, Any],
    searx: dict[str, Any],
    fc: dict[str, Any],
    gh: dict[str, Any],
    hn: dict[str, Any],
    so: dict[str, Any],
    lob: dict[str, Any],
    reg: dict[str, Any],
    arx: dict[str, Any],
    freshness: dict[str, int],
    raw_md_path: Path,
    html_path: Path | None,
    degraded: list[str] | None = None,
    extra_lines: list[str] | None = None,
) -> tuple[str, list[str]]:
    lstats = l30.get("stats") or {}

    reddit_threads = lstats.get("reddit_threads", 0) + len(ar.get("reddit", []))
    reddit_upvotes = lstats.get("reddit_upvotes", 0)
    reddit_comments = lstats.get("reddit_comments", 0)

    yt_videos = max(lstats.get("youtube_videos", 0), len(ar.get("youtube", [])))
    yt_views = lstats.get("youtube_views", 0) or sum(int(v.get("views") or 0) for v in ar.get("youtube", []))
    yt_tr = lstats.get("youtube_transcripts", 0)

    hn_stories = max(lstats.get("hn_stories", 0), len(hn.get("items", [])))
    hn_points = max(lstats.get("hn_points", 0), hn.get("points", 0))
    hn_comments = max(lstats.get("hn_comments", 0), hn.get("comments", 0))

    dev_articles = lstats.get("devto_articles", 0)
    dev_reacts = lstats.get("devto_reactions", 0)
    dev_comments = lstats.get("devto_comments", 0)

    arx_count = max(lstats.get("arxiv_papers", 0), len(arx.get("items", [])))

    web_domains: list[str] = []
    for dom in (
        searx.get("domains", [])
        + [domain_of(i["url"]) for i in argo.get("items", []) if i.get("url")]
        + [p["domain"] for p in fc.get("pages", []) if p.get("domain")]
    ):
        if dom and dom not in web_domains:
            web_domains.append(dom)

    voices: list[str] = []
    for v in lstats.get("top_voices", []):
        if v not in voices:
            voices.append(v)
    if so.get("items"):
        voices.append("Stack Overflow")
    if lob.get("items"):
        voices.append("Lobste.rs")
    if gh.get("repos"):
        voices.append(gh["repos"][0]["repo"])

    similar_names = [r["repo"] for r in gh.get("similar_tools", [])[:5]]
    within_7d = freshness["within_7d"]
    within_30d = freshness["within_30d"]
    total_dated = freshness["total_dated"]

    degraded = degraded or []
    if degraded:
        lines = ["---", f"🟡 Agents reported back with {len(degraded)} degraded engine(s) (devdeep $0 free stack)"]
    else:
        lines = ["---", "✅ All agents reported back! (devdeep $0 free stack)"]
    if reddit_threads:
        lines.append(f"├─ 🟠 Reddit (last30days + Agent-Reach): {reddit_threads} threads │ {reddit_upvotes:,} upvotes │ {reddit_comments:,} comments")
    if yt_videos:
        lines.append(f"├─ 🔴 YouTube (yt-dlp + Agent-Reach): {yt_videos} videos │ {yt_views:,} views │ {yt_tr}/{yt_videos} with transcripts")
    if hn_stories:
        lines.append(f"├─ 🟡 HN (Algolia + last30days): {hn_stories} stories │ {hn_points:,} points │ {hn_comments:,} comments")
    if so.get("items") or lob.get("items"):
        lines.append(
            f"├─ 💬 Stack Overflow & 🦞 Lobste.rs: {len(so.get('items', []))} Q&A ({so.get('votes', 0):,} votes) │ "
            f"{len(lob.get('items', []))} stories ({lob.get('votes', 0):,} votes)"
        )
    if dev_articles:
        lines.append(f"├─ 👩‍💻 dev.to: {dev_articles} articles │ {dev_reacts:,} reactions │ {dev_comments:,} comments")
    if gh.get("repos"):
        rels = sum(1 for r in gh["repos"] if r.get("latest_release"))
        lines.append(
            f"├─ 🐙 GitHub: {len(gh['repos'])} repos │ {gh['total_stars']:,} stars │ "
            f"{gh['total_open_issues']:,} open issues │ {rels} latest releases checked"
        )
    if reg.get("packages") or reg.get("eol"):
        pkg_summary = ", ".join(f"{p['name']}@{p['latest_version']}" for p in reg["packages"][:4])
        eol_summary = ", ".join(f"{e['product']}({e['cycles'][0]['cycle']})" for e in reg["eol"][:3] if e.get("cycles"))
        parts = [p for p in (pkg_summary, f"EOL: {eol_summary}" if eol_summary else "") if p]
        lines.append(f"├─ 📦 Registries & EOL: {' │ '.join(parts)}")
    if reg.get("eol_alerts"):
        lines.append(f"├─ ⚠️ EOL alerts: {', '.join(reg['eol_alerts'][:3])}")
    if reg.get("packages"):
        adv_cnt = len(reg.get("advisories", []))
        adv_txt = f"{adv_cnt} active advisories found!" if adv_cnt else "0 advisories on latest checked versions"
        lines.append(f"├─ 🛡️ Security (OSV.dev): {adv_txt}")
    if arx_count:
        lines.append(f"├─ 📄 arXiv: {arx_count} papers")
    web_total = len(searx.get("items", [])) + len(argo.get("items", [])) + len(ar.get("web", []))
    if web_total:
        lines.append(f"├─ 🌐 Web (SearXNG + Argo + Agent-Reach): {web_total} hits - {', '.join(web_domains[:6])}")
    if fc.get("pages"):
        lines.append(
            f"├─ 🔥 Local Firecrawl ($0 Docker): {len(fc['pages'])} full JS pages scraped "
            f"({fc.get('fallback_pages', 0)} via keyless fallback)"
        )
    lines.extend(extra_lines or [])
    for d in degraded:
        lines.append(f"├─ ⚠️ Degraded: {d}")
    if voices:
        lines.append(f"├─ 🗣️ Top voices: {', '.join(voices[:5])}")
    if total_dated:
        warn = "Recent evidence is thin: " if within_30d < max(3, total_dated // 4) else "Freshness check: "
        lines.append(f"├─ 🕒 {warn}{within_30d} of {total_dated} dated items from last 30 days ({within_7d} from last 7 days).")
    if similar_names:
        lines.append(f"├─ 🔗 Similar tools & repos: {', '.join(similar_names)}")

    rel_md = str(raw_md_path).replace(str(Path.home()), "~").replace("\\", "/")
    if html_path:
        rel_html = str(html_path).replace(str(Path.home()), "~").replace("\\", "/")
        lines.append(f"├─ 📊 Visual HTML report saved to {rel_html}")
    lines.append(f"└─ 📎 Raw dossier saved to {rel_md}")
    lines.append("---")
    return "\n".join(lines), voices


def main() -> int:
    ap = argparse.ArgumentParser(description="devdeep — Strictly $0 multi-engine software deep research orchestrator")
    ap.add_argument("--topic", required=True, help="Software research topic")
    ap.add_argument("--packages", default="", help="Comma-separated eco:pkg probes (e.g. npm:vite,pypi:fastapi,cargo:tokio,go:github.com/gin-gonic/gin)")
    ap.add_argument("--repos", default="", help="Comma-separated GitHub owner/repo targets")
    ap.add_argument("--products", default="", help="Comma-separated endoflife.date slugs (e.g. nodejs,python,postgresql)")
    ap.add_argument("--subreddits", default="", help="Comma-separated subreddits (default: derived from the topic's source packs)")
    ap.add_argument("--packs", default="", help="Comma-separated source packs to force (default: classified from the topic; names are the keys of packs in scripts/sources.json)")
    ap.add_argument("--depth", choices=["quick", "standard", "deep"], default="standard")
    ap.add_argument("--skip-last30days", action="store_true", help="Skip last30days subprocess (for ultra-fast probes)")
    ap.add_argument("--no-html", action="store_true", help="Skip auto-rendering visual HTML report")
    ap.add_argument("--open", action="store_true", help="Open generated visual HTML report in default browser")
    ap.add_argument("--out-dir", default="", help="Override output directory (default: ~/Documents/DeepResearch)")
    ap.add_argument(
        "--model",
        default=os.environ.get("DEVDEEP_MODEL", ""),
        help="AI model selected in the agent session that will write the synthesis (recorded in JSON/report; the engine itself never calls an LLM)",
    )
    args = ap.parse_args()

    topic = args.topic.strip()
    packages = [p.strip() for p in args.packages.split(",") if p.strip()]
    repos = [r.strip() for r in args.repos.split(",") if r.strip()]
    products = [p.strip() for p in args.products.split(",") if p.strip()]
    profile = ds.load_profile()
    forced_packs = [p.strip() for p in args.packs.split(",") if p.strip() in ds.load_registry()["packs"]]
    if forced_packs:
        pack_info: dict[str, Any] = {"packs": forced_packs + ([] if "general" in forced_packs else ["general"]), "matched_by": "flag"}
    else:
        pack_info = ds.classify_topic(topic, profile)
    packs: list[str] = pack_info["packs"]
    subreddits = [s.strip() for s in args.subreddits.split(",") if s.strip()] or ds.subreddits_for(packs, profile)

    out_dir = Path(args.out_dir).expanduser() if args.out_dir else SAVE_ROOT
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(topic)
    raw_md_path = out_dir / f"{slug}-{TODAY_STR}-raw.md"
    json_path = out_dir / f"{slug}-{TODAY_STR}.json"
    html_path = None if args.no_html else (out_dir / f"{slug}-{TODAY_STR}.html")

    t_start = time.time()
    print(f"[devdeep] Launching $0 multi-engine research on: {topic} (depth={args.depth}, date={TODAY_STR})", file=sys.stderr)

    with concurrent.futures.ThreadPoolExecutor(max_workers=14) as ex:
        fut_l30 = None if args.skip_last30days else ex.submit(run_last30days, topic, subreddits, repos, args.depth, out_dir)
        fut_argo = ex.submit(run_argo_search, topic, args.depth)
        fut_ar = ex.submit(run_agent_reach, topic, args.depth)
        fut_searx = ex.submit(run_searxng, topic, args.depth, ds.search_angle(packs))
        fut_gh = ex.submit(run_github_telemetry, topic, repos)
        fut_hn = ex.submit(run_hn_algolia, topic)
        fut_so = ex.submit(run_stackoverflow, topic)
        fut_lob = ex.submit(run_lobsters, topic)
        fut_reg = ex.submit(run_registries_eol_osv, packages, products)
        fut_arx = ex.submit(run_arxiv_direct, topic)

        def _sweep_after_searx() -> dict[str, Any]:
            concurrent.futures.wait([fut_searx])  # one SearXNG client at a time keeps upstream engines unblocked
            return ds.run_trusted_sweep(topic, packs, args.depth, SEARXNG_URL)

        fut_sweep = ex.submit(_sweep_after_searx)
        fut_feeds = ex.submit(ds.run_global_feeds, topic, packs, args.depth)
        fut_cards = ex.submit(ds.run_scorecards, repos)

        searx = safe_future(fut_searx, {"engine": "searxng", "ok": False, "elapsed_s": 0.0, "items": [], "domains": [], "error": ""})
        argo = safe_future(fut_argo, {"engine": "argo", "ok": False, "elapsed_s": 0.0, "items": [], "engines_used": [], "error": ""})
        gh = safe_future(fut_gh, {"engine": "github", "ok": False, "elapsed_s": 0.0, "repos": [], "similar_tools": [], "total_stars": 0, "total_open_issues": 0, "error": ""})
        ar = safe_future(fut_ar, {"engine": "agent-reach", "ok": False, "elapsed_s": 0.0, "youtube": [], "reddit": [], "web": [], "errors": []})
        hn = safe_future(fut_hn, {"engine": "hackernews", "ok": False, "elapsed_s": 0.0, "items": [], "points": 0, "comments": 0})
        so = safe_future(fut_so, {"engine": "stackoverflow", "ok": False, "elapsed_s": 0.0, "items": [], "votes": 0})
        lob = safe_future(fut_lob, {"engine": "lobsters", "ok": False, "elapsed_s": 0.0, "items": [], "votes": 0})
        reg = safe_future(fut_reg, {"engine": "registries-eol-osv", "ok": False, "elapsed_s": 0.0, "packages": [], "eol": [], "eol_alerts": [], "advisories": []})
        arx = safe_future(fut_arx, {"engine": "arxiv", "ok": False, "elapsed_s": 0.0, "items": []})

        sweep = safe_future(fut_sweep, {"engine": "trusted-sweep", "ok": False, "elapsed_s": 0.0, "queries": 0, "items": [], "regions": {}, "sites": 0, "errors": ["sweep crashed"]})
        feeds = safe_future(fut_feeds, {"engine": "global-feeds", "ok": False, "elapsed_s": 0.0, "items": [], "feeds": [], "errors": ["feeds crashed"]})
        try:
            cards: list[dict[str, Any]] = fut_cards.result()
        except Exception:
            cards = []
        sec = safe_future(ex.submit(ds.security_enrich, reg.get("advisories", [])), {"cves": 0, "kev": [], "errors": ["security enrichment crashed"]})

        candidate_urls: list[str] = []
        for r in gh.get("repos", [])[:3]:
            if r.get("homepage") and r["homepage"].startswith("http"):
                candidate_urls.append(r["homepage"])
        found_urls: list[str] = []
        for it in searx.get("items", []):
            if it.get("recent_query"):
                found_urls.append(it["url"])
        for it in argo.get("items", []):
            found_urls.append(it["url"])
        for it in searx.get("items", []):
            found_urls.append(it["url"])
        for it in sweep.get("items", []):
            found_urls.append(it["url"])
        candidate_urls.extend(ds.rank_candidates(found_urls))  # trusted registry pages are scraped first

        max_scrape = 3 if args.depth == "quick" else (5 if args.depth == "standard" else 7)
        fc = run_local_firecrawl_scrape(candidate_urls, max_pages=max_scrape)

        l30 = safe_future(fut_l30, {"engine": "last30days", "ok": False, "elapsed_s": 0.0, "stats": {}, "quotes": [], "clusters_excerpt": "", "raw_file": "", "error": ""})

    # Deduplicated combined web list
    web_items: list[dict[str, Any]] = []
    seen_web: set[str] = set()
    for src_lbl, arr in (
        ("Argo", argo.get("items", [])[:8]),
        ("SearXNG", searx.get("items", [])[:15]),
        ("Agent-Reach", ar.get("web", [])[:6]),
        ("Trusted sweep", sweep.get("items", [])[:24]),
    ):
        for it in arr:
            u = canonical_url(it.get("url") or "")
            if not u or u in seen_web:
                continue
            seen_web.add(u)
            web_items.append({
                "source": src_lbl,
                "title": it.get("title") or domain_of(u),
                "url": u,
                "domain": domain_of(u),
                "date": str(it.get("date") or "")[:10],
                "snippet": (it.get("snippet") or it.get("text") or "")[:240],
            })
    ds.annotate(web_items)
    region_spread = ds.region_spread(web_items + feeds.get("items", []))
    related = ds.library_recall(topic, out_dir, exclude_stem=f"{slug}-{TODAY_STR}")

    all_dates: list[str] = []
    for r in gh.get("repos", []):
        all_dates.append(r.get("pushed_at", ""))
        all_dates.append(r.get("latest_release_date", ""))
    for arr in (hn.get("items", []), so.get("items", []), lob.get("items", []), web_items, arx.get("items", []), ar.get("reddit", []), ar.get("youtube", []), feeds.get("items", [])):
        for it in arr:
            all_dates.append(it.get("date", ""))
    for p in reg.get("packages", []):
        all_dates.append(p.get("release_date", ""))

    freshness = compute_freshness(all_dates)
    elapsed_total = round(time.time() - t_start, 1)

    degraded: list[str] = []
    def _short(x: Any) -> str:
        return re.sub(r"\s+", " ", str(x or "")).strip()[:110]
    if fut_l30 is not None and not l30.get("ok"):
        degraded.append(f"last30days — {_short(l30.get('error')) or 'no results'}")
    for name, res in (("Argo Search", argo), ("SearXNG", searx), ("GitHub CLI", gh)):
        if not res.get("ok"):
            degraded.append(f"{name} — {_short(res.get('error')) or 'no results'}")
    if ar.get("errors"):
        degraded.append(f"Agent-Reach — {_short('; '.join(ar['errors'][:2]))}")
    if not fc.get("ok"):
        degraded.append(f"Firecrawl local — {_short('; '.join(fc.get('errors', [])[:2])) or 'no pages'}")
    for name, res in (("Hacker News", hn), ("Stack Overflow", so), ("Lobste.rs", lob), ("arXiv", arx)):
        if name == "arXiv" and res.get("reachable"):
            continue  # reachable but no relevant papers is an accurate empty result
        if not res.get("ok"):
            degraded.append(f"{name} — no results")
    if (packages or products) and not reg.get("ok"):
        degraded.append("Registries/EOL/OSV — no results")
    if sweep.get("errors"):
        degraded.append(f"Trusted worldwide sweep — {_short('; '.join(sweep['errors'][:2]))}")
    if feeds.get("errors"):
        degraded.append(f"Regional feeds — {_short('; '.join(feeds['errors'][:3]))}")
    if sec.get("errors"):
        degraded.append(f"Exploit signals — {_short('; '.join(sec['errors'][:2]))}")

    extra_lines: list[str] = []
    if sweep.get("items"):
        spread_txt = ", ".join(f"{r} {c}" for r, c in sweep["regions"].items())
        extra_lines.append(f"├─ 🌍 Trusted worldwide sweep: {len(sweep['items'])} hits from {sweep['sites']} registry sites │ {spread_txt}")
    live_feeds = [f for f in feeds.get("feeds", []) if f.get("count")]
    if live_feeds:
        extra_lines.append(f"├─ 🗺️ Regional feeds: {len(feeds['items'])} items │ " + ", ".join(f"{f['name']} {f['count']}" for f in live_feeds))
    if sec.get("cves"):
        extra_lines.append(f"├─ 🧪 Exploit signals: {sec['cves']} CVEs scored with EPSS │ {len(sec.get('kev', []))} listed in CISA KEV")
    if cards:
        extra_lines.append("├─ 🏅 OpenSSF Scorecard: " + ", ".join(f"{c['repo']} {c['score']}/10" for c in cards[:4]))
    if related:
        extra_lines.append(f"├─ 📚 Related library reports: {len(related)} │ " + "; ".join(r["title"][:48] for r in related[:2]))
    extra_lines.append(f"├─ 🧭 Source packs: {', '.join(packs)} (matched by {pack_info['matched_by']})")

    telemetry_tree, voices = build_telemetry_tree(
        l30, ar, argo, searx, fc, gh, hn, so, lob, reg, arx, freshness, raw_md_path, html_path, degraded, extra_lines
    )

    # Layer 4: Raw Markdown Dossier
    md_parts: list[str] = [
        f"# devdeep Raw Research Dossier: {topic}",
        f"- **Generated (UTC):** {NOW_UTC.strftime('%Y-%m-%d %H:%M UTC')}",
        f"- **Depth:** `{args.depth}` | **Cost:** `$0.00` (100% free local, self-hosted & keyless engines) | **Elapsed:** `{elapsed_total}s`",
        f"- **Synthesis model:** {args.model or 'the AI model selected in the agent session'} (engine makes no LLM calls; paid/LLM credentials stripped from every engine subprocess)",
        "",
        "## 1. Update-Sensitive Truth (Versions, Releases, EOL & Security)",
    ]
    if reg.get("packages"):
        md_parts.append("\n### Package Registries (Live)")
        md_parts.append("| Ecosystem | Package | Latest Version | Release Date | Downloads / Note | Registry URL |")
        md_parts.append("|---|---|---|---|---|---|")
        for p in reg["packages"]:
            dl = p.get("monthly_downloads") or p.get("recent_downloads") or p.get("requires_python") or "-"
            dl_s = f"{dl:,}/mo" if isinstance(dl, int) and dl > 0 else str(dl)
            md_parts.append(f"| {p['ecosystem']} | `{p['name']}` | **{p['latest_version']}** | {p['release_date']} | {dl_s} | {p['url']} |")

    if reg.get("eol"):
        md_parts.append("\n### Support Cycles & End-of-Life (`endoflife.date`)")
        for e in reg["eol"]:
            cyc_txt = " | ".join(
                f"`{c['cycle']}` (latest `{c['latest']}`, rel {c['releaseDate']}, EOL `{c['eol']}` [{c['status'].upper()}]{' LTS' if c['lts'] else ''})"
                for c in e["cycles"]
            )
            md_parts.append(f"- **{e['product']}** ({e['url']}): {cyc_txt}")

    md_parts.append("\n### Security Advisories (`OSV.dev`)")
    if reg.get("advisories"):
        for a in reg["advisories"]:
            al = f" ({', '.join(a['aliases'])})" if a.get("aliases") else ""
            risk = f" EPSS {a['epss']:.3f} (percentile {a['epss_percentile']:.0%})." if "epss" in a else ""
            risk += " **Listed in CISA KEV (exploited in the wild).**" if a.get("kev") else ""
            md_parts.append(f"- ⚠️ **{a['id']}**{al} on `{a['package']}@{a['version_checked']}` (mod {a['modified']}): {a['summary']}{risk} — {a['url']}")
    else:
        md_parts.append("- No active OSV.dev advisories returned for the explicitly checked latest package versions.")

    if gh.get("repos"):
        md_parts.append("\n## 2. GitHub Live Telemetry & Similar Tools / Alternatives")
        md_parts.append("| Repository | Stars | Forks | Open Issues | Last Push | Latest Release | License | Homepage / Docs |")
        md_parts.append("|---|---:|---:|---:|---|---|---|---|")
        for r in gh["similar_tools"]:
            rel_col = f"`{r['latest_release']}` ({r['latest_release_date']})" if r.get("latest_release") else "-"
            hp = r["homepage"] or r["url"]
            md_parts.append(
                f"| [{r['repo']}]({r['url']}) | {r['stars']:,} | {r['forks']:,} | {r['open_issues']:,} | "
                f"{r['pushed_at']} | {rel_col} | {r['license']} | {hp} |"
            )
        md_parts.append("")
        for r in gh["repos"][:4]:
            if r.get("release_notes_excerpt"):
                md_parts.append(f"- **{r['repo']} `{r['latest_release']}` ({r['latest_release_date']})**: {r['release_notes_excerpt']}")

    if cards:
        md_parts.append("\n### OpenSSF Scorecard (`deps.dev`)")
        for c in cards:
            weak = f"; weakest checks: {', '.join(c['weak_checks'])}" if c.get("weak_checks") else ""
            md_parts.append(f"- **{c['repo']}**: {c['score']}/10 (scored {c['date']}){weak} — {c['url']}")

    if l30.get("clusters_excerpt"):
        md_parts.append("\n## 3. Community Pulse (`last30days` $0 Keyless Mode)")
        md_parts.append(l30["clusters_excerpt"][:3500])
    if l30.get("quotes"):
        md_parts.append("\n### Top Community Quotes (`last30days`)")
        md_parts.extend(l30["quotes"])

    if ar.get("reddit") or ar.get("youtube"):
        md_parts.append("\n## 4. Local Platform Pulls (`Agent-Reach`)")
        for it in ar.get("reddit", [])[:5]:
            md_parts.append(f"- [Reddit] **{it['title']}** ({it['date']}) — {it['url']}\n  > {it['text'][:240]}")
        for it in ar.get("youtube", [])[:5]:
            md_parts.append(f"- [YouTube] **{it['title']}** by {it['author']} ({it['views']:,} views) — {it['url']}")

    if hn.get("items"):
        md_parts.append("\n## 5. Hacker News Engineering Discussions")
        for it in hn["items"][:10]:
            md_parts.append(f"- ({it['date']}, {it['points']} pts, {it['comments']} cmts) [{it['title']}]({it['url']})")

    if so.get("items") or lob.get("items"):
        md_parts.append("\n## 6. Stack Overflow & Lobste.rs")
        for it in lob.get("items", [])[:6]:
            md_parts.append(f"- [Lobste.rs] ({it['date']}, {it['score']} votes, {it['comments']} cmts) [{it['title']}]({it['url']})")
        for it in so.get("items", [])[:6]:
            md_parts.append(f"- [Stack Overflow] ({it['date']}, score {it['score']}, {it['answers']} ans) [{it['title']}]({it['url']})")

    if web_items:
        md_parts.append("\n## 7. Multi-Engine Open Web (`Argo` + Local `SearXNG` + `Agent-Reach`)")
        for it in web_items[:18]:
            d_str = f" ({it['date']})" if it.get("date") else ""
            md_parts.append(f"- [{it['source']}]{d_str} [{it['title']}]({it['url']}) — {it['snippet'][:180]}")

    if fc.get("pages"):
        md_parts.append("\n## 8. Full-Page JS-Rendered Extractions (Local Docker `Firecrawl` $0)")
        for p in fc["pages"]:
            md_parts.append(f"\n### {p['title'] or p['domain']} (`{p['backend']}`, {p['chars']:,} chars)\nURL: {p['url']}\n\n{p['excerpt'][:1200]}")

    if arx.get("items"):
        md_parts.append("\n## 9. arXiv Recent Papers")
        for it in arx["items"][:5]:
            md_parts.append(f"- ({it['date']}) [{it['title']}]({it['url']}) — {it['summary'][:180]}")

    if sweep.get("items"):
        md_parts.append("\n## 10. Trusted Worldwide Sources (registry sweep)")
        md_parts.append(f"Source packs: {', '.join(packs)}. Region spread of all trusted hits: " + (", ".join(f"{r} {c}" for r, c in region_spread.items()) or "none") + ".")
        for it in sweep["items"][:30]:
            d_str = f" ({it['date']})" if it.get("date") else ""
            lang = f", {it['lang']}" if it.get("lang") not in ("", "en") else ""
            md_parts.append(f"- [{it['region']} · {it['site']} · tier {it['tier']}{lang}]{d_str} [{it['title']}]({it['url']}) — {it['snippet'][:180]}")

    if feeds.get("items"):
        md_parts.append("\n## 11. Regional Developer Communities & Knowledge Feeds")
        for it in feeds["items"]:
            bits = [b for b in (it.get("date"), f"score {it['score']:,}" if it.get("score") else "", it.get("note")) if b]
            lang = f", {it['lang']}" if it.get("lang") not in ("", "en") else ""
            md_parts.append(f"- [{it['source']} · {it['region']}{lang}] [{it['title']}]({it['url']})" + (f" — {'; '.join(bits)}" if bits else ""))

    if related:
        md_parts.append("\n## 12. Related Reports in the Local Library")
        md_parts.append("Read these before synthesizing; reuse what still holds and state what this run changes.")
        for r in related:
            md_parts.append(f"- ({r['date']}) **{r['title']}** — {r['path']} (shared terms: {', '.join(r['shared'])})")

    md_parts.append("\n## 13. Engine Telemetry Tree\n")
    md_parts.append("```text\n" + telemetry_tree + "\n```")

    full_md = "\n".join(md_parts)
    raw_md_path.write_text(full_md, encoding="utf-8")

    # Layer 4: Complete Structured JSON Payload
    full_json: dict[str, Any] = {
        "schema": "devdeep.raw.v3",
        "topic": topic,
        "slug": slug,
        "date": TODAY_STR,
        "generated_utc": NOW_UTC.isoformat(),
        "depth": args.depth,
        "elapsed_s": elapsed_total,
        "cost_usd": 0.0,
        "synthesis_model": args.model or "",
        "llm_calls_by_engine": 0,
        "credentials_stripped": len(stripped_credential_names()),
        "degraded": degraded,
        "paths": {
            "raw_md": str(raw_md_path),
            "json": str(json_path),
            "html": str(html_path) if html_path else "",
        },
        "freshness": freshness,
        "voices": voices,
        "packages": reg.get("packages", []),
        "eol": reg.get("eol", []),
        "eol_alerts": reg.get("eol_alerts", []),
        "advisories": reg.get("advisories", []),
        "github": {
            "repos": gh.get("repos", []),
            "similar_tools": gh.get("similar_tools", []),
            "total_stars": gh.get("total_stars", 0),
            "total_open_issues": gh.get("total_open_issues", 0),
        },
        "community": {
            "last30days_stats": l30.get("stats", {}),
            "quotes": l30.get("quotes", []),
            "clusters_excerpt": l30.get("clusters_excerpt", ""),
            "reddit": ar.get("reddit", []),
            "youtube": ar.get("youtube", []),
            "hn": hn.get("items", []),
            "stackoverflow": so.get("items", []),
            "lobsters": lob.get("items", []),
        },
        "web": web_items,
        "firecrawl_pages": fc.get("pages", []),
        "arxiv": arx.get("items", []),
        "packs": packs,
        "packs_matched_by": pack_info["matched_by"],
        "subreddits": subreddits,
        "trusted": {"queries": sweep.get("queries", 0), "sites": sweep.get("sites", 0), "regions": sweep.get("regions", {}), "items": sweep.get("items", [])},
        "feeds": {"sources": feeds.get("feeds", []), "items": feeds.get("items", [])},
        "region_spread": region_spread,
        "scorecards": cards,
        "exploit_signals": {"cves": sec.get("cves", 0), "kev": sec.get("kev", [])},
        "related_reports": related,
        "engines": {
            "last30days": {"ok": l30["ok"], "elapsed_s": l30.get("elapsed_s", 0), "error": l30.get("error", ""), "raw_file": l30.get("raw_file", "")},
            "argo": {"ok": argo["ok"], "elapsed_s": argo["elapsed_s"], "count": len(argo["items"]), "error": argo.get("error", "")},
            "agent_reach": {"ok": ar["ok"], "elapsed_s": ar["elapsed_s"], "count": len(ar["reddit"]) + len(ar["youtube"]) + len(ar["web"]), "errors": ar.get("errors", [])},
            "searxng": {"ok": searx["ok"], "elapsed_s": searx["elapsed_s"], "count": len(searx["items"]), "error": searx.get("error", "")},
            "firecrawl_local": {"ok": fc["ok"], "elapsed_s": fc["elapsed_s"], "count": len(fc["pages"]), "errors": fc.get("errors", [])},
            "github": {"ok": gh["ok"], "elapsed_s": gh["elapsed_s"], "count": len(gh["repos"]), "error": gh.get("error", "")},
            "hn": {"ok": hn["ok"], "elapsed_s": hn["elapsed_s"], "count": len(hn["items"])},
            "stackoverflow": {"ok": so["ok"], "elapsed_s": so["elapsed_s"], "count": len(so["items"])},
            "lobsters": {"ok": lob["ok"], "elapsed_s": lob["elapsed_s"], "count": len(lob["items"])},
            "registries_eol_osv": {"ok": reg["ok"], "elapsed_s": reg["elapsed_s"], "packages": len(reg["packages"]), "eol": len(reg["eol"]), "advisories": len(reg["advisories"])},
            "arxiv": {"ok": arx["ok"], "elapsed_s": arx["elapsed_s"], "count": len(arx["items"])},
            "trusted_sweep": {"ok": sweep["ok"], "elapsed_s": sweep["elapsed_s"], "count": len(sweep["items"]), "errors": sweep.get("errors", [])},
            "global_feeds": {"ok": feeds["ok"], "elapsed_s": feeds["elapsed_s"], "count": len(feeds["items"]), "errors": feeds.get("errors", [])},
        },
        "telemetry_tree": telemetry_tree,
    }
    json_path.write_text(json.dumps(full_json, indent=2, ensure_ascii=False), encoding="utf-8")

    # Layer 2: Auto-render responsive visual HTML report + update local library index
    if html_path:
        renderer = Path(__file__).with_name("render_report.py")
        if renderer.exists():
            try:
                subprocess.run(
                    [sys.executable, str(renderer), "--raw", str(json_path), "--out", str(html_path), "--update-index"],
                    check=True,
                    capture_output=True,
                    env=clean_env(),
                    timeout=60,
                )
            except Exception as e:
                print(f"[devdeep] Visual renderer warning: {e}", file=sys.stderr)

    print(full_md[:18000])
    if len(full_md) > 18000:
        print(f"\n[... truncated for stdout; full dossier saved to {raw_md_path} ...]\n")
        print("```text\n" + telemetry_tree + "\n```")

    if args.open and html_path and html_path.exists():
        try:
            if sys.platform == "win32":
                os.startfile(str(html_path))  # type: ignore[attr-defined]
            else:
                webbrowser.open(html_path.as_uri())
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
