(() => {
  if (window.__OSM_SPLIT_V2__) return;
  window.__OSM_SPLIT_V2__ = true;

  let autoFollow = false;
  let lastKey = '';
  let debounceTimer = null;

  function parseMapHash(str) {
    if (!str) return null;
    const m = str.match(/map=([\d.]+)\/([-\d.]+)\/([-\d.]+)/);
    if (!m) return null;
    return { zoom: parseFloat(m[1]), lat: parseFloat(m[2]), lon: parseFloat(m[3]) };
  }

  function getCurrentView() {
    let v = parseMapHash(window.location.hash) || parseMapHash(window.location.href);
    if (!v) {
      const idFrame = document.querySelector('iframe#id-embed, iframe.id-embed, #content iframe');
      if (idFrame) {
        try { v = parseMapHash(idFrame.contentWindow.location.hash); } catch (_e) {}
      }
    }
    return v;
  }

  function getScreenMetrics() {
    return {
      availLeft: window.screen.availLeft || 0,
      availTop: window.screen.availTop || 0,
      availWidth: window.screen.availWidth || window.screen.width || 1920,
      availHeight: window.screen.availHeight || window.screen.height || 1040,
    };
  }

  // Inject compact floating toolbar pill on top-right (non-intrusive, works on both OSM browse & iD edit pages)
  const bar = document.createElement('div');
  bar.id = 'osm-split-v2-bar';
  bar.innerHTML = `
    <style>
      #osm-split-v2-bar {
        position: fixed;
        top: 6px;
        right: 12px;
        z-index: 2147483600;
        display: flex;
        align-items: center;
        gap: 5px;
        background: rgba(24, 28, 34, 0.92);
        border: 1px solid #3d444d;
        border-radius: 6px;
        padding: 4px 6px;
        box-shadow: 0 3px 10px rgba(0,0,0,0.35);
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
        backdrop-filter: blur(4px);
      }
      #osm-split-v2-bar button {
        height: 24px;
        padding: 0 8px;
        border-radius: 4px;
        border: 1px solid #444c56;
        background: #22272e;
        color: #f0f6fc;
        font-size: 12px;
        cursor: pointer;
        white-space: nowrap;
      }
      #osm-split-v2-bar button:hover { background: #373e47; }
      #osm-split-v2-bar button.primary { background: #1f6feb; border-color: #388bfd; }
      #osm-split-v2-bar button.primary:hover { background: #388bfd; }
      #osm-split-v2-bar button.on { background: #238636; border-color: #2ea043; }
      #osm-split-v2-bar button.danger:hover { background: #da3633; border-color: #f85149; }
    </style>
    <button id="osv2-tile" class="primary" title="左3/4 OSM + 右上1/8原版高德官网 + 右下1/8原版百度官网">⊞ 三窗分屏</button>
    <button id="osv2-sync" title="把当前视角同步到右上高德和右下百度 (快捷键 Alt+S)">⟳ 同步(Alt+S)</button>
    <button id="osv2-auto" title="开启后停止拖动 1.2 秒自动同步右侧双窗">自动跟随:关</button>
    <button id="osv2-close" class="danger" title="关闭高德/百度小窗并恢复最大化">✕</button>
  `;
  document.body.appendChild(bar);

  function doOpenTile() {
    const v = getCurrentView();
    if (!v) { alert('当前页面 URL 未检测到 #map=z/lat/lon 坐标，请先略微拖动一下地图'); return; }
    chrome.runtime.sendMessage({ type: 'OPEN_TILE_POPUPS', ...v, screen: getScreenMetrics() });
  }

  function doSync(openIfClosed = false) {
    const v = getCurrentView();
    if (!v) return;
    chrome.runtime.sendMessage({ type: 'SYNC_POPUPS', ...v }, (resp) => {
      if (openIfClosed && (!resp || resp.count === 0)) {
        doOpenTile();
      }
    });
  }

  document.getElementById('osv2-tile').addEventListener('click', doOpenTile);
  document.getElementById('osv2-sync').addEventListener('click', () => doSync(true));
  document.getElementById('osv2-auto').addEventListener('click', (e) => {
    autoFollow = !autoFollow;
    e.target.textContent = autoFollow ? '自动跟随:开' : '自动跟随:关';
    e.target.classList.toggle('on', autoFollow);
  });
  document.getElementById('osv2-close').addEventListener('click', () => {
    chrome.runtime.sendMessage({ type: 'CLOSE_POPUPS' });
  });

  // Listen for Alt+S shortcut from background
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === 'TRIGGER_SYNC_FROM_SHORTCUT') {
      doSync(true);
    }
  });

  // Debounced auto-follow watcher (fires 1.2s after user stops panning/zooming)
  setInterval(() => {
    if (!autoFollow) return;
    const v = getCurrentView();
    if (!v) return;
    const key = `${v.zoom.toFixed(1)}/${v.lat.toFixed(5)}/${v.lon.toFixed(5)}`;
    if (key === lastKey) return;
    lastKey = key;
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => doSync(false), 1200);
  }, 250);
})();
