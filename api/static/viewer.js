// Page viewer. The page follows the pointer 1:1, keeps its release speed, and can be caught mid-flight.
import { icon } from './common.js';

const seen = new Map(); // zoom and position per page, kept while you work through its lines
const reduce = matchMedia('(prefers-reduced-motion: reduce)');
const project = (v) => (v / 1000) * 0.994 / (1 - 0.994);
const rubber = (over, size) => (over * size * 0.55) / (size + 0.55 * Math.abs(over));

export function mountViewer(el, src, alt, key) {
  el.innerHTML = `<img alt="" draggable="false"><div class="tools">
    <button class="iconbtn" data-z="out" aria-label="Zoom out">${icon('minus')}</button>
    <button class="iconbtn" data-z="fit" aria-label="Fit page width">${icon('fit')}</button>
    <button class="iconbtn" data-z="in" aria-label="Zoom in">${icon('plus')}</button></div>`;
  el.tabIndex = 0;
  el.setAttribute('role', 'group');
  el.setAttribute('aria-label', 'Page image. Drag or use arrow keys to move, plus and minus to zoom.');
  const img = el.querySelector('img');
  img.alt = alt;
  let s = seen.get(key) || { x: 0, y: 0, z: 1 }, raf = 0;

  const size = () => ({ W: el.clientWidth, H: el.clientHeight, h: el.clientWidth * (img.naturalHeight / img.naturalWidth || 1.4) });
  const clamp = (p) => {
    const { W, H, h } = size();
    const z = Math.min(5, Math.max(1, p.z));
    return { z, x: Math.min(0, Math.max(W - W * z, p.x)), y: Math.min(0, Math.max(Math.min(0, H - h * z), p.y)) };
  };
  const draw = () => {
    img.style.width = el.clientWidth + 'px';
    img.style.transform = `translate(${s.x}px, ${s.y}px) scale(${s.z})`;
    seen.set(key, { ...s });
  };
  const stop = () => { cancelAnimationFrame(raf); raf = 0; };
  // Critically damped spring from wherever the page is now, at the speed it is already moving.
  function spring(to, v = { x: 0, y: 0 }, response = 0.35) {
    stop();
    if (reduce.matches) { s = to; draw(); return; }
    const from = { ...s }, w = (2 * Math.PI) / response, t0 = performance.now();
    const at = (k, t) => { const d = from[k] - to[k]; return to[k] + (d + ((v[k] || 0) + w * d) * t) * Math.exp(-w * t); };
    const step = (now) => {
      const t = Math.max(0, now - t0) / 1000;
      if (t > response * 2.5) { s = to; raf = 0; draw(); return; }
      s = { x: at('x', t), y: at('y', t), z: at('z', t) };
      draw();
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  }
  function zoomed(f, cx = el.clientWidth / 2, cy = el.clientHeight / 2) {
    const z = Math.min(5, Math.max(1, s.z * f)), k = z / s.z;
    return clamp({ z, x: cx - (cx - s.x) * k, y: cy - (cy - s.y) * k });
  }

  const pts = new Map();
  let grab, trail = [], pinch;
  const local = (e) => { const r = el.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  const regrab = () => {
    const [a, b] = [...pts.values()];
    pinch = b ? { d: Math.hypot(a.x - b.x, a.y - b.y) } : null;
    if (a) grab = { x: a.x - s.x, y: a.y - s.y };
    trail = [];
  };
  el.onpointerdown = (e) => {
    if (e.target.closest('.tools') || e.button) return;
    stop();
    el.setPointerCapture(e.pointerId);
    pts.set(e.pointerId, local(e));
    regrab();
  };
  el.onpointermove = (e) => {
    if (!pts.has(e.pointerId)) return;
    pts.set(e.pointerId, local(e));
    const [a, b] = [...pts.values()];
    if (b && pinch) {
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      s = zoomed(d / pinch.d, (a.x + b.x) / 2, (a.y + b.y) / 2);
      pinch.d = d;
      grab = { x: a.x - s.x, y: a.y - s.y };
    } else {
      const raw = { x: a.x - grab.x, y: a.y - grab.y, z: s.z }, c = clamp(raw);
      s = { z: s.z, x: c.x + rubber(raw.x - c.x, el.clientWidth), y: c.y + rubber(raw.y - c.y, el.clientHeight) };
      trail.push({ t: e.timeStamp, x: a.x, y: a.y });
      if (trail.length > 6) trail.shift();
    }
    draw();
  };
  el.onpointerup = el.onpointercancel = (e) => {
    if (!pts.delete(e.pointerId)) return;
    if (pts.size) { regrab(); return; }
    const a = trail[0], b = trail.at(-1);
    const dt = a && b ? b.t - a.t : 0;
    const v = dt > 0 && e.timeStamp - b.t < 60 ? { x: (b.x - a.x) / dt * 1000, y: (b.y - a.y) / dt * 1000 } : { x: 0, y: 0 };
    spring(clamp({ z: s.z, x: s.x + project(v.x), y: s.y + project(v.y) }), v, 0.45);
  };
  el.ondblclick = (e) => { if (e.target.closest('.tools')) return; const p = local(e); spring(s.z > 1.05 ? clamp({ x: 0, y: s.y / s.z, z: 1 }) : zoomed(2.2, p.x, p.y)); };
  el.onwheel = (e) => { // pinch on a trackpad arrives as ctrl+wheel; a plain wheel keeps scrolling the console
    if (!e.ctrlKey) return;
    e.preventDefault(); stop();
    const p = local(e);
    s = zoomed(Math.exp(-e.deltaY / 150), p.x, p.y); draw();
  };
  const fit = () => spring({ x: 0, y: 0, z: 1 });
  el.onclick = (e) => {
    const z = e.target.closest('[data-z]')?.dataset.z;
    if (z) z === 'fit' ? fit() : spring(zoomed(z === 'in' ? 1.5 : 1 / 1.5));
  };
  el.onkeydown = (e) => {
    const move = { ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80] }[e.key];
    if (e.target !== el) return;
    if (move) spring(clamp({ z: s.z, x: s.x + move[0], y: s.y + move[1] }));
    else if (e.key === '+' || e.key === '=') spring(zoomed(1.5));
    else if (e.key === '-') spring(zoomed(1 / 1.5));
    else if (e.key === '0') fit();
    else return;
    e.preventDefault();
  };
  img.onload = () => { s = clamp(s); draw(); };
  img.src = src;
  const ro = new ResizeObserver(() => { if (!el.isConnected) { ro.disconnect(); return; } if (img.naturalWidth && !raf) { s = clamp(s); draw(); } });
  ro.observe(el);
}
