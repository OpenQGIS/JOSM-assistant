// Background Service Worker: manages left 3/4 OSM window + top-right 1/8 AMap popup + bottom-right 1/8 Baidu popup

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
function gcj02ToBd09(lat, lon) {
  const z = Math.hypot(lon, lat) + 0.00002 * Math.sin(lat * X_PI);
  const theta = Math.atan2(lat, lon) + 0.000003 * Math.cos(lon * X_PI);
  return [z * Math.sin(theta) + 0.006, z * Math.cos(theta) + 0.0065];
}
function wgs84ToBd09(lat, lon) {
  const [gLat, gLon] = wgs84ToGcj02(lat, lon);
  return gcj02ToBd09(gLat, gLon);
}

// BD-09LL -> BD-09MC (Baidu native web URL @x,y,zz)
const LLBAND = [75, 60, 45, 30, 15, 0];
const LL2MC = [
  [-0.0015702102444, 111320.7020616939, 1704480524535203, -10338987376042340, 26112667856603880, -35149669176653700, 26595700718403920, -10725012454188240, 1800819912950474, 82.5],
  [0.0008277824516172526, 111320.7020463578, 647795574.6671607, -4082003173.641316, 10774905663.51142, -15171875531.51559, 12053065338.62167, -5124939663.577472, 913311935.9512032, 67.5],
  [0.00337398766765, 111320.7020202162, 4481351.045890365, -23393751.19931662, 79682215.47186455, -115964993.2797253, 97236711.15602145, -43661946.33752821, 8477230.501135234, 52.5],
  [0.00220636496208, 111320.7020209128, 51751.86112841131, 3796837.749470245, 992013.7397791013, -1221952.21711287, 1340652.697009075, -620943.6990984312, 144416.9293806241, 37.5],
  [-0.0003441963504368392, 111320.7020576856, 278.2353980772752, 2485758.690035394, 6070.750963243378, 54821.18345352118, 9540.606633304236, -2710.55326746645, 1405.483844121726, 22.5],
  [-0.0003218135878613132, 111320.7020701615, 0.00369383431289, 823725.6402795718, 0.46104986909093, 2351.343141331292, 1.58060784298199, 8.77738589078284, 0.37238884252424, 7.45]
];
function bd09llToMc(lat, lon) {
  let c = LL2MC[5];
  for (let i = 0; i < LLBAND.length; i++) {
    if (Math.abs(lat) >= LLBAND[i]) { c = LL2MC[i]; break; }
  }
  const rx = c[0] + c[1] * Math.abs(lon);
  const cc = Math.abs(lat) / c[9];
  const ry = c[2] + c[3]*cc + c[4]*cc*cc + c[5]*Math.pow(cc,3) + c[6]*Math.pow(cc,4) + c[7]*Math.pow(cc,5) + c[8]*Math.pow(cc,6);
  return [lon < 0 ? -rx : rx, lat < 0 ? -ry : ry];
}

function buildUrls(lat, lon, zoom) {
  const [gLat, gLon] = wgs84ToGcj02(lat, lon);
  const [bLat, bLon] = wgs84ToBd09(lat, lon);
  const [mcX, mcY] = bd09llToMc(bLat, bLon);
  const zBd = Math.min(19, Math.max(10, Math.round((zoom || 16) + 1)));

  // AMap official web marker (auto-loads latest interactive ditu.amap.com with pin)
  const amapUrl = `https://uri.amap.com/marker?position=${gLon.toFixed(6)},${gLat.toFixed(6)}&name=OSM%E4%B8%AD%E5%BF%83&coordinate=gaode&callnative=0`;
  // Baidu official interactive web map (supports direct POI click + Baidu Street View)
  const baiduUrl = `https://map.baidu.com/@${mcX.toFixed(2)},${mcY.toFixed(2)},${zBd}z`;
  return { amapUrl, baiduUrl };
}

let state = {
  amapWinId: null,
  amapTabId: null,
  baiduWinId: null,
  baiduTabId: null,
};

async function isWindowAlive(winId) {
  if (!winId) return false;
  try {
    await chrome.windows.get(winId);
    return true;
  } catch {
    return false;
  }
}

async function openOrTilePopups(senderTab, lat, lon, zoom, scr) {
  const { amapUrl, baiduUrl } = buildUrls(lat, lon, zoom);
  const availLeft = Math.round(scr.availLeft || 0);
  const availTop = Math.round(scr.availTop || 0);
  const availW = Math.round(scr.availWidth || 1920);
  const availH = Math.round(scr.availHeight || 1040);

  const leftW = Math.round(availW * 0.74);
  const rightW = availW - leftW;
  const halfH = Math.round(availH * 0.5);

  // 1. Place current OSM browser window on left 3/4
  if (senderTab && senderTab.windowId) {
    try {
      await chrome.windows.update(senderTab.windowId, {
        state: "normal",
        left: availLeft,
        top: availTop,
        width: leftW,
        height: availH,
      });
    } catch (_e) {}
  }

  // 2. Top-right 1/8: AMap official web popup
  if (await isWindowAlive(state.amapWinId)) {
    await chrome.windows.update(state.amapWinId, {
      left: availLeft + leftW,
      top: availTop,
      width: rightW,
      height: halfH,
    });
    if (state.amapTabId) await chrome.tabs.update(state.amapTabId, { url: amapUrl });
  } else {
    const win = await chrome.windows.create({
      url: amapUrl,
      type: "popup",
      left: availLeft + leftW,
      top: availTop,
      width: rightW,
      height: halfH,
      focused: false,
    });
    state.amapWinId = win.id;
    state.amapTabId = win.tabs && win.tabs[0] ? win.tabs[0].id : null;
  }

  // 3. Bottom-right 1/8: Baidu official web popup
  if (await isWindowAlive(state.baiduWinId)) {
    await chrome.windows.update(state.baiduWinId, {
      left: availLeft + leftW,
      top: availTop + halfH,
      width: rightW,
      height: availH - halfH,
    });
    if (state.baiduTabId) await chrome.tabs.update(state.baiduTabId, { url: baiduUrl });
  } else {
    const win = await chrome.windows.create({
      url: baiduUrl,
      type: "popup",
      left: availLeft + leftW,
      top: availTop + halfH,
      width: rightW,
      height: availH - halfH,
      focused: false,
    });
    state.baiduWinId = win.id;
    state.baiduTabId = win.tabs && win.tabs[0] ? win.tabs[0].id : null;
  }

  // Keep focus on OSM window
  if (senderTab && senderTab.windowId) {
    try { await chrome.windows.update(senderTab.windowId, { focused: true }); } catch (_e) {}
  }
}

async function syncPopupsOnly(lat, lon, zoom) {
  const { amapUrl, baiduUrl } = buildUrls(lat, lon, zoom);
  let synced = 0;
  if (await isWindowAlive(state.amapWinId) && state.amapTabId) {
    await chrome.tabs.update(state.amapTabId, { url: amapUrl });
    synced++;
  }
  if (await isWindowAlive(state.baiduWinId) && state.baiduTabId) {
    await chrome.tabs.update(state.baiduTabId, { url: baiduUrl });
    synced++;
  }
  return synced;
}

async function closePopups(senderTab) {
  if (await isWindowAlive(state.amapWinId)) {
    try { await chrome.windows.remove(state.amapWinId); } catch (_e) {}
  }
  if (await isWindowAlive(state.baiduWinId)) {
    try { await chrome.windows.remove(state.baiduWinId); } catch (_e) {}
  }
  state = { amapWinId: null, amapTabId: null, baiduWinId: null, baiduTabId: null };
  if (senderTab && senderTab.windowId) {
    try { await chrome.windows.update(senderTab.windowId, { state: "maximized" }); } catch (_e) {}
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return;
  if (msg.type === "OPEN_TILE_POPUPS") {
    openOrTilePopups(sender.tab, msg.lat, msg.lon, msg.zoom, msg.screen || {})
      .then(() => sendResponse({ ok: true }))
      .catch((e) => sendResponse({ ok: false, err: String(e) }));
    return true;
  }
  if (msg.type === "SYNC_POPUPS") {
    syncPopupsOnly(msg.lat, msg.lon, msg.zoom)
      .then((n) => sendResponse({ ok: true, count: n }))
      .catch((e) => sendResponse({ ok: false, err: String(e) }));
    return true;
  }
  if (msg.type === "CLOSE_POPUPS") {
    closePopups(sender.tab)
      .then(() => sendResponse({ ok: true }))
      .catch((e) => sendResponse({ ok: false, err: String(e) }));
    return true;
  }
});

// Keyboard shortcut Alt+S: ask active OSM tab for current coords and sync both popups
chrome.commands.onCommand.addListener(async (command) => {
  if (command !== "sync-views") return;
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tabs[0]) return;
  chrome.tabs.sendMessage(tabs[0].id, { type: "TRIGGER_SYNC_FROM_SHORTCUT" });
});
