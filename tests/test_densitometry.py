from __future__ import annotations

import dataclasses
import math
import unittest

import biolabcalc
from biolabcalc.densitometry import (
    BioRadImageLanesResult,
    LaneDensitometryResult,
    WesternBlotResult,
    normalize_western_blot,
    quantify_biorad_image_lanes,
    quantify_lane_bands,
)
from biolabcalc.eln.parsers.biorad_parser import BioRadImage, ExposureMetadata


class TestDensitometryModule(unittest.TestCase):
    """Sprint 5 tests for 1D lane band IOD, Western blot normalization, and Bio-Rad lanes."""

    def test_top_level_exports(self) -> None:
        self.assertIs(biolabcalc.quantify_lane_bands, quantify_lane_bands)
        self.assertIs(biolabcalc.normalize_western_blot, normalize_western_blot)
        self.assertIs(biolabcalc.quantify_biorad_image_lanes, quantify_biorad_image_lanes)

    def test_quantify_lane_bands_baseline_subtraction_and_fractions(self) -> None:
        # Constant background = 100.0 + two Gaussian-like bands
        profile = []
        for i in range(60):
            bg = 100.0
            b1 = 500.0 * math.exp(-((i - 15) ** 2) / (2.0 * 2.0 ** 2))
            b2 = 250.0 * math.exp(-((i - 42) ** 2) / (2.0 * 2.0 ** 2))
            profile.append(bg + b1 + b2)

        res = quantify_lane_bands(profile, peak_windows=[(10, 20), (37, 47)], baseline_method="rolling_min")
        self.assertIsInstance(res, LaneDensitometryResult)
        self.assertEqual(len(res.bands), 2)
        self.assertFalse(res.saturation_warning)
        ratio = res.bands[0].integrated_optical_density / res.bands[1].integrated_optical_density
        self.assertAlmostEqual(ratio, 2.0, delta=0.1)
        self.assertAlmostEqual(
            res.bands[0].lane_fraction_pct + res.bands[1].lane_fraction_pct, 100.0, places=5
        )

    def test_quantify_lane_bands_auto_peak_detection(self) -> None:
        profile = [50.0] * 10 + [50.0, 200.0, 600.0, 200.0, 50.0] + [50.0] * 15
        res = quantify_lane_bands(profile, baseline_method="min")
        self.assertEqual(len(res.bands), 1)
        self.assertAlmostEqual(res.bands[0].peak_height, 550.0, places=2)
        self.assertAlmostEqual(res.total_iod, 850.0, places=2)

    def test_quantify_lane_bands_saturation_warning(self) -> None:
        profile = [100.0] * 5 + [1000.0, 65535.0, 65535.0, 1000.0] + [100.0] * 5
        res = quantify_lane_bands(profile, saturation_threshold=65535.0, baseline_method="linear")
        self.assertTrue(res.saturation_warning)
        self.assertTrue(any(b.saturated for b in res.bands))

    def test_normalize_western_blot_fold_change_and_welch(self) -> None:
        res = normalize_western_blot(
            control_target_iods=[1000.0, 1100.0, 900.0],
            control_housekeeping_iods=[1000.0, 1100.0, 900.0],
            treatment_target_iods=[3000.0, 3300.0, 2700.0],
            treatment_housekeeping_iods=[1000.0, 1100.0, 900.0],
        )
        self.assertIsInstance(res, WesternBlotResult)
        self.assertAlmostEqual(res.control_mean, 1.0, places=6)
        self.assertAlmostEqual(res.treatment_mean, 3.0, places=6)
        self.assertAlmostEqual(res.fold_change, 3.0, places=6)

    def test_normalize_western_blot_with_noise_computes_p_value(self) -> None:
        res = normalize_western_blot(
            control_target_iods=[102.0, 98.0, 100.0, 105.0],
            control_housekeeping_iods=[100.0, 100.0, 100.0, 100.0],
            treatment_target_iods=[248.0, 255.0, 240.0, 260.0],
            treatment_housekeeping_iods=[100.0, 100.0, 100.0, 100.0],
        )
        self.assertIsNotNone(res.p_value)
        self.assertLess(res.p_value, 1e-4)
        self.assertTrue(res.significant)

    def test_biorad_image_lanes_quantification_and_saturation(self) -> None:
        # Build synthetic 8-bit 8x30 image with 2 lanes: lane 2 has twice the intensity of lane 1
        w, h = 8, 30
        pixels = [10] * (w * h)
        for y in range(10, 15):
            for x in range(0, 4):
                pixels[y * w + x] = 110  # +100 signal
            for x in range(4, 8):
                pixels[y * w + x] = 210  # +200 signal
        img = BioRadImage(
            file_format="TIFF_8",
            width=w,
            height=h,
            bit_depth=8,
            channels=1,
            min_pixel_value=10.0,
            max_pixel_value=210.0,
            exposure=ExposureMetadata(),
            preview_png_bytes=b"",
            preview_width=w,
            preview_height=h,
            saturated_pixel_count=0,
            raw_pixels=tuple(pixels),
        )
        res = quantify_biorad_image_lanes(img, n_lanes=2, baseline_method="min")
        self.assertIsInstance(res, BioRadImageLanesResult)
        self.assertEqual(len(res.lanes), 2)
        ratio = res.lanes[1].total_iod / res.lanes[0].total_iod
        self.assertAlmostEqual(ratio, 2.0, places=4)
        self.assertFalse(res.saturation_warning)

    def test_biorad_image_lanes_explicit_boxes_and_saturation_propagation(self) -> None:
        w, h = 6, 20
        pixels = [5] * (w * h)
        for y in range(8, 11):
            for x in range(1, 3):
                pixels[y * w + x] = 255
        img = BioRadImage(
            file_format="TIFF_8",
            width=w,
            height=h,
            bit_depth=8,
            channels=1,
            min_pixel_value=5.0,
            max_pixel_value=255.0,
            exposure=ExposureMetadata(),
            preview_png_bytes=b"",
            preview_width=w,
            preview_height=h,
            saturated_pixel_count=6,
            raw_pixels=tuple(pixels),
        )
        res = quantify_biorad_image_lanes(img, lane_boxes=[(0, 3), (3, 6)], baseline_method="min")
        self.assertTrue(res.saturation_warning)
        self.assertTrue(res.lanes[0].saturation_warning)

    def test_validation_guards_zero_housekeeping_and_bad_windows(self) -> None:
        with self.assertRaises(ValueError):
            normalize_western_blot([10.0], [0.0], [20.0], [10.0])
        with self.assertRaises(ValueError):
            normalize_western_blot([10.0, 20.0], [5.0], [20.0], [5.0])
        with self.assertRaises(ValueError):
            quantify_lane_bands([1.0, 2.0, 3.0], peak_windows=[(1, 5)])
        with self.assertRaises(ValueError):
            quantify_lane_bands([1.0, float("nan"), 3.0])

    def test_invalid_baseline_method_and_empty_biorad_pixels(self) -> None:
        with self.assertRaises(ValueError):
            quantify_lane_bands([1.0, 2.0, 3.0, 4.0], baseline_method="quadratic")
        bad_img = BioRadImage(
            file_format="SCN",
            width=4,
            height=4,
            bit_depth=16,
            channels=1,
            min_pixel_value=0.0,
            max_pixel_value=0.0,
            exposure=ExposureMetadata(),
            preview_png_bytes=b"",
            preview_width=4,
            preview_height=4,
            raw_pixels=(),
        )
        with self.assertRaises(ValueError):
            quantify_biorad_image_lanes(bad_img, n_lanes=2)

    def test_frozen_immutability_and_html_repr(self) -> None:
        lane_res = quantify_lane_bands([10.0, 10.0, 100.0, 10.0, 10.0], baseline_method="min")
        self.assertIsInstance(lane_res.bands, tuple)
        self.assertIsInstance(lane_res.corrected_profile, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            lane_res.total_iod = 0.0  # type: ignore[misc]
        self.assertIn("1D Lane Densitometry", lane_res._repr_html_())

        wb_res = normalize_western_blot([10.0], [5.0], [20.0], [5.0])
        self.assertIsInstance(wb_res.warnings, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            wb_res.fold_change = 99.0  # type: ignore[misc]
        self.assertIn("Western Blot Densitometry", wb_res._repr_html_())

    def test_lane_linear_baseline_handles_sloped_background(self) -> None:
        profile = [10.0 + i * 2.0 for i in range(10)]
        profile[4] += 100.0
        profile[5] += 100.0
        res = quantify_lane_bands(profile, peak_windows=[(3, 6)], baseline_method="linear")
        self.assertAlmostEqual(res.total_iod, 200.0, delta=5.0)


if __name__ == "__main__":
    unittest.main()
