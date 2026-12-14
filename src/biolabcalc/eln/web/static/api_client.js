/**
 * BioLabCalc ELN REST API Client (`api_client.js`)
 * Lightweight native-fetch client targeting `/api/v1/*` endpoints.
 */

export class ELNApiError extends Error {
  constructor(message, status = 0, payload = null) {
    super(message);
    this.name = 'ELNApiError';
    this.status = status;
    this.payload = payload;
  }
}

export class ELNApiClient {
  /**
   * @param {Object} [options]
   * @param {string} [options.baseUrl=''] Base origin or prefix
   * @param {string} [options.apiPrefix='/api/v1'] API prefix
   * @param {string|null} [options.authToken=null] Bearer token for authenticated mutations
   * @param {Function} [options.fetchImpl] Custom fetch implementation for tests
   */
  constructor(options = {}) {
    this.baseUrl = (options.baseUrl || '').replace(/\/+$/, '');
    this.apiPrefix = (options.apiPrefix || '/api/v1').replace(/\/+$/, '');
    this.authToken = options.authToken || null;
    this.timeoutMs = typeof options.timeoutMs === 'number' ? options.timeoutMs : 8000;
    this.maxRetries = typeof options.maxRetries === 'number' ? options.maxRetries : 2;
    this.offlineQueueKey = options.offlineQueueKey || 'biolabcalc_offline_mutation_queue';
    this._fetch = options.fetchImpl || ((...args) => fetch(...args));
    this._syncListeners = new Set();
    this._replayingQueue = false;
    this._memoryQueue = null;
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      this._onlineHandler = () => {
        this.replayOfflineQueue().catch(() => {});
      };
      window.addEventListener('online', this._onlineHandler);
    }
  }

  _loadQueue() {
    if (typeof localStorage !== 'undefined' && typeof localStorage.getItem === 'function') {
      try {
        const raw = localStorage.getItem(this.offlineQueueKey);
        if (!raw) return [];
        const parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed : [];
      } catch (_e) {
        return [];
      }
    }
    return Array.isArray(this._memoryQueue) ? this._memoryQueue : [];
  }

  _saveQueue(items) {
    const clean = Array.isArray(items) ? items : [];
    if (typeof localStorage !== 'undefined' && typeof localStorage.setItem === 'function') {
      try {
        localStorage.setItem(this.offlineQueueKey, JSON.stringify(clean));
      } catch (_e) {}
    }
    this._memoryQueue = clean;
    this._syncToIndexedDb(clean);
  }

  _syncToIndexedDb(items) {
    if (typeof indexedDB === 'undefined' || !indexedDB || typeof indexedDB.open !== 'function') return;
    try {
      const req = indexedDB.open('biolabcalc_offline_sync', 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains('queue')) {
          db.createObjectStore('queue', { keyPath: 'id' });
        }
      };
      req.onsuccess = () => {
        try {
          const db = req.result;
          const tx = db.transaction('queue', 'readwrite');
          const store = tx.objectStore('queue');
          store.clear();
          for (const item of items) {
            store.put(item);
          }
          tx.oncomplete = () => db.close();
        } catch (_e) {}
      };
    } catch (_e) {}
  }

  subscribeSyncState(fn) {
    if (typeof fn === 'function') this._syncListeners.add(fn);
    return () => this._syncListeners.delete(fn);
  }

  getSyncState() {
    const items = this._loadQueue();
    const errorCount = items.filter((i) => i && i.status === 'error').length;
    const pendingCount = items.length;
    let status = 'online';
    if (errorCount > 0) status = 'sync_error';
    else if (pendingCount > 0) status = 'offline_pending';
    return { status, pendingCount, errorCount, items };
  }

  _emitSyncState() {
    const state = this.getSyncState();
    for (const fn of this._syncListeners) {
      try {
        fn(state);
      } catch (_e) {}
    }
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
      try {
        window.dispatchEvent(new CustomEvent('biolabcalc:sync-state', { detail: state }));
      } catch (_e) {}
    }
    return state;
  }

  _isQueueableMutation(method, path) {
    const m = String(method || 'GET').toUpperCase();
    if (!['POST', 'PUT', 'PATCH', 'DELETE'].includes(m)) return false;
    return String(path || '').startsWith('/inventory/') && !String(path || '').includes('/undo');
  }

  _enqueueOfflineMutation({ method, path, body, headers }) {
    const items = this._loadQueue();
    const entry = {
      id: `off-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      method,
      path,
      body,
      headers: headers || {},
      status: 'pending',
      error: null,
      timestamp: new Date().toISOString(),
    };
    items.push(entry);
    this._saveQueue(items);
    this._emitSyncState();
    return entry;
  }

  async replayOfflineQueue() {
    if (this._replayingQueue) return this.getSyncState();
    this._replayingQueue = true;
    try {
      const items = this._loadQueue();
      const remaining = [];
      for (let idx = 0; idx < items.length; idx++) {
        const item = Object.assign({}, items[idx]);
        try {
          await this._rawRequest(item.path, {
            method: item.method,
            body: item.body,
            headers: item.headers || {},
            skipOfflineQueue: true,
          });
        } catch (err) {
          if (err instanceof ELNApiError && err.status >= 400 && err.status < 500) {
            item.status = 'error';
            item.error = err.message;
            remaining.push(item, ...items.slice(idx + 1));
            break;
          }
          item.status = 'pending';
          remaining.push(item, ...items.slice(idx + 1));
          break;
        }
      }
      this._saveQueue(remaining);
      return this._emitSyncState();
    } finally {
      this._replayingQueue = false;
    }
  }

  setAuthToken(token) {
    this.authToken = token || null;
  }

  _buildUrl(path, query = null) {
    const normalizedPath = path.startsWith('/') ? path : `/${path}`;
    let full = `${this.baseUrl}${this.apiPrefix}${normalizedPath}`;
    if (query && typeof query === 'object') {
      const params = new URLSearchParams();
      for (const [k, v] of Object.entries(query)) {
        if (v !== undefined && v !== null && v !== '') {
          params.append(k, String(v));
        }
      }
      const qs = params.toString();
      if (qs) {
        full += (full.includes('?') ? '&' : '?') + qs;
      }
    }
    return full;
  }

  async _rawRequest(path, options = {}) {
    const {
      method = 'GET',
      body = null,
      query = null,
      headers = {},
      timeoutMs = this.timeoutMs,
      maxRetries = this.maxRetries,
    } = options;
    const reqHeaders = Object.assign({ Accept: 'application/json' }, headers);
    if (this.authToken && !reqHeaders.Authorization) {
      reqHeaders.Authorization = `Bearer ${this.authToken}`;
    }

    const url = this._buildUrl(path, query);
    const totalAttempts = Math.max(1, 1 + Number(maxRetries || 0));
    let lastErr = null;

    for (let attempt = 0; attempt < totalAttempts; attempt++) {
      const controller = (typeof AbortController !== 'undefined') ? new AbortController() : null;
      let timer = null;
      const fetchOpts = { method, headers: Object.assign({}, reqHeaders) };
      if (controller) fetchOpts.signal = controller.signal;
      if (body !== null && body !== undefined) {
        if (typeof FormData !== 'undefined' && body instanceof FormData) {
          fetchOpts.body = body;
        } else {
          fetchOpts.headers['Content-Type'] = 'application/json';
          fetchOpts.body = JSON.stringify(body);
        }
      }

      if (controller && timeoutMs > 0) {
        timer = setTimeout(() => {
          try { controller.abort(); } catch (_e) {}
        }, timeoutMs);
      }

      try {
        const resp = await this._fetch(url, fetchOpts);
        const contentType = (resp.headers && resp.headers.get && resp.headers.get('content-type')) || '';
        const isJson = contentType.includes('application/json');
        const parsed = isJson
          ? await resp.json().catch(() => null)
          : await resp.text().catch(() => '');

        if (!resp.ok) {
          const msg = (parsed && typeof parsed === 'object' && (parsed.detail || parsed.error || parsed.message))
            || `HTTP ${resp.status} for ${method} ${url}`;
          const err = new ELNApiError(String(msg), resp.status, parsed);
          if (resp.status >= 400 && resp.status < 500) {
            throw err; // Never retry 4xx client/validation errors
          }
          lastErr = err;
        } else {
          return parsed;
        }
      } catch (err) {
        if (err instanceof ELNApiError && err.status >= 400 && err.status < 500) {
          throw err;
        }
        lastErr = err;
      } finally {
        if (timer) clearTimeout(timer);
      }

      if (attempt < totalAttempts - 1) {
        const delay = Math.min(400, 40 * Math.pow(2, attempt));
        await new Promise((resolve) => setTimeout(resolve, delay));
      }
    }
    throw lastErr || new ELNApiError(`Request failed for ${method} ${url}`, 0, null);
  }

  async request(path, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    try {
      return await this._rawRequest(path, options);
    } catch (err) {
      if (
        !options.skipOfflineQueue
        && this._isQueueableMutation(method, path)
        && !(err instanceof ELNApiError && err.status >= 400 && err.status < 500)
      ) {
        const queued = this._enqueueOfflineMutation({
          method,
          path,
          body: options.body ?? null,
          headers: options.headers || {},
        });
        return {
          status: 'queued_offline',
          queued_offline: true,
          offline_id: queued.id,
          queued_item: queued,
        };
      }
      throw err;
    }
  }

  get(path, query = null) {
    return this.request(path, { method: 'GET', query });
  }

  post(path, body = {}, query = null) {
    return this.request(path, { method: 'POST', body, query });
  }

  put(path, body = {}, query = null) {
    return this.request(path, { method: 'PUT', body, query });
  }

  patch(path, body = {}, query = null) {
    return this.request(path, { method: 'PATCH', body, query });
  }

  delete(path, query = null) {
    return this.request(path, { method: 'DELETE', query });
  }

  // ---- Campaigns & Notebook Entries ----
  listCampaigns() {
    return this.get('/campaigns');
  }

  createCampaign(payload) {
    return this.post('/campaigns', payload);
  }

  getCampaign(campaignId) {
    return this.get(`/campaigns/${encodeURIComponent(campaignId)}`);
  }

  addEntry(campaignId, payload) {
    return this.post(`/campaigns/${encodeURIComponent(campaignId)}/entries`, payload);
  }

  updateEntry(campaignId, entryId, payload) {
    return this.put(
      `/campaigns/${encodeURIComponent(campaignId)}/entries/${encodeURIComponent(entryId)}`,
      payload
    );
  }

  carryForward(campaignId, payload) {
    return this.post(`/campaigns/${encodeURIComponent(campaignId)}/carry-forward`, payload);
  }

  getRollup(campaignId, day) {
    return this.get(`/campaigns/${encodeURIComponent(campaignId)}/rollup/${encodeURIComponent(day)}`);
  }

  completeCampaign(campaignId, payload = {}) {
    return this.post(`/campaigns/${encodeURIComponent(campaignId)}/complete`, payload);
  }

  // ---- Timepoints & Timers ----
  listTimers() {
    return this.get('/timepoints/timers');
  }

  getTimepoints(entryId) {
    return this.get(`/timepoints/${encodeURIComponent(entryId)}`);
  }

  recordTimepoint(payload) {
    return this.post('/timepoints', payload);
  }

  startTimer(payload) {
    return this.post('/timepoints/timers/start', payload);
  }

  stopTimer(timerId, payload = {}) {
    return this.post(`/timepoints/timers/${encodeURIComponent(timerId)}/stop`, payload);
  }

  // ---- Files & OCR ----
  uploadFile(payload) {
    return this.post('/files/upload', payload);
  }

  getFile(fileId) {
    return this.get(`/files/${encodeURIComponent(fileId)}`);
  }

  correctOcrToken(fileId, payload) {
    return this.post(`/files/${encodeURIComponent(fileId)}/ocr-correct`, payload);
  }

  // ---- FPLC ----
  integrateFplc(payload) {
    return this.post('/fplc/integrate', payload);
  }

  poolFractions(payload) {
    return this.post('/fplc/pool', payload);
  }

  linkPool(payload) {
    return this.post('/fplc/link', payload);
  }

  getPool(poolId) {
    return this.get(`/fplc/pools/${encodeURIComponent(poolId)}`);
  }

  // ---- Gels ----
  calibrateGel(payload) {
    return this.post('/gels/calibrate', payload);
  }

  estimateBandMw(payload) {
    return this.post('/gels/estimate-mw', payload);
  }

  registerGel(payload) {
    return this.post('/gels', payload);
  }

  tagGelLane(gelId, payload) {
    return this.post(`/gels/${encodeURIComponent(gelId)}/tag-lane`, payload);
  }

  getGel(gelId) {
    return this.get(`/gels/${encodeURIComponent(gelId)}`);
  }

  // ---- NanoDrop ----
  listNanodrop() {
    return this.get('/nanodrop');
  }

  getNanodrop(recordId) {
    return this.get(`/nanodrop/${encodeURIComponent(recordId)}`);
  }

  recordNanodrop(payload) {
    return this.post('/nanodrop/record', payload);
  }

  // ---- Freezer Inventory ----
  getHierarchy() {
    return this.get('/inventory/hierarchy');
  }

  getBoxGrid(boxId) {
    return this.get(`/inventory/boxes/${encodeURIComponent(boxId)}/grid`);
  }

  createBox(payload) {
    return this.post('/inventory/boxes', payload);
  }

  searchTubes(query = '', params = {}) {
    const merged = Object.assign({}, params || {});
    if (query !== undefined && query !== null && String(query).trim() !== '') {
      merged.q = String(query).trim();
    }
    return this.get('/inventory/tubes', merged);
  }

  placeTube(payload) {
    return this.post('/inventory/tubes', payload);
  }

  placeAliquots(payload) {
    return this.post('/inventory/tubes/aliquots', payload);
  }

  updateTube(tubeId, payload) {
    return this.patch(`/inventory/tubes/${encodeURIComponent(tubeId)}`, payload);
  }

  consumeTube(tubeId, payload) {
    return this.post(`/inventory/tubes/${encodeURIComponent(tubeId)}/consume`, payload);
  }

  deleteTube(tubeId) {
    return this.delete(`/inventory/tubes/${encodeURIComponent(tubeId)}`);
  }

  moveTube(tubeId, payload) {
    return this.post(`/inventory/tubes/${encodeURIComponent(tubeId)}/move`, payload);
  }

  getTubeLineage(tubeId) {
    return this.get(`/inventory/tubes/${encodeURIComponent(tubeId)}/lineage`);
  }

  getInventoryExcelUrl() {
    return this._buildUrl('/inventory/export/excel');
  }

  getGeneralReagentsExcelUrl() {
    return this._buildUrl('/inventory/export/general-reagents/excel');
  }

  getBoxExcelUrl(boxId) {
    return this._buildUrl(`/inventory/boxes/${encodeURIComponent(boxId)}/export/excel`);
  }

  getBoxTemplateExcelUrl(boxId) {
    return this._buildUrl(`/inventory/boxes/${encodeURIComponent(boxId)}/template/excel`);
  }

  importCsv(csvText, options = {}) {
    return this.post('/inventory/import/csv', Object.assign({ csv_text: csvText, conflict_policy: 'upsert' }, options || {}));
  }

  importExcel(contentB64, options = {}) {
    return this.post('/inventory/import/excel', Object.assign({ content_b64: contentB64, conflict_policy: 'upsert', auto_register_sequences: true }, options || {}));
  }

  getVisualSummary(params = {}) {
    return this.get('/inventory/visual-summary', params);
  }

  getUnitLayout(unitId) {
    return this.get(`/inventory/units/${encodeURIComponent(unitId)}/layout`);
  }

  quickPipette(tubeId, payload) {
    return this.post(`/inventory/tubes/${encodeURIComponent(tubeId)}/quick-pipette`, payload);
  }

  undoPipette(tubeId, payload) {
    return this.post(`/inventory/tubes/${encodeURIComponent(tubeId)}/undo-pipette`, payload);
  }

  undoLastMutation(payload = {}) {
    return this.post('/inventory/undo', payload);
  }

  getStandaloneVisualHtmlUrl(theme = 'minimal-light') {
    return this._buildUrl('/inventory/standalone-html', { theme });
  }

  getInventoryAnalytics(params = {}) {
    return this.get('/inventory/analytics', params);
  }

  getLabProfiles() {
    return this.get('/inventory/profiles');
  }

  setActiveLabProfile(profileId) {
    return this.put('/inventory/profiles/active', { profile_id: profileId });
  }

  // ---- Sequences ----
  listSequences() {
    return this.get('/sequences');
  }

  registerSequence(payload) {
    return this.post('/sequences', payload);
  }

  getSequence(entityId) {
    return this.get(`/sequences/${encodeURIComponent(entityId)}`);
  }

  calculateSequence(payload) {
    return this.post('/sequences/calculate', payload);
  }

  // ---- SOPs ----
  listSops() {
    return this.get('/sops');
  }

  createSop(payload) {
    return this.post('/sops', payload);
  }

  getSop(sopId) {
    return this.get(`/sops/${encodeURIComponent(sopId)}`);
  }

  approveSop(sopId, payload = {}) {
    return this.post(`/sops/${encodeURIComponent(sopId)}/approve`, payload);
  }

  forkSop(sopId, payload = {}) {
    return this.post(`/sops/${encodeURIComponent(sopId)}/fork`, payload);
  }

  getSopFork(forkId) {
    return this.get(`/sops/forks/${encodeURIComponent(forkId)}`);
  }

  checkoffSopStep(forkId, payload) {
    return this.post(`/sops/forks/${encodeURIComponent(forkId)}/checkoff`, payload);
  }

  // ---- Search & Theme ----
  search(query, params = {}) {
    return this.get('/search', Object.assign({ q: query }, params));
  }

  getTheme() {
    return this.get('/theme');
  }

  updateTheme(payload) {
    return this.post('/theme', payload);
  }

  // ---- Approvals ----
  listApprovals(entryId = 'all') {
    return this.get(`/approvals/history/${encodeURIComponent(entryId)}`);
  }

  requestApproval(payload) {
    return this.post('/approvals/submit', payload);
  }

  reviewApproval(entryId, payload) {
    if (payload && payload.approve === false) {
      return this.post('/approvals/request-changes', Object.assign({ entry_id: entryId }, payload));
    }
    return this.post('/approvals/sign', Object.assign({ entry_id: entryId }, payload));
  }

  // ---- Custom Experiments ----
  listCustomExperiments() {
    return this.get('/custom-experiments/templates');
  }

  createCustomExperiment(payload) {
    return this.post('/custom-experiments/entries', payload);
  }

  getCustomExperiment(expId) {
    return this.get(`/custom-experiments/entries/${encodeURIComponent(expId)}`);
  }

  addCustomExperimentRow(expId, payload) {
    return this.post(`/custom-experiments/entries/${encodeURIComponent(expId)}`, payload);
  }

  // ---- In Vivo, Purchases, Audit Logs, Progress Reports ----
  listInVivoStudies() {
    return this.get('/in-vivo/studies');
  }

  createInVivoStudy(payload) {
    return this.post('/in-vivo/studies', payload);
  }

  listInVivoExperiments() {
    return this.get('/in-vivo/experiments');
  }

  createInVivoExperiment(payload) {
    return this.post('/in-vivo/experiments', payload);
  }

  logInVivoObservation(studyId, payload) {
    return this.post('/in-vivo/observations', Object.assign({ subject_id: studyId }, payload));
  }

  listPurchases() {
    return this.get('/purchases');
  }

  createPurchase(payload) {
    return this.post('/purchases', payload);
  }

  listAuditLogs(query = null) {
    return this.get('/logs', query);
  }

  generateProgressReport(payload = {}) {
    return this.post('/reports/progress', payload);
  }
}

export default ELNApiClient;
