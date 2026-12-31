(() => {
  if (window.__OSM_ID_SPLIT_INSTALLED__) return;
  window.__OSM_ID_SPLIT_INSTALLED__ = true;

  const PANEL_WIDTH_PCT = 25; // Left 75% (3/4) native iD, Right 25% (upper 1/8 AMap + lower 1/8 Baidu)
  let collapsed = false;

  // Inject layout CSS so native iD occupies left 75% cleanly
  const style = document.createElement('style');
  style.textContent = `
    body.osm-split-active {
      overflow: hidden !important;
    }
    body.osm-split-active #content,
    body.osm-split-active #id-embed,
    body.osm-split-active iframe.id-embed,
    body.osm-split-active header.closed {
      width: calc(100vw - ${PANEL_WIDTH_PCT}vw) !important;
      max-width: calc(100vw - ${PANEL_WIDTH_PCT}vw) !important;
      transition: width 0.15s ease;
    }
    body.osm-split-collapsed #content,
    body.osm-split-collapsed #id-embed,
    body.osm-split-collapsed iframe.id-embed,
    body.osm-split-collapsed header.closed {
      width: 100vw !important;
      max-width: 100vw !important;
    }
    #osm-split-dock {
      position: fixed;
      top: 0;
      right: 0;
      width: ${PANEL_WIDTH_PCT}vw;
      height: 100vh;
      z-index: 2147483000;
      border: none;
      border-left: 2px solid #30363d;
      background: #14171c;
      transition: transform 0.15s ease;
      box-shadow: -3px 0 12px rgba(0,0,0,0.35);
    }
    body.osm-split-collapsed #osm-split-dock {
      transform: translateX(100%);
    }
    #osm-split-toggle {
      position: fixed;
      top: 50%;
      right: ${PANEL_WIDTH_PCT}vw;
      transform: translateY(-50%);
      z-index: 2147483001;
      width: 20px;
      height: 54px;
      background: #1c2128;
      color: #f0f6fc;
      border: 1px solid #30363d;
      border-right: none;
      border-radius: 6px 0 0 6px;
      cursor: pointer;
      font-size: 12px;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: -2px 0 6px rgba(0,0,0,0.3);
      transition: right 0.15s ease;
    }
    #osm-split-toggle:hover {
      background: #30363d;
    }
    body.osm-split-collapsed #osm-split-toggle {
      right: 0;
    }
  `;
  document.head.appendChild(style);
  document.body.classList.add('osm-split-active');

  // Create right-side dock iframe loading extension's own side.html (completely bypasses OSM CSP)
  const dock = document.createElement('iframe');
  dock.id = 'osm-split-dock';
  dock.src = chrome.runtime.getURL('side.html');
  document.body.appendChild(dock);

  // Collapse / Expand button
  const toggleBtn = document.createElement('button');
  toggleBtn.id = 'osm-split-toggle';
  toggleBtn.title = '折叠 / 展开分屏侧栏';
  toggleBtn.textContent = '»';
  toggleBtn.addEventListener('click', () => {
    collapsed = !collapsed;
    document.body.classList.toggle('osm-split-collapsed', collapsed);
    toggleBtn.textContent = collapsed ? '«' : '»';
    // Trigger window resize so native iD canvas recalculates immediately
    setTimeout(() => window.dispatchEvent(new Event('resize')), 180);
  });
  document.body.appendChild(toggleBtn);

  // Parse #map=zoom/lat/lon from URL hash (supports both outer page hash and inner iD iframe hash)
  let lastKey = '';
  function parseMapHash(hashStr) {
    if (!hashStr) return null;
    const m = hashStr.match(/map=([\d.]+)\/([-\d.]+)\/([-\d.]+)/);
    if (!m) return null;
    return {
      zoom: parseFloat(m[1]),
      lat: parseFloat(m[2]),
      lon: parseFloat(m[3]),
    };
  }

  function readCurrentIdView() {
    let view = parseMapHash(window.location.hash);
    if (!view) {
      const idFrame = document.querySelector('iframe#id-embed, iframe.id-embed, #content iframe');
      if (idFrame) {
        try {
          view = parseMapHash(idFrame.contentWindow.location.hash);
        } catch (_e) {
          // ignore cross-origin if any
        }
      }
    }
    return view;
  }

  function pushViewToDock(force = false) {
    const view = readCurrentIdView();
    if (!view || !dock.contentWindow) return;
    const key = `${view.zoom.toFixed(2)}/${view.lat.toFixed(6)}/${view.lon.toFixed(6)}`;
    if (!force && key === lastKey) return;
    lastKey = key;
    dock.contentWindow.postMessage({ type: 'OSM_VIEW_UPDATE', ...view }, '*');
  }

  window.addEventListener('hashchange', () => pushViewToDock(false));
  dock.addEventListener('load', () => {
    setTimeout(() => pushViewToDock(true), 250);
    setTimeout(() => window.dispatchEvent(new Event('resize')), 300);
  });

  // Poll at 150ms because iD updates hash via history.replaceState (does not always fire hashchange)
  setInterval(() => pushViewToDock(false), 150);

  // Sync mouse cursor from left OSM / iD map to both right-side reference panes in real time
  function latLonToWorldPx(lat, lon, z) {
    const world = 256 * Math.pow(2, z);
    const x = ((lon + 180) / 360) * world;
    const clampedLat = Math.max(-85.05112878, Math.min(85.05112878, lat));
    const sinLat = Math.sin((clampedLat * Math.PI) / 180);
    const y = (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * world;
    return [x, y];
  }

  function worldPxToLatLon(x, y, z) {
    const world = 256 * Math.pow(2, z);
    const lon = (x / world) * 360 - 180;
    const n = Math.PI - (2 * Math.PI * y) / world;
    const lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
    return [lat, lon];
  }

  let mouseRaf = 0;
  let pendingMouse = null;
  function emitMouseFromRect(clientX, clientY, rect) {
    if (!dock.contentWindow || !rect || rect.width <= 0 || rect.height <= 0) return;
    if (clientX < rect.left || clientX > rect.right || clientY < rect.top || clientY > rect.bottom) {
      dock.contentWindow.postMessage({ type: 'OSM_MOUSE_LEAVE' }, '*');
      return;
    }
    const view = readCurrentIdView();
    if (!view) return;
    const dx = clientX - (rect.left + rect.width / 2);
    const dy = clientY - (rect.top + rect.height / 2);
    const [cx, cy] = latLonToWorldPx(view.lat, view.lon, view.zoom);
    const [mLat, mLon] = worldPxToLatLon(cx + dx, cy + dy, view.zoom);
    pendingMouse = { lat: mLat, lon: mLon };
    if (!mouseRaf) {
      mouseRaf = requestAnimationFrame(() => {
        mouseRaf = 0;
        if (pendingMouse && dock.contentWindow) {
          dock.contentWindow.postMessage({ type: 'OSM_MOUSE_MOVE', ...pendingMouse }, '*');
        }
      });
    }
  }

  // 1) OSM browse page (#map)
  document.addEventListener('mousemove', (ev) => {
    const mapEl = document.getElementById('map');
    if (!mapEl) return;
    emitMouseFromRect(ev.clientX, ev.clientY, mapEl.getBoundingClientRect());
  }, { passive: true });
  document.addEventListener('mouseleave', () => {
    if (dock.contentWindow) dock.contentWindow.postMessage({ type: 'OSM_MOUSE_LEAVE' }, '*');
  }, { passive: true });

  // 2) Native iD editor (same-origin iframe#id-embed)
  function bindIdFrameMouse() {
    const idFrame = document.querySelector('iframe#id-embed, iframe.id-embed, #content iframe');
    if (!idFrame || idFrame.__osmSplitMouseBound) return;
    const attach = () => {
      try {
        const doc = idFrame.contentDocument;
        if (!doc || doc.__osmSplitMouseBound) return;
        doc.__osmSplitMouseBound = true;
        doc.addEventListener('mousemove', (ev) => {
          const surface = doc.querySelector('.main-map, .map-panes, #map, canvas.surface');
          if (!surface) return;
          emitMouseFromRect(ev.clientX, ev.clientY, surface.getBoundingClientRect());
        }, { passive: true });
        doc.addEventListener('mouseleave', () => {
          if (dock.contentWindow) dock.contentWindow.postMessage({ type: 'OSM_MOUSE_LEAVE' }, '*');
        }, { passive: true });
      } catch (_e) {}
    };
    idFrame.__osmSplitMouseBound = true;
    idFrame.addEventListener('load', attach);
    attach();
  }
  bindIdFrameMouse();
  setInterval(bindIdFrameMouse, 1000);

  // Optional reverse sync & iD label enhancer toggle relay
  let idLabelEnabled = true;

  function pushIdLabelToggle() {
    const idFrame = document.querySelector('iframe#id-embed, iframe.id-embed, #content iframe');
    if (idFrame && idFrame.contentWindow) {
      try {
        idFrame.contentWindow.postMessage({ type: 'OSM_ID_LABEL_TOGGLE', enabled: idLabelEnabled }, '*');
      } catch (_e) {}
    }
  }

  window.addEventListener('message', (ev) => {
    if (!ev.data) return;
    if (ev.data.type === 'OSM_ID_LABEL_READY') {
      pushIdLabelToggle();
      return;
    }
    if (ev.data.type === 'ID_LABEL_TOGGLE') {
      idLabelEnabled = Boolean(ev.data.enabled);
      pushIdLabelToggle();
      return;
    }
    if (ev.data.type !== 'SYNC_TO_ID') return;
    const { lat, lon, zoom } = ev.data;
    const z = Math.round(zoom || 16);
    const newHash = `#map=${z}/${lat.toFixed(5)}/${lon.toFixed(5)}`;
    window.location.hash = newHash;
    const idFrame = document.querySelector('iframe#id-embed, iframe.id-embed, #content iframe');
    if (idFrame) {
      try {
        idFrame.contentWindow.location.hash = newHash;
      } catch (_e) {}
    }
  });
})();
