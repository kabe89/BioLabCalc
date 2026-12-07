from __future__ import annotations

import gc
import os
import re
import tempfile
import unittest
import urllib.request
from pathlib import Path
from typing import Optional

from biolabcalc.eln.server import launch_eln_server
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store


STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "biolabcalc" / "eln" / "web" / "static"
TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "src" / "biolabcalc" / "eln" / "web" / "templates"


def _read_static(filename: str) -> str:
    return (STATIC_DIR / filename).read_text(encoding="utf-8")


class TestELNWebWiringV160(unittest.TestCase):
    """Sprint 2 verification: ELN live REST wiring, explicit demo trigger, and XSS/listener hardening."""

    def test_api_client_js_exists_and_covers_v1_endpoints(self) -> None:
        api_js = _read_static("api_client.js")
        self.assertIn("export class ELNApiClient", api_js)
        self.assertIn("apiPrefix = (options.apiPrefix || '/api/v1')", api_js)
        self.assertIn("Authorization = `Bearer ${this.authToken}`", api_js)

        required_paths = [
            "/campaigns",
            "/timepoints/timers",
            "/timepoints",
            "/files/upload",
            "/ocr-correct",
            "/fplc/integrate",
            "/fplc/pool",
            "/gels/calibrate",
            "/gels",
            "/nanodrop",
            "/nanodrop/record",
            "/inventory/hierarchy",
            "/inventory/boxes/",
            "/inventory/tubes",
            "/sequences",
            "/sops",
            "/search",
            "/theme",
            "/approvals",
            "/custom-experiments",
            "/in-vivo/studies",
            "/purchases",
            "/logs",
            "/reports/progress",
        ]
        for endpoint in required_paths:
            self.assertIn(endpoint, api_js, f"Missing /api/v1 route coverage for {endpoint}")

    def test_index_html_has_explicit_load_demo_campaign_button(self) -> None:
        html = (TEMPLATE_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="btn-load-demo-campaign"', html)
        self.assertIn("Load Demo Campaign", html)
        self.assertIn('<script type="module" src="/static/app.js"></script>', html)

    def test_app_js_wires_api_client_gates_demo_and_adds_ws_backoff(self) -> None:
        app_js = _read_static("app.js")
        self.assertIn("import { ELNApiClient } from './api_client.js';", app_js)
        self.assertIn("this.apiClient = new ELNApiClient(", app_js)

        # Constructor must NOT auto-load the demo campaign on boot
        ctor_block = app_js.split("constructor()", 1)[1].split("\n  _createEmptyCampaignState()", 1)[0]
        self.assertIn("this.campaignData = this._createEmptyCampaignState();", ctor_block)
        self.assertNotIn("this.campaignData = this._initCampaignDatabase();", ctor_block)

        # Demo trigger is explicitly wired
        self.assertIn("btn-load-demo-campaign", app_js)
        self.assertIn("this.loadDemoData()", app_js)

        # Live backend hydration & RBAC token updates
        self.assertIn("this.apiClient.listCampaigns()", app_js)
        self.assertIn("this.apiClient.getTheme()", app_js)
        self.assertIn("this.apiClient.setAuthToken(", app_js)

        # Exponential backoff WebSocket reconnection
        self.assertIn("this.wsReconnectAttempts", app_js)
        self.assertIn("Math.pow(2, this.wsReconnectAttempts)", app_js)
        self.assertIn("this.wsReconnectTimer = setTimeout", app_js)

        # All previously unescaped dynamic innerHTML interpolations are escaped
        for raw_interp in [
            "<td><code>${poId}</code></td>",
            "<td>${item}</td>",
            "<td>${catalog}</td>",
            "<td>${vendor}</td>",
            "<td>${grant}</td>",
            ">${cat}<",
            "<strong>${title}</strong>",
            ">${step.text}<",
            ">${step.duration}<",
            ">${b.mw} kDa<",
            ">Rf: ${b.rf}<",
            ">${aa}<",
        ]:
            self.assertNotIn(raw_interp, app_js, f"Unescaped innerHTML interpolation found: {raw_interp}")

        self.assertIn("this._escapeHtml(step.text)", app_js)
        self.assertIn("this._escapeHtml(b.mw)", app_js)
        self.assertIn("this._escapeHtml(aa)", app_js)

    def test_ocr_corrector_dedupes_document_click_escapes_text_and_wires_rest(self) -> None:
        ocr_js = _read_static("ocr_corrector.js")
        # Only a single document.addEventListener('click', ...) in _bindGlobalDocumentClick (not inside _bindTagInteractions)
        doc_click_matches = re.findall(r"document\.addEventListener\(\s*['\"]click['\"]", ocr_js)
        self.assertEqual(len(doc_click_matches), 1)
        self.assertIn("_bindGlobalDocumentClick()", ocr_js)
        self.assertIn("if (!this._docClickBound", ocr_js)
        self.assertIn("destroy()", ocr_js)

        # XSS escaping in popover snippet and pill attribute
        self.assertNotIn("\n          ${token.text}\n", ocr_js)
        self.assertIn("${this._escapeHtml(token.text)}", ocr_js)
        self.assertIn('data-token-id="${this._escapeHtml(id)}"', ocr_js)

        # Live REST wiring
        self.assertIn("async hydrateFromBackend(", ocr_js)
        self.assertIn("this.options.apiClient.getFile(", ocr_js)
        self.assertIn("this.options.apiClient.correctOcrToken(", ocr_js)

    def test_freezer_grid_escapes_lineage_drawer_and_wires_rest(self) -> None:
        freezer_js = _read_static("freezer_grid.js")
        self.assertIn("_escapeHtml(str)", freezer_js)
        drawer_html = freezer_js.split("drawerBody.innerHTML = `", 1)[1].split("`;", 1)[0]
        self.assertNotIn("${tube.sampleName}", drawer_html)
        self.assertNotIn("${tube.tubeId}", drawer_html)
        self.assertNotIn("${this.activeBox.locationPath}", drawer_html)
        self.assertNotIn("${s.desc}", freezer_js)
        self.assertIn("this._escapeHtml(tube.sampleName)", freezer_js)
        self.assertIn("this._escapeHtml(s.desc)", freezer_js)

        # Gated demo loading + live REST hydration & mutations
        self.assertIn("if (this.options.loadDemo)", freezer_js)
        self.assertIn("async hydrateFromBackend(", freezer_js)
        self.assertIn("this.options.apiClient.getBoxGrid(", freezer_js)
        self.assertIn("this.options.apiClient.getTubeLineage(", freezer_js)
        self.assertIn("this.options.apiClient.placeTube(", freezer_js)
        self.assertIn("this.options.apiClient.moveTube(", freezer_js)

    def test_remaining_subviewers_wire_rest_and_gate_demo_loads(self) -> None:
        fplc_js = _read_static("fplc_viewer.js")
        self.assertIn("if (this.options.loadDemo)", fplc_js)
        self.assertIn("loadDemoData()", fplc_js)
        self.assertIn("hydrateFromPool(", fplc_js)
        self.assertIn("this.options.apiClient.poolFractions(", fplc_js)
        self.assertIn("this.options.apiClient.integrateFplc(", fplc_js)

        gel_js = _read_static("gel_canvas.js")
        self.assertIn("if (this.options.loadDemo)", gel_js)
        self.assertIn("loadDemoData()", gel_js)
        self.assertIn("hydrateFromBackend(", gel_js)
        self.assertIn("this.options.apiClient.tagGelLane(", gel_js)
        self.assertIn("this.options.apiClient.getGel(", gel_js)

        spec_js = _read_static("spectrum_viewer.js")
        self.assertIn("if (this.options.loadDemo)", spec_js)
        self.assertIn("loadDemoData()", spec_js)
        self.assertIn("hydrateFromBackend()", spec_js)
        self.assertIn("this.options.apiClient.listNanodrop()", spec_js)
        self.assertIn("this.options.apiClient.recordNanodrop(", spec_js)

        timer_js = _read_static("timer_widget.js")
        self.assertIn("_escapeHtml(str)", timer_js)
        self.assertIn("hydrateFromBackend(", timer_js)
        self.assertIn("this.options.apiClient.startTimer(", timer_js)
        self.assertIn("this.options.apiClient.stopTimer(", timer_js)
        self.assertIn("this.options.apiClient.recordTimepoint(", timer_js)

    def test_live_http_server_serves_api_client_and_updated_frontend(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            old_home: Optional[str] = os.environ.get("BIOLABCALC_HOME")
            old_storage: Optional[str] = os.environ.get("BIOLABCALC_STORAGE_DIR")
            os.environ["BIOLABCALC_HOME"] = tmpdir
            os.environ["BIOLABCALC_STORAGE_DIR"] = tmpdir
            reset_sqlite_store()
            try:
                base_url = launch_eln_server(
                    host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True
                )
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                with opener.open(f"{base_url}/static/api_client.js", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertIn("export class ELNApiClient", body)

                with opener.open(f"{base_url}/static/app.js", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertIn("ELNApiClient", body)

                with opener.open(f"{base_url}/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("btn-load-demo-campaign", html)
            finally:
                try:
                    get_sqlite_store().close()
                except Exception:
                    pass
                reset_sqlite_store()
                gc.collect()
                if old_home is None:
                    os.environ.pop("BIOLABCALC_HOME", None)
                else:
                    os.environ["BIOLABCALC_HOME"] = old_home
                if old_storage is None:
                    os.environ.pop("BIOLABCALC_STORAGE_DIR", None)
                else:
                    os.environ["BIOLABCALC_STORAGE_DIR"] = old_storage


if __name__ == "__main__":
    unittest.main()
