"""Offline checks for the report renderer's worldwide-source and related-report sections."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import render_report as rr  # noqa: E402

RAW = {
    "schema": "devdeep.raw.v3", "topic": "Postgres connection pooling", "date": "2026-01-05", "depth": "quick",
    "trusted": {"items": [
        {"site": "PostgreSQL", "region": "global", "tier": 1, "lang": "en", "title": "Pooling <b>docs</b>",
         "url": "https://www.postgresql.org/docs/pooling", "date": "2025-12-01"},
        {"site": "PostgreSQL", "region": "global", "tier": 1, "lang": "en", "title": "Duplicate",
         "url": "https://www.postgresql.org/docs/pooling", "date": ""},
    ]},
    "feeds": {"items": [
        {"source": "Qiita", "region": "asia", "lang": "ja", "title": "PgBouncer 入門", "url": "https://qiita.com/x/items/1", "date": "2025-11-02"},
    ]},
    "related_reports": [{"title": "PgBouncer vs Odyssey", "date": "2025-10-01", "path": "/lib/pgbouncer-vs-odyssey-2025-10-01.html", "score": 0.5}],
}


class RawSections(unittest.TestCase):
    def test_raw_evidence_fills_the_spec_without_duplicates(self):
        spec = rr.attach_raw_sections({}, [RAW])
        self.assertEqual([r["url"] for r in spec["trusted_sources"]],
                         ["https://www.postgresql.org/docs/pooling", "https://qiita.com/x/items/1"])
        self.assertEqual(spec["trusted_sources"][1]["tier"], 3)
        self.assertEqual(len(spec["related_reports"]), 1)

    def test_a_spec_that_sets_the_sections_wins(self):
        spec = rr.attach_raw_sections({"trusted_sources": [], "related_reports": []}, [RAW])
        self.assertEqual(spec["trusted_sources"], [])
        self.assertEqual(spec["related_reports"], [])

    def test_default_report_renders_both_sections_and_escapes_titles(self):
        spec = rr.attach_raw_sections(rr.build_default_spec_from_raw(RAW), [RAW])
        page = rr.render_html(spec)
        self.assertIn("Trusted sources worldwide", page)
        self.assertIn("Related reports in this library", page)
        self.assertIn("Pooling &lt;b&gt;docs&lt;/b&gt;", page)
        self.assertIn("PgBouncer 入門", page)
        self.assertIn("pgbouncer-vs-odyssey-2025-10-01.html", page)
        self.assertIn("<title>Postgres connection pooling", page)

    def test_sections_are_left_out_when_there_is_nothing_to_show(self):
        raw = {"schema": "devdeep.raw.v3", "topic": "Empty", "date": "2026-01-05", "depth": "quick"}
        page = rr.render_html(rr.attach_raw_sections(rr.build_default_spec_from_raw(raw), [raw]))
        self.assertNotIn("Trusted sources worldwide", page)
        self.assertNotIn("Related reports in this library", page)


if __name__ == "__main__":
    unittest.main()
