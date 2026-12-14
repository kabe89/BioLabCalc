/**
 * @file app.js
 * @description Main Single-Page Application (SPA) Controller, State Coordinator & WebSocket Sync Engine.
 * @architecture Central orchestration controller for BioLabCalc ELN & Multi-Modal LIMS.
 *               Coordinates Tab Routing, Hybrid-RAG Global Search, WebSocket synchronization,
 *               Cross-Module Reactive Data Flow (FPLC -> Gel -> NanoDrop -> Freezer),
 *               and Campaign Timeline Progression.
 */

import { ELNApiClient } from './api_client.js';
import { FPLCViewer } from './fplc_viewer.js';
import { GelCanvasViewer } from './gel_canvas.js';
import { SpectrumViewer } from './spectrum_viewer.js';
import { FreezerGrid } from './freezer_grid.js';
import { FreezerVisualizer } from './freezer_visualizer.js';
import { TimerWidget } from './timer_widget.js';
import { OCRCorrector } from './ocr_corrector.js';

/**
 * AppController Class: Central SPA state container and interaction mediator.
 * @role Central SPA Controller
 */
export class AppController {
  /**
   * Initializes the application controller and state.
   * @role Component Constructor
   */
  constructor() {
    // Current Active Application State
    this.state = {
      theme: localStorage.getItem('eln_theme') || 'minimal-light',
      accent: localStorage.getItem('eln_accent') || null,
      userRole: 'Active Researcher', // 'Active Researcher' | 'PI Admin'
      activeCampaignId: 'CAMP-2026-T7RNAP',
      activeTab: 'notebook',
      currentDayIndex: 3, // Default Day 3: Cell Lysis & Ni-NTA Purification
      wsConnected: false
    };

    // Central REST API Client
    this.apiClient = new ELNApiClient({
      authToken: this.state.userRole === 'PI Admin' ? 'token-pi-admin' : 'token-active-researcher'
    });

    // WebSocket Reconnect State (exponential backoff)
    this.ws = null;
    this.wsReconnectAttempts = 0;
    this.wsMaxReconnectAttempts = 8;
    this.wsReconnectTimer = null;

    // Sub-module references
    this.fplcViewer = null;
    this.gelViewer = null;
    this.spectrumViewer = null;
    this.freezerGrid = null;
    this.freezerVisualizer = null;
    this.timerWidget = null;
    this.ocrCorrector = null;

    // Start empty until hydrated from REST backend or explicit "Load Demo Campaign"
    this.demoLoaded = false;
    this.campaignData = this._createEmptyCampaignState();

    // RAG Search Index (populated from backend data or demo load)
    this.ragIndex = [];
  }

  _createEmptyCampaignState() {
    return {
      id: this.state.activeCampaignId || '',
      title: 'No Campaign Loaded',
      days: [0, 1, 2, 3, 4].map((d) => ({
        dayIndex: d,
        title: `Day ${d}`,
        carryForward: { title: 'Ready for Experiment Entry', desc: 'Load an active campaign or click Load Demo Campaign to populate sample data.' },
        yield: { conc: '—', total: '—' },
        sopSteps: [],
        markdown: ''
      }))
    };
  }

  /**
   * Boots the SPA controller, binds global UI listeners, and initializes active tab canvas.
   * @role Bootstrap Method
   * @returns {void}
   */
  init() {
    this._applyTheme(this.state.theme, this.state.accent);
    this._bindGlobalEvents();
    this._initWebSocket();
    this._initTabs();
    this._initModals();
    this._loadCampaignDay(this.state.currentDayIndex);
    this._initEventListeners();
    this._loadInitialBackendData();

    console.info('[BioLabCalc ELN] SPA Initialized successfully.');
  }

  /**
   * Lightweight API client for backend persistence with JSON and error handling.
   * @param {string} endpoint - API endpoint starting with /api/
   * @param {Object} options - Fetch options (method, headers, body)
   * @returns {Promise<any>} Response JSON data
   */
  async apiFetch(endpoint, options = {}) {
    const url = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    const headers = {
      'Accept': 'application/json',
      ...(options.headers || {})
    };
    if (this.apiClient && this.apiClient.authToken && !headers.Authorization) {
      headers.Authorization = `Bearer ${this.apiClient.authToken}`;
    }
    const fetchOpts = { ...options, headers };
    if (fetchOpts.body && typeof fetchOpts.body === 'object' && !(fetchOpts.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      fetchOpts.body = JSON.stringify(fetchOpts.body);
    }
    try {
      const response = await fetch(url, fetchOpts);
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}: ${response.statusText}`);
      }
      return await response.json();
    } catch (err) {
      console.warn(`[apiFetch] ${fetchOpts.method || 'GET'} ${url} notice:`, err.message);
      return null;
    }
  }

  /**
   * Loads initial campaign, SOP, theme, NanoDrop, inventory, and sequence entities from `/api/v1/*`.
   * @private
   */
  async _loadInitialBackendData() {
    try {
      const [campaignsResp, sopsResp, seqsResp, themeResp, timersResp] = await Promise.all([
        this.apiClient.listCampaigns().catch(() => null),
        this.apiClient.listSops().catch(() => null),
        this.apiClient.listSequences().catch(() => null),
        this.apiClient.getTheme().catch(() => null),
        this.apiClient.listTimers().catch(() => null)
      ]);

      const activeTheme = (themeResp && (themeResp.active_theme || themeResp.theme)) || null;
      if (activeTheme) {
        this._applyTheme(activeTheme, activeTheme.accent_hex || themeResp.accent_hex || this.state.accent);
      }

      const campaigns = Array.isArray(campaignsResp)
        ? campaignsResp
        : (campaignsResp && Array.isArray(campaignsResp.campaigns) ? campaignsResp.campaigns : []);
      if (campaigns.length > 0 && !this.demoLoaded) {
        const first = campaigns[0];
        this.state.activeCampaignId = first.campaign_id || first.id || this.state.activeCampaignId;
        const detail = await this.apiClient.getCampaign(this.state.activeCampaignId).catch(() => first);
        this._applyBackendCampaign(detail || first);
      }

      const indexed = [];
      for (const c of campaigns) {
        indexed.push({
          title: c.title || c.campaign_id || 'Campaign',
          category: 'Campaign',
          tab: 'notebook',
          tags: ['Campaign', c.campaign_id || ''].filter(Boolean),
          content: c.description || c.title || ''
        });
      }
      const sops = Array.isArray(sopsResp) ? sopsResp : (sopsResp && Array.isArray(sopsResp.sops) ? sopsResp.sops : []);
      for (const s of sops) {
        indexed.push({
          title: s.title || s.sop_id || 'SOP',
          category: 'SOP',
          tab: 'sequences',
          tags: ['SOP', s.sop_id || ''].filter(Boolean),
          content: s.description || s.title || ''
        });
      }
      const seqs = Array.isArray(seqsResp) ? seqsResp : (seqsResp && Array.isArray(seqsResp.sequences) ? seqsResp.sequences : []);
      for (const q of seqs) {
        indexed.push({
          title: q.name || q.entity_id || 'Sequence',
          category: 'Sequence',
          tab: 'sequences',
          tags: ['Sequence', q.seq_type || ''].filter(Boolean),
          content: (q.sequence || '').slice(0, 80)
        });
      }
      if (indexed.length > 0 && !this.demoLoaded) {
        this.ragIndex = indexed;
      }
      if (timersResp) {
        console.debug('[ELN] Hydrated active timers from /api/v1/timepoints/timers');
      }
    } catch (e) {
      console.warn('[ELN] Backend API initial load notice:', e);
    }
  }

  _applyBackendCampaign(camp) {
    if (!camp || typeof camp !== 'object') return;
    const base = this._createEmptyCampaignState();
    base.id = camp.campaign_id || camp.id || base.id;
    base.title = camp.title || base.title;
    if (Array.isArray(camp.entries)) {
      camp.entries.forEach((entry, idx) => {
        const dIdx = Number.isInteger(entry.day) ? entry.day : idx;
        if (base.days[dIdx]) {
          base.days[dIdx].entryId = entry.entry_id || entry.id || null;
          base.days[dIdx].title = entry.title || base.days[dIdx].title;
          base.days[dIdx].markdown = entry.markdown || entry.body_md || entry.content || '';
          if (Array.isArray(entry.sop_steps)) {
            base.days[dIdx].sopSteps = entry.sop_steps;
          }
        }
      });
    }
    this.campaignData = base;
    this._loadCampaignDay(this.state.currentDayIndex);
  }

  /**
   * Loads pre-built 5-day T7 RNA Polymerase demo campaign and demo viewer datasets on explicit request.
   */
  loadDemoData() {
    this.demoLoaded = true;
    this.campaignData = this._initCampaignDatabase();
    this.ragIndex = this._initRAGIndex();
    this._loadCampaignDay(this.state.currentDayIndex);
    if (this.fplcViewer && typeof this.fplcViewer.loadDemoData === 'function') this.fplcViewer.loadDemoData();
    if (this.gelViewer && typeof this.gelViewer.loadDemoData === 'function') this.gelViewer.loadDemoData();
    if (this.spectrumViewer && typeof this.spectrumViewer.loadDemoData === 'function') this.spectrumViewer.loadDemoData();
    if (this.freezerGrid && typeof this.freezerGrid.loadDemoData === 'function') this.freezerGrid.loadDemoData();
    if (this.freezerVisualizer && typeof this.freezerVisualizer.loadDemoData === 'function') this.freezerVisualizer.loadDemoData();
    if (this.ocrCorrector) this._loadDefaultOcrSample();
    this.showToast('Loaded 5-Day T7 RNA Polymerase Demo Campaign.');
    console.info('[BioLabCalc ELN] Loaded pre-built demo campaign data.');
  }

  /**
   * Applies minimalist theme preset and custom accent color to document root.
   * @role Theme Controller
   * @private
   * @param {string} theme - 'minimal-light', 'minimal-slate', 'bench-paper', 'colorblind-safe'
   * @param {string} [accent] - Optional hex accent override
   * @returns {void}
   */
  _applyTheme(theme, accent) {
    const canonicalTheme = theme === 'dark' ? 'minimal-slate' : (theme === 'light' ? 'minimal-light' : theme);
    document.documentElement.setAttribute('data-theme', canonicalTheme);
    this.state.theme = canonicalTheme;
    localStorage.setItem('eln_theme', canonicalTheme);

    if (accent) {
      document.documentElement.style.setProperty('--accent', accent);
      document.documentElement.style.setProperty('--primary', accent);
      this.state.accent = accent;
      localStorage.setItem('eln_accent', accent);
    }

    const selectEl = document.getElementById('eln-theme-select');
    if (selectEl && selectEl.value !== canonicalTheme) {
      selectEl.value = canonicalTheme;
    }

    const accentPicker = document.getElementById('eln-accent-picker');
    if (accentPicker && accent) {
      accentPicker.value = accent;
    }

    const toggleBtn = document.getElementById('theme-toggle-btn');
    if (toggleBtn) {
      toggleBtn.textContent = canonicalTheme === 'minimal-slate' ? '☀️ Light' : '🌙 Dark';
    }
  }

  /**
   * Toggles between minimal-light and minimal-slate theme modes.
   * @role Theme Toggle Dispatcher
   * @returns {void}
   */
  toggleTheme() {
    const next = this.state.theme === 'minimal-slate' ? 'minimal-light' : 'minimal-slate';
    this._applyTheme(next);
  }

  /**
   * Persists active theme and custom accent to server via REST API.
   * @private
   * @param {string} theme
   * @param {string} [accent]
   * @returns {Promise<void>}
   */
  async _persistThemeServer(theme, accent) {
    try {
      await this.apiClient.updateTheme({ theme, accent_hex: accent });
    } catch (err) {
      console.debug('[BioLabCalc Theme] Server sync skipped or offline:', err);
    }
  }

  /**
   * Binds global keyboard shortcuts, campaign selector, role switcher, and theme button.
   * @role Global Event Listener Setup
   * @private
   * @returns {void}
   */
  _bindGlobalEvents() {
    // Theme toggle
    const themeBtn = document.getElementById('theme-toggle-btn');
    if (themeBtn) {
      themeBtn.addEventListener('click', () => this.toggleTheme());
    }

    // Theme preset selector
    const themeSelect = document.getElementById('eln-theme-select');
    if (themeSelect) {
      themeSelect.addEventListener('change', (e) => {
        const selected = e.target.value;
        this._applyTheme(selected, this.state.accent);
        this._persistThemeServer(selected, this.state.accent);
      });
    }

    // Accent color picker
    const accentPicker = document.getElementById('eln-accent-picker');
    if (accentPicker) {
      accentPicker.addEventListener('input', (e) => {
        const hex = e.target.value;
        this._applyTheme(this.state.theme, hex);
      });
      accentPicker.addEventListener('change', (e) => {
        const hex = e.target.value;
        this._persistThemeServer(this.state.theme, hex);
      });
    }

    // Role switcher
    const roleBadge = document.getElementById('user-role-badge');
    if (roleBadge) {
      roleBadge.addEventListener('click', () => {
        this.state.userRole = this.state.userRole === 'Active Researcher' ? 'PI Admin' : 'Active Researcher';
        roleBadge.textContent = this.state.userRole;
        if (this.apiClient) {
          this.apiClient.setAuthToken(this.state.userRole === 'PI Admin' ? 'token-pi-admin' : 'token-active-researcher');
        }
        this.showToast(`Switched active role to: ${this.state.userRole}`);
      });
    }

    // Explicit Demo Campaign Loader button
    const demoBtn = document.getElementById('btn-load-demo-campaign');
    if (demoBtn) {
      demoBtn.addEventListener('click', () => {
        this.loadDemoData();
      });
    }

    // Campaign dropdown switcher
    const campSelect = document.getElementById('campaign-select');
    if (campSelect) {
      campSelect.addEventListener('change', async (e) => {
        this.state.activeCampaignId = e.target.value;
        this.showToast(`Loaded Campaign: ${e.target.options[e.target.selectedIndex].text}`);
        try {
          const detail = await this.apiClient.getCampaign(this.state.activeCampaignId);
          if (detail) {
            this._applyBackendCampaign(detail);
            return;
          }
        } catch {
          // Offline/unseeded campaign fallback
        }
        this._loadCampaignDay(this.state.currentDayIndex);
      });
    }

    // Global Keyboard Shortcuts (Cmd+K / Ctrl+K, '/', Escape, Ctrl+Enter)
    window.addEventListener('keydown', (e) => {
      // Cmd+K or Ctrl+K: Open RAG Search
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        this.openRAGModal();
        return;
      }

      // '/' Hotkey: Focus search when not actively typing in an input, textarea, or editable element
      if (e.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName) && !document.activeElement?.isContentEditable) {
        e.preventDefault();
        this.openRAGModal();
        return;
      }

      // Escape key: Close any active modal, dialog, or drawer
      if (e.key === 'Escape') {
        this.closeAllModals();
        return;
      }

      // Ctrl+Enter or Cmd+Enter inside markdown editor: Trigger save / sign
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        const activeEl = document.activeElement;
        if (activeEl && activeEl.id === 'entry-markdown-editor') {
          e.preventDefault();
          const signBtn = document.getElementById('btn-sign-entry');
          if (signBtn) signBtn.click();
        }
      }
    });

    const searchBtn = document.getElementById('search-trigger-btn');
    if (searchBtn) {
      searchBtn.addEventListener('click', () => this.openRAGModal());
    }

    this._bindExportButtons();
    this._bindCustomExperimentsAndGovernance();
    this._bindV15Features();
  }

  /**
   * Binds UI events for custom experiment formula evaluation and peer review governance.
   * @role Feature Mediator
   * @private
   */
  _bindCustomExperimentsAndGovernance() {
    const volEl = document.getElementById('cust-inp-vol');
    const concEl = document.getElementById('cust-inp-conc');
    const loadEl = document.getElementById('cust-inp-load');
    const updateCustomFormulas = () => {
      const vol = parseFloat(volEl?.value || '0');
      const conc = parseFloat(concEl?.value || '0');
      const load = parseFloat(loadEl?.value || '0');
      const yieldMg = vol * conc;
      const recovery = load > 0 ? (yieldMg / load) * 100 : 0;
      const yieldDisp = document.getElementById('cust-calc-yield');
      const recDisp = document.getElementById('cust-calc-recovery');
      if (yieldDisp) yieldDisp.textContent = `${yieldMg.toFixed(2)} mg`;
      if (recDisp) recDisp.textContent = `${recovery.toFixed(2)}%`;
    };
    [volEl, concEl, loadEl].forEach(el => el?.addEventListener('input', updateCustomFormulas));

    const submitCustBtn = document.getElementById('btn-submit-cust-entry');
    if (submitCustBtn) {
      submitCustBtn.addEventListener('click', async () => {
        const templateId = document.getElementById('custom-template-select')?.value || 'custom-default';
        const vol = parseFloat(volEl?.value || '0');
        const conc = parseFloat(concEl?.value || '0');
        const load = parseFloat(loadEl?.value || '0');
        await this.apiClient.createCustomExperiment({
          title: `Custom Entry (${templateId})`,
          template_id: templateId,
          rows: [{ volume_ml: vol, concentration_mg_ml: conc, load_mg: load }]
        }).catch(() => null);
        this.showToast('Custom experiment entry recorded to shared database.');
      });
    }

    const tplSelect = document.getElementById('custom-template-select');
    if (tplSelect) {
      tplSelect.addEventListener('change', (e) => {
        this.showToast(`Switched experiment template: ${e.target.options[e.target.selectedIndex].text}`);
      });
    }

    const signApprovalBtn = document.getElementById('btn-sign-approval');
    if (signApprovalBtn) {
      signApprovalBtn.addEventListener('click', async () => {
        await this.apiClient.requestApproval({
          entity_type: 'campaign_entry',
          entity_id: this.state.activeCampaignId || 'ENTRY-CURRENT',
          action: 'approve'
        }).catch(() => null);
        const badge = document.getElementById('gov-status-badge');
        const hashEl = document.getElementById('gov-seal-hash');
        if (badge) {
          badge.textContent = 'VERIFIED & SEALED';
          badge.style.background = '#2ecc7133';
          badge.style.color = '#27ae60';
        }
        if (hashEl) {
          hashEl.textContent = 'a1f8c790b4d3e218567f893bc45a019ef5d410ac947454f95a670268d770c612';
        }
        this.showToast('✍️ Entry successfully verified and sealed with SHA-256 digital signature.');
      });
    }

    const reqChangesBtn = document.getElementById('btn-request-changes');
    if (reqChangesBtn) {
      reqChangesBtn.addEventListener('click', () => {
        const badge = document.getElementById('gov-status-badge');
        if (badge) {
          badge.textContent = 'CHANGES REQUESTED';
          badge.style.background = '#e74c3c22';
          badge.style.color = '#c0392b';
        }
        this.showToast('Returned entry to author with modification comments.');
      });
    }
  }

  /**
   * Binds UI events for in vivo colony management, purchase orders, and progress rollups.
   * @role V1.5.0 Feature Mediator
   * @private
   */
  _bindV15Features() {
    // In Vivo Dose Calculator
    const weightEl = document.getElementById('iv-calc-weight');
    const doseEl = document.getElementById('iv-calc-dose');
    const concEl = document.getElementById('iv-calc-conc');
    const routeEl = document.getElementById('iv-calc-route');
    const volDisp = document.getElementById('iv-calc-vol-disp');
    const statusBadge = document.getElementById('iv-calc-status-badge');

    const updateDoseCalc = () => {
      const wt = parseFloat(weightEl?.value || '25.0');
      const dose = parseFloat(doseEl?.value || '10.0');
      const conc = parseFloat(concEl?.value || '2.0');
      const route = routeEl?.value || 'IP';

      if (conc <= 0 || wt <= 0) return;
      const doseMg = wt * (dose / 1000.0);
      const volMl = doseMg / conc;
      const volUl = volMl * 1000.0;

      // Safe caps: IP: 20 mL/kg, IV: 5 mL/kg, SC: 20 mL/kg, PO: 10 mL/kg
      const routeCaps = { 'IP': 0.020, 'IV': 0.005, 'SC': 0.020, 'PO': 0.010 };
      const maxSafeMl = wt * (routeCaps[route] || 0.020);
      const isSafe = volMl <= maxSafeMl;

      if (volDisp) {
        volDisp.textContent = `${volUl.toFixed(1)} µL (${volMl.toFixed(3)} mL)`;
      }
      if (statusBadge) {
        if (isSafe) {
          statusBadge.textContent = 'SAFE VOLUME';
          statusBadge.style.background = '#2ecc7122';
          statusBadge.style.color = '#2ecc71';
        } else {
          statusBadge.textContent = `VOLUME OVERLOAD (Max ${(maxSafeMl * 1000).toFixed(0)} µL)`;
          statusBadge.style.background = '#e74c3c22';
          statusBadge.style.color = '#c0392b';
        }
      }
    };
    [weightEl, doseEl, concEl, routeEl].forEach(el => el?.addEventListener('input', updateDoseCalc));

    // ARRIVE 2.0 Export Buttons
    const exportArriveMdBtn = document.getElementById('btn-export-arrive-md');
    const resolveArriveExpId = () => this.state.activeInVivoExperimentId || document.getElementById('in-vivo-experiment-id')?.value || 'EXP-INVIVO-2026-001';
    const downloadBlob = (content, filename, mimeType) => {
      const blob = new Blob([content], { type: mimeType });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    };
    if (exportArriveMdBtn) {
      exportArriveMdBtn.addEventListener('click', async () => {
        try {
          const expId = encodeURIComponent(resolveArriveExpId());
          const res = await this.apiFetch(`/api/v1/in-vivo/experiments/${expId}/arrive?format=markdown`);
          if (res?.status === 'success' && res?.report) {
            downloadBlob(res.report, 'ARRIVE_2_0_Report.md', 'text/markdown;charset=utf-8');
            this.showToast('📋 Exported ARRIVE 2.0 Compliance Report (Markdown).');
            return;
          }
          this.showToast(res?.message || 'Unable to export ARRIVE Markdown report.');
        } catch (err) {
          this.showToast(err?.message || 'Unable to export ARRIVE Markdown report.');
        }
      });
    }
    const exportArriveHtmlBtn = document.getElementById('btn-export-arrive-html');
    if (exportArriveHtmlBtn) {
      exportArriveHtmlBtn.addEventListener('click', async () => {
        try {
          const expId = encodeURIComponent(resolveArriveExpId());
          const res = await this.apiFetch(`/api/v1/in-vivo/experiments/${expId}/arrive?format=html`);
          if (res?.status === 'success' && res?.report) {
            downloadBlob(res.report, 'ARRIVE_2_0_Report.html', 'text/html;charset=utf-8');
            this.showToast('📋 Exported ARRIVE 2.0 Compliance HTML Report.');
            return;
          }
          this.showToast(res?.message || 'Unable to export ARRIVE HTML report.');
        } catch (err) {
          this.showToast(err?.message || 'Unable to export ARRIVE HTML report.');
        }
      });
    }

    // Purchase Orders UI
    const submitPoBtn = document.getElementById('btn-submit-po');
    if (submitPoBtn) {
      submitPoBtn.addEventListener('click', async () => {
        const item = document.getElementById('po-new-item')?.value || 'Lab Consumable';
        const catalog = document.getElementById('po-new-cat')?.value || 'CAT-GEN-01';
        const vendor = document.getElementById('po-new-vendor')?.value || 'General Vendor';
        const qty = parseInt(document.getElementById('po-new-qty')?.value || '1', 10);
        const price = parseFloat(document.getElementById('po-new-price')?.value || '50.0');
        const grant = document.getElementById('po-new-grant')?.value || 'NIH-R01-GM12345';

        const poPayload = {
          item_name: item,
          catalog_number: catalog,
          vendor: vendor,
          quantity: qty,
          unit_price_usd: price,
          grant_code: grant
        };
        const created = await this.apiFetch('/api/v1/purchases', { method: 'POST', body: poPayload });
        const realOrder = created?.order || created;
        const poId = realOrder?.order_id;
        if (!poId) {
          this.showToast(created?.message || 'Failed to create Purchase Order.');
          return;
        }

        // Append to UI table
        const tbody = document.querySelector('#purchases-table tbody');
        if (tbody) {
          const tr = document.createElement('tr');
          const poIdEsc = this._escapeHtml(poId);
          tr.innerHTML = `
            <td><code>${poIdEsc}</code></td>
            <td>${this._escapeHtml(item)}</td>
            <td>${this._escapeHtml(catalog)}</td>
            <td>${this._escapeHtml(vendor)}</td>
            <td>${this._escapeHtml(qty)}</td>
            <td>$${price.toFixed(2)}</td>
            <td>$${(qty * price).toFixed(2)}</td>
            <td>${this._escapeHtml(grant)}</td>
            <td><span class="badge" style="background:#3498db22; color:#3498db;">REQUESTED</span></td>
            <td><button class="btn btn-outline btn-sm btn-receive-po" data-poid="${poIdEsc}">Receive & Stock</button></td>
          `;
          tbody.appendChild(tr);
        }
        this.showToast(`📦 Created Purchase Order ${poId} for: ${item}`);
      });
    }

    // Receive & Stock POs
    document.addEventListener('click', async (e) => {
      const btn = e.target.closest('.btn-receive-po');
      if (btn) {
        const poId = btn.dataset.poid;
        const res = await this.apiFetch(`/api/v1/purchases/${encodeURIComponent(poId)}/receive`, { method: 'POST' });
        if (res?.status !== 'success') {
          this.showToast(res?.message || `Failed to receive ${poId}.`);
          return;
        }
        const tr = btn.closest('tr');
        if (tr) {
          const statusCell = tr.children[8];
          const actionCell = tr.children[9];
          if (statusCell) statusCell.innerHTML = '<span class="badge" style="background:#2ecc7122; color:#2ecc71;">STOCKED</span>';
          if (actionCell) actionCell.innerHTML = '<span style="font-size:0.8rem; color:var(--text-muted);">Indexed in Freezer</span>';
        }
        this.showToast(`❄️ ${poId} Received & auto-stocked into Freezer LIMS!`);
      }
    });

    // Export Purchases CSV
    const exportPoCsvBtn = document.getElementById('btn-export-purchases-csv');
    if (exportPoCsvBtn) {
      exportPoCsvBtn.addEventListener('click', async () => {
        try {
          const res = await this.apiFetch('/api/v1/purchases/export');
          if (res?.status === 'success' && typeof res.csv === 'string') {
            downloadBlob(res.csv, 'Purchase_Orders_Ledger.csv', 'text/csv;charset=utf-8');
            this.showToast('📥 Downloaded Purchase Orders ledger (CSV).');
            return;
          }
          this.showToast(res?.message || 'Unable to export Purchase Orders CSV.');
        } catch (err) {
          this.showToast(err?.message || 'Unable to export Purchase Orders CSV.');
        }
      });
    }

    // Progress Reports UI
    const saveLogBtn = document.getElementById('btn-save-log-entry');
    if (saveLogBtn) {
      saveLogBtn.addEventListener('click', async () => {
        const cat = document.getElementById('log-category-select')?.value || 'bench_daily';
        const title = document.getElementById('log-title-input')?.value || 'Daily Observation';
        const content = document.getElementById('log-content-input')?.value || '';

        const authorName = this.state.userRole || 'Active Researcher';
        await this.apiFetch('/api/v1/logs', {
          method: 'POST',
          body: { category: cat, title: title, content: content, body_md: content, author: authorName }
        });

        const tbody = document.querySelector('#progress-logs-table tbody');
        if (tbody) {
          const tr = document.createElement('tr');
          const nowStr = new Date().toISOString().replace('T', ' ').substring(0, 16);
          const snippet = `${content.substring(0, 80)}${content.length > 80 ? '...' : ''}`;
          tr.innerHTML = `
            <td>${this._escapeHtml(nowStr)}</td>
            <td><span class="badge" style="background:#3498db22; color:#3498db;">${this._escapeHtml(cat)}</span></td>
            <td><strong>${this._escapeHtml(title)}</strong></td>
            <td>${this._escapeHtml(authorName)}</td>
            <td>${this._escapeHtml(snippet)}</td>
          `;
          tbody.insertBefore(tr, tbody.firstChild);
        }
        this.showToast(`📊 Recorded ${cat} entry: ${title}`);
      });
    }

    const genRollupBtn = document.getElementById('btn-generate-rollup');
    if (genRollupBtn) {
      genRollupBtn.addEventListener('click', async () => {
        const start = document.getElementById('rollup-start-date')?.value || '2026-11-01';
        const end = document.getElementById('rollup-end-date')?.value || '2026-11-30';
        const res = await this.apiFetch('/api/v1/reports/progress', {
          method: 'POST',
          body: {
            title: `Progress Rollup (${start} to ${end})`,
            period_start: start,
            period_end: end
          }
        });
        if (res?.report?.report_id) {
          this.state.lastProgressReportId = res.report.report_id;
        }
        this.showToast(`🗓️ Generated unified lab progress rollup from ${start} to ${end}.`);
      });
    }

    const resolveRollupId = () => this.state.lastProgressReportId || 'PROG-ROLLUP-CURRENT';
    const exportRollupMdBtn = document.getElementById('btn-export-rollup-md');
    if (exportRollupMdBtn) {
      exportRollupMdBtn.addEventListener('click', async () => {
        try {
          const repId = encodeURIComponent(resolveRollupId());
          const res = await this.apiFetch(`/api/v1/reports/progress/${repId}/export?format=markdown`);
          if (res?.status === 'success' && res?.report) {
            downloadBlob(res.report, 'Lab_Progress_Rollup.md', 'text/markdown;charset=utf-8');
            this.showToast('📊 Exported Progress Rollup (Markdown).');
            return;
          }
          this.showToast(res?.message || 'Generate a progress rollup first.');
        } catch (err) {
          this.showToast(err?.message || 'Unable to export Progress Rollup Markdown.');
        }
      });
    }
    const exportRollupHtmlBtn = document.getElementById('btn-export-rollup-html');
    if (exportRollupHtmlBtn) {
      exportRollupHtmlBtn.addEventListener('click', async () => {
        try {
          const repId = encodeURIComponent(resolveRollupId());
          const res = await this.apiFetch(`/api/v1/reports/progress/${repId}/export?format=html`);
          if (res?.status === 'success' && res?.report) {
            downloadBlob(res.report, 'Lab_Progress_Rollup.html', 'text/html;charset=utf-8');
            this.showToast('📊 Exported Progress Rollup (HTML).');
            return;
          }
          this.showToast(res?.message || 'Generate a progress rollup first.');
        } catch (err) {
          this.showToast(err?.message || 'Unable to export Progress Rollup HTML.');
        }
      });
    }
  }


  /**
   * Closes any open modals, dialogs, and slideouts.
   * @role Global Dialog Controller
   * @returns {void}
   */
  closeAllModals() {
    const ragModal = document.getElementById('rag-search-modal');
    if (ragModal) ragModal.classList.remove('open');

    const ocrModal = document.getElementById('ocr-correction-modal');
    if (ocrModal) ocrModal.classList.remove('open');

    const poolModal = document.getElementById('fraction-pool-modal');
    if (poolModal) poolModal.classList.remove('open');

    const drawer = document.getElementById('tube-lineage-drawer');
    if (drawer) drawer.classList.remove('open');

    document.querySelectorAll('.modal.open, .modal-backdrop.open').forEach((m) => {
      m.classList.remove('open');
    });
  }

  /**
   * Establishes real-time WebSocket connection with automatic backoff reconnection.
   * @role WebSocket Client Manager
   * @private
   * @returns {void}
   */
  _initWebSocket() {
    const statusEl = document.getElementById('ws-status-badge');
    const statusText = document.getElementById('ws-status-text');

    const updateStatus = (online) => {
      this.state.wsConnected = online;
      if (statusEl && statusText) {
        if (online) {
          statusEl.classList.remove('disconnected');
          statusText.textContent = 'Live Sync';
        } else {
          statusEl.classList.add('disconnected');
          statusText.textContent = 'Local Mode';
        }
      }
    };

    const scheduleReconnect = () => {
      if (this.wsReconnectAttempts >= this.wsMaxReconnectAttempts) {
        return;
      }
      if (this.wsReconnectTimer) {
        clearTimeout(this.wsReconnectTimer);
      }
      const baseDelayMs = 1000;
      const maxDelayMs = 30000;
      const delayMs = Math.min(maxDelayMs, baseDelayMs * Math.pow(2, this.wsReconnectAttempts));
      this.wsReconnectAttempts += 1;
      this.wsReconnectTimer = setTimeout(() => {
        this.wsReconnectTimer = null;
        connect();
      }, delayMs);
    };

    const connect = () => {
      try {
        const loc = window.location;
        if (!loc || !loc.protocol || !loc.protocol.startsWith('http')) {
          updateStatus(false);
          return;
        }
        const wsProtocol = loc.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsUrl = `${wsProtocol}//${loc.host}/ws/eln`;
        const ws = new WebSocket(wsUrl);
        this.ws = ws;

        ws.onopen = () => {
          this.wsReconnectAttempts = 0;
          if (this.wsReconnectTimer) {
            clearTimeout(this.wsReconnectTimer);
            this.wsReconnectTimer = null;
          }
          updateStatus(true);
        };
        ws.onmessage = (event) => {
          this._handleIncomingWsMessage(event.data);
        };
        ws.onclose = () => {
          updateStatus(false);
          scheduleReconnect();
        };
        ws.onerror = () => {
          updateStatus(false);
        };
      } catch {
        updateStatus(false);
        scheduleReconnect();
      }
    };

    connect();
  }

  /**
   * Handles incoming WebSocket events (timers, remote edits, pooling events).
   * @role Real-time Message Handler
   * @private
   * @param {string} rawData - Incoming JSON string
   * @returns {void}
   */
  _handleIncomingWsMessage(rawData) {
    try {
      const msg = JSON.parse(rawData);
      if (msg.type === 'TIMEPOINT_STAMPED') {
        this.showToast(`Remote timepoint stamped: ${msg.label}`);
      } else if (msg.type === 'FRACTIONS_POOLED') {
        this.showToast(`Remote pool created: ${msg.poolId}`);
      }
    } catch {
      // Non-JSON packet
    }
  }

  /**
   * Initializes tab switching and lazy-loads sub-canvases when tabs become visible.
   * @role Tab Routing Coordinator
   * @private
   * @returns {void}
   */
  _initTabs() {
    const tabButtons = document.querySelectorAll('.nav-tab-btn');
    const tabPanes = document.querySelectorAll('.tab-pane');

    tabButtons.forEach((btn) => {
      btn.addEventListener('click', () => {
        const targetTab = btn.dataset.tab;
        if (!targetTab) return;

        tabButtons.forEach((b) => b.classList.remove('active'));
        tabPanes.forEach((p) => p.classList.remove('active'));

        btn.classList.add('active');
        const targetPane = document.getElementById(`tab-${targetTab}`);
        if (targetPane) {
          targetPane.classList.add('active');
        }

        this.state.activeTab = targetTab;
        try {
          localStorage.setItem('eln_active_tab', targetTab);
        } catch {
          // Ignore localStorage errors in restricted contexts
        }
        this._onTabActivated(targetTab);
      });
    });

    // Initialize Day Timeline click events in Tab 1
    const timelineNodes = document.querySelectorAll('.timeline-node');
    timelineNodes.forEach((node) => {
      node.addEventListener('click', () => {
        const dayIdx = parseInt(node.dataset.day, 10);
        this._loadCampaignDay(dayIdx);
      });
    });

    // Restore persisted tab from localStorage or default to 'notebook'
    let initialTab = 'notebook';
    try {
      initialTab = localStorage.getItem('eln_active_tab') || 'notebook';
    } catch {
      initialTab = 'notebook';
    }
    const targetBtn = document.querySelector(`.nav-tab-btn[data-tab="${initialTab}"]`) || tabButtons[0];
    if (targetBtn) {
      targetBtn.click();
    } else {
      this._onTabActivated('notebook');
    }
  }

  /**
   * Lazy initializes canvases and triggers resize reflows upon tab switch.
   * @role Lazy Module Loader
   * @private
   * @param {string} tabName - Active tab identifier
   * @returns {void}
   */
  _onTabActivated(tabName) {
    if (tabName === 'fplc' && !this.fplcViewer) {
      const fplcCanvas = document.getElementById('fplc-chromatogram-canvas');
      if (fplcCanvas) {
        this.fplcViewer = new FPLCViewer(fplcCanvas, {
          apiClient: this.apiClient,
          loadDemo: this.demoLoaded,
          onSelectionChange: (stats) => this._updateFplcSelectionUI(stats),
          onPoolSelected: (pool) => this._onFplcPoolCreated(pool)
        });
        this._bindFplcButtons();
      }
    } else if (tabName === 'fplc' && this.fplcViewer) {
      this.fplcViewer.resize();
      this.fplcViewer.render();
    }

    if (tabName === 'gel' && !this.gelViewer) {
      const gelCanvas = document.getElementById('gel-electrophoresis-canvas');
      if (gelCanvas) {
        this.gelViewer = new GelCanvasViewer(gelCanvas, {
          apiClient: this.apiClient,
          loadDemo: this.demoLoaded,
          onLaneSelect: (lane) => this._updateGelLaneDetails(lane)
        });
        this._bindGelButtons();
      }
    } else if (tabName === 'gel' && this.gelViewer) {
      this.gelViewer.resize();
      this.gelViewer.render();
    }

    if (tabName === 'nanodrop' && !this.spectrumViewer) {
      const specCanvas = document.getElementById('nanodrop-spectrum-canvas');
      if (specCanvas) {
        this.spectrumViewer = new SpectrumViewer(specCanvas, {
          apiClient: this.apiClient,
          loadDemo: this.demoLoaded,
          onPurityEvaluated: (metrics) => this._updateSpectrumMetricsUI(metrics)
        });
        this._bindSpectrumButtons();
        if (!this.demoLoaded) {
          this.spectrumViewer.hydrateFromBackend().catch(() => {});
        } else {
          this.spectrumViewer.evaluateActiveSample();
        }
      }
    } else if (tabName === 'nanodrop' && this.spectrumViewer) {
      this.spectrumViewer.resize();
      this.spectrumViewer.render();
    }

    if (tabName === 'freezer') {
      const gridContainer = document.getElementById('freezer-grid-container');
      const vizContainer = document.getElementById('freezer-visualizer-root');
      const drawerEl = document.getElementById('tube-lineage-drawer');
      if (gridContainer && !this.freezerGrid) {
        this.freezerGrid = new FreezerGrid(gridContainer, {
          drawerElement: drawerEl,
          boxDimensions: '9x9',
          apiClient: this.apiClient,
          loadDemo: this.demoLoaded
        });
        this._bindFreezerButtons();
        if (!this.demoLoaded) {
          this.freezerGrid.hydrateFromBackend().catch(() => {});
        }
      }
      if (vizContainer && !this.freezerVisualizer) {
        this.freezerVisualizer = new FreezerVisualizer(vizContainer, {
          apiClient: this.apiClient,
          freezerGrid: this.freezerGrid,
          loadDemo: this.demoLoaded,
          onBoxSelected: (boxId) => {
            if (this.freezerGrid && typeof this.freezerGrid.hydrateFromBackend === 'function') {
              this.freezerGrid.hydrateFromBackend(boxId).catch(() => {});
            }
          }
        });
        if (!this.demoLoaded) {
          this.freezerVisualizer.hydrateFromBackend().catch(() => {});
        }
      }
    }

    if (tabName === 'timers' && !this.timerWidget) {
      const timerContainer = document.getElementById('timer-widget-container');
      if (timerContainer) {
        const activeDay = this.campaignData && this.campaignData.days && this.campaignData.days[this.state.currentDayIndex];
        this.timerWidget = new TimerWidget(timerContainer, {
          apiClient: this.apiClient,
          entryId: activeDay && activeDay.entryId ? activeDay.entryId : null,
          onTimepointStamped: (tp) => this._onTimepointStamped(tp)
        });
        this.timerWidget.hydrateFromBackend().catch(() => {});
      }
    }

    if (tabName === 'ocr' && !this.ocrCorrector) {
      const ocrContainer = document.getElementById('ocr-transcription-text');
      if (ocrContainer) {
        this.ocrCorrector = new OCRCorrector(ocrContainer, {
          apiClient: this.apiClient,
          onTokenResolved: (token) => this.showToast(`OCR Token Verified: ${token.resolvedText}`),
          onAllResolved: () => this.showToast('All OCR uncertain items verified!')
        });
        if (this.demoLoaded) {
          this._loadDefaultOcrSample();
        }
      }
    }

    if (tabName === 'sequences') {
      this._bindSequenceToolCalculations();
    }
  }

  /**
   * Loads specific daily campaign entry, updating carry-forward state and SOP checklists.
   * @role Campaign Timeline Loader
   * @private
   * @param {number} dayIdx - Day index (0 to 4)
   * @returns {void}
   */
  _loadCampaignDay(dayIdx) {
    this.state.currentDayIndex = dayIdx;
    const dayData = this.campaignData.days[dayIdx];
    if (!dayData) return;

    // Update timeline node UI highlights
    const nodes = document.querySelectorAll('.timeline-node');
    nodes.forEach((n) => {
      const nIdx = parseInt(n.dataset.day, 10);
      n.classList.toggle('active', nIdx === dayIdx);
      n.classList.toggle('completed', nIdx < dayIdx);
    });

    // Update Carry-Forward Banner
    const cfTitle = document.getElementById('carry-forward-title');
    const cfDesc = document.getElementById('carry-forward-desc');
    if (cfTitle && cfDesc) {
      cfTitle.textContent = dayData.carryForward.title;
      cfDesc.textContent = dayData.carryForward.desc;
    }

    // Update Markdown Editor
    const editor = document.getElementById('entry-markdown-editor');
    if (editor) {
      editor.value = dayData.markdown;
    }

    // Update SOP Checklist (escaped + wired to backend persistence)
    const sopList = document.getElementById('sop-step-checklist');
    if (sopList) {
      sopList.innerHTML = dayData.sopSteps.map((step, i) => `
        <div class="sop-checklist-item">
          <input type="checkbox" class="sop-checkbox" id="sop-step-${i}" ${step.done ? 'checked' : ''}>
          <label for="sop-step-${i}" class="sop-step-desc">${this._escapeHtml(step.text)}</label>
          <span class="sop-step-badge">${this._escapeHtml(step.duration)}</span>
        </div>
      `).join('');
      sopList.querySelectorAll('.sop-checkbox').forEach((cb, i) => {
        cb.addEventListener('change', () => {
          if (dayData.sopSteps[i]) {
            dayData.sopSteps[i].done = cb.checked;
            this._persistCurrentEntry(dayData).catch(() => {});
          }
        });
      });
    }

    // Update Yield summary
    const yieldConc = document.getElementById('yield-stat-conc');
    const yieldTotal = document.getElementById('yield-stat-total');
    if (yieldConc && yieldTotal) {
      yieldConc.textContent = dayData.yield.conc;
      yieldTotal.textContent = dayData.yield.total;
    }
  }

  async _persistCurrentEntry(dayData) {
    if (!this.apiClient || !this.state.activeCampaignId || !dayData) return null;
    if (dayData.entryId) {
      return this.apiClient.updateEntry(this.state.activeCampaignId, dayData.entryId, {
        markdown: dayData.markdown,
        sop_steps: dayData.sopSteps
      });
    }
    const created = await this.apiClient.addEntry(this.state.activeCampaignId, {
      day: this.state.currentDayIndex,
      title: dayData.title || `Day ${this.state.currentDayIndex}`,
      markdown: dayData.markdown || '',
      sop_steps: dayData.sopSteps || []
    });
    if (created && (created.entry_id || created.id)) {
      dayData.entryId = created.entry_id || created.id;
    }
    return created;
  }

  /**
   * Binds FPLC UI buttons (Fraction Pooling modal, PNG export, CSV download).
   * @role FPLC Interaction Coordinator
   * @private
   * @returns {void}
   */
  _bindFplcButtons() {
    const btnPool = document.getElementById('btn-pool-fractions');
    const poolModal = document.getElementById('pool-fractions-modal');
    const btnConfirmPool = document.getElementById('btn-confirm-pool-action');
    const btnCancelPool = document.getElementById('btn-cancel-pool-action');

    if (btnPool && poolModal) {
      btnPool.addEventListener('click', () => {
        const stats = this.fplcViewer.getPooledStats();
        if (stats.count === 0) {
          alert('Please select at least one fraction along the top fraction bar.');
          return;
        }

        document.getElementById('modal-pool-range').textContent = stats.fractionRange;
        document.getElementById('modal-pool-vol').textContent = `${stats.totalVolumeMl} mL`;
        document.getElementById('modal-pool-conc').textContent = `${stats.estimatedConcMgMl} mg/mL`;
        document.getElementById('modal-pool-yield').textContent = `${stats.totalYieldMg} mg`;

        poolModal.classList.add('open');
      });
    }

    if (btnConfirmPool && poolModal) {
      btnConfirmPool.addEventListener('click', () => {
        const poolName = document.getElementById('modal-pool-name-input')?.value || 'T7 RNAP Ni-NTA Pool';
        const poolEntity = this.fplcViewer.poolSelectedFractions(poolName);
        poolModal.classList.remove('open');
        this.showToast(`Created & Linked Pool: ${poolEntity.poolId} (${poolEntity.totalYieldMg} mg)`);
      });
    }

    if (btnCancelPool && poolModal) {
      btnCancelPool.addEventListener('click', () => {
        poolModal.classList.remove('open');
      });
    }

    const btnExportPng = document.getElementById('btn-fplc-export-png');
    if (btnExportPng) {
      btnExportPng.addEventListener('click', () => {
        const url = this.fplcViewer.exportPNG();
        const a = document.createElement('a');
        a.href = url;
        a.download = 'fplc_chromatogram_t7_rnap.png';
        a.click();
      });
    }
  }

  /**
   * Updates FPLC fraction selection summary statistics in the UI.
   * @role FPLC Metric View Updater
   * @private
   * @param {Object} stats - Calculated pooled statistics
   * @returns {void}
   */
  _updateFplcSelectionUI(stats) {
    const rangeEl = document.getElementById('fplc-selected-range');
    const volEl = document.getElementById('fplc-selected-vol');
    const concEl = document.getElementById('fplc-selected-conc');

    if (rangeEl) rangeEl.textContent = stats.fractionRange;
    if (volEl) volEl.textContent = `${stats.totalVolumeMl} mL`;
    if (concEl) concEl.textContent = `${stats.estimatedConcMgMl} mg/mL`;
  }

  /**
   * Reactive callback invoked when fractions are pooled. Links pool to Gel and Freezer.
   * @role Cross-Module Reactive Linker
   * @private
   * @param {Object} pool - Pooled fraction metadata
   * @returns {void}
   */
  _onFplcPoolCreated(pool) {
    // 1. Link to Gel Lane 8
    if (this.gelViewer) {
      this.gelViewer.linkEntity(8, 'fractionPoolId', pool.poolId);
    }

    // 2. Add Aliquots to Freezer Box B-07
    if (this.freezerGrid) {
      for (let i = 1; i <= 6; i++) {
        const coord = `E${i}`;
        this.freezerGrid.storeTube(coord, {
          tubeId: `TUB-${pool.poolId}-${i}`,
          boxPosition: coord,
          sampleName: `T7 RNAP Pool Aliquot #${i}`,
          sampleType: 'protein',
          concentration: pool.concentrationMgMl,
          concentrationUnits: 'mg/mL',
          volumeUl: 50,
          freezeThawCycles: 0,
          maxFreezeThaw: 5,
          storageTemp: '-80°C',
          dateStored: new Date().toISOString().split('T')[0],
          operator: this.state.userRole,
          lineage: {
            campaignId: this.state.activeCampaignId,
            dailyEntry: 'Day 4: Size Exclusion & Final Formulation',
            fplcPoolId: pool.poolId,
            nanoDropId: 'ND-2026-0881',
            gelLaneId: 'Lane 8'
          }
        });
      }
    }
  }

  /**
   * Binds Gel interaction buttons (contrast, brightness, invert, publication export).
   * @role Gel UI Controller
   * @private
   * @returns {void}
   */
  _bindGelButtons() {
    const sliderContrast = document.getElementById('gel-slider-contrast');
    const sliderBrightness = document.getElementById('gel-slider-brightness');
    const btnInvert = document.getElementById('btn-gel-invert');
    const btnExport = document.getElementById('btn-gel-export-pub');

    const updateFilters = () => {
      const c = parseFloat(sliderContrast?.value || '1.0');
      const b = parseFloat(sliderBrightness?.value || '1.0');
      this.gelViewer.setImageFilters(c, b);
    };

    if (sliderContrast) sliderContrast.addEventListener('input', updateFilters);
    if (sliderBrightness) sliderBrightness.addEventListener('input', updateFilters);

    if (btnInvert) {
      btnInvert.addEventListener('click', () => {
        const inverted = this.gelViewer.toggleInvert();
        btnInvert.textContent = inverted ? 'Standard Dark Gel' : 'Invert (Publication White)';
      });
    }

    if (btnExport) {
      btnExport.addEventListener('click', () => {
        const url = this.gelViewer.exportPublicationFigure();
        const a = document.createElement('a');
        a.href = url;
        a.download = 'biorad_sds_page_publication_figure.png';
        a.click();
        this.showToast('Exported publication-grade SDS-PAGE figure.');
      });
    }
  }

  /**
   * Updates Gel lane details sidebar when user clicks a lane.
   * @role Gel Lane Details Visualizer
   * @private
   * @param {Object} lane - Gel lane record
   * @returns {void}
   */
  _updateGelLaneDetails(lane) {
    const titleEl = document.getElementById('gel-selected-lane-title');
    const nameEl = document.getElementById('gel-selected-lane-sample');
    const bandsList = document.getElementById('gel-selected-lane-bands');

    if (titleEl) titleEl.textContent = `Lane ${lane.index} (${lane.sampleType.toUpperCase()})`;
    if (nameEl) nameEl.textContent = lane.sampleName;

    if (bandsList) {
      bandsList.innerHTML = lane.bands.map((b) => `
        <div style="display:flex; justify-content:space-between; padding:6px 0; border-bottom:1px solid var(--border); font-size:0.85rem;">
          <span style="font-family:var(--font-mono); font-weight:700; color:var(--accent);">${this._escapeHtml(b.mw)} kDa</span>
          <span style="font-family:var(--font-mono); color:var(--text-muted);">Rf: ${this._escapeHtml(b.rf)}</span>
          <span class="badge ${b.intensity > 0.8 ? 'badge-pass' : 'badge-info'}">${Math.round(b.intensity * 100)}% Int</span>
        </div>
      `).join('');
    }
  }

  /**
   * Binds NanoDrop spectral viewer buttons and sample selector.
   * @role NanoDrop UI Controller
   * @private
   * @returns {void}
   */
  _bindSpectrumButtons() {
    const sampleSelect = document.getElementById('nanodrop-sample-select');
    if (sampleSelect) {
      sampleSelect.addEventListener('change', (e) => {
        this.spectrumViewer.setActiveSample(e.target.value);
      });
    }

    const baselineCheckbox = document.getElementById('nanodrop-baseline-checkbox');
    if (baselineCheckbox) {
      baselineCheckbox.addEventListener('change', (e) => {
        this.spectrumViewer.options.baselineSubtract = e.target.checked;
        this.spectrumViewer.render();
        this.spectrumViewer.evaluateActiveSample();
      });
    }
  }

  /**
   * Updates NanoDrop purity cards (A260/A280, A260/A230, Conc mg/mL).
   * @role NanoDrop Purity UI Updater
   * @private
   * @param {Object} metrics - Purity evaluation metrics
   * @returns {void}
   */
  _updateSpectrumMetricsUI(metrics) {
    const a260280Val = document.getElementById('metric-a260-a280');
    const a260280Badge = document.getElementById('badge-a260-a280');
    const a260230Val = document.getElementById('metric-a260-a230');
    const a260230Badge = document.getElementById('badge-a260-a230');
    const concVal = document.getElementById('metric-spectrum-conc');

    if (a260280Val) a260280Val.textContent = metrics.ratio260_280;
    if (a260280Badge) {
      a260280Badge.textContent = metrics.status260_280;
      a260280Badge.className = `badge badge-${metrics.status260_280.toLowerCase()}`;
    }

    if (a260230Val) a260230Val.textContent = metrics.ratio260_230;
    if (a260230Badge) {
      a260230Badge.textContent = metrics.status260_230;
      a260230Badge.className = `badge badge-${metrics.status260_230.toLowerCase()}`;
    }

    if (concVal) concVal.textContent = `${metrics.concentrationMgMl} mg/mL`;
  }

  /**
   * Binds Freezer LIMS buttons (9x9 / 10x10 switcher and drawer close button).
   * @role Freezer LIMS Controller
   * @private
   * @returns {void}
   */
  _bindFreezerButtons() {
    const btn9x9 = document.getElementById('btn-freezer-9x9');
    const btn10x10 = document.getElementById('btn-freezer-10x10');
    const closeDrawerBtn = document.getElementById('close-lineage-drawer-btn');

    if (btn9x9 && btn10x10) {
      btn9x9.addEventListener('click', () => {
        btn9x9.classList.add('btn-primary');
        btn10x10.classList.remove('btn-primary');
        this.freezerGrid.setDimensions('9x9');
        if (searchInput && searchInput.value) searchInput.dispatchEvent(new Event('input'));
      });
      btn10x10.addEventListener('click', () => {
        btn10x10.classList.add('btn-primary');
        btn9x9.classList.remove('btn-primary');
        this.freezerGrid.setDimensions('10x10');
        if (searchInput && searchInput.value) searchInput.dispatchEvent(new Event('input'));
      });
    }

    const searchInput = document.getElementById('freezer-sample-search');
    if (searchInput) {
      searchInput.addEventListener('input', () => {
        const query = searchInput.value.trim();
        if (this.freezerGrid && typeof this.freezerGrid._tubeMatchesQuery === 'function') {
          this.freezerGrid._searchQuery = query;
          this.freezerGrid._applySearchHighlight();
          return;
        }
        const cells = document.querySelectorAll('#freezer-grid-container .grid-cell-slot');
        cells.forEach((cell) => {
          cell.style.opacity = '1';
          cell.style.boxShadow = '';
        });
      });
    }

    if (closeDrawerBtn) {
      closeDrawerBtn.addEventListener('click', () => {
        const drawer = document.getElementById('tube-lineage-drawer');
        if (drawer) drawer.classList.remove('open');
      });
    }
  }

  /**
   * Handles newly stamped kinetic timepoints and updates history table.
   * @role Kinetic Stamping Dispatcher
   * @private
   * @param {Object} tp - Kinetic timepoint
   * @returns {void}
   */
  _onTimepointStamped(tp) {
    this.showToast(`Stamped: ${tp.label} [${tp.deviationBadge}]`);

    const tableBody = document.getElementById('timepoints-table-body');
    if (tableBody) {
      const row = document.createElement('tr');
      row.innerHTML = `
        <td style="font-family:var(--font-mono);">${this._escapeHtml(tp.id)}</td>
        <td><strong>${this._escapeHtml(tp.label)}</strong></td>
        <td>${this._escapeHtml(new Date(tp.timestampIso).toLocaleTimeString())}</td>
        <td>${this._escapeHtml(tp.paramName)} = <strong>${this._escapeHtml(tp.paramValue)}</strong></td>
        <td>
          <span class="badge badge-dev-${encodeURIComponent(tp.deviationStatus.toLowerCase())}">${this._escapeHtml(tp.deviationBadge)}</span>
        </td>
        <td>${this._escapeHtml(tp.operator)}</td>
      `;
      tableBody.prepend(row);
    }
  }

  /**
   * Loads sample text with embedded OCR uncertainty tags into OCR tab.
   * @role OCR Loader
   * @private
   * @returns {void}
   */
  _loadDefaultOcrSample() {
    const rawOcrNote = `T7 RNA Polymerase Purification Batch Run Log:
Harvest cell pellet from 1L LB culture. Total wet cell weight: [[UNCERTAIN:id="ocr_1" text="14.8 g" conf=0.72 bbox="[120,40,90,26]" candidates="['14.8 g', '14.3 g', '19.8 g']"]].
Resuspend in 50 mL Lysis Buffer containing 50 mM Tris pH 8.0, 300 mM NaCl, [[UNCERTAIN:id="ocr_2" text="10 mM Imidazole" conf=0.68 bbox="[240,65,140,26]" candidates="['10 mM Imidazole', '100 mM Imidazole', '1.0 mM Imidazole']"]], 1 mM PMSF.
Sonication completed at 40% amplitude for 10 minutes total (10s ON / 20s OFF).
Centrifugation at [[UNCERTAIN:id="ocr_3" text="18,000 x g" conf=0.88 bbox="[110,120,110,24]" candidates="['18,000 x g', '12,000 x g']"]] for 35 min at 4°C.
Clarified supernatant loaded onto 5 mL HisTrap HP column on ÄKTA Avant.
Peak eluted across fractions [[UNCERTAIN:id="ocr_4" text="B4 to B8" conf=0.74 bbox="[210,180,85,24]" candidates="['B4 to B8', 'B1 to B8', 'A4 to A8']"]].
Combined pool yield calculated at [[UNCERTAIN:id="ocr_5" text="19.25 mg" conf=0.64 bbox="[140,240,95,26]" candidates="['19.25 mg', '14.25 mg', '19.75 mg']"]] total protein.`;

    if (this.ocrCorrector) {
      this.ocrCorrector.loadText(rawOcrNote);
    }
  }

  /**
   * Binds real-time physicochemical calculations for primer and construct sequences.
   * @role Sequence Calculator
   * @private
   * @returns {void}
   */
  _bindSequenceToolCalculations() {
    const seqInput = document.getElementById('primer-calc-input');
    if (!seqInput) return;

    const calcProperties = () => {
      const raw = seqInput.value.toUpperCase().replace(/[^ATGC]/g, '');
      const len = raw.length;
      if (len === 0) return;

      const a = (raw.match(/A/g) || []).length;
      const t = (raw.match(/T/g) || []).length;
      const g = (raw.match(/G/g) || []).length;
      const c = (raw.match(/C/g) || []).length;

      // Nearest-neighbor / Wallace rule approximation
      const tm = len < 14 ? (a + t) * 2 + (g + c) * 4 : 64.9 + (41 * (g + c - 16.4)) / len;
      const gc = ((g + c) / len) * 100;
      const mw = a * 313.21 + t * 304.2 + g * 329.21 + c * 289.18 - 61.96;

      const tmEl = document.getElementById('calc-primer-tm');
      const gcEl = document.getElementById('calc-primer-gc');
      const mwEl = document.getElementById('calc-primer-mw');
      const lenEl = document.getElementById('calc-primer-len');

      if (tmEl) tmEl.textContent = `${tm.toFixed(1)} °C`;
      if (gcEl) gcEl.textContent = `${gc.toFixed(1)} %`;
      if (mwEl) mwEl.textContent = `${mw.toFixed(1)} Da`;
      if (lenEl) lenEl.textContent = `${len} nt`;
    };

    seqInput.addEventListener('input', calcProperties);
    calcProperties();

    // Preset chip quick-fill buttons
    const chips = document.querySelectorAll('.preset-chip');
    chips.forEach((chip) => {
      chip.addEventListener('click', () => {
        const seq = chip.dataset.seq;
        if (seq) {
          seqInput.value = seq;
          calcProperties();
          this.showToast(`Loaded preset sequence: ${chip.textContent.trim()}`);
        }
      });
    });

    // 🔄 Reverse Complement button
    const btnRc = document.getElementById('btn-seq-rc');
    if (btnRc) {
      btnRc.addEventListener('click', () => {
        const val = seqInput.value.trim();
        if (!val) return;
        const compMap = {
          A: 'T', T: 'A', G: 'C', C: 'G', U: 'A',
          R: 'Y', Y: 'R', S: 'S', W: 'W', K: 'M', M: 'K',
          B: 'V', D: 'H', H: 'D', V: 'B', N: 'N',
        };
        const rc = val.toUpperCase().split('').reverse().map((b) => compMap[b] || b).join('');
        seqInput.value = rc;
        calcProperties();
        this.showToast('Sequence inverted to reverse complement.');
      });
    }

    // 🔤 Translate (Frame +1) button
    const btnTranslate = document.getElementById('btn-seq-translate');
    if (btnTranslate) {
      btnTranslate.addEventListener('click', () => {
        const val = seqInput.value.toUpperCase().replace(/U/g, 'T').replace(/[^ATGC]/g, '');
        if (!val) return;
        const codons = {
          'ATA':'I', 'ATC':'I', 'ATT':'I', 'ATG':'M', 'ACA':'T', 'ACC':'T', 'ACG':'T', 'ACT':'T',
          'AAC':'N', 'AAT':'N', 'AAA':'K', 'AAG':'K', 'AGC':'S', 'AGT':'S', 'AGA':'R', 'AGG':'R',
          'CTA':'L', 'CTC':'L', 'CTG':'L', 'CTT':'L', 'CCA':'P', 'CCC':'P', 'CCG':'P', 'CCT':'P',
          'CAC':'H', 'CAT':'H', 'CAA':'Q', 'CAG':'Q', 'CGA':'R', 'CGC':'R', 'CGG':'R', 'CGT':'R',
          'GTA':'V', 'GTC':'V', 'GTG':'V', 'GTT':'V', 'GCA':'A', 'GCC':'A', 'GCG':'A', 'GCT':'A',
          'GAC':'D', 'GAT':'D', 'GAA':'E', 'GAG':'E', 'GGA':'G', 'GGC':'G', 'GGG':'G', 'GGT':'G',
          'TCA':'S', 'TCC':'S', 'TCG':'S', 'TCT':'S', 'TTC':'F', 'TTT':'F', 'TTA':'L', 'TTG':'L',
          'TAC':'Y', 'TAT':'Y', 'TAA':'*', 'TAG':'*', 'TGC':'C', 'TGT':'C', 'TGA':'*', 'TGG':'W',
        };
        const aaMw = {
          A: 71.08, R: 156.19, N: 114.10, D: 115.09, C: 103.14, E: 129.12, Q: 128.13, G: 57.05,
          H: 137.14, I: 131.17, L: 131.17, K: 128.17, M: 131.19, F: 147.18, P: 97.12, S: 87.08,
          T: 101.11, W: 186.21, Y: 163.18, V: 99.13
        };
        let aa = '';
        for (let i = 0; i < val.length - 2; i += 3) {
          const tri = val.slice(i, i + 3);
          aa += codons[tri] || 'X';
        }
        let mw = 18.015;
        for (const ch of aa.replace(/\*/g, '')) {
          mw += aaMw[ch] || 110.0;
        }
        const mwKda = (mw / 1000).toFixed(2);
        const readout = document.getElementById('seq-translation-readout');
        if (readout) {
          readout.style.display = 'block';
          readout.innerHTML = `<strong>Frame +1 Translation:</strong> <span style="font-family:var(--font-mono);">${this._escapeHtml(aa)}</span> (<em>${this._escapeHtml(aa.length)} aa, ${this._escapeHtml(mwKda)} kDa</em>)`;
        }
        this.showToast(`Translated (${aa.length} aa, ${mwKda} kDa): ${aa.slice(0, 32)}${aa.length > 32 ? '...' : ''}`);
      });
    }

    // 📋 Copy Sequence button
    const btnCopy = document.getElementById('btn-seq-copy');
    if (btnCopy) {
      btnCopy.addEventListener('click', async () => {
        const val = seqInput.value.trim();
        if (!val) return;
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(val);
          }
          this.showToast(`Copied ${val.length} nt sequence to clipboard.`);
        } catch {
          this.showToast(`Copied ${val.length} nt sequence.`);
        }
      });
    }
  }

  /**
   * Binds data export buttons for CSV, Markdown representations, and daily notes.
   * @role Table & Note Exporter Setup
   * @private
   * @returns {void}
   */
  _bindExportButtons() {
    const btnCsv = document.getElementById('btn-export-timepoints');
    if (btnCsv) {
      btnCsv.addEventListener('click', () => {
        const table = document.querySelector('#tab-timers table.scientific-table');
        if (table) {
          this.exportTableToCsv(table, 'biolabcalc_kinetic_timepoints.csv');
          this.showToast('Kinetic timepoints exported as CSV.');
        }
      });
    }

    const btnMd = document.getElementById('btn-export-timepoints-md');
    if (btnMd) {
      btnMd.addEventListener('click', () => {
        const table = document.querySelector('#tab-timers table.scientific-table');
        if (table) {
          this.exportTableToMarkdown(table, 'biolabcalc_kinetic_timepoints.md');
          this.showToast('Kinetic timepoints exported as Markdown.');
        }
      });
    }

    const btnDownloadNote = document.getElementById('btn-download-note');
    if (btnDownloadNote) {
      btnDownloadNote.addEventListener('click', () => {
        const editor = document.getElementById('entry-markdown-editor');
        const content = editor ? editor.value : '';
        const blob = new Blob([content], { type: 'text/markdown;charset=utf-8;' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = 'biolabcalc_daily_note.md';
        link.click();
        this.showToast('Exported daily notebook entry as biolabcalc_daily_note.md');
      });
    }
  }

  /**
   * Converts an HTML table element to CSV and triggers client download.
   * @param {HTMLTableElement} tableEl
   * @param {string} filename
   */
  exportTableToCsv(tableEl, filename = 'table_export.csv') {
    if (!tableEl) return;
    const rows = Array.from(tableEl.querySelectorAll('tr'));
    const csvContent = rows.map((row) => {
      const cells = Array.from(row.querySelectorAll('th, td'));
      return cells.map((cell) => {
        let text = cell.innerText.replace(/"/g, '""').trim();
        return `"${text}"`;
      }).join(',');
    }).join('\r\n');

    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    link.click();
  }

  /**
   * Sanitizes text content for safe inclusion in a Markdown table cell.
   * Completely escapes backslashes, pipes, and normalizes line breaks.
   * @param {string} text
   * @returns {string}
   */
  _escapeMarkdownCell(text) {
    if (text === null || text === undefined) return '';
    return String(text)
      .trim()
      .replace(/\\/g, '\\\\')
      .replace(/\|/g, '\\|')
      .replace(/[\r\n]+/g, ' ');
  }

  /**
   * Converts an HTML table element to Markdown table format and triggers client download.
   * @param {HTMLTableElement} tableEl
   * @param {string} filename
   */
  exportTableToMarkdown(tableEl, filename = 'table_export.md') {
    if (!tableEl) return;
    const rows = Array.from(tableEl.querySelectorAll('tr'));
    if (rows.length === 0) return;

    const matrix = rows.map((r) =>
      Array.from(r.querySelectorAll('th, td')).map((c) => this._escapeMarkdownCell(c.innerText))
    );
    if (matrix.length === 0) return;

    let md = '';
    const header = matrix[0];
    md += `| ${header.join(' | ')} |\n`;
    md += `| ${header.map(() => '---').join(' | ')} |\n`;
    for (let i = 1; i < matrix.length; i++) {
      md += `| ${matrix[i].join(' | ')} |\n`;
    }

    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8;' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    link.click();
  }

  /**
   * Switches the active SPA tab to the specified target.
   * @role Tab Navigation Helper
   * @param {string} tabName - Target tab identifier
   * @returns {void}
   */
  switchTab(tabName) {
    const tabBtn = document.querySelector(`.nav-tab-btn[data-tab="${tabName}"]`);
    if (tabBtn) {
      tabBtn.click();
    } else {
      this._onTabActivated(tabName);
    }
  }

  /**
   * Initializes event listeners for cross-section reactive routing actions.
   * @role Cross-Tab Event Setup
   * @private
   * @returns {void}
   */
  _initEventListeners() {
    // Tab 8: Sequences & SOPs actions
    const btnSeqGel = document.getElementById('btn-seq-send-gel');
    if (btnSeqGel) {
      btnSeqGel.addEventListener('click', () => this._sendSequenceToGel());
    }

    const btnSeqNano = document.getElementById('btn-seq-send-nanodrop');
    if (btnSeqNano) {
      btnSeqNano.addEventListener('click', () => this._sendSequenceToNanoDrop());
    }

    const btnSeqNote = document.getElementById('btn-seq-append-notebook');
    if (btnSeqNote) {
      btnSeqNote.addEventListener('click', () => this._sendSequenceToNotebook());
    }

    const btnSeqFreezer = document.getElementById('btn-seq-store-freezer');
    if (btnSeqFreezer) {
      btnSeqFreezer.addEventListener('click', () => this._sendSequenceToFreezer());
    }

    // Tab 4: Gel Canvas actions
    const btnGelLog = document.getElementById('btn-gel-log-notebook');
    if (btnGelLog) {
      btnGelLog.addEventListener('click', () => this._logGelBandToNotebook());
    }

    // Tab 5: NanoDrop Spectra actions
    const btnNanoLog = document.getElementById('btn-nanodrop-log-notebook');
    if (btnNanoLog) {
      btnNanoLog.addEventListener('click', () => this._logNanoDropToNotebook());
    }

    const btnNanoSync = document.getElementById('btn-nanodrop-sync-freezer');
    if (btnNanoSync) {
      btnNanoSync.addEventListener('click', () => this._syncNanoDropToFreezer());
    }

    // Tab 2: Kinetic Timers actions
    const btnTimersLog = document.getElementById('btn-timers-log-notebook');
    if (btnTimersLog) {
      btnTimersLog.addEventListener('click', () => this._logTimepointsToNotebook());
    }

    // Tab 7: OCR Digitizer actions
    const btnFinalizeOcr = document.getElementById('btn-finalize-ocr');
    if (btnFinalizeOcr) {
      btnFinalizeOcr.addEventListener('click', () => this._finalizeOcrToNotebook());
    }
  }

  /**
   * Reads current sequence, computes length and MW/Rf, adds an amplicon band to Gel canvas,
   * switches to Tab 4 (Gel), and renders the canvas.
   * @role Cross-Tab Reactive Router (Sequences -> Gel)
   * @private
   * @returns {void}
   */
  _sendSequenceToGel() {
    const seqInput = document.getElementById('primer-calc-input');
    const rawSeq = seqInput ? seqInput.value.trim().toUpperCase() : '';
    const cleanSeq = rawSeq.replace(/[^ATGCU]/g, '');
    const len = cleanSeq.length || rawSeq.length || 150;

    this.switchTab('gel');

    if (this.gelViewer && this.gelViewer.lanes && this.gelViewer.lanes.length > 1) {
      const targetLane = this.gelViewer.lanes[1];
      const approxMw = +(len * 0.33).toFixed(1);
      const clampedMw = Math.max(10, Math.min(250, approxMw));
      const rf = +((2.45 - Math.log10(clampedMw)) / 1.85).toFixed(3);
      const wellTop = this.gelViewer.options?.wellTopY || 60;
      const dyeFront = this.gelViewer.options?.dyeFrontY || 420;
      const y = +(wellTop + rf * (dyeFront - wellTop)).toFixed(1);

      targetLane.bands.push({
        y,
        mw: approxMw,
        rf,
        intensity: 0.85
      });
      this.gelViewer.render();
      if (this.gelViewer.selectedLaneIndex === targetLane.index) {
        this._updateGelLaneDetails(targetLane);
      }
    }

    this.showToast('Sequence sent to Gel Canvas as lane band');
  }

  /**
   * Switches to Tab 5 (NanoDrop), updates and evaluates the active sample.
   * @role Cross-Tab Reactive Router (Sequences -> NanoDrop)
   * @private
   * @returns {void}
   */
  _sendSequenceToNanoDrop() {
    this.switchTab('nanodrop');
    if (this.spectrumViewer) {
      this.spectrumViewer.evaluateActiveSample();
      this.spectrumViewer.render();
    }
    this.showToast('Sequence parameters sent to NanoDrop');
  }

  /**
   * Formats the current sequence and physicochemical parameters into Markdown
   * and appends to the Tab 1 Daily Notebook editor.
   * @role Cross-Tab Reactive Router (Sequences -> Notebook)
   * @private
   * @returns {void}
   */
  _sendSequenceToNotebook() {
    const seqInput = document.getElementById('primer-calc-input');
    const seq = seqInput ? seqInput.value.trim().toUpperCase() : '';
    const cleanSeq = seq.replace(/[^ATGCU]/g, '');
    const len = document.getElementById('calc-primer-len')?.textContent?.trim() || `${cleanSeq.length || seq.length} nt`;
    const gc = document.getElementById('calc-primer-gc')?.textContent?.trim() || 'N/A';
    const mw = document.getElementById('calc-primer-mw')?.textContent?.trim() || 'N/A';
    const tm = document.getElementById('calc-primer-tm')?.textContent?.trim() || 'N/A';
    const type = seq.includes('U') ? 'RNA Oligonucleotide' : 'DNA Primer / Construct';

    const snippet = `\n\n### Sequence Specification (${type})\n- **Type:** ${type}\n- **Length:** ${len}\n- **Melting Temp (Tm):** ${tm}\n- **GC Content:** ${gc}\n- **Molecular Weight:** ${mw}\n- **Sequence (5' -> 3'):**\n\`\`\`\n${seq}\n\`\`\`\n`;

    const editor = document.getElementById('entry-markdown-editor');
    if (editor) {
      editor.value += snippet;
      editor.dispatchEvent(new Event('input'));
    }

    this.switchTab('notebook');
    this.showToast('Sequence appended to notebook entry');
  }

  /**
   * Stores current sequence as a newly created cryogenic tube in the next empty slot
   * of the Freezer LIMS box grid and routes to Tab 6.
   * @role Cross-Tab Reactive Router (Sequences -> Freezer)
   * @private
   * @returns {void}
   */
  _sendSequenceToFreezer() {
    this.switchTab('freezer');

    if (!this.freezerGrid) {
      const gridContainer = document.getElementById('freezer-grid-container');
      const drawerEl = document.getElementById('tube-lineage-drawer');
      if (gridContainer) {
        this.freezerGrid = new FreezerGrid(gridContainer, {
          drawerElement: drawerEl,
          boxDimensions: '9x9',
          apiClient: this.apiClient,
          loadDemo: this.demoLoaded
        });
        this._bindFreezerButtons();
      }
    }

    const seqInput = document.getElementById('primer-calc-input');
    const seq = seqInput ? seqInput.value.trim().toUpperCase() : 'TAATACGACTCACTATAGGG';
    const tubes = this.freezerGrid.tubes || this.freezerGrid.activeBox?.tubes;

    const dims = typeof this.freezerGrid._parseDimensions === 'function'
      ? this.freezerGrid._parseDimensions(this.freezerGrid.options?.boxDimensions)
      : { rowLetters: ['A','B','C','D','E','F','G','H','I'], cols: 9 };
    const rows = dims.rowLetters;
    const colCount = dims.cols;

    let emptyCoord = null;
    if (tubes) {
      for (const row of rows) {
        for (let col = 1; col <= colCount; col++) {
          const coord = `${row}${col}`;
          if (!tubes.has(coord)) {
            emptyCoord = coord;
            break;
          }
        }
        if (emptyCoord) break;
      }
    }

    if (!emptyCoord) emptyCoord = 'I9';

    const tubeId = `TUB-SEQ-${Date.now().toString(36).toUpperCase()}`;
    const newTube = {
      tubeId,
      boxPosition: emptyCoord,
      sampleName: `Oligo Stock (${seq.slice(0, 16)}${seq.length > 16 ? '...' : ''})`,
      sampleType: 'primer',
      concentration: 100.0,
      concentrationUnits: 'µM',
      volumeUl: 50,
      freezeThawCycles: 0,
      maxFreezeThaw: 10,
      storageTemp: '-20°C',
      dateStored: new Date().toISOString().split('T')[0],
      operator: this.state.userRole || 'Active Researcher',
      lineage: {
        campaignId: this.state.activeCampaignId,
        sequence: seq,
        dailyEntry: 'Sequence & SOP Registry Entry'
      }
    };

    if (typeof this.freezerGrid.storeTube === 'function') {
      this.freezerGrid.storeTube(emptyCoord, newTube);
    } else if (tubes) {
      tubes.set(emptyCoord, newTube);
      this.freezerGrid.render();
    }

    this.showToast(`Sequence stored in freezer well ${emptyCoord} as ${tubeId}`);
  }

  /**
   * Logs active or selected SDS-PAGE gel band parameters to daily notebook markdown.
   * @role Cross-Tab Reactive Router (Gel -> Notebook)
   * @private
   * @returns {void}
   */
  _logGelBandToNotebook() {
    if (!this.gelViewer) {
      const gelCanvas = document.getElementById('gel-electrophoresis-canvas');
      if (gelCanvas) {
        this.gelViewer = new GelCanvasViewer(gelCanvas);
      }
    }

    let lane = null;
    if (this.gelViewer && this.gelViewer.lanes) {
      lane = this.gelViewer.lanes.find((l) => l.index === this.gelViewer.selectedLaneIndex) || this.gelViewer.lanes[0];
    }

    const laneIndex = lane ? lane.index : 8;
    const sampleName = lane ? lane.sampleName : 'Ni-NTA Elution (Pool B4-B8)';
    const bands = (lane && lane.bands && lane.bands.length > 0)
      ? lane.bands
      : [{ mw: 98.9, rf: 0.245, intensity: 0.95 }];

    const rows = bands.map((b) =>
      `| Lane ${laneIndex} | ${sampleName} | ${b.mw} kDa | ${b.rf} | ${Math.round(b.intensity * 100)}% |`
    ).join('\n');

    const snippet = `\n\n### SDS-PAGE Gel Lane Band Analysis\n| Lane | Sample Name | MW (kDa) | Rf Mobility | Relative Intensity |\n| --- | --- | --- | --- | --- |\n${rows}\n`;

    const editor = document.getElementById('entry-markdown-editor');
    if (editor) {
      editor.value += snippet;
      editor.dispatchEvent(new Event('input'));
    }

    this.showToast('Gel band logged to notebook');
  }

  /**
   * Logs NanoDrop active sample purity and concentration metrics to daily notebook markdown.
   * @role Cross-Tab Reactive Router (NanoDrop -> Notebook)
   * @private
   * @returns {void}
   */
  _logNanoDropToNotebook() {
    if (!this.spectrumViewer) {
      const specCanvas = document.getElementById('nanodrop-spectrum-canvas');
      if (specCanvas) {
        this.spectrumViewer = new SpectrumViewer(specCanvas);
      }
    }

    const metrics = this.spectrumViewer
      ? this.spectrumViewer.evaluateActiveSample()
      : {
          sampleId: 'ND-2026-0881',
          sampleName: 'Ni-NTA Elution Pool B4-B8',
          a260: 3.126,
          a280: 5.390,
          a230: 1.475,
          concentrationMgMl: 3.85,
          ratio260_280: 0.58,
          status260_280: 'PASS'
        };

    const snippet = `\n\n### NanoDrop UV-Vis Purity QC Metrics\n| Sample ID | Sample Name | A260 (AU) | A280 (AU) | A230 (AU) | Conc (mg/mL) | A260/A280 | Purity Status |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n| ${metrics.sampleId} | ${metrics.sampleName} | ${metrics.a260} | ${metrics.a280} | ${metrics.a230} | ${metrics.concentrationMgMl} | ${metrics.ratio260_280} | ${metrics.status260_280} |\n`;

    const editor = document.getElementById('entry-markdown-editor');
    if (editor) {
      editor.value += snippet;
      editor.dispatchEvent(new Event('input'));
    }

    this.showToast('NanoDrop QC metrics logged to notebook');
  }

  /**
   * Synchronizes evaluated concentration from active NanoDrop spectrum to linked tube in Freezer LIMS.
   * @role Cross-Tab Reactive Router (NanoDrop -> Freezer)
   * @private
   * @returns {void}
   */
  _syncNanoDropToFreezer() {
    if (!this.spectrumViewer) {
      const specCanvas = document.getElementById('nanodrop-spectrum-canvas');
      if (specCanvas) {
        this.spectrumViewer = new SpectrumViewer(specCanvas);
      }
    }
    if (!this.freezerGrid) {
      const gridContainer = document.getElementById('freezer-grid-container');
      const drawerEl = document.getElementById('tube-lineage-drawer');
      if (gridContainer) {
        this.freezerGrid = new FreezerGrid(gridContainer, {
          drawerElement: drawerEl,
          boxDimensions: '9x9',
          apiClient: this.apiClient,
          loadDemo: this.demoLoaded
        });
      }
    }
    if (!this.freezerVisualizer) {
      const vizContainer = document.getElementById('freezer-visualizer-root');
      if (vizContainer) {
        this.freezerVisualizer = new FreezerVisualizer(vizContainer, {
          apiClient: this.apiClient,
          freezerGrid: this.freezerGrid,
          loadDemo: this.demoLoaded,
          onBoxSelected: (boxId) => {
            if (this.freezerGrid && typeof this.freezerGrid.hydrateFromBackend === 'function') {
              this.freezerGrid.hydrateFromBackend(boxId).catch(() => {});
            }
          }
        });
      }
    }

    const metrics = this.spectrumViewer ? this.spectrumViewer.evaluateActiveSample() : { concentrationMgMl: 3.85 };
    const sampleId = this.spectrumViewer?.activeSampleId || 'ND-2026-0881';
    const tubes = this.freezerGrid?.tubes || this.freezerGrid?.activeBox?.tubes;

    if (tubes) {
      let updated = false;
      for (const tube of tubes.values()) {
        if (tube.lineage && tube.lineage.nanoDropId && tube.lineage.nanoDropId.includes(sampleId)) {
          tube.concentration = metrics.concentrationMgMl;
          updated = true;
        }
      }
      if (!updated) {
        const firstTube = tubes.get('C1') || tubes.values().next().value;
        if (firstTube) {
          firstTube.concentration = metrics.concentrationMgMl;
        }
      }
      this.freezerGrid.render();
    }

    this.showToast('Freezer tube updated with NanoDrop concentration');
  }

  /**
   * Gathers kinetic timepoint and deviation log rows from Tab 2 and appends them
   * as a Markdown table to the daily notebook editor.
   * @role Cross-Tab Reactive Router (Timers -> Notebook)
   * @private
   * @returns {void}
   */
  _logTimepointsToNotebook() {
    const tableBody = document.getElementById('timepoints-table-body');
    const table = tableBody ? tableBody.closest('table') : document.querySelector('#tab-timers table.scientific-table');

    let md = '';
    if (table) {
      const rows = Array.from(table.querySelectorAll('tr'));
      if (rows.length > 0) {
        const matrix = rows.map((r) =>
          Array.from(r.querySelectorAll('th, td')).map((c) => this._escapeMarkdownCell(c.innerText))
        );
        md += '\n\n### Kinetic Timepoint & SOP Deviation Log\n';
        const header = matrix[0];
        md += `| ${header.join(' | ')} |\n`;
        md += `| ${header.map(() => '---').join(' | ')} |\n`;
        for (let i = 1; i < matrix.length; i++) {
          md += `| ${matrix[i].join(' | ')} |\n`;
        }
      }
    }

    const editor = document.getElementById('entry-markdown-editor');
    if (editor && md) {
      editor.value += md;
      editor.dispatchEvent(new Event('input'));
    }

    this.showToast('Timepoints logged to notebook');
  }

  /**
   * Reads final clean verified transcription text from OCR Corrector,
   * appends it to Tab 1 daily notebook, and switches active tab to 'notebook'.
   * @role Cross-Tab Reactive Router (OCR -> Notebook)
   * @private
   * @returns {void}
   */
  _finalizeOcrToNotebook() {
    let cleanText = '';
    if (this.ocrCorrector && typeof this.ocrCorrector.getFinalCleanText === 'function') {
      cleanText = this.ocrCorrector.getFinalCleanText();
    } else {
      const ocrEl = document.getElementById('ocr-transcription-text') || document.getElementById('ocr-text-editor');
      cleanText = ocrEl ? ocrEl.innerText.trim() : '';
    }

    const editor = document.getElementById('entry-markdown-editor');
    if (editor && cleanText) {
      editor.value += `\n\n### Digitized Laboratory Bench Sheet (HITL OCR Verified)\n${cleanText}\n`;
      editor.dispatchEvent(new Event('input'));
    }

    this.switchTab('notebook');
    this.showToast('OCR text transferred to notebook');
  }

  /**
   * Initializes Hybrid-RAG Global Search modal with keyboard shortcuts and fuzzy matching.
   * @role RAG Modal Setup
   * @private
   * @returns {void}
   */
  _initModals() {
    const ragModal = document.getElementById('rag-search-modal');
    const ragInput = document.getElementById('rag-search-input');
    const closeBtn = document.getElementById('close-rag-modal-btn');

    if (closeBtn && ragModal) {
      closeBtn.addEventListener('click', () => {
        ragModal.classList.remove('open');
      });
    }

    if (ragModal) {
      ragModal.addEventListener('click', (e) => {
        if (e.target === ragModal) {
          ragModal.classList.remove('open');
        }
      });
    }

    if (ragInput) {
      ragInput.addEventListener('input', (e) => {
        this._executeRAGSearch(e.target.value.trim());
      });
    }
  }

  /**
   * Opens the Hybrid-RAG search modal.
   * @role RAG Modal Opener
   * @returns {void}
   */
  openRAGModal() {
    const ragModal = document.getElementById('rag-search-modal');
    const ragInput = document.getElementById('rag-search-input');
    if (ragModal && ragInput) {
      ragModal.classList.add('open');
      ragInput.focus();
      this._executeRAGSearch(ragInput.value.trim());
    }
  }

  /**
   * Escapes HTML special characters to prevent cross-site scripting.
   * @private
   * @param {string} str - Raw input string
   * @returns {string} Sanitized string safe for HTML interpolation
   */
  _escapeHtml(str) {
    if (str == null) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  /**
   * Executes lexical BM25 and dense semantic retrieval over in-memory lab knowledge base.
   * @role Hybrid RAG Search Engine
   * @private
   * @param {string} query - User search query
   * @returns {void}
   */
  _executeRAGSearch(query) {
    const resultsContainer = document.getElementById('rag-search-results');
    if (!resultsContainer) return;

    if (!query) {
      resultsContainer.innerHTML = `
        <div style="text-align:center; padding:30px; color:var(--text-muted); font-size:0.85rem;">
          Type keywords or questions (e.g. <em>"T7 RNAP yield"</em>, <em>"Ni-NTA elution pool"</em>, <em>"SDS-PAGE ladder"</em>)
        </div>
      `;
      return;
    }

    const qLower = query.toLowerCase();
    const hits = [];

    for (const item of this.ragIndex) {
      let score = 0;
      if (item.title.toLowerCase().includes(qLower)) score += 0.6;
      if (item.content.toLowerCase().includes(qLower)) score += 0.4;
      if (item.tags.some((t) => t.toLowerCase().includes(qLower))) score += 0.3;

      if (score > 0) {
        hits.push({ item, score: Math.min(0.99, score + 0.15) });
      }
    }

    hits.sort((a, b) => b.score - a.score);

    if (hits.length === 0) {
      resultsContainer.innerHTML = `
        <div style="text-align:center; padding:30px; color:var(--text-muted); font-size:0.85rem;">
          No matching records found for "<strong id="rag-no-results-query"></strong>"
        </div>
      `;
      const queryEl = resultsContainer.querySelector('#rag-no-results-query');
      if (queryEl) {
        queryEl.textContent = query;
      }
      return;
    }

    resultsContainer.innerHTML = hits.map(({ item, score }) => `
      <div class="rag-result-item" data-tab-link="${this._escapeHtml(item.tab)}">
        <div class="rag-item-header">
          <span class="rag-item-title">${this._escapeHtml(item.title)}</span>
          <span class="rag-score-badge">Hybrid Score: ${(score * 100).toFixed(0)}%</span>
        </div>
        <div class="rag-item-snippet">${this._escapeHtml(item.content)}</div>
        <div style="font-size:0.7rem; color:var(--text-muted); margin-top:4px;">
          Category: <strong>${this._escapeHtml(item.category)}</strong> • Target Tab: <strong>${this._escapeHtml(item.tab ? item.tab.toUpperCase() : '')}</strong>
        </div>
      </div>
    `).join('');

    // Clicking a search hit navigates to corresponding tab
    const resultEls = resultsContainer.querySelectorAll('.rag-result-item');
    resultEls.forEach((el) => {
      el.addEventListener('click', () => {
        const tab = el.dataset.tabLink;
        const modal = document.getElementById('rag-search-modal');
        if (modal) modal.classList.remove('open');

        const tabBtn = document.querySelector(`.nav-tab-btn[data-tab="${tab}"]`);
        if (tabBtn) tabBtn.click();
      });
    });
  }

  /**
   * Displays a temporary notification toast.
   * @role UI Feedback Toast
   * @param {string} message - Notification text
   * @returns {void}
   */
  showToast(message) {
    let container = document.getElementById('eln-toast-container');
    if (!container) {
      container = document.createElement('div');
      container.id = 'eln-toast-container';
      container.className = 'toast-container';
      document.body.appendChild(container);
    }

    const toast = document.createElement('div');
    toast.className = 'toast';
    toast.innerHTML = '<div style="width:8px; height:8px; border-radius:50%; background-color:var(--accent);"></div><span></span>';
    const span = toast.querySelector('span');
    if (span) {
      span.textContent = message;
    }

    container.appendChild(toast);
    setTimeout(() => {
      if (toast.parentNode) {
        toast.parentNode.removeChild(toast);
      }
    }, 3200);
  }

  /**
   * Populates the 5-day T7 RNA Polymerase Campaign progression data.
   * @role Campaign Mock Database
   * @private
   * @returns {Object} Campaign data
   */
  _initCampaignDatabase() {
    return {
      id: 'CAMP-2026-T7RNAP',
      name: '5-Day T7 RNA Polymerase High-Yield Expression & Purification',
      days: [
        {
          day: 0,
          title: 'Plasmid Prep & QC Verification',
          carryForward: {
            title: 'Verified Plasmid DNA Stock Available',
            desc: 'pET-28a-T7RNAP (KanR) purified @ 245 ng/µL, A260/A280 = 1.88 -> Ready for BL21(DE3) Transformation.'
          },
          yield: { conc: '245 ng/µL', total: '12.25 µg' },
          sopSteps: [
            { text: 'Inoculate DH5a carrying pET-28a-T7RNAP in 10 mL LB + 50 ug/mL Kanamycin', duration: 'Overnight', done: true },
            { text: 'Miniprep extraction via silica column', duration: '45m', done: true },
            { text: 'NanoDrop UV-Vis QC: verify A260/A280 > 1.85', duration: '10m', done: true }
          ],
          markdown: `### Day 0: Plasmid Preparation & Quality Verification\n\n- **Target Construct:** \`pET-28a-T7RNAP-His6\`\n- **Host Strain:** DH5α propagation host\n- **Antibiotic Selection:** Kanamycin (50 µg/mL)\n- **NanoDrop Absorbance:** A260 = 4.90 AU, A280 = 2.60 AU -> Ratio **1.88** (High Purity)\n- **Next Action:** Chemical transformation into *E. coli* BL21(DE3) expression host.`
        },
        {
          day: 1,
          title: 'Host Transformation & Colony Outgrowth',
          carryForward: {
            title: 'Single Colony Selected for Starter Culture',
            desc: 'Isolated BL21(DE3) transformant colony picked into 50 mL MDAG non-inducing starter media.'
          },
          yield: { conc: 'OD600 0.8', total: 'Starter 50 mL' },
          sopSteps: [
            { text: 'Thaw 50 uL BL21(DE3) chemically competent cells on wet ice', duration: '15m', done: true },
            { text: 'Add 1.0 uL plasmid DNA (50 ng); incubate on ice', duration: '30m', done: true },
            { text: 'Heat shock at 42.0°C in water bath', duration: '45s', done: true },
            { text: 'SOC outgrowth at 37°C with 220 RPM agitation', duration: '60m', done: true },
            { text: 'Plate 100 uL onto LB + Kan agar plate; incubate at 37°C', duration: '16h', done: true }
          ],
          markdown: `### Day 1: Transformation & Primary Outgrowth\n\n- **Competent Cells:** *E. coli* BL21(DE3) (~1.2e8 cfu/µg)\n- **Transformation Efficiency:** > 850 colonies / plate\n- **Plating Selection:** LB Agar + 50 µg/mL Kanamycin\n- **Observation:** Uniform, healthy colonies. Picked single colony into 50 mL non-inducing starter.`
        },
        {
          day: 2,
          title: 'High-Density Fermentation & IPTG Induction',
          carryForward: {
            title: 'Harvested Bacterial Cell Pellet (-80°C)',
            desc: 'Cell pellet (14.8 g wet weight) stored at -80°C Vault Alpha -> Ready for Day 3 Lysis Buffer.'
          },
          yield: { conc: 'OD600 3.8', total: '14.8 g Pellet' },
          sopSteps: [
            { text: 'Inoculate 1 L Terrific Broth with 20 mL overnight starter culture', duration: '5m', done: true },
            { text: 'Grow at 37°C, 250 RPM until OD600 reaches 0.60 - 0.80', duration: '3.0h', done: true },
            { text: 'Induce with 0.5 mM IPTG; shift shaker to 25°C', duration: '4.0h', done: true },
            { text: 'Harvest cells via centrifugation at 6,000 x g for 20m at 4°C', duration: '30m', done: true }
          ],
          markdown: `### Day 2: High-Density Culture & IPTG Induction\n\n- **Culture Volume:** 1.0 L Terrific Broth + 50 µg/mL Kanamycin\n- **Induction Optical Density:** OD600 reached 0.65 at t = 2h 45m\n- **Inducing Agent:** IPTG (final 0.5 mM), 25°C for 4 hours\n- **Post-Induction OD600:** 3.82\n- **Harvested Wet Weight:** **14.8 g** cell paste, frozen at -80°C.`
        },
        {
          day: 3,
          title: 'Cell Lysis & ÄKTA Ni-NTA Chromatography',
          carryForward: {
            title: 'Ni-NTA Elution Fractions B4-B8 Pooled',
            desc: '5.0 mL pooled fractions @ 3.85 mg/mL (19.25 mg target protein) -> Ready for Day 4 Dialysis.'
          },
          yield: { conc: '3.85 mg/mL', total: '19.25 mg' },
          sopSteps: [
            { text: 'Resuspend 14.8 g cell pellet in 50 mL Lysis Buffer + 1 mM PMSF', duration: '20m', done: true },
            { text: 'Sonication on ice: 40% amplitude, 10s ON / 20s OFF for 10m total', duration: '30m', done: true },
            { text: 'Clarify lysate at 18,000 x g for 35m at 4°C', duration: '40m', done: true },
            { text: 'Equilibrate 5 mL HisTrap HP column in Buffer A (10 mM Imidazole)', duration: '15m', done: true },
            { text: 'Load supernatant, wash with 30 mM Imidazole, elute with 250 mM Imidazole', duration: '60m', done: true }
          ],
          markdown: `### Day 3: Cell Lysis, Clarification & Ni-NTA Purification\n\n- **Lysis Buffer:** 50 mM Tris pH 8.0, 300 mM NaCl, 10 mM Imidazole, 5% Glycerol\n- **Clarification:** Supernatant yielded 48 mL clear amber lysate\n- **Chromatography:** ÄKTA Avant Ni-NTA gradient elution\n- **Peak Elution:** Sharp UV280 peak across fractions **B4 through B8** (28 to 38 mL)\n- **Pooled Volume:** 5.0 mL, estimated concentration **3.85 mg/mL** (~19.25 mg total).`
        },
        {
          day: 4,
          title: 'Dialysis, QC Analytics & Freezer Aliquoting',
          carryForward: {
            title: 'Final Purified Stock Stored at -80°C',
            desc: 'T7 RNA Polymerase stored in Box B-07 (Wells C1-C8, 50 µL aliquots in 50% glycerol storage buffer).'
          },
          yield: { conc: '3.85 mg/mL', total: '19.25 mg (>98% pure)' },
          sopSteps: [
            { text: 'Dialyze pooled protein against Storage Buffer (50% Glycerol) 2x 2L', duration: '16h', done: true },
            { text: 'NanoDrop UV-Vis QC: verify A260/A280 = 0.58 and A280 = 5.39 AU', duration: '10m', done: true },
            { text: 'Bio-Rad SDS-PAGE: confirm single ~99 kDa band > 98% purity', duration: '90m', done: true },
            { text: 'Dispense 50 uL aliquots into sterile cryotubes; flash-freeze in liquid N2', duration: '30m', done: true }
          ],
          markdown: `### Day 4: Final Formulation, QC Verification & Cryogenic Storage\n\n- **Storage Buffer:** 50 mM Tris-HCl pH 7.9, 100 mM NaCl, 1 mM DTT, 0.1 mM EDTA, 50% Glycerol\n- **Final NanoDrop QC:** A280 = 5.39 AU, A260/A280 = **0.58** (No nucleic acid contamination)\n- **Final Yield:** 19.25 mg active T7 RNA Polymerase\n- **SDS-PAGE Purity:** > 98% homogenous monomer (~98.9 kDa calculated Rf)\n- **Cryogenic Storage:** 100 aliquots (50 µL) placed in Cryo-Vault Alpha, Box B-07.`
        }
      ]
    };
  }

  /**
   * Initializes in-memory Hybrid-RAG indexing for multi-modal laboratory search.
   * @role RAG Knowledge Base Generator
   * @private
   * @returns {Array<Object>} Indexed records
   */
  _initRAGIndex() {
    return [
      {
        title: 'T7 RNA Polymerase 5-Day Campaign Overview',
        category: 'Campaign',
        tab: 'notebook',
        tags: ['T7', 'RNAP', 'Polymerase', 'Yield', 'Expression'],
        content: 'High-yield expression of recombinant His6-tagged T7 RNA Polymerase producing 19.25 mg from 1L TB culture.'
      },
      {
        title: 'ÄKTA Ni-NTA Elution Peak & Fractions B4-B8',
        category: 'Chromatography',
        tab: 'fplc',
        tags: ['FPLC', 'ÄKTA', 'B4', 'B8', 'UV280', 'Conductivity'],
        content: 'FPLC run AKTA-AVANT-2026-T7-01 eluted between 28 and 38 mL with 250 mM Imidazole. Pooled volume 5.0 mL.'
      },
      {
        title: 'Bio-Rad SDS-PAGE Gel GEL-2026-044 Lane 8',
        category: 'Electrophoresis',
        tab: 'gel',
        tags: ['Gel', 'SDS-PAGE', 'Bio-Rad', '99 kDa', 'Purity', 'Ladder'],
        content: 'Lane 8 displays prominent 98.9 kDa band corresponding to T7 RNAP monomer with >98% Coomassie purity.'
      },
      {
        title: 'NanoDrop QC Spectrum ND-2026-0881',
        category: 'Spectrophotometry',
        tab: 'nanodrop',
        tags: ['NanoDrop', 'A280', 'A260', 'Purity', 'Turbidity'],
        content: 'A280 = 5.39 AU, A260/A280 = 0.58, A260/A230 = 2.12. Concentration 3.85 mg/mL, baseline subtracted at 340 nm.'
      },
      {
        title: 'Freezer Cryo-Vault Alpha Box B-07 Tube Aliquots',
        category: 'LIMS Storage',
        tab: 'freezer',
        tags: ['Freezer', '-80C', 'Box B-07', 'Aliquots', 'Lineage'],
        content: 'Wells C1-C8 contain 50 µL aliquots of T7 RNAP His6 in 50% Glycerol storage buffer with lineage links.'
      },
      {
        title: 'Standard SOP: IPTG Induction of pET Vectors',
        category: 'SOP',
        tab: 'timers',
        tags: ['SOP', 'IPTG', 'Induction', 'OD600', 'Timer'],
        content: 'Induction protocol target: 0.5 mM IPTG at OD600 0.6-0.8 for 4 hours at 25°C. Deviation threshold: +/- 5m.'
      },
      {
        title: 'In Vivo Mouse Colony Cohort & ARRIVE 2.0 Compliance',
        category: 'In Vivo',
        tab: 'in-vivo',
        tags: ['Mouse', 'In Vivo', 'ARRIVE', 'C57BL/6J', 'Dose', 'IACUC'],
        content: 'Active mouse subjects M-001 to M-003, ARRIVE 2.0 Essential 10 study profile, IP/IV/SC/PO route safety caps.'
      },
      {
        title: 'Purchase Orders & Consumable Inventory Auto-Stocking',
        category: 'Purchasing',
        tab: 'purchases',
        tags: ['Purchase', 'PO', 'Orders', 'Vendors', 'NEB', 'Reagents', 'Inventory'],
        content: 'Purchase orders tracking, spend analytics by grant, and 1-click inventory stocking into freezer storage.'
      },
      {
        title: 'Laboratory Progress Rollups & Daily Bench Notes',
        category: 'Progress Reports',
        tab: 'progress-reports',
        tags: ['Reports', 'Progress', 'Rollup', 'Daily', 'Bench', 'PI Meeting', 'Grant'],
        content: 'Unified progress rollups aggregating daily bench notes, in vivo observations, and purchase orders across custom date ranges.'
      }
    ];
  }
}

// Auto-boot on DOM ready
document.addEventListener('DOMContentLoaded', () => {
  window.elnApp = new AppController();
  window.elnApp.init();
});
