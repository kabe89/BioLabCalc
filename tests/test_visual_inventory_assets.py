from __future__ import annotations

import json
import os
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / ".ai_docs" / "asset_manifest.json"
ASSET_ROOT = REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static" / "assets" / "inventory"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"

VESSEL_STATES = ("empty_0", "critical_10", "low_25", "half_50", "high_75", "full_95")
EXPECTED_CATEGORIES = {
    "vessel": 90,
    "storage_unit": 12,
    "container": 18,
    "instrument": 22,
    "molecule": 16,
    "badge": 18,
}
V310_PLURAL_CATEGORIES = {
    "containers": "containers",
    "vessels": "vessels",
    "units": "units",
    "badges": "badges",
}
V310_ASSET_PATHS = frozenset(
    {
        "containers/cryo_unipuck_16slot.svg",
        "containers/cryo_autogrid_box_4slot.svg",
        "containers/qpcr_optical_plate_96.svg",
        "containers/crystal_sitting_drop_tray.svg",
        "vessels/amicon_spin_concentrator.svg",
        "vessels/fplc_sec_column.svg",
        "vessels/spr_sensor_chip.svg",
        "units/desiccator_cabinet.svg",
        "badges/badge_dmso_hygroscopic.svg",
        "badges/badge_ft_warning.svg",
        "badges/badge_ft_critical.svg",
        "badges/badge_qc_purified_pass.svg",
        "badges/badge_sync_online.svg",
        "badges/badge_sync_offline_pending.svg",
        "badges/badge_sync_error.svg",
        "badges/badge_qr_cryo_label.svg",
        "badges/badge_readonly_safe.svg",
        "badges/badge_write_mode_live.svg",
        "badges/badge_communal_stock.svg",
        "badges/badge_personal_tube.svg",
        "badges/badge_alumni_handoff.svg",
        "badges/badge_audit_verified.svg",
        "badges/badge_dry_run_preview.svg",
        "badges/badge_beginner_tooltip_help.svg",
    }
)


def _strip_tag(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


class TestVisualInventoryAssets(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8")) if MANIFEST_PATH.is_file() else None

    def _iter_asset_records(self, force_disk_fallback: bool = False):
        if self.manifest is not None and not force_disk_fallback:
            records = []
            for a in self.manifest["assets"]:
                if "subdir" in a:
                    records.append((ASSET_ROOT / a["subdir"] / a["filename"], a))
                elif "path" in a:
                    rel_path = Path(a["path"])
                    item = dict(a)
                    item.setdefault("subdir", rel_path.parts[0] if len(rel_path.parts) > 1 else "")
                    records.append((ASSET_ROOT / rel_path, item))
            return records
        subdir_map = {
            "vessels": ("vessel", "0 0 80 112"),
            "units": ("storage_unit", "0 0 140 176"),
            "containers": ("container", "0 0 96 96"),
            "instruments": ("instrument", "0 0 96 96"),
            "molecules": ("molecule", "0 0 64 64"),
            "badges": ("badge", "0 0 32 32"),
        }
        records = []
        for svg_path in sorted(ASSET_ROOT.rglob("*.svg")):
            rel_posix = svg_path.relative_to(ASSET_ROOT).as_posix()
            subdir = svg_path.parent.name
            if rel_posix in V310_ASSET_PATHS:
                records.append(
                    (
                        svg_path,
                        {
                            "path": rel_posix,
                            "subdir": subdir,
                            "filename": svg_path.name,
                            "category": V310_PLURAL_CATEGORIES[subdir],
                            "added_in": "3.1.0",
                        },
                    )
                )
            else:
                cat, vb = subdir_map[subdir]
                records.append(
                    (svg_path, {"subdir": subdir, "filename": svg_path.name, "category": cat, "viewBox": vb})
                )
        return records

    def test_manifest_counts_and_files_exist(self) -> None:
        disk_svgs = sorted(p.relative_to(ASSET_ROOT).as_posix() for p in ASSET_ROOT.rglob("*.svg"))
        self.assertEqual(len(disk_svgs), 200)

        counts = {}
        subdir_to_cat = {
            "vessels": "vessel",
            "units": "storage_unit",
            "containers": "container",
            "instruments": "instrument",
            "molecules": "molecule",
            "badges": "badge",
        }
        for rel in disk_svgs:
            cat = subdir_to_cat[rel.split("/", 1)[0]]
            counts[cat] = counts.get(cat, 0) + 1
        self.assertEqual(counts["vessel"], 93)
        self.assertEqual(counts["storage_unit"], 13)
        self.assertEqual(counts["container"], 22)
        self.assertEqual(counts["instrument"], 22)
        self.assertEqual(counts["molecule"], 16)
        self.assertEqual(counts["badge"], 34)

        if self.manifest is not None:
            self.assertIn(self.manifest.get("schema_version"), ("3.0.0", "3.1.0"))
            self.assertEqual(self.manifest.get("total_assets"), 200)
            self.assertEqual(self.manifest.get("categories"), EXPECTED_CATEGORIES)
            assets = self.manifest.get("assets", [])
            self.assertEqual(len(assets), 200)
            manifest_svgs = sorted(
                item["path"] if "path" in item else f"{item['subdir']}/{item['filename']}"
                for item in assets
            )
            self.assertEqual(disk_svgs, manifest_svgs)

    def test_all_124_svgs_parse_cleanly_and_have_no_id_collisions(self) -> None:
        seen_ids = {}
        for svg_path, item in self._iter_asset_records():
            raw = svg_path.read_text(encoding="utf-8")
            root = ET.fromstring(raw)
            self.assertEqual(_strip_tag(root.tag), "svg", msg=item["filename"])
            if "viewBox" in item:
                self.assertEqual(root.attrib.get("viewBox"), item["viewBox"], msg=item["filename"])
            else:
                self.assertIn(root.attrib.get("viewBox"), ("0 0 120 120", "0 0 250 120"), msg=item["filename"])
            self.assertEqual(root.attrib.get("role"), "img", msg=item["filename"])
            self.assertTrue(root.attrib.get("aria-label"), msg=item["filename"])

            stem = Path(item["filename"]).stem
            for elem in root.iter():
                local = _strip_tag(elem.tag).lower()
                self.assertNotIn(local, ("script", "foreignobject"), msg=item["filename"])
                for attr_name, attr_val in elem.attrib.items():
                    self.assertFalse(attr_name.lower().startswith("on"), msg=f"{item['filename']}: {attr_name}")
                    if attr_name.lower().endswith("href"):
                        self.assertFalse(
                            re.match(r"^\s*(?:https?:|javascript:)", attr_val, re.I),
                            msg=f"{item['filename']}: {attr_val}",
                        )
                elem_id = elem.attrib.get("id")
                if elem_id:
                    if item.get("added_in") == "3.1.0":
                        self.assertTrue(elem_id.startswith("blc-v31-"), msg=f"{item['filename']} id: {elem_id}")
                    else:
                        self.assertTrue(
                            elem_id.startswith(f"blc-{stem}-"),
                            msg=f"{item['filename']} un-namespaced id: {elem_id}",
                        )
                    self.assertNotIn(
                        elem_id,
                        seen_ids,
                        msg=f"Collision on SVG id '{elem_id}' between {seen_ids.get(elem_id)} and {item['filename']}",
                    )
                    seen_ids[elem_id] = item["filename"]

    def test_vessel_svgs_have_calibration_attributes_and_liquid_layers(self) -> None:
        vessel_items = [(p, a) for p, a in self._iter_asset_records() if a["category"] == "vessel"]
        self.assertEqual(len(vessel_items), 90)

        families = {}
        for svg_path, item in vessel_items:
            root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
            fam = item.get("vessel_family") or root.attrib.get("data-vessel")
            state = item.get("volume_state") or root.attrib.get("data-volume-state")
            families.setdefault(fam, set()).add(state)
            self.assertEqual(root.attrib.get("viewBox"), "0 0 80 112")
            for attr in (
                "data-vessel",
                "data-tube-types",
                "data-volume-state",
                "data-fill-pct",
                "data-nominal-ul",
                "data-dead-ul",
                "data-fill-y-empty",
                "data-fill-y-full",
            ):
                self.assertIn(attr, root.attrib, msg=f"{item['filename']} missing {attr}")

            y_empty = float(root.attrib["data-fill-y-empty"])
            y_full = float(root.attrib["data-fill-y-full"])
            self.assertGreater(y_empty, y_full, msg=item["filename"])

            tags = {_strip_tag(el.tag) for el in root.iter()}
            classes = set()
            for el in root.iter():
                for c in el.attrib.get("class", "").split():
                    classes.add(c)
            self.assertIn("clipPath", tags, msg=item["filename"])
            self.assertIn("liquid-body", classes, msg=item["filename"])
            self.assertIn("liquid-meniscus", classes, msg=item["filename"])

        self.assertEqual(len(families), 15)
        for fam, states in families.items():
            self.assertEqual(states, set(VESSEL_STATES), msg=f"Missing states in {fam}")

    def test_units_containers_instruments_molecules_and_badges_metadata(self) -> None:
        records = self._iter_asset_records()
        units = [(p, a) for p, a in records if a["category"] == "storage_unit"]
        self.assertEqual(len(units), 12)
        for svg_path, item in units:
            root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
            self.assertEqual(root.attrib.get("viewBox"), "0 0 140 176")
            self.assertIn("data-unit-type", root.attrib, msg=item["filename"])
            self.assertIn("data-shelf-count", root.attrib, msg=item["filename"])

        for cat, expected_count, vb in (
            ("container", 18, "0 0 96 96"),
            ("instrument", 22, "0 0 96 96"),
            ("molecule", 16, "0 0 64 64"),
            ("badge", 18, "0 0 32 32"),
        ):
            subset = [(p, a) for p, a in records if a["category"] == cat]
            self.assertEqual(len(subset), expected_count)
            for svg_path, item in subset:
                root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
                self.assertEqual(root.attrib.get("viewBox"), vb, msg=item["filename"])

    def test_pyproject_keeps_zero_core_deps_adds_viz_and_svg_package_data(self) -> None:
        text = PYPROJECT_PATH.read_text(encoding="utf-8")
        self.assertIn("dependencies = []", text)
        self.assertRegex(text, r'(?m)^viz\s*=\s*\[')
        self.assertIn("matplotlib>=3.5.0", text)
        self.assertIn("Pillow>=9.0.0", text)
        self.assertIn('"*.svg"', text)
        self.assertIn('"*.json"', text)

    def test_ci_disk_fallback_matches_clean_checkout_without_manifest(self) -> None:
        fallback_records = self._iter_asset_records(force_disk_fallback=True)
        self.assertEqual(len(fallback_records), 200)
        v300_vessels = [a for _, a in fallback_records if a["category"] == "vessel"]
        v300_units = [a for _, a in fallback_records if a["category"] == "storage_unit"]
        v310_items = [a for _, a in fallback_records if a.get("added_in") == "3.1.0"]
        self.assertEqual(len(v300_vessels), 90)
        self.assertEqual(len(v300_units), 12)
        self.assertEqual(len(v310_items), 24)
        # Verify the exact metadata/viewBox checks pass even with self.manifest temporarily None
        orig_manifest = self.manifest
        try:
            type(self).manifest = None
            self.test_all_124_svgs_parse_cleanly_and_have_no_id_collisions()
            self.test_vessel_svgs_have_calibration_attributes_and_liquid_layers()
            self.test_units_containers_instruments_molecules_and_badges_metadata()
        finally:
            type(self).manifest = orig_manifest


if __name__ == "__main__":
    unittest.main()
