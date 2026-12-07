"""Sprint 1 (v1.6.0) parser security tests: OCR no-fabrication, ZIP path traversal, and 50 MB zip-bomb caps."""

from __future__ import annotations

import io
import os
import sys
import unittest
import zipfile

_src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

from biolabcalc.eln.parsers import MAX_ZIP_UNCOMPRESSED_BYTES, _safe_zip_read, _validate_zip_member_name
from biolabcalc.eln.parsers.doc_parser import DocParser
from biolabcalc.eln.parsers.fplc_parser import FPLCParser
from biolabcalc.eln.parsers.nanodrop_parser import NanoDropParser
from biolabcalc.eln.parsers.ocr_engine import OCREngine


def _build_zip(entries: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestParserSecurityV160(unittest.TestCase):
    """Verify BUG-04 (OCR no fabrication) and BUG-05 (safe ZIP reading)."""

    def test_ocr_engine_does_not_fabricate_protocols_on_image_bytes(self) -> None:
        fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
        for modality in ("handwritten_notebook", "whiteboard", "fraction_sheet"):
            res = OCREngine.transcribe(fake_png, modality=modality)
            self.assertEqual(res.markdown, "")
            self.assertEqual(res.tokens, [])
            self.assertEqual(res.mean_confidence, 0.0)
            self.assertEqual(res.uncertain_token_count, 0)
            self.assertTrue(res.raw_metadata.get("ocr_unavailable"))
            self.assertNotIn("Lysozyme", res.markdown)
            self.assertNotIn("Superdex", res.markdown)

    def test_validate_zip_member_name_normalizes_and_blocks_traversal(self) -> None:
        self.assertEqual(_validate_zip_member_name(r"xl\worksheets\sheet1.xml"), "xl/worksheets/sheet1.xml")
        for bad in (
            "../evil.csv",
            r"..\..\Windows\System32\evil.csv",
            "subdir/../../escape.xml",
            "/etc/passwd",
            r"\Windows\win.ini",
            "C:/secret.txt",
            r"D:\secret.txt",
            "bad\x00name.xml",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject unsafe ZIP path: {bad!r}"):
                _validate_zip_member_name(bad)

    def test_safe_zip_read_enforces_50mb_uncompressed_cap(self) -> None:
        oversized = b"A" * (MAX_ZIP_UNCOMPRESSED_BYTES + 1024)
        zip_bytes = _build_zip({"Curves.csv": oversized})
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            with self.assertRaises(ValueError):
                _safe_zip_read(zf, "Curves.csv")

        with self.assertRaises(ValueError):
            FPLCParser.parse(zip_bytes, filename="bomb.zip")

    def test_fplc_parser_blocks_zip_slip_entries(self) -> None:
        for bad_name in ("../../evil.csv", r"..\evil.csv", "/abs/Curves.csv"):
            z = _build_zip({bad_name: "Volume (ml),UV 1_280 (mAU)\n1.0,10.0\n"})
            with self.assertRaises(ValueError):
                FPLCParser.parse(z, filename="malicious.zip")

    def test_nanodrop_parser_blocks_zip_slip_and_oversized_xlsx(self) -> None:
        z_traversal = _build_zip(
            {
                "../evil.xml": "<evil/>",
                "xl/worksheets/sheet1.xml": "<worksheet/>",
            }
        )
        with self.assertRaises(ValueError):
            NanoDropParser.parse(z_traversal, filename="bad.xlsx")

        z_bomb = _build_zip({"xl/worksheets/sheet1.xml": b"X" * (MAX_ZIP_UNCOMPRESSED_BYTES + 2048)})
        with self.assertRaises(ValueError):
            NanoDropParser.parse(z_bomb, filename="bomb.xlsx")

    def test_doc_parser_blocks_zip_slip_and_oversized_docx(self) -> None:
        z_traversal = _build_zip(
            {
                r"..\..\evil.png": b"123",
                "word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
            }
        )
        with self.assertRaises(ValueError):
            DocParser.parse(z_traversal, filename="bad.docx")

        z_bomb = _build_zip(
            {
                "word/document.xml": b"B" * (MAX_ZIP_UNCOMPRESSED_BYTES + 2048),
            }
        )
        with self.assertRaises(ValueError):
            DocParser.parse(z_bomb, filename="bomb.docx")

    def test_safe_zip_read_enforces_cumulative_archive_cap(self) -> None:
        part = b"Z" * (30 * 1024 * 1024)
        z = _build_zip({"a.txt": part, "b.txt": part})
        running = [0]
        with zipfile.ZipFile(io.BytesIO(z)) as zf:
            _safe_zip_read(zf, "a.txt", running_total=running)
            with self.assertRaises(ValueError):
                _safe_zip_read(zf, "b.txt", running_total=running)

    def test_ocr_engine_text_transcribe_still_flags_uncertain_tokens_and_serializes_raw_metadata(self) -> None:
        res = OCREngine.transcribe("Add 0.5 mg/mL lysozyme\n", modality="handwritten_notebook")
        self.assertGreaterEqual(res.uncertain_token_count, 1)
        d = res.to_dict()
        self.assertIn("raw_metadata", d)


if __name__ == "__main__":
    unittest.main()
