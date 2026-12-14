/**
 * @file inventory_charts.js
 * @description Zero-dependency theme-aware SVG charts & BioLabCalc Calculator-to-Inventory bridge.
 */

export class InventoryAnalyticsPanel {
  constructor(containerElement, apiClient) {
    this.container = typeof containerElement === 'string'
      ? document.getElementById(containerElement)
      : containerElement;
    this.apiClient = apiClient || null;
  }

  async refresh(theme = 'minimal-light') {
    if (!this.container || !this.apiClient || typeof this.apiClient.get !== 'function') return null;
    const payload = await this.apiClient.get('/inventory/visual/analytics', { theme });
    const data = (payload && payload.analytics) ? payload.analytics : payload;
    this.render(data);
    return data;
  }

  render(analytics) {
    if (!this.container || !analytics) return;
    const charts = analytics.charts || {};
    this.container.innerHTML = `
      <div class="viz-analytics-grid" style="display:grid; grid-template-columns:repeat(auto-fit, minmax(320px, 1fr)); gap:12px;">
        <div class="viz-chart-card">${charts.burndown_svg || ''}</div>
        <div class="viz-chart-card">${charts.fossil_svg || ''}</div>
        <div class="viz-chart-card">${charts.freeze_thaw_svg || ''}</div>
        <div class="viz-chart-card">${charts.expiry_svg || ''}</div>
      </div>
    `;
  }
}

/**
 * Calculator-to-Inventory bridge: checks stock sufficiency and logs deduction in one call.
 * @param {Object} apiClient
 * @param {string} reagentQuery
 * @param {number} requiredUl
 * @param {boolean} [autoDeduct=false]
 */
export async function checkStockAndDeduct(apiClient, reagentQuery, requiredUl, autoDeduct = false) {
  if (!apiClient || typeof apiClient.searchTubes !== 'function') {
    return { sufficient: false, available_ul: 0, deducted: false };
  }
  const searchRes = await apiClient.searchTubes(reagentQuery);
  const tubes = (searchRes && Array.isArray(searchRes.tubes)) ? searchRes.tubes : [];
  if (!tubes.length) {
    return { sufficient: false, available_ul: 0, tube: null, deducted: false };
  }
  const primary = tubes[0];
  const avail = Number(primary.volume_ul || 0);
  const req = Number(requiredUl || 0);
  const sufficient = avail >= req;
  if (autoDeduct && sufficient && req > 0 && primary.tube_id && typeof apiClient.post === 'function') {
    const res = await apiClient.post(`/inventory/tubes/${encodeURIComponent(primary.tube_id)}/deduct-from-calc`, {
      required_ul: req,
      reagent_query: reagentQuery,
    });
    return Object.assign({ sufficient: true, deducted: true }, res || {});
  }
  return { sufficient, available_ul: avail, required_ul: req, tube: primary, deducted: false };
}
