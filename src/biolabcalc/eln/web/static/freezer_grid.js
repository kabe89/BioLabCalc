/**
 * @file freezer_grid.js
 * @description Interactive 2D Freezer Box Grid (9x9 and 10x10) & Sample Lineage Tracking Visualizer.
 * @architecture Manages hierarchical cryogenic storage topologies (-80°C Vaults, Racks, Shelves, Boxes),
 *               renders dynamic CSS Grid / Canvas 2D tube visualizers, handles slot hover tooltips,
 *               and drives the slide-out Sample Provenance Lineage Drawer connecting daily entries,
 *               FPLC fraction pools, NanoDrop QC spectra, and gel lanes.
 */

/**
 * Represents a stored cryogenic tube in the LIMS database.
 * @typedef {Object} LimsTube
 * @property {string} tubeId - Unique barcode identifier (e.g., 'TUB-2026-T7-042')
 * @property {string} boxPosition - Well coordinate (e.g., 'C4')
 * @property {string} sampleName - Human-readable sample name
 * @property {string} sampleType - Sample type category ('protein', 'plasmid', 'primer', 'glycerol', 'buffer')
 * @property {number} concentration - Concentration numeric value
 * @property {string} concentrationUnits - Units (e.g., 'mg/mL', 'ng/µL', 'µM')
 * @property {number} volumeUl - Remaining liquid volume in microliters
 * @property {number} freezeThawCycles - Number of recorded freeze-thaw cycles
 * @property {number} maxFreezeThaw - Maximum recommended freeze-thaw cycles
 * @property {string} storageTemp - Temperature specification (e.g., '-80°C')
 * @property {string} dateStored - ISO timestamp of initial storage
 * @property {string} operator - Researcher name
 * @property {Object} lineage - Provenance metadata
 * @property {string} [lineage.campaignId] - Originating experimental campaign
 * @property {string} [lineage.dailyEntry] - Originating notebook entry
 * @property {string} [lineage.fplcPoolId] - Source FPLC fraction pool
 * @property {string} [lineage.nanoDropId] - Source QC NanoDrop spectrum
 * @property {string} [lineage.gelLaneId] - Source SDS-PAGE gel lane
 * @property {string} [lineage.constructId] - Source plasmid construct
 */

/**
 * FreezerGrid Class: Coordinates 2D box grid rendering, slot interactions, and lineage cards.
 * @role Cryogenic storage LIMS component
 */
export class FreezerGrid {
  /**
   * Initializes the FreezerGrid instance.
   * @role Component Constructor
   * @param {string|HTMLElement} containerElement - Container element or ID for grid rendering
   * @param {Object} options - Configuration options
   * @param {string} [options.boxDimensions='9x9'] - Box dimension ('9x9' or '10x10')
   * @param {string|HTMLElement} [options.drawerElement] - Tube lineage drawer element
   * @param {Function} [options.onTubeSelected] - Callback triggered when a tube slot is clicked
   */
  constructor(containerElement, options = {}) {
    this.container = typeof containerElement === 'string' ? document.getElementById(containerElement) : containerElement;
    if (!this.container) {
      throw new Error(`[FreezerGrid] Container element not found: ${containerElement}`);
    }
    this.drawer = options.drawerElement
      ? (typeof options.drawerElement === 'string' ? document.getElementById(options.drawerElement) : options.drawerElement)
      : null;

    this.options = Object.assign({
      boxDimensions: '9x9', // '9x9' (81 wells: A1-I9) or '10x10' (100 wells: A1-J10)
      activeBoxId: 'BOX-B-07',
      viewMode: 'cap', // 'cap' | 'vessel'
      apiClient: null,
      loadDemo: false,
      onTubeSelected: null
    }, options);

    this.viewMode = this.options.viewMode === 'vessel' ? 'vessel' : 'cap';
    this._lastUndoToken = null;

    // Current Active Box Topology
    this.activeBox = {
      id: this.options.activeBoxId || 'BOX-B-07',
      boxLabel: 'Cryo Storage Box',
      name: 'Cryo Storage Box',
      boxType: this.options.boxDimensions || '9x9',
      colorTag: 'blue',
      locationPath: '-80°C Cryo-Vault',
      dimensions: this.options.boxDimensions,
      tubes: new Map() // Key: coordinate like 'C4'
    };
    this._searchQuery = '';
    this._ownerFilter = 'all'; // 'all' | 'communal' | 'mine' | 'alumni'
    this._colorblindSafe = (typeof localStorage !== 'undefined' && localStorage.getItem('biolabcalc_cb_safe') === '1');
    this._focusedCoord = 'A1';
    this._boxCatalog = [];
    this._syncState = (this.options.apiClient && typeof this.options.apiClient.getSyncState === 'function')
      ? this.options.apiClient.getSyncState()
      : { status: 'online', pendingCount: 0, errorCount: 0 };
    if (this.options.apiClient && typeof this.options.apiClient.subscribeSyncState === 'function') {
      this._unsubscribeSync = this.options.apiClient.subscribeSyncState((st) => {
        this._syncState = st;
        this._updateSyncPillUI();
      });
    }
    this._ensureAccessibleStyles();

    if (this.options.loadDemo) {
      this.loadDemoData();
    } else {
      this.render();
    }
  }

  loadDemoData() {
    this.activeBox.id = 'BOX-B-07';
    this.activeBox.name = 'T7 RNAP Purification & Aliquots 2026';
    this.activeBox.locationPath = '-80°C Cryo-Vault Alpha > Rack R-02 > Shelf S-3 > Box B-07';
    this._populateInitialTubes();
    this.render();
  }

  async hydrateFromBackend(boxId = null) {
    if (!this.options.apiClient) return null;
    const targetBoxId = boxId || this.activeBox.id || this.options.activeBoxId;
    const payload = await this.options.apiClient.getBoxGrid(targetBoxId);
    if (!payload) return null;
    const grid = (payload && payload.box_grid && typeof payload.box_grid === 'object')
      ? payload.box_grid
      : payload;

    this.activeBox.id = grid.box_id || grid.id || targetBoxId;
    this.activeBox.boxLabel = grid.box_label || grid.name || this.activeBox.boxLabel;
    this.activeBox.name = grid.name || grid.box_label || grid.box_name || this.activeBox.name;
    this.activeBox.boxType = grid.box_type || grid.dimensions || this.activeBox.boxType;
    this.activeBox.colorTag = grid.color_tag || this.activeBox.colorTag || 'blue';
    this.activeBox.locationPath = grid.location_path || grid.location || grid.freezer_location || this.activeBox.locationPath;

    const dims = grid.dimensions || (
      (grid.row_count && grid.col_count) ? `${grid.row_count}x${grid.col_count}` : null
    );
    if (dims) {
      const parsed = this._parseDimensions(dims);
      this.options.boxDimensions = parsed.key;
      this.activeBox.dimensions = parsed.key;
    }

    if (typeof this.options.apiClient.getHierarchy === 'function') {
      try {
        const hier = await this.options.apiClient.getHierarchy();
        if (hier) {
          const collected = [];
          const seen = new Set();
          const addBox = (b) => {
            if (!b || typeof b !== 'object') return;
            const bid = b.box_id || b.id;
            if (bid && seen.has(bid)) return;
            if (bid) seen.add(bid);
            collected.push(b);
          };
          if (Array.isArray(hier.boxes)) {
            hier.boxes.forEach(addBox);
          }
          const rooms = Array.isArray(hier.hierarchy) ? hier.hierarchy : [];
          for (const room of rooms) {
            for (const unit of (room.units || [])) {
              for (const rack of (unit.racks || [])) {
                for (const box of (rack.boxes || [])) {
                  addBox(box);
                }
              }
            }
          }
          this._boxCatalog = collected;
        }
      } catch (_err) {
        // Non-fatal: box switcher simply uses current activeBox
      }
    }

    this.activeBox.tubes.clear();
    let rawTubes = [];
    if (Array.isArray(grid.grid)) {
      for (const rowCells of grid.grid) {
        if (!Array.isArray(rowCells)) continue;
        for (const cell of rowCells) {
          if (cell && cell.tube) {
            rawTubes.push(Object.assign({ boxPosition: cell.slot || cell.coord }, cell.tube));
          }
        }
      }
    } else if (Array.isArray(grid.tubes)) {
      rawTubes = grid.tubes;
    } else {
      rawTubes = Object.entries(grid.slots || grid.wells || {}).map(([coord, t]) => Object.assign({ boxPosition: coord }, t));
    }

    for (const raw of rawTubes) {
      if (!raw) continue;
      const coord = raw.boxPosition || raw.slot || raw.position || raw.coord;
      if (!coord) continue;
      this.activeBox.tubes.set(coord, {
        tubeId: raw.tubeId || raw.tube_id || raw.id || coord,
        boxPosition: coord,
        sampleName: raw.sampleName || raw.sample_name || raw.name || 'Sample',
        altNames: Array.isArray(raw.altNames) ? raw.altNames : (Array.isArray(raw.alt_names) ? raw.alt_names : []),
        sampleType: raw.sampleType || raw.sample_type || 'protein',
        cycleNumber: raw.cycleNumber || raw.cycle_number || '',
        sequence: raw.sequence || '',
        compositionSummary: raw.compositionSummary || raw.composition_summary || '',
        customFields: raw.customFields || raw.custom_fields || {},
        referenceNumber: raw.referenceNumber || raw.reference_number || '',
        concentration: raw.concentration_value ?? raw.concentration ?? raw.conc_value ?? 0,
        concentrationUnits: raw.concentration_unit || raw.concentrationUnits || raw.conc_unit || raw.units || 'mg/mL',
        volumeUl: raw.volumeUl ?? raw.volume_ul ?? 0,
        initialVolumeUl: raw.initialVolumeUl ?? raw.initial_volume_ul ?? null,
        tubeType: raw.tubeType || raw.tube_type || '1.5 mL microfuge',
        volumeUnit: raw.volumeUnit || raw.volume_unit || 'µL',
        workingVolume1xMl: raw.workingVolume1xMl ?? raw.working_volume_1x_ml ?? null,
        loadingBufferAddPer10ulUl: raw.loadingBufferAddPer10ulUl ?? raw.loading_buffer_add_per_10ul_sample_ul ?? null,
        freezeThawCycles: raw.freezeThawCycles ?? raw.freeze_thaw_cycles ?? 0,
        maxFreezeThaw: raw.maxFreezeThaw ?? raw.max_freeze_thaw ?? 5,
        storageTemp: raw.storageTemp || raw.storage_temp || '-80°C',
        dateStored: raw.dateStored || raw.date_made || raw.created_at || '',
        operator: raw.operator || '',
        ownerId: raw.ownerId || raw.owner_id || raw.owner || '',
        makerId: raw.makerId || raw.maker_id || '',
        isCommunal: Boolean(raw.isCommunal ?? raw.is_communal ?? false),
        ownerHasLeftLab: Boolean(raw.ownerHasLeftLab ?? raw.owner_has_left_lab ?? false),
        status: raw.status || '',
        lineage: raw.lineage || null
      });
    }
    this.render();
    this._announce(`Loaded ${this.activeBox.boxLabel || this.activeBox.id} with ${this.activeBox.tubes.size} tubes.`);
    return grid;
  }

  /**
   * Returns the map of tubes stored in the active box.
   * @type {Map<string, LimsTube>}
   */
  get tubes() {
    return this.activeBox ? this.activeBox.tubes : new Map();
  }

  /**
   * Populates default aliquots from the T7 RNA Polymerase 5-Day Campaign.
   * @role Synthetic Inventory Population
   * @private
   * @returns {void}
   */
  _populateInitialTubes() {
    this.activeBox.tubes.clear();

    // 1. T7 RNAP Purified Aliquots (Pool B4-B8, 50 µL each @ 3.85 mg/mL) in Wells C1 through C8
    for (let col = 1; col <= 8; col++) {
      const coord = `C${col}`;
      this.activeBox.tubes.set(coord, {
        tubeId: `TUB-2026-T7-04${col}`,
        boxPosition: coord,
        sampleName: `T7 RNAP His6 - Pool B4-B8 Aliquot #${col}`,
        sampleType: 'protein',
        concentration: 3.85,
        concentrationUnits: 'mg/mL',
        volumeUl: 50,
        freezeThawCycles: 1,
        maxFreezeThaw: 5,
        storageTemp: '-80°C',
        dateStored: '2026-10-28',
        operator: 'Active Researcher',
        lineage: {
          campaignId: 'CAMP-2026-T7RNAP',
          campaignName: '5-Day T7 RNA Polymerase High-Yield Expression',
          dailyEntry: 'Day 4: Size Exclusion & Final Formulation',
          fplcPoolId: 'POOL-B4-B8 (5.0 mL, 19.25 mg yield)',
          nanoDropId: 'ND-2026-0881 (A280=5.39, A260/A280=0.58)',
          gelLaneId: 'GEL-2026-044 Lane 8 (MW: 98.9 kDa, >98% purity)',
          constructId: 'pET-28a-T7RNAP (KanR, T7 promoter)',
          buffer: '50 mM Tris-HCl pH 7.9, 100 mM NaCl, 1 mM DTT, 0.1 mM EDTA, 50% Glycerol'
        }
      });
    }

    // 2. Expression Plasmid Minipreps in Wells A1, A2
    this.activeBox.tubes.set('A1', {
      tubeId: 'TUB-2026-PLAS-001',
      boxPosition: 'A1',
      sampleName: 'pET-28a-T7RNAP Working Stock',
      sampleType: 'plasmid',
      concentration: 245.0,
      concentrationUnits: 'ng/µL',
      volumeUl: 40,
      freezeThawCycles: 2,
      maxFreezeThaw: 10,
      storageTemp: '-20°C',
      dateStored: '2026-10-24',
      operator: 'Active Researcher',
      lineage: {
        campaignId: 'CAMP-2026-T7RNAP',
        dailyEntry: 'Day 0: Plasmid Prep & Quality Verification',
        nanoDropId: 'ND-2026-0870 (A260/A280 = 1.88)',
        constructId: 'pET-28a-T7RNAP',
        buffer: '10 mM Tris-HCl pH 8.0, 0.1 mM EDTA'
      }
    });

    // 3. Forward & Reverse Primers in Wells B1, B2
    this.activeBox.tubes.set('B1', {
      tubeId: 'TUB-2026-PRM-01',
      boxPosition: 'B1',
      sampleName: 'T7-Promoter-Fwd (100 µM)',
      sampleType: 'primer',
      concentration: 100.0,
      concentrationUnits: 'µM',
      volumeUl: 85,
      freezeThawCycles: 3,
      maxFreezeThaw: 15,
      storageTemp: '-20°C',
      dateStored: '2026-10-20',
      operator: 'Active Researcher',
      lineage: {
        constructId: 'pET-28a-T7RNAP',
        sequence: "5'-TAATACGACTCACTATAGGG-3'"
      }
    });

    // 4. Glycerol Stocks in Wells D1, D2
    this.activeBox.tubes.set('D1', {
      tubeId: 'TUB-2026-GLYC-01',
      boxPosition: 'D1',
      sampleName: 'BL21(DE3) [pET-28a-T7RNAP] Master Stock',
      sampleType: 'glycerol',
      concentration: 1.0,
      concentrationUnits: 'OD600 equivalent',
      volumeUl: 800,
      freezeThawCycles: 0,
      maxFreezeThaw: 2,
      storageTemp: '-80°C',
      dateStored: '2026-10-25',
      operator: 'Active Researcher',
      lineage: {
        campaignId: 'CAMP-2026-T7RNAP',
        dailyEntry: 'Day 1: Transformation & Primary Outgrowth',
        constructId: 'pET-28a-T7RNAP'
      }
    });
  }

  /**
   * Renders the 2D visual box grid into the DOM.
   * @role DOM Visual Grid Builder
   * @returns {void}
   */
  _ensureAccessibleStyles() {
    if (typeof document === 'undefined' || document.getElementById('biolabcalc-freezer-a11y-styles')) return;
    const style = document.createElement('style');
    style.id = 'biolabcalc-freezer-a11y-styles';
    style.textContent = `
      .sr-only {
        position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
        overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
      }
      .grid-cell-slot {
        min-width: 44px; min-height: 44px; display: flex; flex-direction: column;
        align-items: center; justify-content: center; font-size: 0.75rem; line-height: 1.1;
      }
      .freezer-toolbar button, .freezer-toolbar a, .freezer-toolbar input {
        min-height: 44px; display: inline-flex; align-items: center;
      }
      .grid-cell-slot:focus-visible, .freezer-toolbar button:focus-visible,
      .freezer-toolbar a:focus-visible, .freezer-toolbar input:focus-visible {
        outline: 3px solid #005fcc !important; outline-offset: 2px;
      }
      .freezer-chip-active {
        background: #0072B2 !important; color: #FFFFFF !important; border-color: #0072B2 !important;
      }
      .freezer-cb-safe .grid-cell-slot.type-protein { background: #0072B2; color: #FFFFFF; }
      .freezer-cb-safe .grid-cell-slot.type-plasmid { background: #CC79A7; color: #000000; }
      .freezer-cb-safe .grid-cell-slot.type-primer { background: #E69F00; color: #000000; }
      .freezer-cb-safe .grid-cell-slot.type-glycerol { background: #009E73; color: #FFFFFF; }
      .freezer-cb-safe .grid-cell-slot.type-reagent, .freezer-cb-safe .grid-cell-slot.type-Buffer { background: #56B4E9; color: #000000; }
      @media print {
        .freezer-toolbar, .drawer, .no-print, #biolabcalc-log-tube-modal { display: none !important; }
        .box-grid-container { border: 2px solid #000 !important; page-break-inside: avoid; }
        .grid-cell-slot {
          border: 1px solid #000 !important; color: #000 !important; background: #fff !important;
          min-width: 52px; min-height: 52px; font-weight: 700;
        }
        .freezer-print-header { display: block !important; font-size: 14pt; font-weight: 700; margin-bottom: 8px; }
      }
    `;
    document.head.appendChild(style);
  }

  _announce(message) {
    if (!this._liveRegion) return;
    this._liveRegion.textContent = '';
    setTimeout(() => {
      if (this._liveRegion) this._liveRegion.textContent = message;
    }, 10);
  }

  _tubeMatchesQuery(tube, q) {
    if (this._ownerFilter === 'communal' && !tube.isCommunal) return false;
    if (this._ownerFilter === 'mine') {
      const me = String(this.options.currentUserId || '').trim().toLowerCase();
      if (me && String(tube.ownerId || '').toLowerCase() !== me) return false;
      if (!me && tube.isCommunal) return false;
    }
    if (this._ownerFilter === 'alumni' && !tube.ownerHasLeftLab) return false;
    if (!q) return true;
    const needle = q.trim().toLowerCase();
    if (!needle) return true;
    const lineage = tube.lineage || {};
    const hay = [
      tube.tubeId,
      tube.sampleName,
      (tube.altNames || []).join(' '),
      tube.sampleType,
      tube.proteinType,
      tube.cycleNumber,
      tube.compositionSummary,
      tube.referenceNumber,
      tube.sequenceRef,
      tube.sequence,
      lineage.constructId,
      lineage.campaignName,
      lineage.sequence,
      lineage.buffer,
      tube.ownerId,
      tube.makerId,
      JSON.stringify(tube.customFields || {})
    ].filter(Boolean).join(' ').toLowerCase();
    const hayCompact = hay.replace(/[^a-z0-9]+/g, '');
    const variants = [needle];
    if (needle.includes('rna polymerase')) variants.push(needle.replace(/rna polymerase/g, 'rnap'));
    if (needle.includes('rnap')) variants.push(needle.replace(/rnap/g, 'rna polymerase'));
    for (const v of variants) {
      if (hay.includes(v)) return true;
      const vCompact = v.replace(/[^a-z0-9]+/g, '');
      if (vCompact.length >= 4 && hayCompact.includes(vCompact)) return true;
      const tokens = v.match(/[a-z0-9]+/g) || [];
      if (tokens.length > 0 && tokens.every((tok) => hay.includes(tok) || (tok.length >= 4 && hayCompact.includes(tok)))) {
        return true;
      }
    }
    return false;
  }

  _colorAccentHex(colorTag) {
    const standard = {
      blue: '#2563eb', green: '#16a34a', red: '#dc2626', yellow: '#ca8a04',
      purple: '#7c3aed', orange: '#ea580c', teal: '#0d9488', gray: '#475569'
    };
    const okabeIto = {
      blue: '#0072B2', green: '#009E73', red: '#D55E00', yellow: '#F0E442',
      purple: '#CC79A7', orange: '#E69F00', teal: '#56B4E9', gray: '#4D4D4D'
    };
    const pal = this._colorblindSafe ? okabeIto : standard;
    return pal[String(colorTag || 'blue').toLowerCase()] || pal.blue;
  }

  _tubeStatusTag(tube) {
    if (!tube) return '';
    if (String(tube.status || '').toLowerCase() === 'expired') return '[EXP]';
    if (String(tube.status || '').toLowerCase() === 'low vol' || (tube.volumeUl != null && tube.volumeUl <= 15)) return '[LOW]';
    if (tube.ownerHasLeftLab) return '[ALUMNI]';
    if (tube.isCommunal) return '[COM]';
    return '';
  }

  /**
   * Renders the accessible toolbar, visual coordinate grid, and triggers DOM listeners.
   * @role Grid & Toolbar Renderer
   * @returns {void}
   */
  _parseDimensions(dimensions) {
    const raw = String(dimensions || '9x9').trim().toLowerCase().replace(/\s+/g, '_');
    const presets = {
      'half': [5, 9],
      'half_box': [5, 9],
      'half-box': [5, 9],
      'halfbox': [5, 9],
      'half_9x9': [5, 9],
      'half_10x10': [5, 10],
      'tray': [4, 6],
      '6-well': [2, 3],
      '6_well': [2, 3],
      '12-well': [3, 4],
      '12_well': [3, 4],
      '24-well': [4, 6],
      '24_well': [4, 6],
      '24-tray': [4, 6],
      '24_tray': [4, 6],
      '48-well': [6, 8],
      '48_well': [6, 8],
      '48-tray': [6, 8],
      '48_tray': [6, 8],
      '96-well': [8, 12],
      '96_well': [8, 12],
      '96-tray': [8, 12],
      '96_tray': [8, 12],
      '384-well': [16, 24],
      '384_well': [16, 24],
      '384-tray': [16, 24],
      '384_tray': [16, 24]
    };
    let rows = 9;
    let cols = 9;
    if (presets[raw]) {
      [rows, cols] = presets[raw];
    } else {
      const m = raw.match(/^(\d+)x(\d+)$/);
      if (m) {
        rows = Math.max(1, Math.min(26, parseInt(m[1], 10) || 9));
        cols = Math.max(1, Math.min(48, parseInt(m[2], 10) || 9));
      } else {
        throw new Error(`Invalid dimensions: ${dimensions}. Expected e.g. '9x9', '10x10', '5x9' (half-box), '4x6'/'24-well', '8x12'/'96-well'.`);
      }
    }
    const rowLetters = Array.from({ length: rows }, (_v, i) => String.fromCharCode(65 + i));
    return { key: `${rows}x${cols}`, rows, cols, rowLetters };
  }

  render() {
    this._ensureAccessibleStyles();
    this.container.innerHTML = '';
    if (this._colorblindSafe) {
      this.container.classList.add('freezer-cb-safe');
    } else {
      this.container.classList.remove('freezer-cb-safe');
    }

    const liveRegion = document.createElement('div');
    liveRegion.className = 'sr-only';
    liveRegion.setAttribute('aria-live', 'polite');
    liveRegion.setAttribute('aria-atomic', 'true');
    this._liveRegion = liveRegion;
    this.container.appendChild(liveRegion);

    const printBanner = document.createElement('div');
    printBanner.className = 'freezer-print-header';
    printBanner.style.display = 'none';
    printBanner.textContent = `${this.activeBox.boxLabel || this.activeBox.name} (${this.activeBox.id}) — ${this.activeBox.locationPath}`;
    this.container.appendChild(printBanner);

    const accent = this._colorAccentHex(this.activeBox.colorTag);
    const toolbar = document.createElement('div');
    toolbar.className = 'freezer-toolbar';
    toolbar.setAttribute('role', 'region');
    toolbar.setAttribute('aria-label', 'Freezer Box Controls and Search');
    toolbar.style.cssText = `display:flex; flex-wrap:wrap; gap:8px; align-items:center; justify-content:space-between; margin-bottom:12px; padding:10px 12px; border:1px solid var(--border); border-left:4px solid ${accent}; border-radius:8px; background:var(--bg-surface, var(--bg-app));`;

    const leftGroup = document.createElement('div');
    leftGroup.style.cssText = 'display:flex; flex-wrap:wrap; gap:8px; align-items:center;';

    const boxTitle = document.createElement('span');
    boxTitle.style.cssText = 'font-weight:700; font-size:0.95rem;';
    boxTitle.textContent = `${this.activeBox.boxLabel || this.activeBox.name} (${this.activeBox.id})`;
    leftGroup.appendChild(boxTitle);

    const catalogList = (Array.isArray(this._boxCatalog) && this._boxCatalog.length)
      ? this._boxCatalog
      : [{ box_id: this.activeBox.id, box_label: this.activeBox.boxLabel || this.activeBox.name }];
    const boxSwitcher = document.createElement('select');
    boxSwitcher.id = 'freezer-box-switcher';
    boxSwitcher.className = 'input input-sm';
    boxSwitcher.setAttribute('aria-label', 'Switch active freezer box');
    boxSwitcher.style.cssText = 'min-height:44px; min-width:160px; padding:6px 10px; font-size:0.85rem;';
    for (const b of catalogList) {
      const bid = b.box_id || b.id;
      if (!bid) continue;
      const opt = document.createElement('option');
      opt.value = bid;
      opt.textContent = `${b.box_label || b.name || bid} (${bid})`;
      if (bid === this.activeBox.id) opt.selected = true;
      boxSwitcher.appendChild(opt);
    }
    boxSwitcher.addEventListener('change', () => {
      if (boxSwitcher.value && boxSwitcher.value !== this.activeBox.id) {
        this.hydrateFromBackend(boxSwitcher.value).catch(() => {});
      }
    });
    leftGroup.appendChild(boxSwitcher);

    const syncPill = document.createElement('button');
    syncPill.type = 'button';
    syncPill.id = 'freezer-sync-status-pill';
    syncPill.className = 'btn btn-outline btn-sm';
    syncPill.style.cssText = 'min-height:44px; min-width:44px; font-size:0.8rem;';
    syncPill.addEventListener('click', () => {
      if (this.options.apiClient && typeof this.options.apiClient.replayOfflineQueue === 'function') {
        this.options.apiClient.replayOfflineQueue().then(() => this.hydrateFromBackend(this.activeBox.id)).catch(() => {});
      }
    });
    leftGroup.appendChild(syncPill);
    this._syncPillEl = syncPill;
    this._updateSyncPillUI();

    const searchInput = document.createElement('input');
    searchInput.type = 'search';
    searchInput.className = 'input input-sm';
    searchInput.id = 'freezer-tube-search';
    searchInput.setAttribute('aria-label', 'Search tubes by name, alias, cycle, sequence, owner, or custom field');
    searchInput.placeholder = 'Search name, alias, cycle, seq, field...';
    searchInput.value = this._searchQuery || '';
    searchInput.style.cssText = 'min-width:220px; min-height:44px; padding:6px 10px; font-size:0.85rem;';
    searchInput.addEventListener('input', (ev) => {
      this._searchQuery = ev.target.value || '';
      this._applySearchHighlight();
    });
    leftGroup.appendChild(searchInput);

    for (const [fKey, fLabel] of [
      ['all', 'All'],
      ['communal', 'Communal Only'],
      ['mine', 'My Tubes'],
      ['alumni', 'Alumni / Left Lab']
    ]) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = `btn btn-outline btn-sm ${this._ownerFilter === fKey ? 'freezer-chip-active' : ''}`;
      chip.textContent = fLabel;
      chip.setAttribute('aria-pressed', this._ownerFilter === fKey ? 'true' : 'false');
      chip.addEventListener('click', () => {
        this._ownerFilter = fKey;
        this.render();
      });
      leftGroup.appendChild(chip);
    }

    const rightGroup = document.createElement('div');
    rightGroup.style.cssText = 'display:flex; flex-wrap:wrap; gap:6px; align-items:center;';

    const btnViewCap = document.createElement('button');
    btnViewCap.type = 'button';
    btnViewCap.id = 'btn-view-cap';
    btnViewCap.className = `btn btn-outline btn-sm ${this.viewMode === 'cap' ? 'freezer-chip-active' : ''}`;
    btnViewCap.textContent = 'Cap-Top Grid';
    btnViewCap.addEventListener('click', () => {
      this.viewMode = 'cap';
      this.render();
    });
    rightGroup.appendChild(btnViewCap);

    const btnViewVessel = document.createElement('button');
    btnViewVessel.type = 'button';
    btnViewVessel.id = 'btn-view-vessel';
    btnViewVessel.className = `btn btn-outline btn-sm ${this.viewMode === 'vessel' ? 'freezer-chip-active' : ''}`;
    btnViewVessel.textContent = 'Vessel Volume View';
    btnViewVessel.addEventListener('click', () => {
      this.viewMode = 'vessel';
      this.render();
    });
    rightGroup.appendChild(btnViewVessel);

    const btnCb = document.createElement('button');
    btnCb.type = 'button';
    btnCb.id = 'btn-toggle-colorblind-safe';
    btnCb.className = `btn btn-outline btn-sm ${this._colorblindSafe ? 'freezer-chip-active' : ''}`;
    btnCb.textContent = this._colorblindSafe ? 'Okabe-Ito Palette: ON' : 'Colorblind-Safe';
    btnCb.setAttribute('aria-pressed', this._colorblindSafe ? 'true' : 'false');
    btnCb.addEventListener('click', () => {
      this._colorblindSafe = !this._colorblindSafe;
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem('biolabcalc_cb_safe', this._colorblindSafe ? '1' : '0');
      }
      this.render();
      this._announce(`Colorblind-safe Okabe-Ito mode ${this._colorblindSafe ? 'enabled' : 'disabled'}.`);
    });
    rightGroup.appendChild(btnCb);

    const btnUndo = document.createElement('button');
    btnUndo.type = 'button';
    btnUndo.id = 'btn-toolbar-undo';
    btnUndo.className = 'btn btn-outline btn-sm';
    btnUndo.style.cssText = 'min-height:44px; min-width:44px;';
    btnUndo.textContent = 'Undo Last';
    btnUndo.addEventListener('click', async () => {
      if (client && typeof client.undoLastMutation === 'function') {
        try {
          await client.undoLastMutation({});
          await this.hydrateFromBackend(this.activeBox.id);
          this._announce('Reverted last inventory mutation.');
        } catch (err) {
          this._announce(`Undo unavailable: ${err && err.message ? err.message : 'none'}`);
        }
      }
    });
    rightGroup.appendChild(btnUndo);

    const btnLogTube = document.createElement('button');
    btnLogTube.type = 'button';
    btnLogTube.id = 'btn-open-log-tube-modal';
    btnLogTube.className = 'btn btn-primary btn-sm';
    btnLogTube.style.cssText = 'min-height:44px; min-width:44px;';
    btnLogTube.textContent = '+ Log Tube / Reagent';
    btnLogTube.addEventListener('click', () => this._openLogTubeModal(btnLogTube));
    rightGroup.appendChild(btnLogTube);

    const client = this.options.apiClient;
    const boxExcelUrl = (client && typeof client.getBoxExcelUrl === 'function')
      ? client.getBoxExcelUrl(this.activeBox.id)
      : `/api/v1/inventory/boxes/${encodeURIComponent(this.activeBox.id)}/export/excel`;
    const reagentsExcelUrl = (client && typeof client.getGeneralReagentsExcelUrl === 'function')
      ? client.getGeneralReagentsExcelUrl()
      : '/api/v1/inventory/export/general-reagents/excel';
    const allExcelUrl = (client && typeof client.getInventoryExcelUrl === 'function')
      ? client.getInventoryExcelUrl()
      : '/api/v1/inventory/export/excel';

    const standaloneHtmlUrl = (client && typeof client.getStandaloneVisualHtmlUrl === 'function')
      ? client.getStandaloneVisualHtmlUrl(this._colorblindSafe ? 'colorblind-safe' : 'minimal-light')
      : '/api/v1/inventory/standalone-html';

    for (const [id, label, href] of [
      ['btn-download-box-xlsx', 'Download Box Sheet (.xlsx)', boxExcelUrl],
      ['btn-download-reagents-xlsx', 'General Reagents (.xlsx)', reagentsExcelUrl],
      ['btn-export-all-xlsx', 'Export All (.xlsx)', allExcelUrl],
      ['btn-export-standalone-html', 'Export Offline Map (HTML)', standaloneHtmlUrl]
    ]) {
      const linkBtn = document.createElement('a');
      linkBtn.id = id;
      linkBtn.className = 'btn btn-outline btn-sm';
      linkBtn.href = href;
      linkBtn.setAttribute('download', '');
      linkBtn.textContent = label;
      rightGroup.appendChild(linkBtn);
    }

    const btnPrintMap = document.createElement('button');
    btnPrintMap.type = 'button';
    btnPrintMap.id = 'btn-print-freezer-door';
    btnPrintMap.className = 'btn btn-outline btn-sm no-print';
    btnPrintMap.textContent = 'Print Freezer Door Map';
    btnPrintMap.addEventListener('click', () => {
      if (typeof window !== 'undefined' && typeof window.print === 'function') {
        window.print();
      }
    });
    rightGroup.appendChild(btnPrintMap);

    const excelInput = document.createElement('input');
    excelInput.type = 'file';
    excelInput.id = 'freezer-import-xlsx-input';
    excelInput.accept = '.xlsx,.xlsm';
    excelInput.style.display = 'none';
    excelInput.addEventListener('change', async (ev) => {
      const file = ev.target && ev.target.files && ev.target.files[0];
      if (!file || !client || typeof client.importExcel !== 'function') return;
      try {
        const buf = await file.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let bin = '';
        for (let i = 0; i < bytes.length; i += 8192) {
          bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
        }
        const b64 = btoa(bin);
        const res = await client.importExcel(b64, { conflict_policy: 'upsert', auto_register_sequences: true });
        const stats = res && res.import_stats ? res.import_stats : {};
        await this.hydrateFromBackend(this.activeBox.id);
        this._announce(`Synced Excel sheet: ${stats.inserted || 0} inserted, ${stats.updated || 0} updated.`);
      } catch (err) {
        console.warn('[FreezerGrid] Failed to import Excel sheet:', err);
        this._announce(`Excel import failed: ${err && err.message ? err.message : 'invalid file'}`);
      } finally {
        excelInput.value = '';
      }
    });
    rightGroup.appendChild(excelInput);

    const btnImportXlsx = document.createElement('button');
    btnImportXlsx.type = 'button';
    btnImportXlsx.id = 'btn-import-xlsx';
    btnImportXlsx.className = 'btn btn-outline btn-sm';
    btnImportXlsx.textContent = 'Sync Excel (.xlsx) -> DB';
    btnImportXlsx.addEventListener('click', () => excelInput.click());
    rightGroup.appendChild(btnImportXlsx);

    toolbar.appendChild(leftGroup);
    toolbar.appendChild(rightGroup);
    this.container.appendChild(toolbar);

    const parsedDims = this._parseDimensions(this.options.boxDimensions);
    const rowLetters = parsedDims.rowLetters;
    const colCount = parsedDims.cols;

    const isBottleRack = this.activeBox.boxType === 'general_reagents';
    const gridWrapper = document.createElement('div');
    gridWrapper.className = isBottleRack
      ? 'box-grid-container viz-bottle-rack-grid'
      : `box-grid-container box-grid-${parsedDims.key}${this.viewMode === 'vessel' ? ' viz-vessel-grid' : ''}`;
    if (!isBottleRack) {
      gridWrapper.style.gridTemplateColumns = `repeat(${colCount}, minmax(${this.viewMode === 'vessel' ? '74px' : '44px'}, 1fr))`;
    }
    gridWrapper.setAttribute('role', 'grid');
    gridWrapper.setAttribute('aria-label', `${this.activeBox.boxLabel || this.activeBox.name} ${rowLetters.length} by ${colCount} Storage Grid`);

    for (let rIdx = 0; rIdx < rowLetters.length; rIdx++) {
      const row = rowLetters[rIdx];
      const rowEl = document.createElement('div');
      rowEl.setAttribute('role', 'row');
      rowEl.style.display = 'contents';
      for (let col = 1; col <= colCount; col++) {
        const coord = `${row}${col}`;
        const slotEl = document.createElement('div');
        slotEl.className = 'grid-cell-slot';
        slotEl.setAttribute('role', 'gridcell');
        slotEl.setAttribute('tabindex', coord === this._focusedCoord ? '0' : '-1');
        slotEl.dataset.coord = coord;
        slotEl.dataset.rowIdx = String(rIdx);
        slotEl.dataset.colIdx = String(col - 1);

        const tube = this.activeBox.tubes.get(coord);
        if (tube) {
          slotEl.classList.add(`type-${tube.sampleType}`);
          const badge = this._tubeStatusTag(tube);
          const refCap = (tube.initialVolumeUl && tube.initialVolumeUl > 0) ? tube.initialVolumeUl : 1500;
          const fillPct = Math.max(0, Math.min(100, Math.round(((tube.volumeUl || 0) / refCap) * 100)));
          if (this.viewMode === 'vessel' || isBottleRack) {
            slotEl.classList.add('viz-vessel-cell');
            const yTop = (97 - (69 * fillPct / 100)).toFixed(1);
            const liqH = Math.max(0, 97 - parseFloat(yTop)).toFixed(1);
            slotEl.innerHTML = `
              <svg class="viz-mini-vessel" viewBox="0 0 80 112" width="34" height="48" aria-hidden="true"
                data-fill-y-empty="97.0" data-fill-y-full="28.0" data-fill-pct="${fillPct}">
                <rect x="24" y="26" width="32" height="72" rx="6" fill="var(--surface, #F8FAFC)" stroke="currentColor" stroke-width="2"/>
                <rect class="liquid-body" x="25" y="${yTop}" width="30" height="${liqH}" fill="var(--accent, #1D4ED8)" fill-opacity="0.82"/>
                <ellipse class="liquid-meniscus" cx="40" cy="${yTop}" rx="15" ry="2" fill="var(--accent, #1D4ED8)"/>
              </svg>
              <span class="viz-cell-label">${this._escapeHtml(coord)} · ${this._escapeHtml(tube.sampleName)}</span>
              <span class="viz-cell-vol">${this._escapeHtml(tube.volumeUl)} uL (${fillPct}%)</span>
            `;
          } else {
            const dash = `${(fillPct * 0.88).toFixed(1)} 88`;
            const visibleName = String(tube.sampleName || tube.tubeId || '').slice(0, 14);
            const syncTag = tube.pendingSync ? '<span class="viz-pending-sync-badge">Pending Sync</span>' : '';
            slotEl.innerHTML = `
              <svg class="viz-cap-ring" viewBox="0 0 36 36" width="22" height="22" aria-hidden="true">
                <circle cx="18" cy="18" r="14" fill="none" stroke="currentColor" stroke-opacity="0.18" stroke-width="3"/>
                <circle cx="18" cy="18" r="14" fill="none" stroke="var(--accent, #1D4ED8)" stroke-width="3" stroke-dasharray="${dash}" transform="rotate(-90 18 18)"/>
              </svg>
              <span class="viz-cap-text">${this._escapeHtml(badge ? `${coord} ${badge}` : coord)}</span>
              <span class="viz-cell-name" style="display:block; font-size:0.65rem; max-width:100%; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${this._escapeHtml(visibleName)}</span>
              ${syncTag}
            `;
          }
          const ownLabel = tube.ownerId ? `, Owner ${tube.ownerId}` : '';
          const commLabel = tube.isCommunal ? ', Communal' : ', Personal';
          slotEl.setAttribute('aria-label', `Well ${coord}: ${tube.sampleName}, ${tube.volumeUl} ${tube.volumeUnit}${ownLabel}${commLabel}`);
          slotEl.title = `${coord}: ${tube.sampleName} (${tube.concentration} ${tube.concentrationUnits}) ${badge}`.trim();
        } else {
          slotEl.textContent = coord;
          slotEl.setAttribute('aria-label', `Well ${coord}: Empty`);
          slotEl.title = `${coord}: Empty Well`;
        }

        slotEl.addEventListener('click', () => {
          this._focusedCoord = coord;
          this._handleSlotClick(coord);
        });
        slotEl.addEventListener('keydown', (ev) => this._handleGridKeyDown(ev, rIdx, col - 1, rowLetters, colCount));
        rowEl.appendChild(slotEl);
      }
      gridWrapper.appendChild(rowEl);
    }

    this.container.appendChild(gridWrapper);
    this._applySearchHighlight();
  }

  _handleGridKeyDown(ev, rIdx, cIdx, rowLetters, colCount) {
    let nr = rIdx;
    let nc = cIdx;
    if (ev.key === 'ArrowRight') nc = Math.min(colCount - 1, cIdx + 1);
    else if (ev.key === 'ArrowLeft') nc = Math.max(0, cIdx - 1);
    else if (ev.key === 'ArrowDown') nr = Math.min(rowLetters.length - 1, rIdx + 1);
    else if (ev.key === 'ArrowUp') nr = Math.max(0, rIdx - 1);
    else if (ev.key === 'Home') nc = 0;
    else if (ev.key === 'End') nc = colCount - 1;
    else if (ev.key === 'Enter' || ev.key === ' ') {
      ev.preventDefault();
      this._handleSlotClick(`${rowLetters[rIdx]}${cIdx + 1}`);
      return;
    } else {
      return;
    }
    ev.preventDefault();
    const nextCoord = `${rowLetters[nr]}${nc + 1}`;
    this._focusedCoord = nextCoord;
    const allCells = this.container.querySelectorAll('.grid-cell-slot');
    for (const cell of allCells) {
      const isTarget = cell.dataset.coord === nextCoord;
      cell.setAttribute('tabindex', isTarget ? '0' : '-1');
      if (isTarget) cell.focus();
    }
  }

  _applySearchHighlight() {
    const q = (this._searchQuery || '').trim();
    const hasFilter = Boolean(q) || this._ownerFilter !== 'all';
    const cells = this.container.querySelectorAll('.grid-cell-slot');
    let matchCount = 0;
    for (const cell of cells) {
      const coord = cell.dataset.coord;
      const tube = this.activeBox.tubes.get(coord);
      if (!hasFilter) {
        cell.style.opacity = '';
        cell.style.outline = '';
        continue;
      }
      if (tube && this._tubeMatchesQuery(tube, q)) {
        matchCount += 1;
        cell.style.opacity = '1';
        cell.style.outline = '2px solid var(--accent, #2563eb)';
      } else {
        cell.style.opacity = '0.28';
        cell.style.outline = '';
      }
    }
    if (hasFilter) {
      this._announce(`${matchCount} matching tube${matchCount === 1 ? '' : 's'} highlighted.`);
    }
  }

  _updateSyncPillUI() {
    if (!this._syncPillEl) return;
    const st = this._syncState || { status: 'online', pendingCount: 0, errorCount: 0 };
    if (st.status === 'sync_error') {
      this._syncPillEl.textContent = `Sync Error (${st.errorCount || st.pendingCount})`;
    } else if (st.status === 'offline_pending') {
      this._syncPillEl.textContent = `Pending Sync (${st.pendingCount})`;
    } else {
      this._syncPillEl.textContent = 'Synced';
    }
  }

  _openLogTubeModal(triggerEl = null, prefillSlot = 'A1') {
    const existing = document.getElementById('biolabcalc-log-tube-modal');
    if (existing) existing.remove();

    const backdrop = document.createElement('div');
    backdrop.id = 'biolabcalc-log-tube-modal';
    backdrop.setAttribute('role', 'dialog');
    backdrop.setAttribute('aria-modal', 'true');
    backdrop.setAttribute('aria-label', `Log Tube or Reagent in ${this.activeBox.id}`);
    backdrop.style.cssText = 'position:fixed; inset:0; background:rgba(15,23,42,0.55); display:flex; align-items:center; justify-content:center; z-index:9999; padding:16px;';

    const modal = document.createElement('div');
    modal.style.cssText = 'background:var(--bg-surface, #fff); color:var(--text-primary, #111); border-radius:10px; max-width:560px; width:100%; max-height:90vh; overflow-y:auto; padding:20px; box-shadow:0 20px 50px rgba(0,0,0,0.3); border:1px solid var(--border, #e2e8f0);';
    const slotDefault = this._escapeHtml((prefillSlot || 'A1').trim().toUpperCase());
    modal.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
        <h3 style="margin:0; font-size:1.05rem;">Log Tube / Reagent (${this._escapeHtml(this.activeBox.id)})</h3>
        <button type="button" id="modal-close-tube-log" class="btn btn-outline btn-sm" style="min-height:44px; min-width:44px;">Close</button>
      </div>
      <form id="form-log-tube" style="display:grid; gap:10px;">
        <div style="display:grid; grid-template-columns:2fr 1fr; gap:8px;">
          <label style="font-size:0.8rem;">Sample / Reagent Name * (shorthand OK)
            <input name="sample_name" required placeholder="e.g. 10% APS or 6X DNA Loading Dye" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
          <label style="font-size:0.8rem;">Category / Type
            <input name="sample_type" value="General" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
        </div>
        <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">
          <label style="font-size:0.8rem;">Alternate Names (comma separated)
            <input name="alt_names" placeholder="aka, alias..." style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
          <label style="font-size:0.8rem;">Cycle / Round #
            <input name="cycle_number" placeholder="e.g. R5" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
        </div>
        <div style="display:grid; grid-template-columns:1fr 1fr 1fr 1fr; gap:8px;">
          <label style="font-size:0.8rem;">Slot (e.g. A1)
            <input name="slot" value="${slotDefault}" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
          <label style="font-size:0.8rem;">Aliquots
            <input name="aliquots" type="number" min="1" max="50" value="1" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
          <label style="font-size:0.8rem;">Volume
            <input name="volume_value" type="number" step="any" min="0" placeholder="100" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
          <label style="font-size:0.8rem;">Volume Unit
            <select name="volume_unit" style="width:100%; min-height:44px; padding:8px; margin-top:3px;">
              <option value="uL">µL</option>
              <option value="mL">mL</option>
              <option value="L">L</option>
              <option value="nL">nL</option>
            </select>
          </label>
        </div>
        <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">
          <label style="font-size:0.8rem;">Concentration (optional)
            <input name="concentration_value" type="number" step="any" min="0" placeholder="e.g. 2.5" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
          </label>
          <label style="font-size:0.8rem;">Concentration Unit
            <select name="concentration_unit" style="width:100%; min-height:44px; padding:8px; margin-top:3px;">
              <option value="mg/mL">mg/mL</option>
              <option value="ng/µL">ng/µL</option>
              <option value="µM">µM</option>
              <option value="mM">mM</option>
              <option value="M">M</option>
              <option value="X">X</option>
              <option value="U/µL">U/µL</option>
            </select>
          </label>
        </div>
        <label style="font-size:0.8rem;">Buffer Composition / Notes
          <input name="composition_summary" placeholder="e.g. 50 mM Tris pH 8.0, 150 mM NaCl" style="width:100%; min-height:44px; padding:8px; margin-top:3px;" />
        </label>
        <label style="font-size:0.8rem;">Sequence (optional DNA/RNA/protein)
          <textarea name="sequence" rows="2" placeholder="ACGT..." style="width:100%; min-height:44px; padding:8px; margin-top:3px; font-family:var(--font-mono);"></textarea>
        </label>
        <div>
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
            <span style="font-size:0.8rem; font-weight:600;">Custom Metadata Fields</span>
            <button type="button" id="btn-add-custom-field-row" class="btn btn-outline btn-sm" style="min-height:44px; min-width:44px;">+ Add Custom Field</button>
          </div>
          <div id="custom-fields-rows" style="display:grid; gap:6px;"></div>
        </div>
        <div id="log-tube-modal-error" style="color:var(--fail, #dc2626); font-size:0.8rem;"></div>
        <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:4px;">
          <button type="button" id="modal-cancel-tube-log" class="btn btn-outline btn-sm" style="min-height:44px; min-width:44px;">Cancel</button>
          <button type="submit" class="btn btn-primary btn-sm" style="min-height:44px; min-width:44px;">Save to Freezer Box</button>
        </div>
      </form>
    `;

    backdrop.appendChild(modal);
    document.body.appendChild(backdrop);

    const close = () => {
      document.removeEventListener('keydown', onModalKey);
      backdrop.remove();
      if (triggerEl && typeof triggerEl.focus === 'function') triggerEl.focus();
    };
    const onModalKey = (ev) => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        close();
        return;
      }
      if (ev.key === 'Tab') {
        const focusables = Array.from(modal.querySelectorAll('button, input, select, textarea, [tabindex]:not([tabindex="-1"])')).filter((el) => !el.disabled);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (ev.shiftKey && document.activeElement === first) {
          ev.preventDefault();
          last.focus();
        } else if (!ev.shiftKey && document.activeElement === last) {
          ev.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener('keydown', onModalKey);
    modal.querySelector('#modal-close-tube-log').addEventListener('click', close);
    modal.querySelector('#modal-cancel-tube-log').addEventListener('click', close);
    const firstInput = modal.querySelector('input[name="sample_name"]');
    if (firstInput) firstInput.focus();

    const cfContainer = modal.querySelector('#custom-fields-rows');
    modal.querySelector('#btn-add-custom-field-row').addEventListener('click', () => {
      const row = document.createElement('div');
      row.className = 'custom-field-pair';
      row.style.cssText = 'display:grid; grid-template-columns:1fr 1fr auto; gap:6px;';
      row.innerHTML = `
        <input type="text" class="cf-key" placeholder="Field key (e.g. target)" style="padding:5px;" />
        <input type="text" class="cf-val" placeholder="Value (e.g. GluK2)" style="padding:5px;" />
        <button type="button" class="btn btn-outline btn-sm cf-del">×</button>
      `;
      row.querySelector('.cf-del').addEventListener('click', () => row.remove());
      cfContainer.appendChild(row);
    });

    modal.querySelector('#form-log-tube').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const form = ev.target;
      const customFields = {};
      for (const pair of cfContainer.querySelectorAll('.custom-field-pair')) {
        const k = pair.querySelector('.cf-key').value.trim();
        const v = pair.querySelector('.cf-val').value.trim();
        if (k) customFields[k] = v;
      }
      const volInput = form.volume_value || form.volume_ul;
      const volRaw = volInput ? volInput.value.trim() : '';
      const parsedVol = volRaw !== '' ? parseFloat(volRaw) : null;
      const concInput = form.concentration_value;
      const concRaw = concInput ? concInput.value.trim() : '';
      const parsedConc = concRaw !== '' ? parseFloat(concRaw) : null;
      const concUnit = form.concentration_unit ? form.concentration_unit.value : 'mg/mL';
      const aliquots = Math.max(1, parseInt(form.aliquots.value || '1', 10) || 1);
      const startSlot = (form.slot.value || 'A1').trim().toUpperCase();
      const basePayload = {
        box_id: this.activeBox.id,
        box_label: this.activeBox.boxLabel || this.activeBox.name,
        sample_name: form.sample_name.value.trim(),
        sample_type: form.sample_type.value.trim() || 'General',
        alt_names: form.alt_names.value ? form.alt_names.value.split(',').map((s) => s.trim()).filter(Boolean) : [],
        cycle_number: form.cycle_number.value.trim() || null,
        volume_value: (parsedVol !== null && Number.isFinite(parsedVol)) ? parsedVol : null,
        volume_unit: form.volume_unit.value,
        concentration_value: (parsedConc !== null && Number.isFinite(parsedConc)) ? parsedConc : null,
        concentration_unit: (parsedConc !== null && Number.isFinite(parsedConc)) ? concUnit : null,
        composition_summary: form.composition_summary.value.trim() || null,
        sequence: form.sequence.value.trim() || null,
        custom_fields: customFields
      };
      try {
        if (this.options.apiClient) {
          if (aliquots > 1 && typeof this.options.apiClient.placeAliquots === 'function') {
            const slots = [];
            const rowCode = startSlot.charCodeAt(0) || 65;
            const colStart = parseInt(startSlot.slice(1) || '1', 10) || 1;
            const gridDims = this._parseDimensions(this.options.boxDimensions);
            const maxCols = gridDims.cols;
            const maxSlots = gridDims.rows * maxCols;
            const startIdx = (rowCode - 65) * maxCols + (colStart - 1);
            if (startIdx < 0 || startIdx >= maxSlots) {
              throw new Error(`Starting coordinate ${startSlot} is outside ${gridDims.key} capacity (${maxSlots} slots).`);
            }
            for (let pos = startIdx; pos < maxSlots && slots.length < aliquots; pos++) {
              const r = String.fromCharCode(65 + Math.floor(pos / maxCols));
              const c = (pos % maxCols) + 1;
              const cand = `${r}${c}`;
              if (!this.activeBox.tubes.has(cand)) {
                slots.push(cand);
              }
            }
            if (slots.length < aliquots) {
              throw new Error(`Insufficient empty wells: requested ${aliquots} aliquots from ${startSlot}, only ${slots.length} empty well(s) remain.`);
            }
            await this.options.apiClient.placeAliquots(Object.assign({ slots }, basePayload));
          } else {
            await this.options.apiClient.placeTube(Object.assign({ slot: startSlot }, basePayload));
          }
          await this.hydrateFromBackend(this.activeBox.id);
        } else {
          const factor = this._volumeUnitFactor(basePayload.volume_unit);
          const localVolUl = (basePayload.volume_value !== null) ? basePayload.volume_value * factor : 0;
          this.activeBox.tubes.set(startSlot, Object.assign({
            tubeId: startSlot,
            boxPosition: startSlot,
            sampleName: basePayload.sample_name,
            sampleType: basePayload.sample_type,
            volumeUl: localVolUl,
            volumeUnit: basePayload.volume_unit === 'nL' ? 'uL' : (basePayload.volume_unit || 'uL'),
            concentration: basePayload.concentration_value || 0,
            concentrationUnits: basePayload.concentration_unit || 'mg/mL'
          }, basePayload));
          this.render();
        }
        close();
      } catch (err) {
        modal.querySelector('#log-tube-modal-error').textContent = (err && err.message) ? err.message : 'Failed to save tube';
      }
    });
  }

  /**
   * Handles user click on a tube well slot.
   * @role Slot Click Dispatcher
   * @private
   * @param {string} coord - Well coordinate (e.g., 'C4')
   * @returns {void}
   */
  _vesselAssetForTube(tubeType = '') {
    const low = String(tubeType || '').toLowerCase();
    if (low.includes('amicon') || low.includes('concentrator')) return 'amicon_spin_concentrator.svg';
    if (low.includes('fplc') || low.includes('sec') || low.includes('column')) return 'fplc_sec_column.svg';
    if (low.includes('spr') || low.includes('sensor chip')) return 'spr_sensor_chip.svg';
    if (low.includes('carboy')) return 'vessel_carboy_half_50.svg';
    if (low.includes('amber')) return 'vessel_amber_bottle_half_50.svg';
    if (low.includes('cuvette') || low.includes('quartz')) return 'vessel_glass_cuvette_half_50.svg';
    if (low.includes('nmr')) return 'vessel_nmr_tube_half_50.svg';
    if (low.includes('scintillation') || low.includes('hplc')) return 'vessel_scintillation_vial_half_50.svg';
    if (low.includes('t25') || low.includes('t75') || low.includes('t175') || low.includes('culture flask')) return 'vessel_culture_flask_t75_half_50.svg';
    if (low.includes('erlenmeyer') || low.includes('baffled') || low.includes('shake flask')) return 'vessel_erlenmeyer_shaker_half_50.svg';
    if (low.includes('0.2') && low.includes('pcr')) return 'vessel_02ml_pcr_half_50.svg';
    if (low.includes('0.5') && low.includes('micro')) return 'vessel_05ml_microfuge_half_50.svg';
    if (low.includes('50') && low.includes('conical')) return 'vessel_50ml_conical_half_50.svg';
    if (low.includes('15') && low.includes('conical')) return 'vessel_15ml_conical_half_50.svg';
    if (low.includes('2.0') || low.includes('cryovial')) return 'vessel_20ml_cryovial_half_50.svg';
    return 'vessel_15ml_microfuge_half_50.svg';
  }

  _handleSlotClick(coord) {
    const tube = this.activeBox.tubes.get(coord);
    if (!tube) {
      if (this.drawer) {
        this.drawer.classList.remove('open');
      }
      const cellEl = this.container ? this.container.querySelector(`.grid-cell-slot[data-coord="${coord}"]`) : null;
      this._openLogTubeModal(cellEl, coord);
      return;
    }

    if (typeof this.options.onTubeSelected === 'function') {
      this.options.onTubeSelected(tube);
    }

    if (this.drawer) {
      this.displayTubeLineage(tube);
      if (this.options.apiClient && tube.tubeId) {
        Promise.resolve(this.options.apiClient.getTubeLineage(tube.tubeId))
          .then((resp) => {
            if (resp && typeof resp === 'object') {
              const lin = (resp.lineage && typeof resp.lineage === 'object') ? resp.lineage : resp;
              tube.lineage = Object.assign({}, tube.lineage || {}, lin);
              this.displayTubeLineage(tube);
            }
          })
          .catch(() => {});
      }
    }
  }

  _escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str).replace(/[&<>"']/g, (m) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;'
    }[m]));
  }

  _volumeUnitFactor(unit) {
    const u = String(unit || 'uL').trim().toLowerCase().replace('µ', 'u');
    if (u === 'l') return 1000000;
    if (u === 'ml') return 1000;
    if (u === 'nl') return 0.001;
    return 1;
  }

  _volumeUlToUnit(volumeUl, unit) {
    const v = Number(volumeUl);
    if (!Number.isFinite(v)) return 0;
    const scaled = v / this._volumeUnitFactor(unit);
    return Number(scaled.toFixed(6));
  }

  formatTubeVolume(volumeUl, displayUnit) {
    const unit = displayUnit || 'µL';
    const converted = this._volumeUlToUnit(volumeUl, unit);
    const label = unit === 'uL' ? 'µL' : unit;
    return `${converted} ${label}`;
  }

  /**
   * Displays full provenance lineage in the slide-out drawer.
   * @role Lineage Drawer Visualizer
   * @param {LimsTube} tube - Target tube record
   * @returns {void}
   */
  displayTubeLineage(tube) {
    if (!this.drawer) return;

    const drawerBody = this.drawer.querySelector('.drawer-body');
    const drawerTitle = this.drawer.querySelector('.drawer-title');

    if (drawerTitle) {
      drawerTitle.textContent = `${tube.boxPosition} • ${tube.sampleName}`;
    }

    if (drawerBody) {
      const sampleTypeEsc = this._escapeHtml((tube.sampleType || 'sample').toUpperCase());
      const tubeIdEsc = this._escapeHtml(tube.tubeId);
      const sampleNameEsc = this._escapeHtml(tube.sampleName);
      const locationPathEsc = this._escapeHtml(this.activeBox.locationPath);
      const boxPosEsc = this._escapeHtml(tube.boxPosition);
      const concEsc = this._escapeHtml(tube.concentration);
      const unitsEsc = this._escapeHtml(tube.concentrationUnits);
      const volFormattedEsc = this._escapeHtml(this.formatTubeVolume(tube.volumeUl, tube.volumeUnit || 'µL'));
      const ftEsc = this._escapeHtml(tube.freezeThawCycles);
      const maxFtEsc = this._escapeHtml(tube.maxFreezeThaw);
      const tempEsc = this._escapeHtml(tube.storageTemp);
      const altNamesEsc = (tube.altNames && tube.altNames.length)
        ? `<div style="font-size:0.8rem; color:var(--text-muted); margin-top:2px;">Aliases: ${this._escapeHtml(tube.altNames.join(', '))}</div>`
        : '';
      const cycleBadgeEsc = tube.cycleNumber
        ? `<span class="badge" style="margin-left:6px; font-size:0.75rem;">${this._escapeHtml(tube.cycleNumber)}</span>`
        : '';
      const compHtml = tube.compositionSummary
        ? `<div style="font-size:0.8rem; color:var(--text-secondary); margin-bottom:8px;"><strong>Composition:</strong> ${this._escapeHtml(tube.compositionSummary)}</div>`
        : '';
      const bufferMathHtml = (tube.workingVolume1xMl != null || tube.loadingBufferAddPer10ulUl != null)
        ? `<div style="font-size:0.8rem; color:var(--text-secondary); margin-bottom:8px;">${tube.workingVolume1xMl != null ? `1X Working Vol: <strong>${this._escapeHtml(tube.workingVolume1xMl)} mL</strong> ` : ''}${tube.loadingBufferAddPer10ulUl != null ? `• Add <strong>${this._escapeHtml(tube.loadingBufferAddPer10ulUl)} µL</strong> per 10 µL sample` : ''}</div>`
        : '';
      const cfEntries = Object.entries(tube.customFields || {});
      const customFieldsHtml = cfEntries.length
        ? '<div style="font-size:0.8rem; margin-bottom:10px;"><strong>Custom Fields:</strong> '
          + cfEntries.map(([k, v]) => `${this._escapeHtml(k)}=${this._escapeHtml(v)}`).join(' • ')
          + '</div>'
        : '';

      drawerBody.innerHTML = `
        <div style="margin-bottom: 16px;">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
            <span><span class="badge badge-info" style="font-size:0.8rem;">${sampleTypeEsc}</span>${cycleBadgeEsc}</span>
            <span style="font-family:var(--font-mono); font-size:0.8rem; color:var(--text-muted);">${tubeIdEsc}</span>
          </div>
          <div style="font-size:1.15rem; font-weight:700; color:var(--text-primary); margin-bottom:4px;">
            ${sampleNameEsc}
          </div>
          ${altNamesEsc}
          <div style="font-size:0.85rem; color:var(--text-muted);">${locationPathEsc} • Well <strong>${boxPosEsc}</strong></div>
        </div>
        ${compHtml}
        ${bufferMathHtml}
        ${customFieldsHtml}

        <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-bottom:20px;">
          <div style="background:var(--bg-app); padding:10px; border-radius:6px; border:1px solid var(--border);">
            <div style="font-size:0.7rem; color:var(--text-muted); text-transform:uppercase;">Concentration</div>
            <div style="font-size:1.1rem; font-weight:700; font-family:var(--font-mono); color:var(--accent);">
              ${concEsc} ${unitsEsc}
            </div>
          </div>
          <div style="background:var(--bg-app); padding:10px; border-radius:6px; border:1px solid var(--border);">
            <div style="font-size:0.7rem; color:var(--text-muted); text-transform:uppercase;">Remaining Volume</div>
            <div style="font-size:1.1rem; font-weight:700; font-family:var(--font-mono); color:var(--text-primary);">
              ${volFormattedEsc}
            </div>
          </div>
          <div style="background:var(--bg-app); padding:10px; border-radius:6px; border:1px solid var(--border);">
            <div style="font-size:0.7rem; color:var(--text-muted); text-transform:uppercase;">Freeze-Thaw Cycles</div>
            <div style="font-size:1.1rem; font-weight:700; font-family:var(--font-mono); color:${tube.freezeThawCycles >= tube.maxFreezeThaw ? 'var(--fail)' : 'var(--pass)'};">
              ${ftEsc} / ${maxFtEsc} max
            </div>
          </div>
          <div style="background:var(--bg-app); padding:10px; border-radius:6px; border:1px solid var(--border);">
            <div style="font-size:0.7rem; color:var(--text-muted); text-transform:uppercase;">Storage Condition</div>
            <div style="font-size:1.1rem; font-weight:700; font-family:var(--font-mono); color:var(--text-primary);">
              ${tempEsc}
            </div>
          </div>
        </div>

        <h4 style="font-size:0.9rem; font-weight:700; margin-bottom:12px; color:var(--text-primary); border-bottom:1px solid var(--border); padding-bottom:6px;">
          Experimental Lineage & QC Provenance
        </h4>

        <div style="position:relative; margin-bottom:20px;">
          ${this._renderLineageChain(tube.lineage)}
        </div>

        <div class="viz-quick-pipette-strip">
          <div style="font-size:0.75rem; font-weight:700; color:var(--text-muted); margin-bottom:6px; text-transform:uppercase;">
            Gloved-Hand Quick-Pipette
          </div>
          <div class="viz-qp-buttons">
            <button type="button" class="btn btn-outline viz-qp-btn" data-qp-vol="1">-1 µL</button>
            <button type="button" class="btn btn-outline viz-qp-btn" data-qp-vol="2">-2 µL</button>
            <button type="button" class="btn btn-outline viz-qp-btn" data-qp-vol="5">-5 µL</button>
            <button type="button" class="btn btn-outline viz-qp-btn" data-qp-vol="10">-10 µL</button>
            <button type="button" class="btn btn-outline viz-qp-btn" data-qp-vol="50">-50 µL</button>
          </div>
          <div style="display:flex; gap:6px; align-items:center; margin-top:6px;">
            <input type="number" id="qp-custom-vol" min="0.1" step="0.5" placeholder="Custom µL" class="input input-sm" style="flex:1; min-height:44px;"/>
            <button type="button" id="btn-qp-custom" class="btn btn-primary viz-qp-btn">Deduct</button>
          </div>
          <label style="display:flex; align-items:center; gap:6px; font-size:0.8rem; margin-top:6px;">
            <input type="checkbox" id="qp-inc-ft" ${(String(tube.storageTemp || '-80C').includes('-80') || String(tube.storageTemp || '').includes('-20')) ? 'checked' : ''} />
            <span>+1 Freeze-Thaw cycle</span>
          </label>
          <div id="qp-undo-slot" style="margin-top:8px;"></div>
        </div>

        <div style="display:flex; gap:8px; align-items:center; margin-top:14px; flex-wrap:wrap;">
          <input type="number" id="drawer-withdraw-vol" min="0.1" step="any" value="10" class="input input-sm" style="width:92px; min-height:44px;" aria-label="Withdraw volume in uL" />
          <button id="btn-decrement-volume" class="btn btn-outline btn-sm" style="flex:1; min-height:44px; min-width:44px;">
            Withdraw µL
          </button>
          <button id="btn-deplete-remaining" class="btn btn-outline btn-sm" style="min-height:44px; min-width:44px;">
            Deplete Remaining
          </button>
        </div>
        <div style="display:flex; gap:10px; margin-top:10px;">
          <button id="btn-increment-ft" class="btn btn-outline btn-sm" style="flex:1; min-height:44px; min-width:44px;">
            Log Freeze-Thaw
          </button>
          <button id="btn-drawer-undo" class="btn btn-outline btn-sm" style="flex:1; min-height:44px; min-width:44px;">
            Undo Last Action
          </button>
        </div>
      `;

      const runQuickPipette = async (vol) => {
        if (!Number.isFinite(vol) || vol <= 0) return;
        const incFtEl = drawerBody.querySelector('#qp-inc-ft');
        const incFt = incFtEl ? Boolean(incFtEl.checked) : true;
        let undoToken = null;
        let queuedOffline = false;
        if (this.options.apiClient && typeof this.options.apiClient.quickPipette === 'function' && tube.tubeId) {
          const res = await this.options.apiClient.quickPipette(tube.tubeId, {
            volume_ul: vol,
            increment_freeze_thaw: incFt
          });
          if (res && res.queued_offline) {
            queuedOffline = true;
            tube.pendingSync = true;
          } else if (res && res.tube) {
            tube.pendingSync = false;
            tube.volumeUl = res.tube.volume_ul ?? Math.max(0, (tube.volumeUl || 0) - vol);
            tube.freezeThawCycles = res.tube.freeze_thaw_cycles ?? (incFt ? tube.freezeThawCycles + 1 : tube.freezeThawCycles);
            undoToken = res.undo_token || null;
            this._lastUndoToken = undoToken;
          }
        } else {
          tube.volumeUl = Math.max(0, (tube.volumeUl || 0) - vol);
          if (incFt) tube.freezeThawCycles += 1;
        }
        this.render();
        this.displayTubeLineage(tube);
        if (queuedOffline && this.drawer) {
          const slot = this.drawer.querySelector('#qp-undo-slot');
          if (slot) slot.innerHTML = `<div class="viz-undo-toast">Offline: Pending Sync (-${vol} µL)</div>`;
          return;
        }
        if (undoToken && this.drawer) {
          const slot = this.drawer.querySelector('#qp-undo-slot');
          if (slot) {
            slot.innerHTML = `<div class="viz-undo-toast">Deducted ${vol} µL · <button type="button" id="btn-qp-undo" class="btn btn-outline btn-sm" style="min-height:44px; min-width:44px;">Undo</button></div>`;
            const undoBtn = slot.querySelector('#btn-qp-undo');
            if (undoBtn) {
              undoBtn.addEventListener('click', async () => {
                if (this.options.apiClient && typeof this.options.apiClient.undoPipette === 'function') {
                  try {
                    const uRes = await this.options.apiClient.undoPipette(tube.tubeId, { undo_token: undoToken });
                    if (uRes && uRes.tube) {
                      tube.volumeUl = uRes.tube.volume_ul;
                      tube.freezeThawCycles = uRes.tube.freeze_thaw_cycles;
                    }
                  } catch (_e) {}
                }
                this.render();
                this.displayTubeLineage(tube);
              });
            }
            setTimeout(() => { if (slot) slot.innerHTML = ''; }, 10000);
          }
        }
      };

      drawerBody.querySelectorAll('[data-qp-vol]').forEach((btn) => {
        btn.addEventListener('click', () => runQuickPipette(parseFloat(btn.getAttribute('data-qp-vol'))));
      });
      const customBtn = drawerBody.querySelector('#btn-qp-custom');
      const customInput = drawerBody.querySelector('#qp-custom-vol');
      if (customBtn && customInput) {
        customBtn.addEventListener('click', () => runQuickPipette(parseFloat(customInput.value)));
      }

      const consumeExactVolume = async (reqVol) => {
        if (!Number.isFinite(reqVol) || reqVol <= 0) return;
        const incFtEl = drawerBody.querySelector('#qp-inc-ft');
        const incFt = incFtEl ? Boolean(incFtEl.checked) : true;
        if (this.options.apiClient && typeof this.options.apiClient.consumeTube === 'function' && tube.tubeId) {
          try {
            const res = await this.options.apiClient.consumeTube(tube.tubeId, {
              volume_ul: reqVol,
              increment_freeze_thaw: incFt
            });
            if (res && res.queued_offline) {
              tube.pendingSync = true;
              this.render();
              this.displayTubeLineage(tube);
              const slot = drawerBody.querySelector('#qp-undo-slot');
              if (slot) slot.innerHTML = `<div class="viz-undo-toast">Pending Sync (-${reqVol} µL queued)</div>`;
              return;
            }
            if (res && res.tube) {
              tube.pendingSync = false;
              tube.volumeUl = res.tube.volume_ul ?? Math.max(0, (tube.volumeUl || 0) - reqVol);
              tube.freezeThawCycles = res.tube.freeze_thaw_cycles ?? (incFt ? tube.freezeThawCycles + 1 : tube.freezeThawCycles);
            }
            this.render();
            this.displayTubeLineage(tube);
          } catch (err) {
            const slot = drawerBody.querySelector('#qp-undo-slot');
            if (slot) slot.innerHTML = `<div class="viz-undo-toast" style="color:var(--fail,#dc2626);">${this._escapeHtml((err && err.message) || 'Withdraw failed')}</div>`;
          }
          return;
        }
        tube.volumeUl = Math.max(0, (tube.volumeUl || 0) - reqVol);
        if (incFt) tube.freezeThawCycles += 1;
        this.render();
        this.displayTubeLineage(tube);
      };

      // Bind configurable withdrawal + deplete remaining + undo inside drawer
      const btnDecVol = drawerBody.querySelector('#btn-decrement-volume');
      const withdrawInput = drawerBody.querySelector('#drawer-withdraw-vol');
      if (btnDecVol) {
        btnDecVol.addEventListener('click', () => {
          const val = withdrawInput ? parseFloat(withdrawInput.value) : 10;
          consumeExactVolume(val);
        });
      }
      const btnDeplete = drawerBody.querySelector('#btn-deplete-remaining');
      if (btnDeplete) {
        btnDeplete.addEventListener('click', () => {
          const rem = Number(tube.volumeUl || 0);
          if (rem > 0) consumeExactVolume(rem);
        });
      }
      const btnDrawerUndo = drawerBody.querySelector('#btn-drawer-undo');
      if (btnDrawerUndo) {
        btnDrawerUndo.addEventListener('click', async () => {
          if (this.options.apiClient && typeof this.options.apiClient.undoLastMutation === 'function' && tube.tubeId) {
            try {
              const uRes = await this.options.apiClient.undoLastMutation({ tube_id: tube.tubeId });
              await this.hydrateFromBackend(this.activeBox.id);
              const refreshed = (uRes && uRes.tube && uRes.tube.slot)
                ? this.activeBox.tubes.get(uRes.tube.slot)
                : this.activeBox.tubes.get(tube.boxPosition);
              if (refreshed) this.displayTubeLineage(refreshed);
            } catch (_e) {}
          }
        });
      }

      const btnIncFT = drawerBody.querySelector('#btn-increment-ft');
      if (btnIncFT) {
        btnIncFT.addEventListener('click', async () => {
          const prevFt = tube.freezeThawCycles || 0;
          const nextFt = prevFt + 1;
          if (this.options.apiClient && typeof this.options.apiClient.updateTube === 'function' && tube.tubeId) {
            try {
              const res = await this.options.apiClient.updateTube(tube.tubeId, { freeze_thaw_cycles: nextFt });
              if (res && res.tube && res.tube.freeze_thaw_cycles !== undefined) {
                tube.freezeThawCycles = res.tube.freeze_thaw_cycles;
              } else {
                tube.freezeThawCycles = nextFt;
              }
            } catch (err) {
              tube.freezeThawCycles = prevFt;
              console.warn('[FreezerGrid] Failed to persist freeze-thaw increment:', err);
              return;
            }
          } else {
            tube.freezeThawCycles = nextFt;
          }
          this.render();
          this.displayTubeLineage(tube);
        });
      }
    }

    this.drawer.classList.add('open');
  }

  /**
   * Generates HTML chain items for experimental lineage.
   * @role Lineage DOM Formatter
   * @private
   * @param {Object} lineage - Lineage provenance dictionary
   * @returns {string} HTML string of lineage steps
   */
  _renderLineageChain(lineage) {
    if (!lineage) return '<p style="color:var(--text-muted); font-size:0.8rem;">No lineage metadata available.</p>';
    const lin = (lineage.lineage && typeof lineage.lineage === 'object') ? lineage.lineage : lineage;
    const t = (lin.tube && typeof lin.tube === 'object') ? lin.tube : {};
    const campaignDesc = (lin.campaign && (lin.campaign.name || lin.campaign.campaign_id))
      || lin.campaign_id || lin.campaignName || lin.campaignId;
    const dailyDesc = (lin.daily_entry && (lin.daily_entry.title || lin.daily_entry.entry_id))
      || lin.daily_entry_id || lin.dailyEntry;
    const constructDesc = (lin.construct && (lin.construct.name || lin.construct.construct_id))
      || lin.construct_id || lin.constructId;
    const poolDesc = (lin.fraction_pool && (lin.fraction_pool.name || lin.fraction_pool.pool_id))
      || lin.pool_id || lin.fplcPoolId;
    const nanodropDesc = lin.nanodrop_id || lin.nanoDropId;
    const gelDesc = lin.gel_lane_id || lin.gelLaneId;
    const bufferDesc = lin.buffer || t.composition_summary || t.buffer_or_solvent;
    const parentDesc = lin.parent_tube_id || t.parent_tube_id || lin.parentTubeId;
    const genVal = lin.generation ?? t.generation;
    const genDesc = (genVal !== undefined && genVal !== null && genVal !== '') ? `Gen ${genVal}` : null;
    const ancestorsDesc = Array.isArray(lin.ancestors) && lin.ancestors.length ? lin.ancestors.join(' -> ') : null;
    const childrenDesc = Array.isArray(lin.child_tubes) && lin.child_tubes.length ? `${lin.child_tubes.length} child aliquot(s)` : null;

    const steps = [
      { title: 'Originating Campaign', desc: campaignDesc },
      { title: 'Notebook Daily Entry', desc: dailyDesc },
      { title: 'Expression Construct', desc: constructDesc },
      { title: 'FPLC Fraction Pool', desc: poolDesc },
      { title: 'QC UV-Vis NanoDrop', desc: nanodropDesc },
      { title: 'SDS-PAGE Gel Verification', desc: gelDesc },
      { title: 'Parent / Generation', desc: [parentDesc, genDesc, ancestorsDesc, childrenDesc].filter(Boolean).join(' • ') },
      { title: 'Formulation Buffer', desc: bufferDesc }
    ].filter((s) => s.desc);

    if (!steps.length) {
      return '<p style="color:var(--text-muted); font-size:0.8rem;">No lineage metadata available.</p>';
    }

    return steps.map((s) => `
      <div class="lineage-chain-item">
        <div class="lineage-dot"></div>
        <div style="font-size:0.8rem; font-weight:700; color:var(--text-primary);">${this._escapeHtml(s.title)}</div>
        <div style="font-size:0.8rem; color:var(--text-secondary);">${this._escapeHtml(s.desc)}</div>
      </div>
    `).join('');
  }

  /**
   * Sets active box dimensions (9x9 or 10x10).
   * @role Box Topology Switcher
   * @param {string} dimensions - '9x9' or '10x10'
   * @returns {void}
   */
  setDimensions(dimensions) {
    const parsed = this._parseDimensions(dimensions);
    this.options.boxDimensions = parsed.key;
    this.activeBox.dimensions = parsed.key;
    this.render();
  }

  /**
   * Inserts or updates a tube in a specified well position.
   * @role Tube Storage Controller
   * @param {string} coord - Well coordinate (e.g. 'C5')
   * @param {LimsTube} tubeData - Tube metadata
   * @returns {void}
   */
  storeTube(coord, tubeData) {
    this.activeBox.tubes.set(coord, tubeData);
    this.render();
    if (this.options.apiClient) {
      const unit = tubeData.volumeUnit || 'uL';
      const volValue = this._volumeUlToUnit(tubeData.volumeUl ?? 0, unit);
      Promise.resolve(
        this.options.apiClient.placeTube({
          box_id: this.activeBox.id,
          slot: coord,
          tube_id: tubeData.tubeId,
          sample_name: tubeData.sampleName,
          sample_type: tubeData.sampleType,
          concentration_value: tubeData.concentration,
          concentration_unit: tubeData.concentrationUnits,
          volume_value: volValue,
          volume_unit: unit,
          lineage: tubeData.lineage || {}
        })
      ).catch((err) => {
        console.warn('[FreezerGrid] Failed to persist tube placement:', err);
      });
    }
  }

  async moveTube(tubeId, targetBoxId, targetCoord) {
    if (this.options.apiClient) {
      await this.options.apiClient.moveTube(tubeId, {
        target_box_id: targetBoxId,
        target_slot: targetCoord
      });
    }
    let oldCoord = null;
    let movedTube = null;
    for (const [coord, t] of this.activeBox.tubes.entries()) {
      if (t && t.tubeId === tubeId) {
        oldCoord = coord;
        movedTube = t;
        break;
      }
    }
    if (oldCoord !== null) {
      this.activeBox.tubes.delete(oldCoord);
    }
    if (movedTube && (!targetBoxId || targetBoxId === this.activeBox.id)) {
      const updatedTube = Object.assign({}, movedTube, { boxPosition: targetCoord });
      this.activeBox.tubes.set(targetCoord, updatedTube);
    }
    this.render();
  }
}
