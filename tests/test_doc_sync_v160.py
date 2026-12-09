from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestDocSyncV160(unittest.TestCase):
    """Sprint 9 verification: README SOTA layout, traffic embeds, zero-Biopython note, and CLI/module doc sync."""

    def test_readme_contains_traffic_badges_picture_and_star_history(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        for needle in (
            "badges/clones.json",
            "badges/unique_cloners.json",
            "badges/views.json",
            "<picture>",
            "prefers-color-scheme: dark",
            "clones_chart_dark.svg",
            "clones_chart.svg",
            "pypi/dm/biolabcalc.svg",
            "star-history.com",
        ):
            self.assertIn(needle, readme, f"README.md missing SOTA element: {needle}")

    def test_readme_corrects_biopython_dependency_note(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Zero Mandatory Dependencies & Zero Biopython", readme)
        self.assertNotIn("Optional scientific extensions (`numpy`, `openpyxl`, `biopython`, `matplotlib`)", readme)

    def test_ai_docs_map_includes_all_phase6_subcommands_and_modules(self) -> None:
        map_path = REPO_ROOT / ".ai_docs" / "CLI_AND_MODULE_MAP.md"
        if not map_path.is_file() and not (REPO_ROOT / ".git").exists():
            self.skipTest(".ai_docs/CLI_AND_MODULE_MAP.md is omitted from unpacked sdist")
        cli_map = map_path.read_text(encoding="utf-8")
        for cmd in (
            "dose-response", "elisa", "viability", "stats-qc", "kinetics",
            "qpcr", "densitometry", "ngs-molarity", "ngs-pool",
            "cell-count", "cell-seed", "lamp", "rpa-check", "proteomics-digest",
        ):
            self.assertIn(f"`{cmd}`", cli_map)

        for mod in (
            "biolabcalc.dose_response", "biolabcalc.stats_qc", "biolabcalc.enzyme_kinetics",
            "biolabcalc.qpcr", "biolabcalc.densitometry", "biolabcalc.ngs_prep",
            "biolabcalc.cell_culture", "biolabcalc.isothermal", "biolabcalc.proteomics",
        ):
            self.assertIn(f"`{mod}`", cli_map)

    def test_update_ai_docs_check_exits_zero(self) -> None:
        map_path = REPO_ROOT / ".ai_docs" / "CLI_AND_MODULE_MAP.md"
        if not map_path.is_file() and not (REPO_ROOT / ".git").exists():
            self.skipTest(".ai_docs/CLI_AND_MODULE_MAP.md is omitted from unpacked sdist")
        res = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "update_ai_docs.py"), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

    def test_update_readme_check_exits_zero(self) -> None:
        res = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "update_readme.py"), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
