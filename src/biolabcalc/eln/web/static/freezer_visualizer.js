/**
 * @file freezer_visualizer.js
 * @description Cold-Chain Spatial Navigator (Tier 1 Facility Floor & Tier 2 Shelf/Rack Elevation).
 * @architecture Consumes `/api/v1/inventory/visual-summary` and `/api/v1/inventory/units/{unitId}/layout`
 *               with SQLite persistence. Zero hardcoded mock defaults unless `loadDemo: true`.
 */

export class FreezerVisualizer {
  /**
   * @param {string|HTMLElement} containerElement
   * @param {Object} [options]
   * @param {Object} [options.apiClient]
   * @param {Object} [options.freezerGrid]
   * @param {Function} [options.onBoxSelected]
   * @param {boolean} [options.loadDemo=false]
   */
  constructor(containerElement, options = {}) {
    this.container = typeof containerElement === 'string'
      ? document.getElementById(containerElement)
      : containerElement;
    if (!this.container) {
      throw new Error(`[FreezerVisualizer] Container element not found: ${containerElement}`);
    }
    this.options = Object.assign({
      apiClient: null,
      freezerGrid: null,
      onBoxSelected: null,
      loadDemo: false,
    }, options || {});

    this.summary = null;
    this.activeUnitLayout = null;
    this.activeUnitId = null;
    this.activeRackName = null;
    this.activeBoxLabel = null;
    this.searchQuery = '';
    this._searchTimer = null;

    if (this.options.loadDemo) {
      this.loadDemoData();
    } else {
      this.render();
    }
  }

  _escapeHtml(val) {
    if (val === null || val === undefined) return '';
    return String(val).replace(/[&<>"']/g, (m) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[m]));
  }

  loadDemoData() {
    this.summary = {
      query: '',
      total_units: 2,
      total_tubes: 12,
      matching_tube_ids: [],
      units: [
        {
          unit_id: 'UNIT-ULT-80',
          name: '-80°C Cryo-Vault Alpha',
          unit_type: '-80C',
          unit_asset: 'unit_minus80_ult_upright.svg',
          accent_hex: '#0284C7',
          rack_count: 1,
          box_count: 1,
          occupied_slots: 11,
          total_slots: 81,
          occupancy_pct: 13.6,
          low_vol_count: 1,
          expired_count: 0,
          alumni_count: 0,
          matching_tube_ids: [],
          racks: [
            {
              rack_id: 'RACK-02',
              name: 'Rack R-02',
              shelf_level: 1,
              boxes: [
                {
                  box_id: 'BOX-B-07',
                  box_label: 'Box B-07 (T7 RNAP 2026)',
                  box_type: '9x9',
                  color_tag: 'blue',
                  occupied_slots: 11,
                  total_slots: 81,
                  low_vol_count: 1,
                  matching_tube_ids: [],
                },
              ],
            },
          ],
        },
        {
          unit_id: 'UNIT-FRIDGE-4C',
          name: '4°C Cold Room Buffer Fridge',
          unit_type: '4C',
          unit_asset: 'unit_4c_glass_fridge.svg',
          accent_hex: '#059669',
          rack_count: 1,
          box_count: 1,
          occupied_slots: 3,
          total_slots: 12,
          occupancy_pct: 25.0,
          low_vol_count: 0,
          expired_count: 0,
          alumni_count: 0,
          matching_tube_ids: [],
          racks: [],
        },
      ],
    };
    this.render();
  }

  async hydrateFromBackend(query = null) {
    if (!this.options.apiClient || typeof this.options.apiClient.getVisualSummary !== 'function') {
      return null;
    }
    if (query !== null) {
      this.searchQuery = String(query);
    }
    const payload = await this.options.apiClient.getVisualSummary(
      this.searchQuery ? { q: this.searchQuery } : {}
    );
    this.summary = (payload && payload.summary) ? payload.summary : payload;
    this.render();
    return this.summary;
  }

  async openUnit(unitId) {
    this.activeUnitId = unitId;
    this.activeRackName = null;
    this.activeBoxLabel = null;
    if (this.options.apiClient && typeof this.options.apiClient.getUnitLayout === 'function') {
      const payload = await this.options.apiClient.getUnitLayout(unitId);
      this.activeUnitLayout = (payload && payload.layout) ? payload.layout : payload;
    } else if (this.summary && Array.isArray(this.summary.units)) {
      const found = this.summary.units.find((u) => u.unit_id === unitId);
      if (found) {
        this.activeUnitLayout = {
          unit: { unit_id: found.unit_id, name: found.name, unit_type: found.unit_type },
          unit_type: found.unit_type,
          unit_asset: found.unit_asset,
          accent_hex: found.accent_hex,
          racks: found.racks || [],
        };
      }
    }
    this.render();
    return this.activeUnitLayout;
  }

  selectBox(box) {
    this.activeBoxLabel = box.box_label || box.name || box.box_id;
    this.render();
    if (typeof this.options.onBoxSelected === 'function') {
      this.options.onBoxSelected(box.box_id, box);
    } else if (this.options.freezerGrid && typeof this.options.freezerGrid.hydrateFromBackend === 'function') {
      this.options.freezerGrid.hydrateFromBackend(box.box_id).catch(() => {});
    }
  }

  _bottleAssetForTube(tubeType = '') {
    const low = String(tubeType || '').toLowerCase();
    if (low.includes('carboy')) return 'vessel_carboy_half_50.svg';
    if (low.includes('amber')) return 'vessel_amber_bottle_half_50.svg';
    if (low.includes('cuvette') || low.includes('quartz')) return 'vessel_glass_cuvette_half_50.svg';
    if (low.includes('nmr')) return 'vessel_nmr_tube_half_50.svg';
    if (low.includes('scintillation') || low.includes('hplc')) return 'vessel_scintillation_vial_half_50.svg';
    if (low.includes('t25') || low.includes('t75') || low.includes('t175') || low.includes('culture flask')) {
      return 'vessel_culture_flask_t75_half_50.svg';
    }
    if (low.includes('erlenmeyer') || low.includes('baffled') || low.includes('shake flask')) {
      return 'vessel_erlenmeyer_shaker_half_50.svg';
    }
    if (low.includes('amicon') || low.includes('concentrator') || low.includes('spin filter')) return 'amicon_spin_concentrator.svg';
    if (low.includes('fplc') || low.includes('sec') || low.includes('column')) return 'fplc_sec_column.svg';
    if (low.includes('spr') || low.includes('sensor chip')) return 'spr_sensor_chip.svg';
    if (low.includes('0.2') && low.includes('pcr')) return 'vessel_02ml_pcr_half_50.svg';
    if (low.includes('0.5') && low.includes('micro')) return 'vessel_05ml_microfuge_half_50.svg';
    if (low.includes('1.5') && low.includes('micro')) return 'vessel_15ml_microfuge_half_50.svg';
    if (low.includes('2.0') || low.includes('cryovial')) return 'vessel_20ml_cryovial_half_50.svg';
    if (low.includes('50') && low.includes('conical')) return 'vessel_50ml_conical_half_50.svg';
    if (low.includes('15') && low.includes('conical')) return 'vessel_15ml_conical_half_50.svg';
    if (low.includes('100 ml') || low.includes('250 ml')) return 'vessel_100ml_bottle_half_50.svg';
    if (low.includes('500 ml') || low.includes('1 l') || low.includes('2 l')) return 'vessel_1l_bottle_half_50.svg';
    return 'vessel_1l_bottle_half_50.svg';
  }

  _handleSearchInput(val) {
    this.searchQuery = val || '';
    if (this._searchTimer) clearTimeout(this._searchTimer);
    this._searchTimer = setTimeout(() => {
      if (this.options.apiClient && typeof this.options.apiClient.getVisualSummary === 'function') {
        this.hydrateFromBackend(this.searchQuery).catch(() => {});
      }
    }, 180);
  }

  _ensureShell() {
    if (!this.container) return;
    let stageEl = this.container.querySelector('#visualizer-content');
    let searchEl = this.container.querySelector('#viz-global-search-input');
    if (stageEl && searchEl) return;

    this.container.innerHTML = `
      <div class="viz-nav-header no-print">
        <nav class="viz-breadcrumbs" aria-label="Cold-Chain Spatial Breadcrumbs"></nav>
        <div class="viz-search-wrap">
          <input id="viz-global-search-input" type="search" class="viz-search-input"
            placeholder="Find across all freezers, shelves, boxes..."
            value="${this._escapeHtml(this.searchQuery)}"
            aria-label="Global Cold-Chain Visual Search" />
          <span id="viz-match-pill-slot"></span>
        </div>
      </div>
      <div id="visualizer-content" class="viz-stage"></div>
    `;

    searchEl = this.container.querySelector('#viz-global-search-input');
    if (searchEl) {
      searchEl.addEventListener('input', (ev) => this._handleSearchInput(ev.target.value));
    }
  }

  _bindStageAndCrumbEvents() {
    if (!this.container) return;
    this.container.querySelectorAll('[data-crumb="root"]').forEach((el) => {
      el.addEventListener('click', () => {
        this.activeUnitId = null;
        this.activeUnitLayout = null;
        this.activeRackName = null;
        this.activeBoxLabel = null;
        this.render();
      });
    });

    this.container.querySelectorAll('[data-crumb="unit"]').forEach((el) => {
      el.addEventListener('click', () => {
        this.activeRackName = null;
        this.activeBoxLabel = null;
        this.render();
      });
    });

    const stageEl = this.container.querySelector('#visualizer-content') || this.container;
    stageEl.querySelectorAll('[data-open-unit-id]').forEach((card) => {
      card.addEventListener('click', () => {
        const uid = card.getAttribute('data-open-unit-id');
        if (uid) this.openUnit(uid).catch(() => {});
      });
    });

    stageEl.querySelectorAll('[data-select-box-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const bid = btn.getAttribute('data-select-box-id');
        const blabel = btn.getAttribute('data-select-box-label') || bid;
        const btype = btn.getAttribute('data-select-box-type') || '9x9';
        this.activeRackName = btn.getAttribute('data-rack-name') || this.activeRackName;
        this.selectBox({ box_id: bid, box_label: blabel, box_type: btype });
      });
    });
  }

  render() {
    if (!this.container) return;
    this._ensureShell();
    const summary = this.summary;
    const units = (summary && Array.isArray(summary.units)) ? summary.units : [];
    const activeLayout = this.activeUnitLayout;
    const activeUnitName = activeLayout && activeLayout.unit ? activeLayout.unit.name : null;

    const breadcrumbs = [
      `<button type="button" class="viz-crumb-btn" data-crumb="root">All Rooms</button>`,
    ];
    if (activeUnitName) {
      breadcrumbs.push(`<span aria-hidden="true">›</span>`);
      breadcrumbs.push(`<button type="button" class="viz-crumb-btn" data-crumb="unit">${this._escapeHtml(activeUnitName)}</button>`);
    }
    if (this.activeRackName) {
      breadcrumbs.push(`<span aria-hidden="true">›</span>`);
      breadcrumbs.push(`<span class="viz-crumb-current">${this._escapeHtml(this.activeRackName)}</span>`);
    }
    if (this.activeBoxLabel) {
      breadcrumbs.push(`<span aria-hidden="true">›</span>`);
      breadcrumbs.push(`<span class="viz-crumb-current">${this._escapeHtml(this.activeBoxLabel)}</span>`);
    }

    const totalMatches = (summary && Array.isArray(summary.matching_tube_ids))
      ? summary.matching_tube_ids.length
      : 0;

    const crumbsEl = this.container.querySelector('.viz-breadcrumbs');
    if (crumbsEl) crumbsEl.innerHTML = breadcrumbs.join('');

    const matchSlotEl = this.container.querySelector('#viz-match-pill-slot');
    if (matchSlotEl) {
      matchSlotEl.innerHTML = this.searchQuery
        ? `<span class="viz-match-pill">${totalMatches} match${totalMatches === 1 ? '' : 'es'}</span>`
        : '';
    }

    const bodyHtml = (activeLayout && this.activeUnitId)
      ? this._renderElevationView(activeLayout)
      : this._renderFacilityView(units);

    const stageEl = this.container.querySelector('#visualizer-content');
    if (stageEl) {
      stageEl.innerHTML = bodyHtml;
    }

    this._bindStageAndCrumbEvents();
  }

  _renderFacilityView(units) {
    if (!units.length) {
      return '<p class="viz-empty-note">Connect to ELN backend or add storage units to view cold-chain floor map.</p>';
    }
    const cards = units.map((u) => {
      const assetPath = `/static/assets/inventory/units/${this._escapeHtml(u.unit_asset || 'unit_minus80_ult_upright.svg')}`;
      const matchCount = Array.isArray(u.matching_tube_ids) ? u.matching_tube_ids.length : 0;
      const alertChips = [];
      if (u.low_vol_count > 0) {
        alertChips.push(
          `<span class="viz-alert-chip viz-alert-warn">`
          + `<img src="/static/assets/inventory/badges/status_vol_low.svg" alt="" width="14" height="14"/>`
          + ` Low ${u.low_vol_count}</span>`
        );
      }
      if (u.expired_count > 0) {
        alertChips.push(
          `<span class="viz-alert-chip viz-alert-danger">`
          + `<img src="/static/assets/inventory/badges/status_expired.svg" alt="" width="14" height="14"/>`
          + ` Exp ${u.expired_count}</span>`
        );
      }
      if (u.alumni_count > 0) {
        alertChips.push(
          `<span class="viz-alert-chip">`
          + `<img src="/static/assets/inventory/badges/badge_alumni_handoff.svg" alt="" width="14" height="14"/>`
          + ` Alumni ${u.alumni_count}</span>`
        );
      }
      if (matchCount > 0) {
        alertChips.push(`<span class="viz-match-pill">${matchCount} hit${matchCount === 1 ? '' : 's'}</span>`);
      }

      return `
        <button type="button" class="viz-unit-card" data-open-unit-id="${this._escapeHtml(u.unit_id)}"
          style="border-top: 3px solid ${this._escapeHtml(u.accent_hex || '#0284C7')};">
          <div class="viz-unit-top">
            <img class="viz-unit-img" src="${assetPath}" alt="${this._escapeHtml(u.name)}" width="56" height="70" />
            <div class="viz-unit-meta">
              <div class="viz-unit-title-row">
                <strong>${this._escapeHtml(u.name)}</strong>
                <span class="viz-temp-pill">${this._escapeHtml(u.unit_type)}</span>
              </div>
              <div class="viz-unit-stats">${u.box_count} boxes · ${u.occupied_slots}/${u.total_slots} wells (${Number(u.occupancy_pct || 0).toFixed(1)}%)</div>
              <div class="viz-occ-bar" aria-hidden="true">
                <div class="viz-occ-fill" style="width:${Math.min(100, Number(u.occupancy_pct || 0))}%; background:${this._escapeHtml(u.accent_hex || 'var(--accent)')};"></div>
              </div>
              <div class="viz-chip-row">${alertChips.join('')}</div>
            </div>
          </div>
        </button>
      `;
    });

    return `<div class="viz-facility-grid">${cards.join('')}</div>`;
  }

  _renderElevationView(layout) {
    const unit = layout.unit || {};
    const unitType = layout.unit_type || unit.unit_type || '-80C';
    const racks = Array.isArray(layout.racks) ? layout.racks : [];
    const isBottleDeck = unitType === '4C' || unitType === 'ambient';

    const shelves = racks.map((rack) => {
      const boxes = Array.isArray(rack.boxes) ? rack.boxes : [];
      const itemsHtml = boxes.map((box) => {
        if (isBottleDeck && box.box_type === 'general_reagents' && Array.isArray(box.gauges) && box.gauges.length) {
          const bottles = box.gauges.map((g) => {
            const bSvg = `/static/assets/inventory/vessels/${this._escapeHtml(g.vessel_asset || this._bottleAssetForTube(g.tube_type))}`;
            const pct = Math.round((g.fill_fraction || 0) * 100);
            return `
              <button type="button" class="viz-bottle-item"
                data-select-box-id="${this._escapeHtml(box.box_id)}"
                data-select-box-label="${this._escapeHtml(box.box_label || box.name)}"
                data-select-box-type="${this._escapeHtml(box.box_type)}"
                data-rack-name="${this._escapeHtml(rack.name)}">
                <img src="${bSvg}" alt="${this._escapeHtml(g.sample_name)}" width="36" height="50" />
                <span class="viz-bottle-name">${this._escapeHtml(g.sample_name)}</span>
                <span class="viz-bottle-vol">${g.volume_ul != null ? `${g.volume_ul} uL` : ''} (${pct}%)</span>
              </button>
            `;
          }).join('');
          return `
            <div class="viz-box-tile">
              <div class="viz-box-tile-hdr">
                <strong>${this._escapeHtml(box.box_label || box.name)}</strong>
                <span>${box.occupied_slots} containers</span>
              </div>
              <div class="viz-bottle-deck">${bottles}</div>
            </div>
          `;
        }

        const boxAssetUrl = `/static/assets/inventory/containers/${this._escapeHtml(box.container_asset || 'box_cryo_9x9_blue.svg')}`;
        return `
          <button type="button" class="viz-box-tile"
            data-select-box-id="${this._escapeHtml(box.box_id)}"
            data-select-box-label="${this._escapeHtml(box.box_label || box.name)}"
            data-select-box-type="${this._escapeHtml(box.box_type || '9x9')}"
            data-rack-name="${this._escapeHtml(rack.name)}">
            <div class="viz-box-tile-hdr">
              <span style="display:inline-flex; align-items:center; gap:6px;">
                <img src="${boxAssetUrl}" alt="" width="20" height="20" />
                <strong>${this._escapeHtml(box.box_label || box.name)}</strong>
              </span>
              <span class="viz-box-dim">${this._escapeHtml(box.box_type || '9x9')}</span>
            </div>
            <div class="viz-box-tile-stats">
              ${box.occupied_slots}/${box.total_slots} wells
              ${box.low_vol_count ? ` · <span class="viz-alert-warn">Low: ${box.low_vol_count}</span>` : ''}
            </div>
          </button>
        `;
      }).join('');

      return `
        <div class="viz-elevation-shelf">
          <div class="viz-shelf-label">
            <span>Shelf ${this._escapeHtml(rack.shelf_level)} · ${this._escapeHtml(rack.name)}</span>
          </div>
          <div class="viz-shelf-boxes">${itemsHtml || '<span class="viz-empty-note">Empty shelf</span>'}</div>
        </div>
      `;
    });

    return `
      <div class="viz-elevation-panel">
        <div class="viz-elevation-bar">
          <button type="button" class="btn btn-outline btn-sm" data-crumb="root">← Back to Facility Floor</button>
          <strong>${this._escapeHtml(unit.name || 'Storage Unit')} (${this._escapeHtml(unitType)})</strong>
        </div>
        ${shelves.join('') || '<p class="viz-empty-note">No racks configured in this unit.</p>'}
      </div>
    `;
  }
}

export default FreezerVisualizer;
