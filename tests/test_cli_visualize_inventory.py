from __future__ import annotations

import builtins
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

try:
    import matplotlib  # noqa: F401
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

from biolabcalc.cli import build_parser
from biolabcalc.cli_inventory import handle_tube
from biolabcalc.inventory_visualizer import BoxVisualSummary, TubeVolumeGauge, export_box_map_png
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeInventory, TubeRecord


class TestCliVisualizeInventory(unittest.TestCase):
    def _write_sample_inventory(self, tmpdir: str) -> str:
        inv_path = os.path.join(tmpdir, "inv.json")
        box = FreezerBoxSpec(box_id="BOX-V1", box_label="Enzymes 1", freezer_name="ULT -80", storage_temp="-80C")
        tube = TubeRecord(
            tube_id="T-VIS-1",
            sample_name="T7 RNAP",
            sample_type="Enzyme",
            box_id="BOX-V1",
            slot="A1",
            volume_ul=100.0,
            initial_volume_ul=200.0,
        )
        TubeInventory(boxes=(box,), tubes=(tube,)).to_json(inv_path)
        return inv_path

    def test_cli_tube_visualize_writes_offline_html(self) -> None:
        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmpdir:
            inv_path = self._write_sample_inventory(tmpdir)
            out_html = os.path.join(tmpdir, "map.html")
            args = parser.parse_args(
                ["tube", "visualize", "--inventory", inv_path, "-o", out_html, "--theme", "bench-paper", "--json"]
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                handle_tube(args)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["format"], "html")
            self.assertTrue(os.path.exists(out_html))
            with open(out_html, encoding="utf-8") as fh:
                html_text = fh.read()
            self.assertIn("T7 RNAP", html_text)
            self.assertIn('data-theme="bench-paper"', html_text)

    @unittest.skipIf(not HAS_MATPLOTLIB, "matplotlib not installed")
    def test_cli_tube_visualize_png_succeeds_with_matplotlib(self) -> None:
        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmpdir:
            inv_path = self._write_sample_inventory(tmpdir)
            out_png = os.path.join(tmpdir, "box_map.png")
            args = parser.parse_args(
                ["tube", "visualize", "--inventory", inv_path, "--format", "png", "--box", "BOX-V1", "-o", out_png, "--json"]
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                handle_tube(args)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["format"], "png")
            self.assertTrue(os.path.exists(out_png))
            self.assertGreater(os.path.getsize(out_png), 1000)

    def test_export_box_map_png_raises_clear_guidance_when_matplotlib_missing(self) -> None:
        real_import = builtins.__import__

        def block_mpl(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "matplotlib" or name.startswith("matplotlib."):
                raise ImportError("No module named 'matplotlib'")
            return real_import(name, globals, locals, fromlist, level)

        box = BoxVisualSummary(
            box_id="B1",
            box_label="Box 1",
            gauges=(TubeVolumeGauge(tube_id="T1", sample_name="Sample", slot="A1"),),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(sys.modules, {"matplotlib": None, "matplotlib.pyplot": None}):
                with patch("builtins.__import__", side_effect=block_mpl):
                    with self.assertRaises(ImportError) as ctx:
                        export_box_map_png(box, os.path.join(tmpdir, "x.png"))
                    self.assertIn("biolabcalc[viz]", str(ctx.exception))

    def test_build_pages_demo_generates_inventory_html(self) -> None:
        import importlib.util
        from pathlib import Path

        script_path = Path(__file__).resolve().parent.parent / "scripts" / "build_pages_demo.py"
        spec = importlib.util.spec_from_file_location("build_pages_demo", str(script_path))
        bpd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bpd)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = bpd.build_pages_demo(tmpdir)
            inv_html = out_dir / "inventory.html"
            idx_html = out_dir / "index.html"
            self.assertTrue(inv_html.exists())
            content = inv_html.read_text(encoding="utf-8")
            self.assertIn("-80°C Cryo-Vault", content)
            self.assertIn("4°C Buffer Fridge", content)
            self.assertIn("inventory.html", idx_html.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
