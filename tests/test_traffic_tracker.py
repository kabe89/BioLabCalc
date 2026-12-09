from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import update_traffic_stats as ts


class _FakeHttpResp:
    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_FakeHttpResp":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _FakeOpener:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.last_req = None

    def open(self, req, timeout: int = 20):
        self.last_req = req
        return _FakeHttpResp(self.payload)


class TestTrafficTracker(unittest.TestCase):
    """Sprint 9 verification for automated GitHub clone tracker and SVG growth renderer."""

    def test_merge_daily_history_14day_overlap_dedup_uses_max(self) -> None:
        day1_clones = {
            "clones": [
                {"timestamp": "2026-11-01T00:00:00Z", "count": 10, "uniques": 4},
                {"timestamp": "2026-11-02T00:00:00Z", "count": 15, "uniques": 6},
            ]
        }
        day1_views = {
            "views": [
                {"timestamp": "2026-11-01T00:00:00Z", "count": 50, "uniques": 20},
            ]
        }
        merged1 = ts.merge_daily_history(None, day1_clones, day1_views)

        # Overlapping 14-day window re-reports day 2 with smaller partial or larger update, plus day 3
        day2_clones = {
            "clones": [
                {"timestamp": "2026-11-01T00:00:00Z", "count": 8, "uniques": 3},
                {"timestamp": "2026-11-02T00:00:00Z", "count": 19, "uniques": 7},
                {"timestamp": "2026-11-03T00:00:00Z", "count": 5, "uniques": 2},
            ]
        }
        merged2 = ts.merge_daily_history(merged1, day2_clones, None)
        self.assertEqual(merged2["days"]["2026-11-01"]["clones"], 10)
        self.assertEqual(merged2["days"]["2026-11-02"]["clones"], 19)
        self.assertEqual(merged2["days"]["2026-11-03"]["clones"], 5)

    def test_cumulative_series_strictly_non_decreasing(self) -> None:
        history = {
            "days": {
                "2026-11-03": {"clones": 0, "unique_cloners": 0, "views": 2, "unique_visitors": 1},
                "2026-11-01": {"clones": 12, "unique_cloners": 5, "views": 40, "unique_visitors": 15},
                "2026-11-02": {"clones": 8, "unique_cloners": 3, "views": 10, "unique_visitors": 4},
            }
        }
        series = ts.compute_cumulative_series(history)
        self.assertEqual([r["date"] for r in series], ["2026-11-01", "2026-11-02", "2026-11-03"])
        self.assertEqual([r["total_clones"] for r in series], [12, 20, 20])
        for i in range(1, len(series)):
            self.assertGreaterEqual(series[i]["total_clones"], series[i - 1]["total_clones"])
            self.assertGreaterEqual(series[i]["total_views"], series[i - 1]["total_views"])

    def test_svg_chart_zero_day_valid_xml(self) -> None:
        for dark in (False, True):
            svg = ts.render_cumulative_chart_svg([], dark_mode=dark)
            root = ET.fromstring(svg)
            self.assertTrue(root.tag.endswith("svg"))
            self.assertIn("No traffic history recorded yet", svg)

    def test_svg_chart_one_day_valid_xml(self) -> None:
        series = [{"date": "2026-11-01", "total_clones": 42, "total_views": 100}]
        svg = ts.render_cumulative_chart_svg(series, dark_mode=False)
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("42", svg)
        self.assertIn("2026-11-01", svg)

    def test_svg_chart_400_days_tick_thinning_valid_xml(self) -> None:
        start = date(2025, 10, 1)
        series = []
        cum = 0
        for i in range(400):
            cum += (i % 5) + 1
            d_str = (start + timedelta(days=i)).isoformat()
            series.append({"date": d_str, "total_clones": cum, "total_views": cum * 3})

        svg = ts.render_cumulative_chart_svg(series, dark_mode=True)
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("#0f172a", svg)
        # Verify tick thinning kept <= 7 date labels along the X-axis (plus title/y-labels)
        date_texts = [
            el.text for el in root.iter()
            if el.tag.endswith("text") and el.text and len(el.text) == 10 and el.text.count("-") == 2
        ]
        self.assertLessEqual(len(date_texts), 7)
        self.assertEqual(date_texts[0], series[0]["date"])
        self.assertEqual(date_texts[-1], series[-1]["date"])

    def test_svg_title_xss_escaped(self) -> None:
        svg = ts.render_cumulative_chart_svg([], title="Clones <script>alert(1)</script>")
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertNotIn("<script>", svg)
        self.assertIn("&lt;script&gt;", svg)

    def test_shields_badges_schema(self) -> None:
        series = [{"date": "2026-11-05", "total_clones": 1234, "total_unique_cloners": 321, "total_views": 5678}]
        badges = ts.build_shields_badges(series)
        self.assertEqual(set(badges.keys()), {"clones.json", "unique_cloners.json", "views.json"})
        for name, schema in badges.items():
            self.assertEqual(schema["schemaVersion"], 1, msg=name)
            self.assertIn("label", schema)
            self.assertIn("message", schema)
            self.assertIn("color", schema)
        self.assertEqual(badges["clones.json"]["message"], "1,234")
        self.assertEqual(badges["unique_cloners.json"]["message"], "321")
        self.assertEqual(badges["views.json"]["message"], "5,678")

    def test_shields_badges_empty_series_zeros(self) -> None:
        badges = ts.build_shields_badges([])
        self.assertEqual(badges["clones.json"]["message"], "0")
        self.assertEqual(badges["views.json"]["message"], "0")

    def test_update_traffic_artifacts_writes_and_preserves_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hist_path = os.path.join(tmpdir, "traffic_history.json")
            badges_dir = os.path.join(tmpdir, "badges")

            ts.update_traffic_artifacts(
                hist_path,
                badges_dir,
                clones_payload={"clones": [{"timestamp": "2026-10-01T00:00:00Z", "count": 5, "uniques": 2}]},
                views_payload={"views": [{"timestamp": "2026-10-01T00:00:00Z", "count": 20, "uniques": 10}]},
            )
            # Second run with only newer date preserves older 2026-10-01 date
            out = ts.update_traffic_artifacts(
                hist_path,
                badges_dir,
                clones_payload={"clones": [{"timestamp": "2026-11-01T00:00:00Z", "count": 7, "uniques": 3}]},
            )
            self.assertIn("2026-10-01", out["history"]["days"])
            self.assertEqual(out["series"][-1]["total_clones"], 12)
            for fname in ("clones.json", "unique_cloners.json", "views.json", "clones_chart.svg", "clones_chart_dark.svg"):
                self.assertTrue(os.path.isfile(os.path.join(badges_dir, fname)))

            clones_badge = json.loads(Path(badges_dir, "clones.json").read_text(encoding="utf-8"))
            self.assertEqual(clones_badge["message"], "12")
            ET.fromstring(Path(badges_dir, "clones_chart.svg").read_text(encoding="utf-8"))
            ET.fromstring(Path(badges_dir, "clones_chart_dark.svg").read_text(encoding="utf-8"))

    def test_offline_cli_rebuild_from_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hist_path = os.path.join(tmpdir, "traffic_history.json")
            badges_dir = os.path.join(tmpdir, "badges")
            Path(hist_path).write_text(
                json.dumps({"days": {"2026-11-10": {"clones": 25, "unique_cloners": 9, "views": 80, "unique_visitors": 30}}}),
                encoding="utf-8",
            )
            rc = ts.main(["--offline", "--history", hist_path, "--badges-dir", badges_dir])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(Path(badges_dir, "clones.json").read_text(encoding="utf-8"))["message"], "25")

    def test_main_skips_gracefully_when_token_unset(self) -> None:
        old_tt = os.environ.pop("TRAFFIC_TOKEN", None)
        old_gt = os.environ.pop("GITHUB_TOKEN", None)
        try:
            rc = ts.main([])
            self.assertEqual(rc, 0)
        finally:
            if old_tt is not None:
                os.environ["TRAFFIC_TOKEN"] = old_tt
            if old_gt is not None:
                os.environ["GITHUB_TOKEN"] = old_gt

    def test_fetch_github_traffic_endpoint_headers_and_mock(self) -> None:
        opener = _FakeOpener({"clones": [{"timestamp": "2026-11-01T00:00:00Z", "count": 3, "uniques": 1}]})
        data = ts.fetch_github_traffic_endpoint("kabe89/BioLabCalc", "clones", "secret_tok", opener=opener)
        self.assertEqual(data["clones"][0]["count"], 3)
        self.assertIn("repos/kabe89/BioLabCalc/traffic/clones", opener.last_req.full_url)
        self.assertEqual(opener.last_req.headers["Authorization"], "Bearer secret_tok")

    def test_fetch_validation_guards(self) -> None:
        with self.assertRaises(ValueError):
            ts.fetch_github_traffic_endpoint("invalidrepo", "clones", "tok")
        with self.assertRaises(ValueError):
            ts.fetch_github_traffic_endpoint("a/b", "stars", "tok")
        with self.assertRaises(ValueError):
            ts.fetch_github_traffic_endpoint("a/b", "clones", "")

    def test_light_vs_dark_svg_palettes_distinct(self) -> None:
        series = [{"date": "2026-11-01", "total_clones": 10}, {"date": "2026-11-02", "total_clones": 22}]
        light = ts.render_cumulative_chart_svg(series, dark_mode=False)
        dark = ts.render_cumulative_chart_svg(series, dark_mode=True)
        self.assertIn("#ffffff", light)
        self.assertIn("#0f172a", dark)

    def test_traffic_tracker_workflow_exists_and_well_formed(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        wf = repo_root / ".github" / "workflows" / "traffic-tracker.yml"
        if not wf.is_file() and not (repo_root / ".git").exists():
            self.skipTest(".github/workflows is omitted from unpacked sdist")
        self.assertTrue(wf.is_file())
        txt = wf.read_text(encoding="utf-8")
        self.assertIn("0 6 * * *", txt)
        self.assertIn("traffic-data", txt)
        self.assertIn("TRAFFIC_TOKEN", txt)
        self.assertIn("actions/checkout@v4", txt)
        self.assertIn("actions/setup-python@v5", txt)


if __name__ == "__main__":
    unittest.main()
