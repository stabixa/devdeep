#!/usr/bin/env python3
"""devdeep trusted-source layer.

A worldwide registry of trusted developer sources (sources.json), topic-pack
classification, a throttled SearXNG `site:` sweep across regions, keyless regional
feeds, security enrichment (EPSS, CISA KEV, OpenSSF Scorecard) and recall of earlier
reports in the local library. Standard library only. Makes no LLM calls.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import email.utils
import gzip
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

USER_AGENT = "devdeep/3.0 (+local-free-orchestrator)"
REGISTRY_PATH = Path(__file__).with_name("sources.json")

# Regions are swept in this order so a small query budget still leaves North America
# (already dominant in every general search engine) for last.
REGION_ORDER = ["eu", "asia", "africa", "oceania", "latam", "mena", "global", "na"]
SWEEP_BUDGET = {"quick": 6, "standard": 8, "deep": 14}
SWEEP_GROUP = 4
SWEEP_DELAY_S = 0.7
FEED_ITEMS = {"quick": 3, "standard": 4, "deep": 6}

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "compare", "comparison", "deep", "do", "does",
    "for", "from", "how", "in", "is", "it", "latest", "of", "on", "or", "research", "should", "the", "to", "use",
    "using", "versus", "vs", "what", "when", "which", "why", "with", "without", "2024", "2025", "2026", "2027",
}

_REGISTRY: dict[str, Any] | None = None


# ---------------------------------------------------------------- http


def fetch(url: str, timeout: float = 12, payload: Any = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, str]:
    """GET (or POST when payload is given). Returns (status, body, error); status 0 means no response."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, application/xml;q=0.9, */*;q=0.5"}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(8_000_000)
            if body[:2] == b"\x1f\x8b":
                body = gzip.decompress(body)
            return resp.status, body, ""
    except urllib.error.HTTPError as e:
        return e.code, b"", f"HTTP {e.code}"
    except Exception as e:  # DNS, TLS, timeout, reset
        return 0, b"", f"{type(e).__name__}: {str(e)[:80]}"


def fetch_json(url: str, **kw: Any) -> tuple[int, Any, str]:
    code, body, err = fetch(url, **kw)
    if code != 200:
        return code, None, err or f"HTTP {code}"
    try:
        return code, json.loads(body.decode("utf-8", errors="replace")), ""
    except ValueError:
        return code, None, "invalid JSON"


# ---------------------------------------------------------------- registry and profile


def profile_path() -> Path:
    return Path(os.environ.get("DEVDEEP_PROFILE") or Path.home() / ".config" / "devdeep" / "profile.json")


def load_profile() -> dict[str, Any]:
    """The user's local focus profile (written by build_profile.py). Empty when absent."""
    try:
        data = json.loads(profile_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_registry(path: str | Path | None = None, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Registry with `packs`, `regions`, `sites` and a `by_domain` index. Profile `extra_sites` are merged in."""
    global _REGISTRY
    if _REGISTRY is not None and path is None and profile is None:
        return _REGISTRY
    data = json.loads(Path(path or REGISTRY_PATH).read_text(encoding="utf-8"))
    sites = list(data["sites"])
    known = {s["d"] for s in sites}
    for s in (load_profile() if profile is None else profile).get("extra_sites", []):
        if isinstance(s, dict) and s.get("d") and s["d"] not in known and s.get("r") in data["regions"]:
            sites.append({"d": s["d"], "n": s.get("n") or s["d"], "r": s["r"], "t": int(s.get("t") or 2),
                          "p": [p for p in s.get("p", ["general"]) if p in data["packs"]] or ["general"]})
            known.add(s["d"])
    data["sites"] = sites
    data["by_domain"] = {s["d"]: s for s in sites}
    if path is None and profile is None:
        _REGISTRY = data
    return data


def host_of(url_or_domain: str) -> str:
    s = (url_or_domain or "").strip().lower()
    if "://" in s:
        s = urllib.parse.urlparse(s).netloc
    s = s.split("/")[0].split(":")[0]
    return s[4:] if s.startswith("www.") else s


def trust_info(url_or_domain: str, registry: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Registry entry for a URL or domain, matching the most specific registered suffix."""
    by_domain = (registry or load_registry())["by_domain"]
    labels = host_of(url_or_domain).split(".")
    for i in range(0, max(len(labels) - 1, 1)):
        hit = by_domain.get(".".join(labels[i:]))
        if hit:
            return hit
    return None


def tokens_of(text: str, limit: int = 0) -> list[str]:
    """Lower-cased topic terms without stop words, order preserved, duplicates removed."""
    out: list[str] = []
    for w in re.findall(r"[a-z0-9][a-z0-9.+#/_-]*", (text or "").lower()):
        w = w.strip("./_-")
        if len(w) < 2 or w in STOP_WORDS or w in out:
            continue
        out.append(w)
    return out[:limit] if limit else out


def _kw_in(kw: str, text: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", text) is not None


def classify_topic(topic: str, profile: dict[str, Any] | None = None, max_packs: int = 3) -> dict[str, Any]:
    """Map a topic to source packs. Falls back to the profile's focus packs when the topic names none."""
    reg = load_registry()
    profile = load_profile() if profile is None else profile
    text = " " + re.sub(r"\s+", " ", (topic or "").lower()) + " "
    weights = profile.get("pack_weights") or {}
    scores: dict[str, float] = {}
    first: dict[str, int] = {}
    for name, pack in reg["packs"].items():
        matched = [kw for kw in pack["kw"] if _kw_in(kw, text)]
        if matched:
            # multi-word keywords are more specific, so they weigh more
            scores[name] = sum(1 + 0.5 * kw.count(" ") for kw in matched)
            first[name] = min(text.find(kw) for kw in matched)
    # equal scores: the pack named first in the topic leads, then the pack the profile uses most
    packs = sorted(scores, key=lambda k: (-scores[k], first[k], -float(weights.get(k) or 0), k))[:max_packs]
    matched_by = "topic"
    if not packs:
        packs = [p for p in profile.get("focus_packs", []) if p in reg["packs"] and p != "general"][:max_packs]
        matched_by = "profile" if packs else "default"
    if "general" not in packs:
        packs.append("general")
    return {"packs": packs, "matched_by": matched_by, "scores": scores}


def subreddits_for(packs: list[str], profile: dict[str, Any] | None = None, limit: int = 6) -> list[str]:
    reg = load_registry()
    profile = load_profile() if profile is None else profile
    out: list[str] = []
    pools = [reg["packs"][p]["subs"] for p in packs if p in reg["packs"]]
    for i in range(max((len(x) for x in pools), default=0)):
        for pool in pools:
            if i < len(pool) and pool[i] not in out:
                out.append(pool[i])
    for s in profile.get("subreddits", []):
        if s not in out:
            out.append(s)
    return out[:limit]


def search_angle(packs: list[str]) -> str:
    """Technical qualifier for the second web query, taken from the leading pack."""
    reg = load_registry()
    return reg["packs"].get(packs[0] if packs else "general", reg["packs"]["general"])["angle"]


# ---------------------------------------------------------------- trusted worldwide sweep


def plan_sweep(topic: str, packs: list[str], depth: str = "standard") -> list[dict[str, Any]]:
    """Query plan: groups of registry sites per region, pack-specific sites first, regions round-robin."""
    reg = load_registry()
    core = " ".join(tokens_of(topic, 4)) or topic.strip()
    specific = [p for p in packs if p != "general"]

    def groups(pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_region: dict[str, list[dict[str, Any]]] = {}
        for s in pool:
            by_region.setdefault(s["r"], []).append(s)
        plan: list[dict[str, Any]] = []
        rnd = 0
        while True:
            added = False
            for r in REGION_ORDER:
                chunk = by_region.get(r, [])[rnd * SWEEP_GROUP:(rnd + 1) * SWEEP_GROUP]
                if chunk:
                    doms = [s["d"] for s in chunk]
                    plan.append({"region": r, "sites": doms, "query": core + " " + " OR ".join("site:" + d for d in doms)})
                    added = True
            if not added:
                return plan
            rnd += 1

    def rank(s: dict[str, Any]) -> tuple[int, int, str]:
        return (min(packs.index(p) for p in s["p"] if p in packs), s["t"], s["d"])

    editorial = [s for s in reg["sites"] if s["t"] <= 2]  # tier 3 communities are read through their own APIs
    first = sorted((s for s in editorial if set(s["p"]) & set(specific)), key=rank)
    rest = sorted((s for s in editorial if "general" in s["p"] and not set(s["p"]) & set(specific)), key=lambda s: (s["t"], s["d"]))
    return (groups(first) + groups(rest))[:SWEEP_BUDGET.get(depth, 8)]


def run_trusted_sweep(topic: str, packs: list[str], depth: str, searx_url: str,
                      delay: float = SWEEP_DELAY_S, fetcher: Callable[..., tuple[int, Any, str]] = fetch_json) -> dict[str, Any]:
    """Run the plan one query at a time against SearXNG and keep only results on registry tier 1-2 sites."""
    t0 = time.time()
    plan = plan_sweep(topic, packs, depth)
    out: dict[str, Any] = {"engine": "trusted-sweep", "ok": False, "elapsed_s": 0.0, "queries": len(plan), "items": [],
                           "regions": {}, "sites": 0, "errors": []}
    terms = tokens_of(topic, 4)
    seen: set[str] = set()
    per_site: dict[str, int] = {}
    failures = 0
    for i, step in enumerate(plan):
        if i:
            time.sleep(delay)
        url = searx_url.rstrip("/") + "/search?" + urllib.parse.urlencode({"q": step["query"], "format": "json"})
        code, data, err = fetcher(url, timeout=20)
        if not isinstance(data, dict):
            out["errors"].append(f"{step['region']}: {err or code}")
            failures += 1
            if failures == 2:
                break  # two failures in a row: SearXNG is down or overloaded, so the rest would fail the same way
            continue
        failures = 0
        for r in data.get("results") or []:
            u = str(r.get("url") or "")
            site = trust_info(u)
            if not site or site["t"] > 2 or u in seen or per_site.get(site["d"], 0) >= 3:
                continue
            title = html.unescape(str(r.get("title") or "")).strip()
            snippet = re.sub(r"\s+", " ", html.unescape(str(r.get("content") or ""))).strip()
            blob = (title + " " + snippet + " " + u).lower()
            if not _has_term(blob, terms, 2):  # one shared word is noise ("cache" alone); two tie the page to the topic
                continue
            seen.add(u)
            per_site[site["d"]] = per_site.get(site["d"], 0) + 1
            out["items"].append({"title": title or site["n"], "url": u, "domain": site["d"], "site": site["n"],
                                 "region": site["r"], "country": site.get("c", ""), "tier": site["t"],
                                 "lang": site.get("l", "en"), "date": str(r.get("publishedDate") or "")[:10],
                                 "snippet": snippet[:240]})
    out["items"].sort(key=lambda it: (it["tier"], REGION_ORDER.index(it["region"])))
    out["items"] = out["items"][:40]
    out["regions"] = region_spread(out["items"])
    out["sites"] = len({it["domain"] for it in out["items"]})
    out["ok"] = bool(out["items"])
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


# ---------------------------------------------------------------- keyless regional feeds


def _has_term(text: str, terms: list[str], need: int = 1) -> bool:
    low = (text or "").lower()
    return sum(1 for t in terms if t in low) >= min(need, len(terms))


def _feed_qiita(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(" ".join("title:" + t for t in terms[:2]))
    code, data, err = fetch_json(f"https://qiita.com/api/v2/items?per_page=20&query={q}")
    if not isinstance(data, list):
        raise RuntimeError(err)
    rows = [d for d in data if _has_term(d.get("title", ""), terms)]
    rows.sort(key=lambda d: -int(d.get("likes_count") or 0))
    return [{"title": d["title"], "url": d["url"], "date": str(d.get("created_at") or "")[:10],
             "score": int(d.get("likes_count") or 0)} for d in rows[:n]]


def _feed_zenn(terms: list[str], n: int) -> list[dict[str, Any]]:
    code, data, err = fetch_json("https://zenn.dev/api/search?source=articles&q=" + urllib.parse.quote(terms[0]))
    if not isinstance(data, dict):
        raise RuntimeError(err)
    rows = sorted(data.get("articles") or [], key=lambda d: -int(d.get("liked_count") or 0))
    return [{"title": d.get("title", ""), "url": "https://zenn.dev" + str(d.get("path") or ""),
             "date": str(d.get("published_at") or "")[:10], "score": int(d.get("liked_count") or 0)} for d in rows[:n]]


def _feed_juejin(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(" ".join(terms[:2]))
    code, data, err = fetch_json(f"https://api.juejin.cn/search_api/v1/search?query={q}&id_type=2&limit=20")
    if not isinstance(data, dict):
        raise RuntimeError(err)
    out = []
    for d in data.get("data") or []:
        info = ((d.get("result_model") or {}).get("article_info")) or {}
        title = re.sub(r"</?em>", "", str(info.get("title") or ""))
        aid = (d.get("result_model") or {}).get("article_id") or info.get("article_id")
        if not title or not aid or not _has_term(title, terms):
            continue
        ts = int(info.get("ctime") or 0)
        out.append({"title": title, "url": f"https://juejin.cn/post/{aid}",
                    "date": dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d") if ts else "",
                    "score": int(info.get("digg_count") or 0)})
    return sorted(out, key=lambda x: -x["score"])[:n]


def _feed_habr(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(" ".join(terms[:2]))
    code, body, err = fetch(f"https://habr.com/ru/rss/search/?q={q}&order=relevance&target_type=posts&hl=en")
    if code != 200:
        raise RuntimeError(err)
    out = []
    for item in re.findall(r"<item>(.*?)</item>", body.decode("utf-8", errors="replace"), flags=re.S):
        def tag(name: str) -> str:
            m = re.search(rf"<{name}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{name}>", item, flags=re.S)
            return html.unescape(m.group(1).strip()) if m else ""
        date = ""
        try:
            date = email.utils.parsedate_to_datetime(tag("pubDate")).strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            pass
        link = tag("link").split("?")[0]
        if tag("title") and link:
            out.append({"title": tag("title"), "url": link, "date": date, "score": 0})
    return out[:n]


def _feed_lemmy(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(terms[0])
    code, data, err = fetch_json(f"https://programming.dev/api/v3/search?type_=Posts&sort=TopAll&limit=20&q={q}")
    if not isinstance(data, dict):
        raise RuntimeError(err)
    out = []
    for d in data.get("posts") or []:
        post = d.get("post") or {}
        if post.get("name") and _has_term(post["name"], terms):
            out.append({"title": post["name"], "url": post.get("ap_id") or "", "date": str(post.get("published") or "")[:10],
                        "score": int((d.get("counts") or {}).get("score") or 0)})
    return out[:n]


def _feed_stackexchange(site: str) -> Callable[[list[str], int], list[dict[str, Any]]]:
    def run(terms: list[str], n: int) -> list[dict[str, Any]]:
        q = urllib.parse.quote(" ".join(terms[:3]))
        code, data, err = fetch_json("https://api.stackexchange.com/2.3/search/advanced?order=desc&sort=relevance"
                                     f"&pagesize={n}&site={site}&q={q}")
        if not isinstance(data, dict):
            raise RuntimeError(err)
        return [{"title": html.unescape(d.get("title", "")), "url": d.get("link", ""),
                 "date": dt.datetime.fromtimestamp(int(d.get("creation_date") or 0), dt.timezone.utc).strftime("%Y-%m-%d"),
                 "score": int(d.get("score") or 0)} for d in (data.get("items") or [])[:n]]
    return run


def _feed_gitlab(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(terms[0])
    code, data, err = fetch_json(f"https://gitlab.com/api/v4/projects?per_page=10&order_by=star_count&search={q}")
    if not isinstance(data, list):
        raise RuntimeError(err)
    return [{"title": d.get("path_with_namespace", ""), "url": d.get("web_url", ""),
             "date": str(d.get("last_activity_at") or "")[:10], "score": int(d.get("star_count") or 0),
             "note": (d.get("description") or "")[:140]} for d in data if int(d.get("star_count") or 0) >= 20][:n]


def _feed_openalex(terms: list[str], n: int) -> list[dict[str, Any]]:
    since = (dt.date.today() - dt.timedelta(days=3 * 365)).isoformat()
    q = urllib.parse.quote(" ".join(terms[:4]))
    code, data, err = fetch_json("https://api.openalex.org/works?per-page=15&select=id,display_name,publication_date,"
                                 f"cited_by_count,doi&filter=from_publication_date:{since}&search={q}")
    if not isinstance(data, dict):
        raise RuntimeError(err)
    rows = [d for d in data.get("results") or [] if _has_term(d.get("display_name") or "", terms, need=2)]
    return [{"title": d["display_name"], "url": d.get("doi") or d.get("id") or "", "date": d.get("publication_date") or "",
             "score": int(d.get("cited_by_count") or 0)} for d in rows[:n]]


def _feed_mdn(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(" ".join(terms[:3]))
    code, data, err = fetch_json(f"https://developer.mozilla.org/api/v1/search?locale=en-US&size={n}&q={q}")
    if not isinstance(data, dict):
        raise RuntimeError(err)
    return [{"title": d.get("title", ""), "url": "https://developer.mozilla.org" + str(d.get("mdn_url") or ""), "date": "",
             "score": 0, "note": (d.get("summary") or "")[:140]} for d in (data.get("documents") or [])[:n]]


def _feed_baseline(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(terms[0])
    code, data, err = fetch_json(f"https://api.webstatus.dev/v1/features?page_size={n}&q={q}")
    if not isinstance(data, dict):
        raise RuntimeError(err)
    out = []
    for d in (data.get("data") or [])[:n]:
        base = d.get("baseline") or {}
        out.append({"title": d.get("name", ""), "url": "https://webstatus.dev/features/" + str(d.get("feature_id") or ""),
                    "date": str(base.get("low_date") or "")[:10], "score": 0,
                    "note": "Baseline: " + str(base.get("status") or "limited")})
    return out


def _feed_huggingface(terms: list[str], n: int) -> list[dict[str, Any]]:
    q = urllib.parse.quote(terms[0])
    code, data, err = fetch_json(f"https://huggingface.co/api/models?limit={n}&sort=downloads&direction=-1&search={q}")
    if not isinstance(data, list):
        raise RuntimeError(err)
    return [{"title": d.get("id", ""), "url": "https://huggingface.co/" + str(d.get("id") or ""),
             "date": str(d.get("createdAt") or "")[:10], "score": int(d.get("downloads") or 0),
             "note": f"{int(d.get('likes') or 0):,} likes"} for d in data[:n]]


def _feed_openrouter(terms: list[str], n: int) -> list[dict[str, Any]]:
    code, data, err = fetch_json("https://openrouter.ai/api/v1/models", timeout=15)
    if not isinstance(data, dict):
        raise RuntimeError(err)
    rows = [m for m in data.get("data") or [] if _has_term(str(m.get("id")) + " " + str(m.get("name")), terms)]
    rows.sort(key=lambda m: -int(m.get("created") or 0))
    out = []
    for m in rows[:n]:
        price = (m.get("pricing") or {}).get("prompt")
        try:
            note = f"{int(m.get('context_length') or 0):,} ctx, ${float(price) * 1e6:.2f}/M input tokens"
        except (TypeError, ValueError):
            note = f"{int(m.get('context_length') or 0):,} ctx"
        out.append({"title": m.get("name") or m.get("id"), "url": "https://openrouter.ai/" + str(m.get("id") or ""),
                    "date": dt.datetime.fromtimestamp(int(m.get("created") or 0), dt.timezone.utc).strftime("%Y-%m-%d"),
                    "score": 0, "note": note})
    return out


# name, region, language, function, packs that enable it (None = always), skipped on quick depth
FEEDS: list[tuple[str, str, str, Callable[[list[str], int], list[dict[str, Any]]], set[str] | None, bool]] = [
    ("Qiita", "asia", "ja", _feed_qiita, None, False),
    ("Zenn", "asia", "ja", _feed_zenn, None, False),
    ("Juejin", "asia", "zh", _feed_juejin, None, False),
    ("Habr", "eu", "ru", _feed_habr, None, False),
    ("programming.dev", "global", "en", _feed_lemmy, None, False),
    ("GitLab", "global", "en", _feed_gitlab, None, True),
    ("OpenAlex", "global", "en", _feed_openalex, None, True),
    ("MDN", "global", "en", _feed_mdn, {"web", "design", "tv"}, False),
    ("Baseline", "global", "en", _feed_baseline, {"web", "design"}, False),
    ("Hugging Face", "global", "en", _feed_huggingface, {"ai"}, False),
    ("OpenRouter", "na", "en", _feed_openrouter, {"ai"}, False),
]


def feeds_for(packs: list[str], depth: str = "standard") -> list[tuple[str, str, str, Callable[..., Any]]]:
    reg = load_registry()
    chosen = [(n, r, l, fn) for n, r, l, fn, gate, slow in FEEDS
              if (gate is None or gate & set(packs)) and not (slow and depth == "quick")]
    se_sites: list[str] = []
    for p in packs:
        for s in reg["packs"].get(p, {}).get("se", []):
            if s not in se_sites:
                se_sites.append(s)
    for s in se_sites[:2]:  # the keyless Stack Exchange quota is 300 requests a day
        chosen.append((f"Stack Exchange ({s})", "global", "en", _feed_stackexchange(s)))
    return chosen


def run_global_feeds(topic: str, packs: list[str], depth: str = "standard") -> dict[str, Any]:
    """Query each keyless feed in parallel. One failing feed never blocks the others."""
    t0 = time.time()
    terms = tokens_of(topic, 4)
    out: dict[str, Any] = {"engine": "global-feeds", "ok": False, "elapsed_s": 0.0, "items": [], "feeds": [], "errors": []}
    if not terms:
        out["errors"].append("topic has no searchable terms")
        return out
    n = FEED_ITEMS.get(depth, 4)

    def one(feed: tuple[str, str, str, Callable[..., Any]]) -> dict[str, Any]:
        name, region, lang, fn = feed
        t1 = time.time()
        try:
            items = fn(terms, n)
            err = ""
        except Exception as e:
            items, err = [], str(e)[:80] or type(e).__name__
        for it in items:
            it.update({"source": name, "region": region, "lang": lang, "domain": host_of(it.get("url", ""))})
        return {"name": name, "region": region, "ok": not err, "count": len(items), "error": err,
                "elapsed_s": round(time.time() - t1, 1), "items": [it for it in items if it.get("url")]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(one, feeds_for(packs, depth)):
            out["items"].extend(res.pop("items"))
            out["feeds"].append(res)
            if res["error"]:
                out["errors"].append(f"{res['name']}: {res['error']}")
    out["ok"] = bool(out["items"])
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


# ---------------------------------------------------------------- security enrichment


def security_enrich(advisories: list[dict[str, Any]]) -> dict[str, Any]:
    """Add EPSS exploit probability and CISA KEV status to advisories that carry a CVE id."""
    out: dict[str, Any] = {"cves": 0, "kev": [], "errors": []}
    by_cve: dict[str, list[dict[str, Any]]] = {}
    for a in advisories:
        for ident in [a.get("id", "")] + list(a.get("aliases") or []):
            if str(ident).startswith("CVE-"):
                by_cve.setdefault(ident, []).append(a)
                break
    out["cves"] = len(by_cve)
    if not by_cve:
        return out
    code, data, err = fetch_json("https://api.first.org/data/v1/epss?cve=" + ",".join(sorted(by_cve)))
    if isinstance(data, dict):
        for row in data.get("data") or []:
            for a in by_cve.get(row.get("cve"), []):
                a["cve"] = row.get("cve")
                a["epss"] = float(row.get("epss") or 0)
                a["epss_percentile"] = float(row.get("percentile") or 0)
    else:
        out["errors"].append(f"EPSS: {err}")
    code, data, err = fetch_json("https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json", timeout=25)
    if isinstance(data, dict):
        listed = {v.get("cveID") for v in data.get("vulnerabilities") or []}
        for cve, advs in by_cve.items():
            for a in advs:
                a["kev"] = cve in listed
            if cve in listed:
                out["kev"].append(cve)
    else:
        out["errors"].append(f"CISA KEV: {err}")
    return out


def run_scorecards(repos: list[str]) -> list[dict[str, Any]]:
    """OpenSSF Scorecard for GitHub repos, read from deps.dev."""
    def one(repo: str) -> dict[str, Any] | None:
        key = urllib.parse.quote("github.com/" + repo.strip("/"), safe="")
        code, data, _ = fetch_json(f"https://api.deps.dev/v3/projects/{key}")
        card = (data or {}).get("scorecard") if isinstance(data, dict) else None
        if not card:
            return None
        weak = sorted((c for c in card.get("checks") or [] if isinstance(c.get("score"), int) and 0 <= c["score"] <= 4),
                      key=lambda c: c["score"])
        return {"repo": repo, "score": card.get("overallScore"), "date": str(card.get("date") or "")[:10],
                "weak_checks": [c.get("name") for c in weak[:4]], "url": f"https://scorecard.dev/viewer/?uri=github.com/{repo}"}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        return [r for r in ex.map(one, repos[:6]) if r]


# ---------------------------------------------------------------- annotation and ranking


def annotate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach registry trust (tier, region, site name) to every item whose URL is on a registry site."""
    for it in items:
        site = trust_info(it.get("url") or it.get("domain") or "")
        if site:
            it["trust"] = {"tier": site["t"], "region": site["r"], "site": site["n"]}
    return items


def region_spread(items: list[dict[str, Any]]) -> dict[str, int]:
    spread: dict[str, int] = {}
    for it in items:
        region = it.get("region") or (it.get("trust") or {}).get("region")
        if region:
            spread[region] = spread.get(region, 0) + 1
    return {r: spread[r] for r in REGION_ORDER if r in spread}


def rank_candidates(urls: list[str]) -> list[str]:
    """Stable sort that moves tier 1-2 registry pages ahead of everything else."""
    def key(u: str) -> int:
        site = trust_info(u)
        return 0 if site and site["t"] <= 2 else 1
    return sorted(urls, key=key)


# ---------------------------------------------------------------- library recall


def _norm_tokens(text: str) -> set[str]:
    out = set()
    for t in tokens_of(text):
        t = re.sub(r"[.\-_/]", "", t)
        if len(t) > 3 and t.endswith("s"):
            t = t[:-1]
        if len(t) >= 2:
            out.add(t)
    return out


def library_recall(topic: str, save_root: str | Path, exclude_stem: str = "", limit: int = 5) -> list[dict[str, Any]]:
    """Earlier reports in the local library that share terms with this topic, best match first."""
    root = Path(save_root)
    want = _norm_tokens(topic)
    if not want or not root.is_dir():
        return []
    found: dict[str, dict[str, Any]] = {}
    for p in root.glob("*.json"):
        if p.stem == exclude_stem:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and isinstance(d.get("topic"), str) and d["topic"].strip():
            page = p.with_suffix(".html")
            stamp = re.search(r"(\d{4}-\d{2}-\d{2})", p.stem)
            found[p.stem] = {"title": str(d["topic"]), "date": str(d.get("date") or (stamp.group(1) if stamp else "")),
                             "path": str(page if page.exists() else p)}
    for p in root.glob("*.html"):
        if p.stem in found or p.stem == exclude_stem or p.name == "index.html":
            continue
        try:
            head = p.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            continue
        m = re.search(r"<title>(.*?)</title>", head, flags=re.S | re.I)
        date = re.search(r"(\d{4}-\d{2}-\d{2})", p.stem)
        if m:
            found[p.stem] = {"title": html.unescape(m.group(1)).strip(), "date": date.group(1) if date else "", "path": str(p)}
    ranked = []
    for rec in found.values():
        shared = want & _norm_tokens(rec["title"])
        score = len(shared) / len(want)
        if shared and score >= 0.25:
            ranked.append({**rec, "score": round(score, 2), "shared": sorted(shared)})
    ranked.sort(key=lambda r: (r["score"], r["date"]), reverse=True)
    return ranked[:limit]
