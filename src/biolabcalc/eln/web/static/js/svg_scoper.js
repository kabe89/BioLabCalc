/**
 * @file svg_scoper.js
 * @description SVG DOM ID instance scoper, sprite-pool mounter, responsive 3-tier LOD, and overlay portal.
 */

const _LOD_COMPACT_MAX_PX = 56;
const _LOD_STANDARD_MAX_PX = 110;

/**
 * Determine Level-of-Detail tier from rendered tile width.
 * @param {number} tileWidthPx
 * @returns {'compact'|'standard'|'expanded'}
 */
export function determineLodTier(tileWidthPx) {
  const w = Number(tileWidthPx) || 0;
  if (w <= _LOD_COMPACT_MAX_PX) return 'compact';
  if (w <= _LOD_STANDARD_MAX_PX) return 'standard';
  return 'expanded';
}

/**
 * Rewrite internal `id`, `url(#...)`, `clip-path`, and `href="#..."` references
 * so 81-384 inline vessel SVGs never suffer ID collisions in the same DOM document.
 * @param {SVGElement} svgEl
 * @param {string} instanceId
 * @returns {SVGElement}
 */
export function scopeSvgIds(svgEl, instanceId) {
  if (!svgEl || !instanceId) return svgEl;
  const safePrefix = String(instanceId).replace(/[^a-zA-Z0-9_-]/g, '_');
  const idMap = new Map();

  svgEl.querySelectorAll('[id]').forEach((el) => {
    const oldId = el.getAttribute('id');
    if (!oldId) return;
    const newId = `${safePrefix}__${oldId}`;
    idMap.set(oldId, newId);
    el.setAttribute('id', newId);
  });

  if (idMap.size === 0) return svgEl;

  const refAttrs = ['clip-path', 'fill', 'stroke', 'mask', 'filter', 'href', 'xlink:href'];
  const rewriteVal = (val) => {
    let out = String(val);
    idMap.forEach((newId, oldId) => {
      out = out
        .replace(new RegExp(`url\\(#${oldId.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&')}\\)`, 'g'), `url(#${newId})`)
        .replace(new RegExp(`^#${oldId.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&')}$`), `#${newId}`);
    });
    return out;
  };

  const visit = (el) => {
    for (const attr of refAttrs) {
      if (el.hasAttribute(attr)) {
        el.setAttribute(attr, rewriteVal(el.getAttribute(attr)));
      }
    }
    Array.from(el.children || []).forEach(visit);
  };
  visit(svgEl);
  return svgEl;
}

/**
 * Ensure a hidden shared <svg id="blc-defs-sprite"> pool exists for dense >=48-well grids.
 * @param {Document} [doc]
 * @returns {SVGElement|null}
 */
export function ensureSharedSpritePool(doc = typeof document !== 'undefined' ? document : null) {
  if (!doc) return null;
  let pool = doc.getElementById('blc-defs-sprite');
  if (!pool) {
    pool = doc.createElementNS('http://www.w3.org/2000/svg', 'svg');
    pool.setAttribute('id', 'blc-defs-sprite');
    pool.setAttribute('aria-hidden', 'true');
    pool.style.cssText = 'position:absolute; width:0; height:0; overflow:hidden; pointer-events:none;';
    doc.body.appendChild(pool);
  }
  return pool;
}

/**
 * Return or mount the top-level #blc-overlay-root container outside overflow:hidden parents.
 * @param {Document} [doc]
 * @returns {HTMLElement|null}
 */
export function ensureOverlayRoot(doc = typeof document !== 'undefined' ? document : null) {
  if (!doc) return null;
  let root = doc.getElementById('blc-overlay-root');
  if (!root) {
    root = doc.createElement('div');
    root.setAttribute('id', 'blc-overlay-root');
    root.style.cssText = 'position:fixed; inset:0; pointer-events:none; z-index:9999;';
    doc.body.appendChild(root);
  }
  return root;
}
