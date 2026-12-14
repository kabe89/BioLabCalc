/**
 * @file bench_power_tools.js
 * @description High-speed bench adoption tools: clone-and-increment, Excel/IDT/Twist paste-import,
 *              keyboard-wedge barcode listener, and 130x130 mm printable box-lid QR map.
 */

export function cloneAndIncrementNames(baseName, count) {
  const n = Math.max(1, Number(count) || 1);
  const raw = String(baseName || 'Sample_01').trim();
  const match = raw.match(/^(.*?)(\d+)$/);
  const out = [];
  if (match) {
    const prefix = match[1];
    const startNum = parseInt(match[2], 10);
    const width = match[2].length;
    for (let i = 0; i < n; i++) {
      out.push(`${prefix}${String(startNum + i).padStart(width, '0')}`);
    }
  } else {
    for (let i = 1; i <= n; i++) {
      out.push(`${raw}_${String(i).padStart(2, '0')}`);
    }
  }
  return out;
}

export function parseTabularClipboard(text) {
  const lines = String(text || '').trim().split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length < 2) return [];
  const delim = lines[0].includes('\t') ? '\t' : ',';
  const headers = lines[0].split(delim).map((h) => h.trim().toLowerCase());
  const rows = [];
  for (let i = 1; i < lines.length; i++) {
    const cols = lines[i].split(delim);
    const item = {};
    headers.forEach((h, idx) => {
      item[h] = (cols[idx] || '').trim();
    });
    rows.push(item);
  }
  return rows;
}

export function attachBarcodeWedgeListener(onScan, targetDoc = typeof document !== 'undefined' ? document : null) {
  if (!targetDoc || typeof onScan !== 'function') return () => {};
  let buf = '';
  let lastTs = 0;
  const handler = (ev) => {
    const tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea') return;
    const now = Date.now();
    if (now - lastTs > 120) buf = '';
    lastTs = now;
    if (ev.key === 'Enter' && buf.length >= 4) {
      const code = buf.trim();
      buf = '';
      onScan(code);
    } else if (ev.key && ev.key.length === 1) {
      buf += ev.key;
    }
  };
  targetDoc.addEventListener('keydown', handler);
  return () => targetDoc.removeEventListener('keydown', handler);
}

export function buildPrintableLidQrMapHtml(boxData) {
  const label = String((boxData && (boxData.box_label || boxData.name)) || 'Cryo Box').replace(/[<>&"]/g, '');
  const boxId = String((boxData && boxData.box_id) || 'BOX').replace(/[<>&"]/g, '');
  const tubes = Array.isArray(boxData && boxData.tubes) ? boxData.tubes : [];
  const rowsHtml = tubes.map((t) => (
    `<tr><td>${String(t.slot || '')}</td><td>${String(t.sample_name || '')}</td><td>${String(t.volume_ul ?? '')} uL</td></tr>`
  )).join('');

  return `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${label} Box Lid Map</title>
<style>
  @page { size: 130mm 130mm; margin: 4mm; }
  body { font-family: monospace; margin: 0; color: #000; background: #fff; font-size: 8pt; }
  .lid-wrap { width: 122mm; height: 122mm; border: 1px solid #000; padding: 3mm; box-sizing: border-box; }
  h1 { font-size: 10pt; margin: 0 0 2mm 0; }
  table { width: 100%; border-collapse: collapse; font-size: 7pt; }
  td, th { border: 1px solid #999; padding: 1px 3px; text-align: left; }
</style></head><body><div class="lid-wrap">
  <h1>${label} (${boxId})</h1>
  <table><thead><tr><th>Slot</th><th>Sample</th><th>Vol</th></tr></thead><tbody>${rowsHtml}</tbody></table>
</div></body></html>`;
}

export class BatchFillController {
  constructor(apiClient) {
    this.apiClient = apiClient;
    this.selectedSlots = new Set();
  }

  toggleSlot(slot) {
    const key = String(slot || '').trim().toUpperCase();
    if (!key) return;
    if (this.selectedSlots.has(key)) this.selectedSlots.delete(key);
    else this.selectedSlots.add(key);
  }

  async commitBatch(boxId, basePayload) {
    const slots = Array.from(this.selectedSlots).sort();
    const names = cloneAndIncrementNames(basePayload.sample_name || 'Sample_01', slots.length);
    const items = slots.map((slot, i) => Object.assign({}, basePayload, {
      box_id: boxId,
      slot,
      sample_name: names[i],
    }));
    if (this.apiClient && typeof this.apiClient.post === 'function') {
      return this.apiClient.post('/inventory/tubes/batch', { items });
    }
    return { status: 'local', items };
  }
}
