#!/usr/bin/env python3
"""Probe every site in the trusted-source registry and every keyless feed, one by one.

    python scripts/verify_sources.py                 # all sites + all feeds
    python scripts/verify_sources.py --sites --region africa
    python scripts/verify_sources.py --apis --term postgres
    python scripts/verify_sources.py --json report.json --strict

A site is LIVE when its server answers at all: a bot wall (401/403/429/503), a 404 on the bare domain,
a certificate chain this machine cannot verify, or an open port 443 that refuses a scripted client all
prove the host exists, and the engine reads such sites through SearXNG, not directly. DEAD means no DNS
or no listener on both the bare and the www host. Standard library only.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devdeep_sources as ds  # noqa: E402

BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
GATED = {401, 403, 405, 406, 429, 451, 503}


def probe(url: str, timeout: float, verify: bool = True) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,*/*;q=0.8",
                                               "Accept-Language": "en;q=0.9"})
    ctx = None if verify else ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            resp.read(512)
            return resp.status, ""
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # DNS, TLS, timeout, reset
        return 0, f"{type(e).__name__}: {str(e)[:70]}"


def tcp_open(host: str, timeout: float) -> bool:
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            return True
    except OSError:
        return False


def check_site(site: dict[str, Any], timeout: float) -> dict[str, Any]:
    t0 = time.time()
    hosts = (site["d"], "www." + site["d"])
    code, err, note = 0, "", ""
    for host in hosts:
        code, err = probe(f"https://{host}/", timeout)
        if code:
            break
    if not code:  # slow hosts and incomplete certificate chains are still live sites
        for host in hosts:
            code, err2 = probe(f"https://{host}/", timeout * 2, verify=False)
            if code:
                note, err = "certificate chain not verified by this machine" if "CERTIFICATE" in err else "slow", ""
                break
    if 200 <= code < 400:
        status = f"LIVE ({note})" if note else "OK"
    elif code in GATED:
        status = "LIVE (bot-gated)"
    elif code:
        status = f"LIVE (HTTP {code} at root)"
    elif any(tcp_open(h, timeout) for h in hosts):
        status = "LIVE (port 443 open, HTTP client refused)"
    else:
        status = "DEAD"
    return {"domain": site["d"], "name": site["n"], "region": site["r"], "tier": site["t"], "status": status,
            "http": code, "error": err if status == "DEAD" else "", "elapsed_s": round(time.time() - t0, 1)}


def check_feeds(term: str) -> list[dict[str, Any]]:
    packs = list(ds.load_registry()["packs"])
    res = ds.run_global_feeds(term, packs, "deep")
    return [{"feed": f["name"], "region": f["region"], "status": "OK" if f["ok"] and f["count"] else ("EMPTY" if f["ok"] else "FAIL"),
             "count": f["count"], "error": f["error"], "elapsed_s": f["elapsed_s"]} for f in res["feeds"]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sites", action="store_true", help="probe registry sites only")
    ap.add_argument("--apis", action="store_true", help="probe keyless feeds only")
    ap.add_argument("--region", default="", help="limit sites to one region code")
    ap.add_argument("--term", default="postgres", help="sample search term for the feeds")
    ap.add_argument("--timeout", type=float, default=12)
    ap.add_argument("--workers", type=int, default=14)
    ap.add_argument("--json", default="", help="write the full result to this file")
    ap.add_argument("--strict", action="store_true", help="exit 1 when any site is DEAD or any feed FAILs")
    args = ap.parse_args()
    do_sites = args.sites or not args.apis
    do_apis = args.apis or not args.sites
    out: dict[str, Any] = {"checked": time.strftime("%Y-%m-%d %H:%M:%S"), "sites": [], "feeds": []}
    bad = 0

    if do_sites:
        sites = [s for s in ds.load_registry(profile={})["sites"] if not args.region or s["r"] == args.region]
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            rows = list(ex.map(lambda s: check_site(s, args.timeout), sites))
        out["sites"] = rows
        print(f"{'REGION':8} {'T':1} {'DOMAIN':38} {'HTTP':>4}  STATUS")
        for r in sorted(rows, key=lambda r: (r["region"], r["domain"])):
            print(f"{r['region']:8} {r['tier']} {r['domain']:38} {r['http'] or '-':>4}  {r['status']}{'  ' + r['error'] if r['error'] else ''}")
        counts: dict[str, int] = {}
        for r in rows:
            key = r["status"].split(" (")[0]
            counts[key] = counts.get(key, 0) + 1
        bad += counts.get("DEAD", 0)
        print(f"\nSites: {len(rows)} checked | " + " | ".join(f"{k} {v}" for k, v in sorted(counts.items())))

    if do_apis:
        feeds = check_feeds(args.term)
        out["feeds"] = feeds
        print(f"\n{'FEED':38} {'REGION':8} {'N':>3}  STATUS")
        for f in feeds:
            print(f"{f['feed']:38} {f['region']:8} {f['count']:>3}  {f['status']}{'  ' + f['error'] if f['error'] else ''}")
        failed = [f for f in feeds if f["status"] == "FAIL"]
        bad += len(failed)
        print(f"\nFeeds: {len(feeds)} checked | OK {sum(f['status'] == 'OK' for f in feeds)} | "
              f"EMPTY {sum(f['status'] == 'EMPTY' for f in feeds)} | FAIL {len(failed)}  (term: {args.term!r})")

    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return 1 if args.strict and bad else 0


if __name__ == "__main__":
    sys.exit(main())
