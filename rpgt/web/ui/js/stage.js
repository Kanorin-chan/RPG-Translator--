// The UI is laid out once at its design size (#stage, app.css --stage-w/--stage-h) and scaled
// like a picture to fit the window, centred; spare space shows the body (letterbox).
// A transform, not zoom: layout is identical at every size, and #stage becomes the containing
// block of position:fixed layers, so modals, menus, toasts and the drop veil scale with the UI.
// Mount those layers with layer(); turn viewport numbers (getBoundingClientRect, clientX) into
// stage CSS px with toStage().
const el = () => document.getElementById('stage');
let fitted = { scale: 1, x: 0, y: 0 };

export function stageSize() {
  const cs = getComputedStyle(el());
  return [parseFloat(cs.getPropertyValue('--stage-w')), parseFloat(cs.getPropertyValue('--stage-h'))];
}

export function fit() {
  const stage = el();
  if (!stage) return fitted;
  const [w, h] = stageSize();
  const scale = Math.min(innerWidth / w, innerHeight / h);
  const dpr = devicePixelRatio || 1;
  const px = (v) => Math.round(Math.max(0, v) * dpr) / dpr;   // whole device pixels: crisp edges
  const x = px((innerWidth - w * scale) / 2);
  const y = px((innerHeight - h * scale) / 2);
  stage.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
  fitted = { scale, x, y };
  return fitted;
}

export const layer = () => el() || document.body;

export function toStage(x, y) {
  const stage = el();
  const r = stage.getBoundingClientRect();
  const s = r.width / stage.offsetWidth || 1;
  return [(x - r.left) / s, (y - r.top) / s];
}

// for the smoke probe and browser checks
export const stageInfo = () => ({ ...fitted, w: innerWidth, h: innerHeight });

export function initStage() {
  let queued = false;
  addEventListener('resize', () => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; fit(); });
  });
  fit();
}
