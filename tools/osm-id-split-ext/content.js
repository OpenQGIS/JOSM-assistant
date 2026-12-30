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
  toggleBtn.title = '折叠 / 展开高德+百度联动侧栏';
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

  // Optional reverse sync: allow side panel button to jump native iD back to a coordinate
  window.addEventListener('message', (ev) => {
    if (!ev.data || ev.data.type !== 'SYNC_TO_ID') return;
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
