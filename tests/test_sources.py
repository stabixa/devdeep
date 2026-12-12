"""Offline checks for the trusted-source registry and the code that plans from it. No network."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import devdeep_sources as ds  # noqa: E402

REG = ds.load_registry(profile={})
DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")


class Registry(unittest.TestCase):
    def test_sites_are_valid_and_unique(self):
        seen = set()
        for s in REG["sites"]:
            self.assertRegex(s["d"], DOMAIN)
            self.assertNotIn(s["d"], seen, "duplicate domain")
            seen.add(s["d"])
            self.assertIn(s["r"], REG["regions"])
            self.assertIn(s["t"], (1, 2, 3))
            self.assertTrue(s["n"].strip())
            self.assertTrue(s["p"] and set(s["p"]) <= set(REG["packs"]), s["d"])

    def test_every_region_and_pack_is_covered(self):
        for region in REG["regions"]:
            self.assertGreaterEqual(sum(s["r"] == region for s in REG["sites"]), 10, region)
        for pack in REG["packs"]:
            sites = [s for s in REG["sites"] if pack in s["p"] and s["t"] <= 2]
            self.assertGreaterEqual(len(sites), 10, pack)
            self.assertGreaterEqual(len({s["r"] for s in sites}), 3, f"{pack} needs sites in 3+ regions")

    def test_no_single_region_dominates(self):
        na = sum(s["r"] == "na" for s in REG["sites"])
        self.assertLess(na / len(REG["sites"]), 0.35)

    def test_packs_are_complete(self):
        for name, pack in REG["packs"].items():
            for key in ("label", "kw", "subs", "se", "angle"):
                self.assertIn(key, pack, name)
            self.assertEqual(pack["kw"], [k.lower() for k in pack["kw"]], name)


class Classification(unittest.TestCase):
    CASES = {
        "Next.js 16 cache components": "web",
        "Stripe payments webhooks idempotency": "payments",
        "Tizen smart TV app video streaming HLS": "tv",
        "MCP server agent skills best practices": "ai",
        "Kubernetes ingress migration": "cloud",
        "CVE supply chain npm": "security",
        "OpenTelemetry tracing sampling": "obs",
        "Postgres vs SQLite for a queue": "backend",
        "web scraping anti-bot proxies": "data",
        "React Native push notifications": "mobile",
    }

    def test_topics_land_in_the_expected_pack(self):
        for topic, pack in self.CASES.items():
            got = ds.classify_topic(topic, {})
            self.assertEqual(got["packs"][0], pack, topic)
            self.assertEqual(got["matched_by"], "topic")
            self.assertEqual(got["packs"][-1], "general")

    def test_keywords_match_whole_words(self):
        self.assertEqual(ds.classify_topic("healthy computer work rest reminder", {})["packs"], ["general"])
        self.assertNotIn("systems", ds.classify_topic("how to go deeper on models", {})["packs"])

    def test_the_topic_outranks_the_profile(self):
        got = ds.classify_topic("Next.js cache components", {"pack_weights": {"backend": 0.9, "web": 0.1}})
        self.assertEqual(got["packs"], ["web", "backend", "general"])

    def test_profile_is_the_fallback(self):
        got = ds.classify_topic("what should I read this week", {"focus_packs": ["tv", "payments"]})
        self.assertEqual(got["packs"], ["tv", "payments", "general"])
        self.assertEqual(got["matched_by"], "profile")


class Planning(unittest.TestCase):
    def test_trust_lookup_uses_the_most_specific_suffix(self):
        self.assertEqual(ds.trust_info("https://developer.mozilla.org/en-US/docs/Web")["t"], 1)
        self.assertEqual(ds.trust_info("https://www.cloudflare.com/learning/")["d"], "cloudflare.com")
        self.assertIsNone(ds.trust_info("https://not-in-registry.example/x"))

    def test_sweep_plan_respects_budget_and_spreads_regions(self):
        for depth, budget in ds.SWEEP_BUDGET.items():
            plan = ds.plan_sweep("postgres connection pooling", ["backend", "general"], depth)
            self.assertEqual(len(plan), budget)
            self.assertGreaterEqual(len({step["region"] for step in plan}), 5)
            self.assertNotEqual(plan[0]["region"], "na")
            for step in plan:
                self.assertLessEqual(len(step["sites"]), ds.SWEEP_GROUP)
                self.assertEqual(step["query"].count("site:"), len(step["sites"]))
                for d in step["sites"]:
                    self.assertLessEqual(REG["by_domain"][d]["t"], 2)

    def test_sweep_keeps_only_registry_pages_about_the_topic(self):
        def fake(url, timeout=0):
            return 200, {"results": [
                {"url": "https://developer.mozilla.org/x", "title": "Postgres pooling guide", "content": "connection pooling"},
                {"url": "https://spam.example/x", "title": "Postgres pooling", "content": "pooling"},
                {"url": "https://developer.mozilla.org/y", "title": "Unrelated page", "content": "nothing here"},
            ]}, ""
        res = ds.run_trusted_sweep("postgres connection pooling", ["backend", "general"], "quick", "http://x", delay=0, fetcher=fake)
        self.assertEqual([it["url"] for it in res["items"]], ["https://developer.mozilla.org/x"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["regions"], {"global": 1})

    def test_sweep_stops_after_two_failures_in_a_row(self):
        calls = []
        def down(url, timeout=0):
            calls.append(url)
            return 0, None, "connection refused"
        res = ds.run_trusted_sweep("postgres pooling", ["backend", "general"], "deep", "http://x", delay=0, fetcher=down)
        self.assertFalse(res["ok"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(res["errors"]), 2)

    def test_sweep_keeps_nothing_when_the_topic_has_no_terms(self):
        calls = []
        def anything(url, timeout=0):
            calls.append(url)
            return 200, {"results": [{"url": "https://developer.mozilla.org/x", "title": "Unrelated", "content": ""}]}, ""
        res = ds.run_trusted_sweep("\u30ad\u30e3\u30c3\u30b7\u30e5", ["web"], "quick", "http://x", delay=0, fetcher=anything)
        self.assertEqual((res["items"], calls), ([], []))
        self.assertTrue(res["errors"])

    def test_rank_candidates_puts_trusted_pages_first(self):
        urls = ["https://random.example/a", "https://nextjs.org/docs", "https://web.dev/y"]
        self.assertEqual(ds.rank_candidates(urls)[-1], "https://random.example/a")

    def test_feeds_follow_packs_and_depth(self):
        names = [f[0] for f in ds.feeds_for(["ai", "general"], "standard")]
        self.assertIn("Hugging Face", names)
        self.assertNotIn("MDN", names)
        self.assertNotIn("OpenAlex", [f[0] for f in ds.feeds_for(["ai", "general"], "quick")])
        self.assertLessEqual(sum(n.startswith("Stack Exchange") for n in names), 2)


class Recall(unittest.TestCase):
    def test_library_recall_finds_overlapping_reports_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            (lib / "postgres-pooling-2026-01-02.json").write_text(json.dumps({"topic": "Postgres connection pooling with PgBouncer"}), encoding="utf-8")
            (lib / "css-grid-2026-01-03.json").write_text(json.dumps({"topic": "CSS grid layout tricks"}), encoding="utf-8")
            (lib / "current-2026-02-01.json").write_text(json.dumps({"topic": "postgres connection pooling"}), encoding="utf-8")
            (lib / "broken.json").write_text("{not json", encoding="utf-8")
            got = ds.library_recall("postgres connection pooling", lib, exclude_stem="current-2026-02-01")
            self.assertEqual([Path(r["path"]).name for r in got], ["postgres-pooling-2026-01-02.json"])
            self.assertEqual(got[0]["date"], "2026-01-02")
            self.assertEqual(ds.library_recall("postgres pooling", lib / "missing"), [])


if __name__ == "__main__":
    unittest.main()
