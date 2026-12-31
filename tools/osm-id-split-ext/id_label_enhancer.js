(() => {
  if (window.__OSM_ID_LABEL_ENHANCER__) return;
  // Only activate inside the iD editor frame/document
  const isIdPath = /\/id(\/|$|\?)/.test(window.location.pathname);
  if (!isIdPath && !document.getElementById('id-container')) return;
  window.__OSM_ID_LABEL_ENHANCER__ = true;

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const FONT_FAMILY = '"Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Segoe UI", sans-serif';

  // Pure SVG presentation palette (immune to OSM strict CSP which blocks inline <style>)
  const PALETTE = {
    bridge: { fill: '#00449e', halo: '#ffffff', haloWidth: 3.8 },
    tunnel: { fill: '#7a3300', halo: '#ffffff', haloWidth: 3.8 },
    warn:   { fill: '#c4001d', halo: '#ffeb3b', haloWidth: 4.4 }
  };

  let enabled = true;
  let isApplying = false;
  let rafId = 0;
  let debounceTimer = 0;
  let observer = null;
  let observedTarget = null;

  function parseZoom() {
    const hash = window.location.hash || '';
    const m = hash.match(/map=([\d.]+)\//);
    if (m) return parseFloat(m[1]);
    try {
      const ph = window.parent && window.parent.location && window.parent.location.hash;
      const pm = ph && ph.match(/map=([\d.]+)\//);
      if (pm) return parseFloat(pm[1]);
    } catch (_e) {}
    return 17;
  }

  function approxTextPx(text, fontSize) {
    let w = 0;
    const scale = fontSize / 14;
    for (let i = 0; i < text.length; i++) {
      w += text.charCodeAt(i) > 0x7f ? 14.4 * scale : 8.1 * scale;
    }
    return w;
  }

  function fontSizeForZoom(zoom, isWarn) {
    if (isWarn) return zoom >= 19 ? 15.5 : 14.5;
    if (zoom >= 19) return 15;
    if (zoom >= 17) return 14;
    return 13.5;
  }

  /**
   * Only enhance bridges, tunnels, and bridge/tunnel/motorway QA warnings.
   * Ordinary roads are left completely untouched for iD's native renderer.
   */
  function computeLabelSpec(tags, pixelLen, zoom) {
    if (!tags || tags.area === 'yes') return null;

    const hw = tags.highway || '';
    const rw = tags.railway || '';
    const ref = (tags.ref || '').trim();
    const name = (tags.name || '').trim();
    const brgName = (tags['bridge:name'] || '').trim();
    const tunName = (tags['tunnel:name'] || '').trim();
    const isBrg = Boolean(tags.bridge && tags.bridge !== 'no');
    const isTun = Boolean(tags.tunnel && tags.tunnel !== 'no');

    // 1) QA warnings (highest priority)
    if (hw && isBrg && !brgName && /桥/.test(name) && zoom >= 15) {
      const fs = fontSizeForZoom(zoom, true);
      const full = `⚠ ${name} [缺bridge:name]`;
      const mid = `⚠ ${name}`;
      if (pixelLen >= approxTextPx(full, fs) + 12) return { text: full, kind: 'warn', fontSize: fs };
      if (pixelLen >= approxTextPx(mid, fs) + 8 || (zoom >= 16.5 && pixelLen >= 34)) {
        return { text: mid, kind: 'warn', fontSize: fs };
      }
      if (zoom >= 16.5 && pixelLen >= 20) return { text: '⚠', kind: 'warn', fontSize: fs };
      return null;
    }

    if (hw && isTun && !tunName && /隧道|隧洞/.test(name) && zoom >= 15) {
      const fs = fontSizeForZoom(zoom, true);
      const full = `⚠ ${name} [缺tunnel:name]`;
      const mid = `⚠ ${name}`;
      if (pixelLen >= approxTextPx(full, fs) + 12) return { text: full, kind: 'warn', fontSize: fs };
      if (pixelLen >= approxTextPx(mid, fs) + 8 || (zoom >= 16.5 && pixelLen >= 34)) {
        return { text: mid, kind: 'warn', fontSize: fs };
      }
      if (zoom >= 16.5 && pixelLen >= 20) return { text: '⚠', kind: 'warn', fontSize: fs };
      return null;
    }

    if (hw === 'motorway' && !name && !ref && !brgName && !tunName && zoom >= 15) {
      const fs = fontSizeForZoom(zoom, true);
      const full = '⚠ 高速无路名';
      if (pixelLen >= approxTextPx(full, fs) + 10 || (zoom >= 16.5 && pixelLen >= 40)) {
        return { text: full, kind: 'warn', fontSize: fs };
      }
      if (zoom >= 16.5 && pixelLen >= 20) return { text: '⚠', kind: 'warn', fontSize: fs };
      return null;
    }

    // 2) Bridge with bridge:name (highway or railway) — road name + bridge:name (no ref)
    if (brgName && (hw || rw) && zoom >= 14.5) {
      const fs = fontSizeForZoom(zoom, false);
      const suffix = tunName ? `桥:${brgName} / 隧:${tunName}` : `桥:${brgName}`;
      const full = name ? `${name} | ${suffix}` : suffix;
      const mid = suffix;
      if (pixelLen >= approxTextPx(full, fs) + 14) return { text: full, kind: 'bridge', fontSize: fs };
      if (pixelLen >= approxTextPx(mid, fs) + 8 || (zoom >= 16 && pixelLen >= 28)) {
        return { text: mid, kind: 'bridge', fontSize: fs };
      }
      return null;
    }

    // 3) Tunnel with tunnel:name (highway or railway) — road name + tunnel:name (no ref)
    if (tunName && (hw || rw) && zoom >= 14.5) {
      const fs = fontSizeForZoom(zoom, false);
      const full = name ? `${name} | 隧:${tunName}` : `隧:${tunName}`;
      const mid = `隧:${tunName}`;
      if (pixelLen >= approxTextPx(full, fs) + 14) return { text: full, kind: 'tunnel', fontSize: fs };
      if (pixelLen >= approxTextPx(mid, fs) + 8 || (zoom >= 16 && pixelLen >= 28)) {
        return { text: mid, kind: 'tunnel', fontSize: fs };
      }
      return null;
    }

    return null;
  }

  function extractEntityFromDatum(datum) {
    if (!datum || typeof datum !== 'object') return null;
    if (datum.tags && typeof datum.id === 'string') return datum;
    if (datum.entity && datum.entity.tags && typeof datum.entity.id === 'string') return datum.entity;
    return null;
  }

  function extractWayIdFromEl(el) {
    const ent = extractEntityFromDatum(el && el.__data__);
    if (ent && ent.id.startsWith('w')) return ent.id;
    const cls = el && typeof el.className === 'object' ? el.className.baseVal : (el && el.className) || '';
    const m = cls.match(/\b(w-?\d+)\b/);
    return m ? m[1] : null;
  }

  function findOsmLayer() {
    return document.querySelector('g.data-layer.osm') || document.querySelector('svg.surface');
  }

  function restoreHiddenNativeLabels(root) {
    if (!root) return;
    const hidden = root.querySelectorAll('text[data-osm-qa-hidden="1"]');
    for (let i = 0; i < hidden.length; i++) {
      hidden[i].removeAttribute('visibility');
      hidden[i].removeAttribute('data-osm-qa-hidden');
    }
  }

  function ensureOverlayGroup(osmLayer) {
    let overlay = osmLayer.querySelector('g.osm-qa-overlay-labels');
    if (overlay) return overlay;
    overlay = document.createElementNS(SVG_NS, 'g');
    overlay.setAttribute('class', 'osm-qa-overlay-labels');
    overlay.setAttribute('pointer-events', 'none');
    osmLayer.appendChild(overlay);
    return overlay;
  }

  /**
   * Create a two-layer SVG text group (bottom thick white/yellow halo + top bold colored fill)
   * using pure SVG presentation attributes so OSM's strict CSP never strips styling.
   */
  function createStyledLabelAt(pathEl, dist, len, spec, viewW, viewH) {
    const pMid = pathEl.getPointAtLength(dist);
    if (viewW > 0 && viewH > 0) {
      if (pMid.x < -40 || pMid.x > viewW + 40 || pMid.y < -40 || pMid.y > viewH + 40) {
        return null;
      }
    }

    const delta = Math.min(10, len * 0.12);
    const p1 = pathEl.getPointAtLength(Math.max(0, dist - delta));
    const p2 = pathEl.getPointAtLength(Math.min(len, dist + delta));

    let angle = (Math.atan2(p2.y - p1.y, p2.x - p1.x) * 180) / Math.PI;
    if (angle > 90) angle -= 180;
    if (angle < -90) angle += 180;

    const pal = PALETTE[spec.kind] || PALETTE.bridge;
    const xStr = pMid.x.toFixed(1);
    const yStr = pMid.y.toFixed(1);
    const rot = `rotate(${angle.toFixed(1)} ${xStr} ${yStr})`;

    const g = document.createElementNS(SVG_NS, 'g');
    g.setAttribute('pointer-events', 'none');

    const makeText = (isHalo) => {
      const t = document.createElementNS(SVG_NS, 'text');
      t.setAttribute('class', isHalo ? 'osm-qa-halo' : 'osm-qa-fill');
      t.setAttribute('x', xStr);
      t.setAttribute('y', yStr);
      t.setAttribute('transform', rot);
      t.setAttribute('text-anchor', 'middle');
      t.setAttribute('dominant-baseline', 'central');
      t.setAttribute('font-family', FONT_FAMILY);
      t.setAttribute('font-weight', '700');
      t.setAttribute('font-size', String(spec.fontSize));
      // Use CSSOM !important so iD's global svg text { font-size } CSS rule cannot override our size
      t.style.setProperty('font-size', `${spec.fontSize}px`, 'important');
      if (isHalo) {
        t.setAttribute('fill', pal.halo);
        t.setAttribute('stroke', pal.halo);
        t.setAttribute('stroke-width', String(pal.haloWidth));
        t.setAttribute('stroke-linejoin', 'round');
        t.setAttribute('stroke-linecap', 'round');
        t.setAttribute('stroke-opacity', '0.96');
        t.setAttribute('fill-opacity', '0.96');
      } else {
        t.setAttribute('fill', pal.fill);
        t.setAttribute('stroke', 'none');
        t.setAttribute('fill-opacity', '1');
      }
      t.textContent = spec.text;
      return t;
    };

    g.appendChild(makeText(true));
    g.appendChild(makeText(false));
    return g;
  }

  function applyEnhancements() {
    const osmLayer = findOsmLayer();
    if (!osmLayer) return;

    isApplying = true;
    try {
      const overlay = ensureOverlayGroup(osmLayer);
      restoreHiddenNativeLabels(osmLayer);

      if (!enabled) {
        overlay.innerHTML = '';
        return;
      }

      const zoom = parseZoom();
      const svg = osmLayer.ownerSVGElement || document.querySelector('svg.surface');
      const viewW = svg ? svg.clientWidth : 0;
      const viewH = svg ? svg.clientHeight : 0;

      // 1) Collect visible ways from BOTH .layer-osm.lines (normal/bridges) AND .layer-osm.covered (tunnels)
      const wayMap = new Map();
      const linePaths = osmLayer.querySelectorAll(
        '.layer-osm.lines g.line-stroke path.way.line, .layer-osm.covered g.line-stroke path.way.line, .layer-osm.lines path.way.line, .layer-osm.covered path.way.line'
      );
      for (let i = 0; i < linePaths.length; i++) {
        const p = linePaths[i];
        const entity = extractEntityFromDatum(p.__data__);
        if (!entity || !entity.id.startsWith('w')) continue;
        if (!wayMap.has(entity.id)) {
          wayMap.set(entity.id, { entity, pathEl: p });
        }
      }

      // 2) Render crisp two-layer overlay labels for bridges, tunnels, and warnings
      const replacedWayIds = new Set();
      const frag = document.createDocumentFragment();
      let labelCount = 0;
      const MAX_LABELS = 220;

      for (const [wayId, { entity, pathEl }] of wayMap.entries()) {
        if (labelCount >= MAX_LABELS) break;

        let pixelLen = 0;
        try { pixelLen = pathEl.getTotalLength(); } catch (_e) { continue; }
        if (!pixelLen || pixelLen < 20) continue;

        const spec = computeLabelSpec(entity.tags, pixelLen, zoom);
        if (!spec) continue;

        let emittedForWay = false;
        if (pixelLen <= 480) {
          const node = createStyledLabelAt(pathEl, pixelLen / 2, pixelLen, spec, viewW, viewH);
          if (node) {
            frag.appendChild(node);
            labelCount++;
            emittedForWay = true;
          }
        } else {
          // For very long bridges/tunnels spanning across viewport, repeat every ~360px inside viewport
          const step = 360;
          const count = Math.min(6, Math.floor(pixelLen / step));
          const offset = (pixelLen - (count - 1) * step) / 2;
          for (let k = 0; k < count && labelCount < MAX_LABELS; k++) {
            const node = createStyledLabelAt(pathEl, offset + k * step, pixelLen, spec, viewW, viewH);
            if (node) {
              frag.appendChild(node);
              labelCount++;
              emittedForWay = true;
            }
          }
        }

        if (emittedForWay) {
          replacedWayIds.add(wayId);
        }
      }

      overlay.innerHTML = '';
      overlay.appendChild(frag);

      // 3) Hide iD's native .linelabel / .linelabel-halo ONLY on the exact ways we enhanced,
      //    so there is zero overlap between iD's road name and our bridge/tunnel label
      if (replacedWayIds.size > 0) {
        const nativeLabels = osmLayer.querySelectorAll('.layer-osm.labels text.linelabel, .layer-osm.labels text.linelabel-halo');
        for (let i = 0; i < nativeLabels.length; i++) {
          const textEl = nativeLabels[i];
          const wayId = extractWayIdFromEl(textEl);
          if (wayId && replacedWayIds.has(wayId)) {
            textEl.setAttribute('visibility', 'hidden');
            textEl.setAttribute('data-osm-qa-hidden', '1');
          }
        }
      }
    } finally {
      isApplying = false;
    }
  }

  function scheduleApply(delayMs = 50) {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = 0;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        applyEnhancements();
      });
    }, delayMs);
  }

  function bindObserver() {
    const osmLayer = findOsmLayer();
    if (!osmLayer || osmLayer === observedTarget) return;
    if (observer) observer.disconnect();
    observedTarget = osmLayer;
    observer = new MutationObserver((mutations) => {
      if (isApplying) return;
      for (let i = 0; i < mutations.length; i++) {
        const t = mutations[i].target;
        if (t && t.closest && t.closest('g.osm-qa-overlay-labels')) continue;
        scheduleApply(50);
        return;
      }
    });
    observer.observe(osmLayer, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['d'] });
    scheduleApply(80);
  }

  window.addEventListener('message', (ev) => {
    if (!ev.data || ev.data.type !== 'OSM_ID_LABEL_TOGGLE') return;
    enabled = Boolean(ev.data.enabled);
    scheduleApply(0);
  });

  window.addEventListener('hashchange', () => scheduleApply(60));

  try {
    window.parent.postMessage({ type: 'OSM_ID_LABEL_READY' }, '*');
  } catch (_e) {}

  bindObserver();
  setInterval(bindObserver, 1000);
})();
