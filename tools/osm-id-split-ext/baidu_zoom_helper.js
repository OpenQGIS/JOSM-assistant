(() => {
  // Read target zoom from #josm_z=<z> at document_start and strip hash before Baidu SPA boots
  const mHash = window.location.hash.match(/josm_z=([\d.]+)/);
  if (!mHash) return;
  const targetZ = Math.min(18, Math.max(12, parseFloat(mHash[1])));
  if (!Number.isFinite(targetZ)) return;
  try {
    history.replaceState(null, '', window.location.pathname + window.location.search);
  } catch (_e) {}

  let cancelled = false;
  const cancel = () => { cancelled = true; };
  ['mousedown', 'touchstart', 'keydown'].forEach((evt) => {
    window.addEventListener(evt, cancel, { capture: true, once: true, passive: true });
  });
  window.addEventListener('wheel', (e) => {
    if (e.isTrusted) cancelled = true;
  }, { capture: true, passive: true });

  // Read Baidu's ACTUAL rendered zoom from the bottom-right scale bar ("2 公里", "500 米", "50 米"...)
  // Because Baidu's URL bar keeps the stale cold-load "/@x,y,17z" even when the canvas rendered at 2公里 (z12)!
  function readRealZoomFromScaleBar() {
    const els = document.querySelectorAll('div, span');
    const h = window.innerHeight, w = window.innerWidth;
    for (const el of els) {
      if (el.childElementCount > 0) continue;
      const txt = (el.textContent || '').trim();
      if (!txt || txt.length > 10) continue;
      const m = txt.match(/^(\d+)\s*(公里|米)$/);
      if (!m) continue;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      if (r.bottom < h * 0.8 || r.right < w * 0.5) continue;
      const meters = parseInt(m[1], 10) * (m[2] === '公里' ? 1000 : 1);
      if (meters > 0) {
        // Empirical exact match to Baidu scale bar:
        // 2000m -> ~11.7, 1000m -> ~12.7, 500m -> ~13.7, 200m -> ~15.0, 100m -> ~16.0, 50m -> ~17.0, 20m -> ~18.3
        return 18.3 - Math.log2(meters / 20);
      }
    }
    return null;
  }

  function findZoomInButton() {
    const direct = document.querySelector(
      '[title="放大一级"], [title="放大"], .BMap_stdMpZoomIn, #zoomin, [class*="zoom-in"], [class*="zoomIn"], [aria-label*="放大"]'
    );
    if (direct && direct.offsetParent !== null) return direct;

    // Fallback: locate a small "+" control on the right edge of the viewport
    const candidates = document.querySelectorAll('button, div, span, a');
    for (const el of candidates) {
      if (el.childElementCount > 1) continue;
      const txt = (el.textContent || '').trim();
      if (txt !== '+' && txt !== '＋') continue;
      const r = el.getBoundingClientRect();
      if (r.width >= 16 && r.width <= 52 && r.height >= 16 && r.height <= 52 && r.right > window.innerWidth * 0.8) {
        return el;
      }
    }
    return null;
  }

  function dispatchWheelZoom() {
    const canvas = document.querySelector('#map canvas, canvas');
    if (!canvas) return false;
    const r = canvas.getBoundingClientRect();
    const opts = {
      deltaY: -120,
      deltaMode: 0,
      clientX: r.left + r.width / 2,
      clientY: r.top + r.height / 2,
      bubbles: true,
      cancelable: true
    };
    canvas.dispatchEvent(new WheelEvent('wheel', opts));
    return true;
  }

  function startZoomLoop() {
    let steps = 0;
    const maxSteps = 12;
    let waitTicks = 0;
    let lastRealZ = null;
    let stuckCount = 0;
    let forceWheel = false;

    const timer = setInterval(() => {
      if (cancelled || steps >= maxSteps) {
        clearInterval(timer);
        return;
      }

      const realZ = readRealZoomFromScaleBar();
      if (realZ === null && waitTicks < 10) {
        waitTicks++;
        return;
      }

      if (realZ !== null && realZ >= targetZ - 0.4) {
        clearInterval(timer);
        return;
      }

      // If clicking button didn't change realZ after 2 attempts, switch to wheel event on canvas
      if (realZ !== null && lastRealZ !== null && Math.abs(realZ - lastRealZ) < 0.05) {
        stuckCount++;
        if (stuckCount >= 2) forceWheel = true;
      } else {
        stuckCount = 0;
      }
      lastRealZ = realZ;

      let acted = false;
      if (!forceWheel) {
        const btn = findZoomInButton();
        if (btn) {
          btn.click();
          acted = true;
        }
      }
      if (!acted) {
        acted = dispatchWheelZoom();
      }
      if (acted) steps++;
    }, 420);
  }

  // Wait for Baidu SPA initial render to settle before reading scale bar & stepping zoom
  const boot = () => setTimeout(startZoomLoop, 1500);
  if (document.readyState === 'complete') boot();
  else window.addEventListener('load', boot, { once: true });
})();
