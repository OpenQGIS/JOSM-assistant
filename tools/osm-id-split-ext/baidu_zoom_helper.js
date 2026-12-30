(() => {
  // Read target zoom from #josm_z=<z> at document_start and strip hash before Baidu SPA boots
  const mHash = window.location.hash.match(/josm_z=([\d.]+)/);
  if (!mHash) return;
  const targetZ = Math.min(19, Math.max(12, parseFloat(mHash[1])));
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

  function getCurrentBaiduZoom() {
    const m = window.location.href.match(/@[-\d.]+,[-\d.]+,([\d.]+)z/);
    return m ? parseFloat(m[1]) : null;
  }

  function findZoomInButton() {
    const direct = document.querySelector(
      '[title="放大一级"], [title="放大"], .BMap_stdMpZoomIn, #zoomin, .zoom-in, [data-title="放大"]'
    );
    if (direct && direct.offsetParent !== null) return direct;

    // Fallback: locate the "+" zoom control on the right edge of the viewport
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

  function triggerZoomIn() {
    const btn = findZoomInButton();
    if (btn) {
      btn.click();
      return true;
    }
    const canvas = document.querySelector('canvas');
    if (canvas) {
      const r = canvas.getBoundingClientRect();
      canvas.dispatchEvent(new WheelEvent('wheel', {
        deltaY: -120,
        clientX: r.left + r.width / 2,
        clientY: r.top + r.height / 2,
        bubbles: true,
        cancelable: true
      }));
      return true;
    }
    return false;
  }

  function startZoomLoop() {
    let steps = 0;
    const maxSteps = 12;
    let settledSince = 0;

    const timer = setInterval(() => {
      if (cancelled || steps >= maxSteps) {
        clearInterval(timer);
        return;
      }
      const curZ = getCurrentBaiduZoom();
      // Wait until Baidu SPA finishes initial mount and exposes /@x,y,z or canvas
      if (curZ === null && settledSince < 6) {
        settledSince++;
        return;
      }
      if (curZ !== null && curZ >= targetZ - 0.6) {
        clearInterval(timer);
        return;
      }
      if (triggerZoomIn()) {
        steps++;
      }
    }, 320);
  }

  // Wait for Baidu SPA initial city-level reset to complete before stepping zoom in
  const boot = () => setTimeout(startZoomLoop, 1400);
  if (document.readyState === 'complete') boot();
  else window.addEventListener('load', boot, { once: true });
})();
