// Precise coordinate transforms (WGS-84 <-> GCJ-02 <-> BD-09)
const PI = Math.PI;
const X_PI = PI * 3000.0 / 180.0;
const A = 6378245.0;
const EE = 0.00669342162296594323;

function outOfChina(lat, lon) {
  return lon < 72.004 || lon > 137.8347 || lat < 0.8293 || lat > 55.8271;
}
function tLat(x, y) {
  let r = -100 + 2*x + 3*y + 0.2*y*y + 0.1*x*y + 0.2*Math.sqrt(Math.abs(x));
  r += (20*Math.sin(6*x*PI) + 20*Math.sin(2*x*PI)) * 2 / 3;
  r += (20*Math.sin(y*PI) + 40*Math.sin(y/3*PI)) * 2 / 3;
  r += (160*Math.sin(y/12*PI) + 320*Math.sin(y*PI/30)) * 2 / 3;
  return r;
}
function tLon(x, y) {
  let r = 300 + x + 2*y + 0.1*x*x + 0.1*x*y + 0.1*Math.sqrt(Math.abs(x));
  r += (20*Math.sin(6*x*PI) + 20*Math.sin(2*x*PI)) * 2 / 3;
  r += (20*Math.sin(x*PI) + 40*Math.sin(x/3*PI)) * 2 / 3;
  r += (150*Math.sin(x/12*PI) + 300*Math.sin(x/30*PI)) * 2 / 3;
  return r;
}
function wgs84ToGcj02(lat, lon) {
  if (outOfChina(lat, lon)) return [lat, lon];
  let dLat = tLat(lon - 105, lat - 35);
  let dLon = tLon(lon - 105, lat - 35);
  const radLat = lat / 180 * PI;
  let magic = Math.sin(radLat);
  magic = 1 - EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180) / ((A * (1 - EE)) / (magic * sqrtMagic) * PI);
  dLon = (dLon * 180) / (A / sqrtMagic * Math.cos(radLat) * PI);
  return [lat + dLat, lon + dLon];
}
function gcj02ToWgs84(lat, lon) {
  if (outOfChina(lat, lon)) return [lat, lon];
  let wLat = lat, wLon = lon;
  for (let i = 0; i < 6; i++) {
    const [gLat, gLon] = wgs84ToGcj02(wLat, wLon);
    const dLat = gLat - lat, dLon = gLon - lon;
    wLat -= dLat; wLon -= dLon;
    if (Math.abs(dLat) < 1e-8 && Math.abs(dLon) < 1e-8) break;
  }
  return [wLat, wLon];
}
function gcj02ToBd09(lat, lon) {
  const z = Math.hypot(lon, lat) + 0.00002 * Math.sin(lat * X_PI);
  const theta = Math.atan2(lat, lon) + 0.000003 * Math.cos(lon * X_PI);
  return [z * Math.sin(theta) + 0.006, z * Math.cos(theta) + 0.0065];
}
function bd09ToGcj02(lat, lon) {
  const x = lon - 0.0065, y = lat - 0.006;
  const z = Math.hypot(x, y) - 0.00002 * Math.sin(y * X_PI);
  const theta = Math.atan2(y, x) - 0.000003 * Math.cos(x * X_PI);
  return [z * Math.sin(theta), z * Math.cos(theta)];
}
function wgs84ToBd09(lat, lon) {
  const [gLat, gLon] = wgs84ToGcj02(lat, lon);
  return gcj02ToBd09(gLat, gLon);
}
function bd09ToWgs84(lat, lon) {
  const [gLat, gLon] = bd09ToGcj02(lat, lon);
  return gcj02ToWgs84(gLat, gLon);
}

// Baidu Mercator CRS
const LLBAND = [75, 60, 45, 30, 15, 0];
const LL2MC = [
  [-0.0015702102444, 111320.7020616939, 1704480524535203, -10338987376042340, 26112667856603880, -35149669176653700, 26595700718403920, -10725012454188240, 1800819912950474, 82.5],
  [0.0008277824516172526, 111320.7020463578, 647795574.6671607, -4082003173.641316, 10774905663.51142, -15171875531.51559, 12053065338.62167, -5124939663.577472, 913311935.9512032, 67.5],
  [0.00337398766765, 111320.7020202162, 4481351.045890365, -23393751.19931662, 79682215.47186455, -115964993.2797253, 97236711.15602145, -43661946.33752821, 8477230.501135234, 52.5],
  [0.00220636496208, 111320.7020209128, 51751.86112841131, 3796837.749470245, 992013.7397791013, -1221952.21711287, 1340652.697009075, -620943.6990984312, 144416.9293806241, 37.5],
  [-0.0003441963504368392, 111320.7020576856, 278.2353980772752, 2485758.690035394, 6070.750963243378, 54821.18345352118, 9540.606633304236, -2710.55326746645, 1405.483844121726, 22.5],
  [-0.0003218135878613132, 111320.7020701615, 0.00369383431289, 823725.6402795718, 0.46104986909093, 2351.343141331292, 1.58060784298199, 8.77738589078284, 0.37238884252424, 7.45]
];
const MCBAND = [12890594.86, 8362377.87, 5591021, 3481989.83, 1678043.12, 0];
const MC2LL = [
  [1.410526172116255e-8, 0.00000898305509648872, -1.9939833816331, 200.9824383106796, -187.2403703815547, 91.6087516669843, -23.38765649603339, 2.57121317296198, -0.03801003308653, 17337981.2],
  [-7.435856389565537e-9, 0.000008983055097726239, -0.78625201886289, 96.32687599759846, -1.85204757529826, -59.36935905485877, 47.40033549296737, -16.50741931063887, 2.28786674699375, 10260144.86],
  [-3.030883460898826e-8, 0.00000898305509983578, 0.30071316287616, 59.74293618442277, 7.357984074871, -25.38371002664745, 13.45380521110908, -3.29883767235584, 0.32710905363475, 6856817.37],
  [-1.981981304930552e-8, 0.000008983055099779535, 0.03278182852591, 40.31678527705744, 0.65659298677277, -4.44255534477492, 0.85341911805263, 0.12923347998204, -0.04625736007561, 4482777.06],
  [3.09191371068437e-9, 0.000008983055096812155, 0.00006995724062, 23.10934304144901, -0.00023663490511, -0.6321817810242, -0.00663494467273, 0.03430082397953, -0.00466043876332, 2555164.4],
  [2.890871144776878e-9, 0.000008983055095805407, -3.068298e-8, 7.47137025468032, -0.00000353937994, -0.02145144861037, -0.00001234426596, 0.00010322952773, -0.00000323890364, 826088.5]
];
function convertor(x, y, c) {
  const rx = c[0] + c[1] * Math.abs(x);
  const cc = Math.abs(y) / c[9];
  const ry = c[2] + c[3]*cc + c[4]*cc*cc + c[5]*Math.pow(cc,3) + c[6]*Math.pow(cc,4) + c[7]*Math.pow(cc,5) + c[8]*Math.pow(cc,6);
  return [x < 0 ? -rx : rx, y < 0 ? -ry : ry];
}
const BaiduProjection = {
  project(latlng) {
    let lon = latlng.lng, lat = Math.max(-74, Math.min(74, latlng.lat));
    let c = LL2MC[5];
    for (let i = 0; i < LLBAND.length; i++) { if (Math.abs(lat) >= LLBAND[i]) { c = LL2MC[i]; break; } }
    const [x, y] = convertor(lon, lat, c);
    return new L.Point(x, y);
  },
  unproject(point) {
    let c = MC2LL[5];
    for (let i = 0; i < MCBAND.length; i++) { if (Math.abs(point.y) >= MCBAND[i]) { c = MC2LL[i]; break; } }
    const [lon, lat] = convertor(point.x, point.y, c);
    return new L.LatLng(lat, lon);
  },
  bounds: L.bounds([-20037726.37, -12474104.17], [20037726.37, 12474104.17])
};
const BaiduCRS = L.extend({}, L.CRS, {
  code: 'Baidu',
  projection: BaiduProjection,
  transformation: new L.Transformation(1, 0, -1, 0),
  scale(zoom) { return 1 / Math.pow(2, 18 - zoom); },
  zoom(scale) { return 18 - Math.log(1 / scale) / Math.LN2; }
});
const BaiduTileLayer = L.TileLayer.extend({
  getTileUrl(coords) {
    const z = coords.z, x = coords.x, y = -coords.y - 1;
    const sx = x < 0 ? 'M' + (-x) : x;
    const sy = y < 0 ? 'M' + (-y) : y;
    const s = Math.abs(x + y) % 4;
    if (this.options.sat) {
      return `https://maponline${s}.bdimg.com/starpic/?qt=satepc&u=x=${sx};y=${sy};z=${z};v=009;type=sate&fm=46`;
    }
    return `https://maponline${s}.bdimg.com/tile/?qt=vtile&x=${sx}&y=${sy}&z=${z}&styles=pl&scaler=2&udt=20260101`;
  }
});

const BD_ZOOM_OFFSET = 18 - Math.log2(40075016.68557849 / 256); // ≈ 0.743785: exact scale match between EPSG:3857 and BaiduCRS

let currentWgs = [32.84893, 120.03919];
let currentZoom = 16;
let lockedToId = true;
let clickToJump = true;
let syncing = false;

const VALID_PROVS = ['amap', 'tx', 'bd'];
const VALID_TYPES = ['vec', 'sat'];
function isBaiduProv(prov) { return prov === 'bd'; }

function openAmapAtWgs(lat, lon) {
  const [gLat, gLon] = wgs84ToGcj02(lat, lon);
  const d = 0.015;
  const geoobj = `${(gLon - d).toFixed(6)}|${(gLat - d).toFixed(6)}|${(gLon + d).toFixed(6)}|${(gLat + d).toFixed(6)}`;
  window.open(
    `https://ditu.amap.com/regeo?lng=${gLon.toFixed(6)}&lat=${gLat.toFixed(6)}&name=OSM%E7%82%B9%E5%87%BB%E4%BD%8D%E7%BD%AE&geoobj=${encodeURIComponent(geoobj)}`,
    '_blank'
  );
}
function openTencentAtWgs(lat, lon) {
  const [gLat, gLon] = wgs84ToGcj02(lat, lon);
  window.open(`https://apis.map.qq.com/uri/v1/marker?marker=coord:${gLat.toFixed(6)},${gLon.toFixed(6)};title:OSM%E7%82%B9%E5%87%BB%E4%BD%8D%E7%BD%AE&referer=josm-assistant`, '_blank');
}
function openBaiduAtWgs(lat, lon, zoom) {
  const [bLat, bLon] = wgs84ToBd09(lat, lon);
  const pt = BaiduProjection.project(L.latLng(bLat, bLon));
  const zBd = Math.min(19, Math.max(10, Math.round((zoom || 16) + BD_ZOOM_OFFSET)));
  window.open(
    `https://map.baidu.com/@${pt.x.toFixed(2)},${pt.y.toFixed(2)},${zBd}z#josm_z=${zBd}`,
    '_blank'
  );
}
function openProviderAtWgs(prov, lat, lon, zoom) {
  if (prov === 'tx') openTencentAtWgs(lat, lon);
  else if (prov === 'bd') openBaiduAtWgs(lat, lon, zoom);
  else openAmapAtWgs(lat, lon);
}

function createTileLayer(prov, type) {
  const mode = `${prov}_${type}`;
  if (mode === 'amap_vec') {
    return L.tileLayer('https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=2&style=8&x={x}&y={y}&z={z}', { subdomains: ['1','2','3','4'], maxNativeZoom: 18, maxZoom: 21 });
  }
  if (mode === 'amap_sat') {
    return L.layerGroup([
      L.tileLayer('https://webst0{s}.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}', { subdomains: ['1','2','3','4'], maxNativeZoom: 18, maxZoom: 21 }),
      L.tileLayer('https://webst0{s}.is.autonavi.com/appmaptile?style=8&x={x}&y={y}&z={z}', { subdomains: ['1','2','3','4'], maxNativeZoom: 18, maxZoom: 21 })
    ]);
  }
  if (mode === 'tx_vec') {
    return L.tileLayer('https://rt{s}.map.gtimg.com/realtimerender?z={z}&x={x}&y={y}&type=vector&style=0', { subdomains: ['0','1','2','3'], tms: true, maxNativeZoom: 18, maxZoom: 21 });
  }
  if (mode === 'tx_sat') {
    return L.layerGroup([
      L.tileLayer('https://p{s}.map.gtimg.com/sateTiles/{z}/{sx}/{sy}/{x}_{y}.jpg', {
        subdomains: ['0','1','2','3'], tms: true, maxNativeZoom: 18, maxZoom: 21,
        sx: (c) => Math.floor(c.x / 16), sy: (c) => Math.floor(c.y / 16)
      }),
      L.tileLayer('https://rt{s}.map.gtimg.com/tile?z={z}&x={x}&y={y}&type=vector&styleid=3', { subdomains: ['0','1','2','3'], tms: true, maxNativeZoom: 18, maxZoom: 21 })
    ]);
  }
  if (mode === 'bd_sat') {
    return new BaiduTileLayer({ sat: true, maxNativeZoom: 18, maxZoom: 22 });
  }
  return new BaiduTileLayer({ sat: false, maxNativeZoom: 18, maxZoom: 22 });
}

function updateLabel() {
  document.getElementById('coordText').textContent =
    `${currentWgs[0].toFixed(5)}, ${currentWgs[1].toFixed(5)} · Z${currentZoom.toFixed(1)}`;
}

// Reusable 4-corner pane controller (top-left provider icons, bottom-left type toggle, top-right web link, bottom-right +/-)
function createPane(id, paneElId, mapElId, defaultProv, defaultType, storageKey) {
  let prov = defaultProv;
  let type = defaultType;
  try {
    const saved = localStorage.getItem(storageKey);
    if (saved && saved.includes('_')) {
      const [p, t] = saved.split('_');
      if (VALID_PROVS.includes(p)) prov = p;
      if (VALID_TYPES.includes(t)) type = t;
    }
  } catch (_e) {}

  let map = null;
  let layer = null;
  let cursorMarker = null;
  let currentIsBd = null;

  const paneEl = document.getElementById(paneElId);
  const provBtns = paneEl.querySelectorAll('.prov-btn');
  const typeBtns = paneEl.querySelectorAll('.type-btn');

  function refreshButtons() {
    provBtns.forEach((b) => b.classList.toggle('active', b.dataset.prov === prov));
    typeBtns.forEach((b) => b.classList.toggle('active', b.dataset.type === type));
  }

  function saveState() {
    try { localStorage.setItem(storageKey, `${prov}_${type}`); } catch (_e) {}
  }

  function mountMap() {
    if (map) {
      map.off();
      map.remove();
      map = null;
      layer = null;
      cursorMarker = null;
    }
    const useBd = isBaiduProv(prov);
    currentIsBd = useBd;
    if (useBd) {
      map = L.map(mapElId, {
        crs: BaiduCRS,
        center: wgs84ToBd09(...currentWgs),
        zoom: Math.min(21 + BD_ZOOM_OFFSET, Math.max(4, currentZoom + BD_ZOOM_OFFSET)),
        zoomSnap: 0,
        zoomDelta: 0.5,
        minZoom: 4,
        maxZoom: 21 + BD_ZOOM_OFFSET,
        zoomControl: false,
        attributionControl: false
      });
    } else {
      map = L.map(mapElId, {
        center: wgs84ToGcj02(...currentWgs),
        zoom: Math.min(21, Math.max(3, currentZoom)),
        zoomSnap: 0,
        zoomDelta: 0.5,
        minZoom: 3,
        maxZoom: 21,
        zoomControl: false,
        attributionControl: false
      });
    }
    layer = createTileLayer(prov, type).addTo(map);
    cursorMarker = L.circleMarker([0, 0], {
      radius: 6,
      color: '#ffffff',
      weight: 2,
      fillColor: '#ff2d55',
      fillOpacity: 0.9,
      interactive: false
    });

    map.on('move zoom', () => {
      if (syncing) return;
      const c = map.getCenter();
      if (currentIsBd) {
        const [wLat, wLon] = bd09ToWgs84(c.lat, c.lng);
        syncBoth(wLat, wLon, Math.max(3, map.getZoom() - BD_ZOOM_OFFSET), id);
      } else {
        const [wLat, wLon] = gcj02ToWgs84(c.lat, c.lng);
        syncBoth(wLat, wLon, map.getZoom(), id);
      }
    });

    map.on('mousemove', (ev) => {
      const [wLat, wLon] = currentIsBd
        ? bd09ToWgs84(ev.latlng.lat, ev.latlng.lng)
        : gcj02ToWgs84(ev.latlng.lat, ev.latlng.lng);
      syncCursor(wLat, wLon, id);
    });
    map.on('mouseout', () => hideCursor(id));

    map.on('click', (ev) => {
      if (!clickToJump) return;
      const [wLat, wLon] = currentIsBd
        ? bd09ToWgs84(ev.latlng.lat, ev.latlng.lng)
        : gcj02ToWgs84(ev.latlng.lat, ev.latlng.lng);
      openProviderAtWgs(prov, wLat, wLon, currentZoom);
    });
  }

  function applySelection(nextProv, nextType) {
    if (nextProv === prov && nextType === type) return;
    prov = nextProv;
    type = nextType;
    saveState();
    refreshButtons();
    const needBd = isBaiduProv(prov);
    if (map && currentIsBd === needBd) {
      if (layer) map.removeLayer(layer);
      layer = createTileLayer(prov, type).addTo(map);
    } else {
      syncing = true;
      try { mountMap(); } finally { setTimeout(() => { syncing = false; }, 20); }
    }
  }

  function setWgsView(lat, lon, zoom) {
    if (!map) return;
    if (currentIsBd) {
      map.setView(wgs84ToBd09(lat, lon), Math.min(21 + BD_ZOOM_OFFSET, Math.max(4, zoom + BD_ZOOM_OFFSET)), { animate: false });
    } else {
      map.setView(wgs84ToGcj02(lat, lon), Math.min(21, Math.max(3, zoom)), { animate: false });
    }
  }

  function setCursorWgs(lat, lon) {
    if (!map || !cursorMarker) return;
    const pt = currentIsBd ? wgs84ToBd09(lat, lon) : wgs84ToGcj02(lat, lon);
    cursorMarker.setLatLng(pt);
    if (!map.hasLayer(cursorMarker)) cursorMarker.addTo(map);
  }

  function clearCursor() {
    if (map && cursorMarker && map.hasLayer(cursorMarker)) {
      map.removeLayer(cursorMarker);
    }
  }

  provBtns.forEach((b) => {
    b.onclick = () => applySelection(b.dataset.prov, type);
  });
  typeBtns.forEach((b) => {
    b.onclick = () => applySelection(prov, b.dataset.type);
  });
  paneEl.querySelector('[data-action="web"]').onclick = () => {
    openProviderAtWgs(prov, currentWgs[0], currentWgs[1], currentZoom);
  };
  paneEl.querySelector('[data-action="zoom-in"]').onclick = () => {
    if (map) map.setZoom(map.getZoom() + 1);
  };
  paneEl.querySelector('[data-action="zoom-out"]').onclick = () => {
    if (map) map.setZoom(map.getZoom() - 1);
  };

  refreshButtons();
  mountMap();

  return { id, setWgsView, setCursorWgs, clearCursor };
}

const paneTop = createPane('top', 'paneTop', 'mapTop', 'amap', 'vec', 'osm_split_top_mode');
const paneBottom = createPane('bottom', 'paneBottom', 'mapBottom', 'bd', 'vec', 'osm_split_bottom_mode');

function syncCursor(lat, lon, source) {
  if (source !== 'top') paneTop.setCursorWgs(lat, lon);
  else paneTop.clearCursor();
  if (source !== 'bottom') paneBottom.setCursorWgs(lat, lon);
  else paneBottom.clearCursor();
}

function hideCursor(source) {
  if (source !== 'top') paneTop.clearCursor();
  if (source !== 'bottom') paneBottom.clearCursor();
}

function syncBoth(lat, lon, zoom, source) {
  if (syncing) return;
  syncing = true;
  currentWgs = [lat, lon];
  currentZoom = zoom;
  try {
    if (source !== 'top') paneTop.setWgsView(lat, lon, zoom);
    if (source !== 'bottom') paneBottom.setWgsView(lat, lon, zoom);
    updateLabel();
  } finally {
    setTimeout(() => { syncing = false; }, 15);
  }
}

// Receive live view & mouse cursor updates from native OSM / iD
window.addEventListener('message', (ev) => {
  if (!ev.data) return;
  if (ev.data.type === 'OSM_VIEW_UPDATE' && lockedToId) {
    syncBoth(ev.data.lat, ev.data.lon, ev.data.zoom, 'id');
  } else if (ev.data.type === 'OSM_MOUSE_MOVE' && lockedToId) {
    syncCursor(ev.data.lat, ev.data.lon, 'id');
  } else if (ev.data.type === 'OSM_MOUSE_LEAVE') {
    hideCursor('id');
  }
});

const ID_BRGTUN_KEY = 'osm_split_id_brgtun_enabled';
let idBrgTunEnabled = true;
try {
  const saved = localStorage.getItem(ID_BRGTUN_KEY);
  if (saved === '0') idBrgTunEnabled = false;
} catch (_e) {}

const btnBrgTun = document.getElementById('btnBrgTun');
function syncBrgTunState() {
  btnBrgTun.classList.toggle('active', idBrgTunEnabled);
  window.parent.postMessage({ type: 'ID_LABEL_TOGGLE', enabled: idBrgTunEnabled }, '*');
}
btnBrgTun.onclick = () => {
  idBrgTunEnabled = !idBrgTunEnabled;
  try { localStorage.setItem(ID_BRGTUN_KEY, idBrgTunEnabled ? '1' : '0'); } catch (_e) {}
  syncBrgTunState();
};
syncBrgTunState();

document.getElementById('btnClickJump').onclick = (e) => {
  clickToJump = !clickToJump;
  e.target.classList.toggle('active', clickToJump);
};
document.getElementById('btnLock').onclick = (e) => {
  lockedToId = !lockedToId;
  e.target.classList.toggle('active', lockedToId);
};
document.getElementById('btnSyncBack').onclick = () => {
  window.parent.postMessage({ type: 'SYNC_TO_ID', lat: currentWgs[0], lon: currentWgs[1], zoom: currentZoom }, '*');
};
