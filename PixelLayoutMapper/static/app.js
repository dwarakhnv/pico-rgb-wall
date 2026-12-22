'use strict';
/* PixelLayoutMapper
 * Everything is stored internally in millimetres, x right, y down.
 * Component = reusable shape with LEDs in DATA ORDER (local coords, origin = centre).
 * Map instance = a placed component: position, rotation, flip, data output, group tag.
 */

// ------------------------------------------------------------------ constants
const UNITS = {mm: 1, cm: 10, m: 1000, in: 25.4};
const OUT_COLORS = ['#ef4444', '#22c55e', '#3b82f6', '#eab308', '#a855f7', '#06b6d4', '#f97316', '#ec4899'];
const PREFIX = {triangle: 'T', line: 'L', square: 'S', hexagon: 'H', polygon: 'P', circle: 'C', grid: 'G', custom: 'X'};
const POLY = {params: {side: 150, perSide: 9, corner: false, inset: 0, dir: 'cw', start: 0, rot: 0}};
const KINDS = {
  triangle: {label: 'Triangle', params: {...POLY.params, sides: 3}},
  square:   {label: 'Square', params: {...POLY.params, sides: 4}},
  hexagon:  {label: 'Hexagon', params: {...POLY.params, sides: 6, side: 100, perSide: 6}},
  polygon:  {label: 'Polygon (N sides)', params: {...POLY.params, sides: 5, side: 120, perSide: 7}},
  line:     {label: 'Line', params: {n: 19, length: 316.7}},
  circle:   {label: 'Circle / ring', params: {n: 24, radius: 80, startAngle: -90, dir: 'cw'}},
  grid:     {label: 'Grid / matrix', params: {cols: 8, rows: 8, spacing: 16.67, serpentine: true}},
  custom:   {label: 'Custom (click to add dots)', params: {closed: false}},
};
const FIELDS = {
  sides: ['Sides', 'int'], side: ['Side length', 'len'], perSide: ['LEDs per side', 'int'],
  corner: ['LED exactly on each corner', 'bool'], inset: ['LED inset from edge', 'len'],
  dir: ['Data direction', 'sel', [['cw', 'clockwise'], ['ccw', 'counter-clockwise']]],
  start: ['Data-in corner #', 'int'], rot: ['Rotate shape (°)', 'num'],
  n: ['LED count', 'int'], length: ['Length', 'len'], radius: ['Radius', 'len'],
  startAngle: ['First LED angle (°)', 'num'],
  cols: ['Columns', 'int'], rows: ['Rows', 'int'], spacing: ['LED spacing', 'len'],
  serpentine: ['Serpentine (zig-zag) wiring', 'bool'], closed: ['Closed outline through dots', 'bool'],
};
const POLY_KINDS = ['triangle', 'square', 'hexagon', 'polygon'];

// ------------------------------------------------------------------ state
const S = {
  tab: localStorage.getItem('plm.tab') || 'map',
  unit: localStorage.getItem('plm.unit') || 'cm',
  lib: {components: []},
  maps: [], mapName: null, map: null,
  sel: new Set(),          // selected instance ids (map)
  comp: null,              // selected component id
  dot: null,               // selected dot index (component editor)
  addMode: false,
  view: {map: {x: 0, y: 0, k: 2}, comp: {x: 0, y: 0, k: 2.5}},
  undo: [], redo: [],
  info: {},
};
let drag = null;
const $ = id => document.getElementById(id);
const svg = $('svg');

// ------------------------------------------------------------------ utils
const uid = () => Math.random().toString(36).slice(2, 10);
const rnd = (v, d = 2) => { const f = 10 ** d; return Math.round(v * f) / f; };
const toU = mm => rnd(mm / UNITS[S.unit], S.unit === 'mm' ? 1 : S.unit === 'm' ? 4 : 2);
const fromU = v => +v * UNITS[S.unit];
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const range = n => Array.from({length: Math.max(0, n)}, (_, i) => i);
const compById = id => S.lib.components.find(c => c.id === id);
const instById = id => S.map.instances.find(i => i.id === id);
const pts = a => a.map(p => p[0].toFixed(2) + ',' + p[1].toFixed(2)).join(' ');
const gcd = (a, b) => { a = Math.abs(a); b = Math.abs(b); while (b) [a, b] = [b, a % b]; return a; };

async function api(method, path, body) {
  const r = await fetch('/api/' + path, {method, headers: {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : (typeof body === 'string' ? body : JSON.stringify(body))});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}

// ------------------------------------------------------------------ generators
function generate(kind, p) {
  if (kind === 'line') {
    const L = +p.length, n = Math.max(1, p.n | 0);
    return {outline: [[-L / 2, 0], [L / 2, 0]], closed: false,
      leds: range(n).map(k => [-L / 2 + (k + 0.5) * L / n, 0])};
  }
  if (kind === 'circle') {
    const n = Math.max(1, p.n | 0), r = +p.radius, a0 = p.startAngle * Math.PI / 180, s = p.dir === 'ccw' ? -1 : 1;
    return {outline: range(64).map(k => [r * Math.cos(k * Math.PI / 32), r * Math.sin(k * Math.PI / 32)]), closed: true,
      leds: range(n).map(k => { const a = a0 + s * 2 * Math.PI * k / n; return [r * Math.cos(a), r * Math.sin(a)]; })};
  }
  if (kind === 'grid') {
    const c = Math.max(1, p.cols | 0), rws = Math.max(1, p.rows | 0), sp = +p.spacing;
    const w = (c - 1) * sp, h = (rws - 1) * sp, leds = [];
    for (let r = 0; r < rws; r++) for (let i = 0; i < c; i++) {
      const cc = p.serpentine && r % 2 ? c - 1 - i : i;
      leds.push([cc * sp - w / 2, r * sp - h / 2]);
    }
    const W = w / 2 + sp / 2, H = h / 2 + sp / 2;
    return {outline: [[-W, -H], [W, -H], [W, H], [-W, H]], closed: true, leds};
  }
  if (POLY_KINDS.includes(kind)) {
    const N = Math.max(3, p.sides | 0), side = +p.side, per = Math.max(1, p.perSide | 0);
    const R = side / (2 * Math.sin(Math.PI / N));
    const Ri = Math.max(0, R - (+p.inset || 0) / Math.cos(Math.PI / N));
    const base = -Math.PI / 2 + (N % 2 === 0 ? Math.PI / N : 0) + (+p.rot || 0) * Math.PI / 180;
    const ang = k => base + 2 * Math.PI * k / N;
    const st = ((p.start | 0) % N + N) % N, s = p.dir === 'ccw' ? -1 : 1;
    const seq = i => (((st + s * i) % N) + N) % N;
    const V = (rad, i) => [rad * Math.cos(ang(seq(i))), rad * Math.sin(ang(seq(i)))];
    const leds = [];
    for (let i = 0; i < N; i++) {
      const a = V(Ri, i), b = V(Ri, i + 1);
      for (let k = 0; k < per; k++) {
        const t = p.corner ? k / per : (k + 0.5) / per;
        leds.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
      }
    }
    return {outline: range(N).map(i => V(R, i)), closed: true, leds};
  }
  return null;   // custom: dots are edited by hand
}

function makeComponent(kind, name) {
  const p = JSON.parse(JSON.stringify(KINDS[kind].params));
  const c = {id: uid(), name: name || KINDS[kind].label, kind, params: p, outline: [], closed: false, leds: [], edited: false};
  const g = generate(kind, p);
  if (g) Object.assign(c, g);
  return c;
}

function regenerate(c) {
  const g = generate(c.kind, c.params);
  if (g) Object.assign(c, g, {edited: false});
}

const compOutline = c => c.kind === 'custom' ? c.leds : c.outline;
const compClosed = c => c.kind === 'custom' ? !!c.params.closed : c.closed;

// ------------------------------------------------------------------ geometry
function xf(inst, p) {
  let x = inst.flip ? -p[0] : p[0], y = p[1];
  const a = (inst.rot || 0) * Math.PI / 180, c = Math.cos(a), s = Math.sin(a);
  return [inst.x + x * c - y * s, inst.y + x * s + y * c];
}

function geomOf(inst) {
  const c = compById(inst.comp);
  if (!c) return {inst, comp: null, leds: [], outline: [[inst.x, inst.y]], closed: false};
  return {inst, comp: c, leds: c.leds.map(p => xf(inst, p)),
    outline: compOutline(c).map(p => xf(inst, p)), closed: compClosed(c)};
}

/** Geometry for every instance + global LED numbering (outputs in order, chain order within). */
function mapGeometry() {
  const G = new Map();
  for (const inst of S.map.instances) G.set(inst.id, geomOf(inst));
  let idx = 0;
  S.map.outputs.forEach((o, oi) => {
    for (const inst of chainOf(oi)) { const g = G.get(inst.id); g.start = idx; idx += g.leds.length; }
  });
  G.total = idx;
  return G;
}

const chainOf = oi => S.map.instances.filter(i => i.output === oi);
const isAssigned = i => Number.isInteger(i.output) && i.output >= 0 && i.output < S.map.outputs.length;

function bounds(points) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [x, y] of points) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
  return isFinite(x0) ? {x0, y0, x1, y1} : null;
}

function nextName(prefix) {
  let max = 0;
  const re = new RegExp('^' + prefix + '(\\d+)$');
  for (const i of S.map.instances) { const m = re.exec(i.name); if (m) max = Math.max(max, +m[1]); }
  return prefix + (max + 1);
}

// ------------------------------------------------------------------ persistence
const timers = {};
function setSaved(t) { $('saved').textContent = t; }
function scheduleSave(what) {
  setSaved('saving…');
  clearTimeout(timers[what]);
  timers[what] = setTimeout(async () => {
    try {
      if (what === 'lib') await api('PUT', 'library', S.lib);
      else if (S.mapName) await api('PUT', 'maps/' + encodeURIComponent(S.mapName), S.map);
      setSaved('saved');
    } catch (e) { setSaved('SAVE FAILED: ' + e.message); }
  }, 600);
}
async function flushSaves() {
  for (const k of Object.keys(timers)) { clearTimeout(timers[k]); delete timers[k]; }
  await api('PUT', 'library', S.lib);
  if (S.mapName) await api('PUT', 'maps/' + encodeURIComponent(S.mapName), S.map);
}

function newMap(name) {
  return {name, grid: 10, snapGrid: true, snapVertex: true, showIdx: false, showChain: true, rotStep: 15,
    outputs: [{pin: 0, max_ma: 8000}], instances: []};
}

async function openMap(name) {
  const m = await api('GET', 'maps/' + encodeURIComponent(name));
  S.map = Object.assign(newMap(name), m);
  S.mapName = name; S.sel.clear(); S.undo = []; S.redo = [];
  localStorage.setItem('plm.map', name);
  fitView('map');
  renderAll();
}

async function refreshMapList() {
  S.maps = (await api('GET', 'maps')).maps;
  $('mapSel').innerHTML = S.maps.map(n => `<option${n === S.mapName ? ' selected' : ''}>${esc(n)}</option>`).join('');
}

// ------------------------------------------------------------------ undo
function pushUndo(tab = S.tab) {
  S.undo.push({tab, s: JSON.stringify(tab === 'map' ? S.map : S.lib)});
  if (S.undo.length > 150) S.undo.shift();
  S.redo = [];
}
function applySnap(stackFrom, stackTo) {
  const e = stackFrom.pop(); if (!e) return;
  stackTo.push({tab: e.tab, s: JSON.stringify(e.tab === 'map' ? S.map : S.lib)});
  if (e.tab === 'map') { S.map = JSON.parse(e.s); scheduleSave('map'); S.sel = new Set([...S.sel].filter(instById)); }
  else { S.lib = JSON.parse(e.s); scheduleSave('lib'); if (!compById(S.comp)) S.comp = null; }
  renderAll();
}
const undo = () => applySnap(S.undo, S.redo);
const redo = () => applySnap(S.redo, S.undo);

// ------------------------------------------------------------------ view
function viewBox(v) {
  const W = svg.clientWidth || 800, H = svg.clientHeight || 600;
  return [v.x - W / 2 / v.k, v.y - H / 2 / v.k, W / v.k, H / v.k];
}
function toWorld(e) {
  const r = svg.getBoundingClientRect(), v = S.view[S.tab];
  return [v.x + (e.clientX - r.left - r.width / 2) / v.k, v.y + (e.clientY - r.top - r.height / 2) / v.k];
}
function fitView(tab = S.tab) {
  let P = [];
  if (tab === 'map' && S.map) { const G = mapGeometry(); for (const g of G.values()) P.push(...g.outline, ...g.leds); }
  if (tab === 'comp') { const c = compById(S.comp); if (c) P = [...compOutline(c), ...c.leds]; }
  const b = bounds(P), v = S.view[tab];
  if (!b) { v.x = 0; v.y = 0; v.k = tab === 'map' ? 1.5 : 2.5; renderSvg(); return; }
  const W = svg.clientWidth || 800, H = svg.clientHeight || 600;
  const w = Math.max(20, b.x1 - b.x0), h = Math.max(20, b.y1 - b.y0);
  v.k = Math.min(W / (w * 1.25), H / (h * 1.25), 40);
  v.x = (b.x0 + b.x1) / 2; v.y = (b.y0 + b.y1) / 2;
  renderSvg();
}

function gridDefs(v, step) {
  let s = step;
  while (s * v.k < 7) s *= 5;
  const S5 = s * 5;
  return `<defs>
    <pattern id="gm" width="${s}" height="${s}" patternUnits="userSpaceOnUse"><path d="M ${s} 0 L 0 0 0 ${s}" fill="none" stroke="#1a1e26" stroke-width="${1 / v.k}"/></pattern>
    <pattern id="gM" width="${S5}" height="${S5}" patternUnits="userSpaceOnUse"><rect width="${S5}" height="${S5}" fill="url(#gm)"/><path d="M ${S5} 0 L 0 0 0 ${S5}" fill="none" stroke="#252a35" stroke-width="${1 / v.k}"/></pattern>
    <marker id="arr" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#9aa3b2"/></marker>
  </defs>`;
}

// ------------------------------------------------------------------ SVG render
function renderSvg() {
  const v = S.view[S.tab], vb = viewBox(v);
  svg.setAttribute('viewBox', vb.join(' '));
  const bg = `<rect x="${vb[0]}" y="${vb[1]}" width="${vb[2]}" height="${vb[3]}" fill="url(#gM)"/>
    <path d="M${-8 / v.k} 0H${8 / v.k}M0 ${-8 / v.k}V${8 / v.k}" stroke="#3b4252" stroke-width="${1 / v.k}"/>`;
  if (S.tab === 'map') svg.innerHTML = gridDefs(v, S.map ? S.map.grid : 10) + bg + (S.map ? mapSvg(v) : '');
  else svg.innerHTML = gridDefs(v, compGrid()) + bg + compSvg(v);
  updateHud();
}

function mapSvg(v) {
  const k = v.k, m = S.map, G = mapGeometry(), out = [];
  const dotR = Math.max(2.5, 2.2 / k), fs = 11 / k;
  // chain links between consecutive pieces on the same output
  if (m.showChain) m.outputs.forEach((o, oi) => {
    const ch = chainOf(oi), col = OUT_COLORS[oi % OUT_COLORS.length];
    for (let i = 1; i < ch.length; i++) {
      const a = G.get(ch[i - 1].id).leds.at(-1), b = G.get(ch[i].id).leds[0];
      if (a && b) out.push(`<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="${col}" stroke-width="${1.5 / k}" stroke-dasharray="${5 / k} ${4 / k}" marker-end="url(#arr)" opacity=".8"/>`);
    }
  });
  for (const inst of m.instances) {
    const g = G.get(inst.id), sel = S.sel.has(inst.id);
    const col = isAssigned(inst) ? OUT_COLORS[inst.output % OUT_COLORS.length] : '#6b7280';
    const olPath = g.outline.length ? 'M' + pts(g.outline) + (g.closed ? 'Z' : '') : '';
    let s = `<g data-inst="${inst.id}" style="cursor:move">`;
    if (olPath) s += `<path d="${olPath}" fill="${g.closed ? (sel ? '#2563eb22' : '#ffffff06') : 'none'}" stroke="transparent" stroke-width="${16 / k}"/>
      <path d="${olPath}" fill="none" stroke="${sel ? '#60a5fa' : '#4b5363'}" stroke-width="${(sel ? 2 : 1.2) / k}"/>`;
    if (g.leds.length > 1) s += `<polyline points="${pts(g.leds)}" fill="none" stroke="${col}" stroke-width="${1 / k}" opacity=".35"/>`;
    g.leds.forEach((p, i) => {
      const edge = i === 0 ? '#4ade80' : i === g.leds.length - 1 ? '#f87171' : '';
      s += `<circle cx="${p[0]}" cy="${p[1]}" r="${dotR}" fill="${col}"${edge ? ` stroke="${edge}" stroke-width="${2 / k}"` : ''}/>`;
      if (m.showIdx && g.start !== undefined) s += `<text x="${p[0]}" y="${p[1] - dotR - 2 / k}" font-size="${9 / k}" fill="#cbd5e1" text-anchor="middle">${g.start + i}</text>`;
    });
    if (!g.comp) s += `<circle cx="${inst.x}" cy="${inst.y}" r="${10 / k}" fill="#7f1d1d"/>`;
    const c = bounds(g.outline.length ? g.outline : g.leds) || {x0: inst.x, x1: inst.x, y0: inst.y, y1: inst.y};
    s += `<text x="${(c.x0 + c.x1) / 2}" y="${(c.y0 + c.y1) / 2 + fs / 3}" font-size="${fs}" fill="${sel ? '#bfdbfe' : '#9aa3b2'}" text-anchor="middle" pointer-events="none">${esc(inst.name)}</text></g>`;
    out.push(s);
  }
  if (S.sel.size) {
    const P = [];
    for (const id of S.sel) { const g = G.get(id); if (g) P.push(...g.outline, ...g.leds); }
    const b = bounds(P), pad = 6 / k;
    if (b) out.push(`<rect x="${b.x0 - pad}" y="${b.y0 - pad}" width="${b.x1 - b.x0 + 2 * pad}" height="${b.y1 - b.y0 + 2 * pad}" fill="none" stroke="#60a5fa" stroke-dasharray="${4 / k}" stroke-width="${1 / k}" pointer-events="none"/>`);
  }
  return out.join('');
}

function compGrid() { const c = compById(S.comp); return (c && c.params.snap) || 5; }

function compSvg(v) {
  const c = compById(S.comp), k = v.k;
  if (!c) return '';
  const ol = compOutline(c), out = [];
  const dotR = Math.max(2.5, 2.5 / k), fs = 10 / k;
  if (ol.length > 1 && c.kind !== 'custom') out.push(`<path d="M${pts(ol)}${c.closed ? 'Z' : ''}" fill="#ffffff08" stroke="#64748b" stroke-width="${1.5 / k}"/>`);
  if (c.kind === 'custom' && c.params.closed && ol.length > 2) out.push(`<path d="M${pts(ol)}Z" fill="#ffffff08" stroke="#64748b" stroke-width="${1.2 / k}"/>`);
  if (c.leds.length > 1) out.push(`<polyline points="${pts(c.leds)}" fill="none" stroke="#9aa3b2" stroke-width="${1 / k}" opacity=".5" marker-mid="url(#arr)"/>`);
  if (POLY_KINDS.includes(c.kind) && ol.length) out.push(`<text x="${ol[0][0]}" y="${ol[0][1] - 8 / k}" font-size="${fs}" fill="#4ade80" text-anchor="middle">DATA IN</text>`);
  c.leds.forEach((p, i) => {
    const sel = i === S.dot;
    const fill = i === 0 ? '#4ade80' : i === c.leds.length - 1 ? '#f87171' : '#e5e7eb';
    out.push(`<g data-dot="${i}" style="cursor:grab"><circle cx="${p[0]}" cy="${p[1]}" r="${dotR + 4 / k}" fill="transparent"/>
      <circle cx="${p[0]}" cy="${p[1]}" r="${dotR}" fill="${fill}"${sel ? ` stroke="#facc15" stroke-width="${3 / k}"` : ''}/></g>`);
    if (dotR * k > 3 || c.leds.length < 80) out.push(`<text x="${p[0] + dotR + 2 / k}" y="${p[1] - dotR}" font-size="${fs}" fill="#cbd5e1" pointer-events="none">${i}</text>`);
  });
  return out.join('');
}

function updateHud() {
  const v = S.view[S.tab];
  let t = `zoom ${(v.k).toFixed(2)} px/mm`;
  if (S.tab === 'map' && S.map) {
    const G = mapGeometry();
    t += `   ·   ${S.map.instances.length} pieces, ${G.total} LEDs on outputs`;
    t += '\nDrag pieces · scroll = zoom · drag empty space = pan · Shift+click = multi-select · R / Shift+R rotate · F flip · arrows nudge · Ctrl+D duplicate · Del delete';
  } else {
    t += S.addMode ? '\nADD MODE: click to add a dot after the selected one (A to stop)' : '\nDrag dots · A = add-dot mode · Del = delete dot · arrows nudge · scroll = zoom';
  }
  $('hud').textContent = t;
}

// ------------------------------------------------------------------ panels
function fieldLen(label, key, val, attrs = '') {
  return `<label class="field"><span>${label} (${S.unit})</span><input type="number" step="any" data-k="${key}" data-t="len" value="${toU(val)}" ${attrs}></label>`;
}
function fieldNum(label, key, val, t = 'num') {
  return `<label class="field"><span>${label}</span><input type="number" step="${t === 'int' ? 1 : 'any'}" data-k="${key}" data-t="${t}" value="${val}"></label>`;
}
function fieldBool(label, key, val) {
  return `<label class="chk"><input type="checkbox" data-k="${key}" data-t="bool"${val ? ' checked' : ''}> ${label}</label>`;
}
function fieldText(label, key, val, list) {
  return `<label class="field"><span>${label}</span><input type="text" data-k="${key}" data-t="text" value="${esc(val || '')}"${list ? ` list="${list}"` : ''}></label>`;
}
function readField(el) {
  const t = el.dataset.t;
  if (t === 'bool') return el.checked;
  if (t === 'len') return fromU(el.value);
  if (t === 'int') return parseInt(el.value, 10) || 0;
  if (t === 'num') return parseFloat(el.value) || 0;
  return el.value;
}

function renderAll() {
  document.querySelectorAll('.tabs button').forEach(b => b.classList.toggle('act', b.dataset.tab === S.tab));
  $('mapctl').style.visibility = S.tab === 'map' ? 'visible' : 'hidden';
  $('unitSel').value = S.unit;
  if (S.tab === 'map') { renderMapLeft(); renderMapRight(); } else { renderCompLeft(); renderCompRight(); }
  renderSvg();
}

// ---------- map panels
function renderMapLeft() {
  const m = S.map, G = mapGeometry();
  let h = `<h3>Components</h3><ul class="list">` + S.lib.components.map(c =>
    `<li data-place="${c.id}" title="Click to place on the map"><span class="n">${esc(c.name)}</span><span class="c">${c.leds.length} LEDs</span><button class="sm">Place</button></li>`).join('') +
    `</ul><p class="hint">Make new shapes on the <a href="#" data-goto="comp">Components</a> tab.</p>`;
  h += `<h3>Data outputs &amp; chain order</h3>`;
  m.outputs.forEach((o, oi) => {
    const ch = chainOf(oi), n = ch.reduce((a, i) => a + G.get(i.id).leds.length, 0);
    h += `<div class="out"><div class="hd"><span class="sw" style="background:${OUT_COLORS[oi % 8]}"></span>
      GP<input type="number" data-out="${oi}" data-f="pin" value="${o.pin}" title="Pico GPIO pin">
      max A<input type="number" step="0.5" data-out="${oi}" data-f="max_a" value="${(o.max_ma || 8000) / 1000}" title="Current limit for this output">
      <span class="c">${n}</span><button class="sm ghost" data-delout="${oi}" title="Remove output">✕</button></div>
      <ul class="list">${ch.map((i, n2) => `<li data-pick="${i.id}" class="${S.sel.has(i.id) ? 'sel' : ''}">
        <span class="c">${n2 + 1}.</span><span class="n">${esc(i.name)}</span><span class="c">${G.get(i.id).start}–${G.get(i.id).start + G.get(i.id).leds.length - 1}</span>
        <button class="sm ghost" data-up="${i.id}" title="Earlier in chain">↑</button><button class="sm ghost" data-down="${i.id}" title="Later in chain">↓</button></li>`).join('')
        || '<li class="c">empty – select pieces and set their output</li>'}</ul></div>`;
  });
  const un = m.instances.filter(i => !isAssigned(i));
  if (un.length) h += `<div class="out"><div class="hd"><span class="sw" style="background:#6b7280"></span>Not connected (not exported)</div>
    <ul class="list">${un.map(i => `<li data-pick="${i.id}" class="${S.sel.has(i.id) ? 'sel' : ''}"><span class="n">${esc(i.name)}</span></li>`).join('')}</ul></div>`;
  h += `<button data-addout>+ Add data output</button><p class="hint">Total on outputs: <b>${G.total}</b> LEDs</p>`;
  $('left').innerHTML = h;
}

function groupsList() {
  return [...new Set(S.map.instances.map(i => i.group).filter(Boolean))];
}

function outputSelect(val, mixed) {
  return `<label class="field"><span>Data output</span><select data-k="output" data-t="out">
    ${mixed ? '<option value="">(mixed)</option>' : ''}
    ${S.map.outputs.map((o, oi) => `<option value="${oi}"${val === oi ? ' selected' : ''}>GP${o.pin} (output ${oi + 1})</option>`).join('')}
    <option value="-1"${!mixed && val === null ? ' selected' : ''}>Not connected</option></select></label>`;
}

function renderMapRight() {
  const m = S.map, sel = [...S.sel].map(instById).filter(Boolean);
  let h = `<datalist id="groups">${groupsList().map(g => `<option value="${esc(g)}">`).join('')}</datalist>`;
  if (sel.length === 1) {
    const i = sel[0], c = compById(i.comp), g = mapGeometry().get(i.id);
    h += `<h3>Piece</h3>` + fieldText('Name', 'name', i.name) +
      `<p class="hint">${c ? esc(c.name) + ' · ' + c.leds.length + ' LEDs' : '<span class="warn">component missing</span>'}${g.start !== undefined ? ` · LEDs ${g.start}–${g.start + g.leds.length - 1}` : ''}</p>` +
      `<div class="row">${fieldLen('X', 'x', i.x)}${fieldLen('Y', 'y', i.y)}</div>` +
      fieldNum('Rotation (°)', 'rot', rnd(i.rot, 2)) + rotButtons() + fieldBool('Mirror (flip)', 'flip', i.flip) +
      outputSelect(isAssigned(i) ? i.output : null) +
      fieldText('Group / cluster tag', 'group', i.group, 'groups') +
      `<div class="row"><button data-act="dup">Duplicate</button><button data-act="del">Delete</button></div>`;
  } else if (sel.length > 1) {
    const outs = new Set(sel.map(i => isAssigned(i) ? i.output : null));
    const grps = new Set(sel.map(i => i.group || ''));
    h += `<h3>${sel.length} pieces selected</h3>` + rotButtons() + `<p class="hint">Rotates the selection around its centre.</p>` +
      outputSelect(outs.size === 1 ? [...outs][0] : undefined, outs.size !== 1) +
      fieldText('Group / cluster tag', 'group', grps.size === 1 ? [...grps][0] : '', 'groups') +
      `<div class="row"><button data-act="dup">Duplicate</button><button data-act="del">Delete</button></div>`;
  } else {
    h += `<h3>Map settings</h3>` + fieldLen('Grid size', 'm.grid', m.grid) +
      fieldBool('Snap to grid', 'm.snapGrid', m.snapGrid) +
      fieldBool('Snap corners to other pieces', 'm.snapVertex', m.snapVertex) +
      fieldNum('Rotate step (°)', 'm.rotStep', m.rotStep) +
      fieldBool('Show LED numbers', 'm.showIdx', m.showIdx) +
      fieldBool('Show data chain arrows', 'm.showChain', m.showChain) +
      `<h3>How it works</h3><p class="hint">Click <b>Place</b> on a component, then drag it into position.
       Each placed piece moves, rotates and exports as one group. Give pieces a <b>group tag</b> to make clusters
       (e.g. <i>inner</i>, <i>outer</i>, <i>spokes</i>).<br><br>
       The chain order on the left is the order the data wire visits pieces on each pin.
       Green ring = first LED (data in), red = last.</p>`;
  }
  $('right').innerHTML = h;
}
function rotButtons() {
  return `<div class="row"><button data-rot="-60">−60°</button><button data-rot="-15">−15°</button><button data-rot="15">+15°</button><button data-rot="60">+60°</button></div>`;
}

// ---------- component panels
function renderCompLeft() {
  const used = new Set(S.map ? S.map.instances.map(i => i.comp) : []);
  $('left').innerHTML = `<h3>Library</h3><ul class="list">` + S.lib.components.map(c =>
    `<li data-comp="${c.id}" class="${c.id === S.comp ? 'sel' : ''}"><span class="n">${esc(c.name)}</span><span class="c">${c.leds.length}${used.has(c.id) ? ' · used' : ''}</span></li>`).join('') +
    `</ul><h3>New component</h3><select id="newKind">${Object.entries(KINDS).map(([k, v]) => `<option value="${k}">${v.label}</option>`).join('')}</select>
    <div class="row" style="margin-top:6px"><button id="newComp" class="pri">Create</button></div>
    <p class="hint">Components are reusable. Editing one updates every copy placed on your maps.</p>`;
}

function renderCompRight() {
  const c = compById(S.comp);
  if (!c) { $('right').innerHTML = '<p class="hint">Select or create a component.</p>'; return; }
  let h = `<h3>${esc(KINDS[c.kind].label)}</h3>` + fieldText('Name', 'c.name', c.name);
  const keys = Object.keys(KINDS[c.kind].params).filter(k => !(k === 'sides' && c.kind !== 'polygon'));
  for (const k of keys) {
    const [label, t, opts] = FIELDS[k], val = c.params[k];
    if (t === 'len') h += fieldLen(label, 'p.' + k, val);
    else if (t === 'bool') h += fieldBool(label, 'p.' + k, val);
    else if (t === 'sel') h += `<label class="field"><span>${label}</span><select data-k="p.${k}" data-t="text">${opts.map(([v, l]) => `<option value="${v}"${v === val ? ' selected' : ''}>${l}</option>`).join('')}</select></label>`;
    else h += fieldNum(label, 'p.' + k, val, t);
  }
  if (c.edited && c.kind !== 'custom') h += `<p class="warn">Dots were edited by hand. Changing a setting above regenerates them.</p>`;
  const d = c.leds.length > 1 ? c.leds.slice(1).reduce((a, p, i) => a + Math.hypot(p[0] - c.leds[i][0], p[1] - c.leds[i][1]), 0) / (c.leds.length - 1) : 0;
  h += `<p class="hint">${c.leds.length} LEDs${d ? ` · avg spacing ${toU(d)} ${S.unit} (${rnd(1000 / d, 0)} LEDs/m)` : ''}</p>`;
  h += `<h3>Dots</h3><div class="row"><button data-cact="add" class="${S.addMode ? 'on' : ''}">${S.addMode ? 'Adding… (A)' : 'Add dots (A)'}</button><button data-cact="deldot"${S.dot === null ? ' disabled' : ''}>Delete dot</button></div>
    <div class="row" style="margin-top:6px"><button data-cact="rev">Reverse order</button><button data-cact="shiftm" title="Make the previous dot the first">Start −1</button><button data-cact="shiftp" title="Make the next dot the first">Start +1</button></div>`;
  if (S.dot !== null && c.leds[S.dot]) h += `<div class="row">${fieldLen('Dot ' + S.dot + ' X', 'd.0', c.leds[S.dot][0])}${fieldLen('Y', 'd.1', c.leds[S.dot][1])}</div>`;
  h += fieldLen('Snap dots to', 'p.snap', c.params.snap || 5) +
    `<div class="row" style="margin-top:10px"><button data-cact="dup">Duplicate</button><button data-cact="clear">Clear dots</button><button data-cact="del">Delete</button></div>`;
  $('right').innerHTML = h;
}

// ------------------------------------------------------------------ actions
function placeComponent(id) {
  const c = compById(id); if (!c) return;
  pushUndo('map');
  const v = S.view.map, g = S.map.grid || 10;
  const inst = {id: uid(), name: nextName(PREFIX[c.kind] || 'X'), comp: id,
    x: Math.round(v.x / g) * g, y: Math.round(v.y / g) * g, rot: 0, flip: false,
    output: S.map.outputs.length ? 0 : null, group: ''};
  // don't drop it on top of another piece: step right until it is clear
  const others = S.map.instances.map(i => { const q = geomOf(i); return bounds([...q.outline, ...q.leds]); }).filter(Boolean);
  for (let n = 0; n < 60; n++) {
    const b = bounds([...geomOf(inst).outline, ...geomOf(inst).leds]);
    if (!b || !others.some(o => b.x0 < o.x1 && b.x1 > o.x0 && b.y0 < o.y1 && b.y1 > o.y0)) break;
    inst.x += Math.ceil((b.x1 - b.x0) / g) * g + g;
  }
  S.map.instances.push(inst);
  S.sel = new Set([inst.id]);
  scheduleSave('map'); renderAll();
}

function rotateSel(deg) {
  const sel = [...S.sel].map(instById).filter(Boolean); if (!sel.length) return;
  pushUndo('map');
  const cx = sel.reduce((a, i) => a + i.x, 0) / sel.length, cy = sel.reduce((a, i) => a + i.y, 0) / sel.length;
  const a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a);
  for (const i of sel) {
    const dx = i.x - cx, dy = i.y - cy;
    if (sel.length > 1) { i.x = rnd(cx + dx * c - dy * s, 3); i.y = rnd(cy + dx * s + dy * c, 3); }
    i.rot = rnd((((i.rot || 0) + deg) % 360 + 360) % 360, 3);
  }
  scheduleSave('map'); renderAll();
}

function dupSel() {
  const sel = [...S.sel].map(instById).filter(Boolean); if (!sel.length) return;
  pushUndo('map');
  const off = (S.map.grid || 10) * 2, ids = [];
  for (const i of sel) {
    const c = compById(i.comp);
    const n = {...i, id: uid(), name: nextName(PREFIX[c ? c.kind : 'custom'] || 'X'), x: i.x + off, y: i.y + off};
    S.map.instances.push(n); ids.push(n.id);
  }
  S.sel = new Set(ids); scheduleSave('map'); renderAll();
}

function delSel() {
  if (!S.sel.size) return;
  pushUndo('map');
  S.map.instances = S.map.instances.filter(i => !S.sel.has(i.id));
  S.sel.clear(); scheduleSave('map'); renderAll();
}

function nudgeSel(dx, dy) {
  const sel = [...S.sel].map(instById).filter(Boolean); if (!sel.length) return;
  pushUndo('map');
  for (const i of sel) { i.x = rnd(i.x + dx, 3); i.y = rnd(i.y + dy, 3); }
  scheduleSave('map'); renderSvg(); renderMapRight();
}

function moveInChain(id, dir) {
  const a = S.map.instances, i = a.findIndex(x => x.id === id); if (i < 0) return;
  const o = a[i].output;
  let j = i + dir;
  while (j >= 0 && j < a.length && a[j].output !== o) j += dir;
  if (j < 0 || j >= a.length) return;
  pushUndo('map');
  [a[i], a[j]] = [a[j], a[i]];
  scheduleSave('map'); renderAll();
}

function compAction(act) {
  const c = compById(S.comp); if (!c) return;
  if (act === 'add') { S.addMode = !S.addMode; renderCompRight(); updateHud(); return; }
  if (act === 'del') {
    const n = S.map ? S.map.instances.filter(i => i.comp === c.id).length : 0;
    if (!confirm(`Delete component "${c.name}"?${n ? `\nIt is used ${n}× on the current map.` : ''}`)) return;
    pushUndo('comp');
    S.lib.components = S.lib.components.filter(x => x !== c); S.comp = S.lib.components[0]?.id || null; S.dot = null;
  } else {
    pushUndo('comp');
    if (act === 'dup') {
      const n = JSON.parse(JSON.stringify(c)); n.id = uid(); n.name = c.name + ' copy';
      S.lib.components.push(n); S.comp = n.id;
    } else if (act === 'rev') { c.leds.reverse(); c.edited = true; }
    else if (act === 'shiftp' && c.leds.length) { c.leds.push(c.leds.shift()); c.edited = true; }
    else if (act === 'shiftm' && c.leds.length) { c.leds.unshift(c.leds.pop()); c.edited = true; }
    else if (act === 'clear') { c.leds = []; c.edited = true; S.dot = null; }
    else if (act === 'deldot' && S.dot !== null) {
      c.leds.splice(S.dot, 1); c.edited = true; S.dot = c.leds.length ? Math.min(S.dot, c.leds.length - 1) : null;
    }
  }
  scheduleSave('lib'); renderAll();
}

// ------------------------------------------------------------------ panel events
document.addEventListener('click', e => {
  const t = e.target.closest('[data-goto],[data-tab],[data-place],[data-up],[data-down],[data-pick],[data-delout],' +
    '[data-addout],[data-rot],[data-act],[data-comp],[data-cact],#newComp');
  if (!t || t.disabled) return;
  const d = t.dataset;
  if (d.goto) { e.preventDefault(); setTab(d.goto); return; }
  if (d.tab) return setTab(d.tab);
  if (d.place) return placeComponent(d.place);
  if (d.up) return moveInChain(d.up, -1);
  if (d.down) return moveInChain(d.down, 1);
  if (d.pick) { S.sel = e.shiftKey ? new Set([...S.sel, d.pick]) : new Set([d.pick]); return renderAll(); }
  if (d.delout !== undefined) {
    const oi = +d.delout; pushUndo('map');
    S.map.outputs.splice(oi, 1);
    for (const i of S.map.instances) { if (i.output === oi) i.output = null; else if (i.output > oi) i.output--; }
    scheduleSave('map'); return renderAll();
  }
  if (d.addout !== undefined) {
    pushUndo('map');
    const used = S.map.outputs.map(o => o.pin);
    let pin = 0; while (used.includes(pin)) pin++;
    S.map.outputs.push({pin, max_ma: 8000}); scheduleSave('map'); return renderAll();
  }
  if (d.rot) return rotateSel(+d.rot);
  if (d.act === 'dup') return dupSel();
  if (d.act === 'del') return delSel();
  if (d.comp) { S.comp = d.comp; S.dot = null; S.addMode = false; renderAll(); fitView('comp'); return; }
  if (d.cact) return compAction(d.cact);
  if (t.id === 'newComp') {
    pushUndo('comp');
    const kind = $('newKind').value, c = makeComponent(kind);
    const same = S.lib.components.filter(x => x.kind === kind).length;
    c.name = KINDS[kind].label.split(' (')[0] + (c.leds.length ? ' ' + c.leds.length : '') + (same ? ' #' + (same + 1) : '');
    S.lib.components.push(c); S.comp = c.id; S.dot = null; S.addMode = kind === 'custom';
    scheduleSave('lib'); renderAll(); fitView('comp');
  }
});

let fieldUndoArmed = false;
document.addEventListener('focusin', e => { if (e.target.dataset && e.target.dataset.k) fieldUndoArmed = true; });
function onField(e) {
  const el = e.target, key = el.dataset.k;
  if (el.dataset.out !== undefined) {                 // output pin / current
    const o = S.map.outputs[+el.dataset.out];
    if (el.dataset.f === 'pin') o.pin = parseInt(el.value, 10) || 0; else o.max_ma = Math.round((parseFloat(el.value) || 0) * 1000);
    scheduleSave('map'); renderSvg(); return;
  }
  if (!key) return;
  if (fieldUndoArmed) { pushUndo(S.tab); fieldUndoArmed = false; }
  const val = readField(el);
  if (S.tab === 'map') {
    if (key.startsWith('m.')) { S.map[key.slice(2)] = val; }
    else {
      const sel = [...S.sel].map(instById).filter(Boolean);
      for (const i of sel) {
        if (key === 'output') { if (el.value === '') continue; const o = +el.value; i.output = o < 0 ? null : o; }
        else if (key === 'rot') i.rot = val;
        else i[key] = val;
      }
      if (key === 'output') { renderMapLeft(); }
    }
    scheduleSave('map'); renderSvg();
    if (key === 'name' || key === 'group') renderMapLeft();
    if (e.type === 'change' && key.startsWith('m.')) renderMapRight();
  } else {
    const c = compById(S.comp); if (!c) return;
    if (key === 'c.name') c.name = val;
    else if (key.startsWith('d.') && S.dot !== null) { c.leds[S.dot][+key[2]] = val; c.edited = true; }
    else if (key.startsWith('p.')) {
      const pk = key.slice(2);
      if (pk === 'snap') c.params.snap = Math.max(0.1, val);
      else {
        if (c.edited && c.kind !== 'custom') {
          if (e.type === 'input') return;          // ask once, when the edit is finished
          if (!confirm('Regenerate the dots from these settings? Your hand edits will be lost.')) { renderCompRight(); return; }
        }
        c.params[pk] = val;
        if (c.kind !== 'custom') regenerate(c);
        if (S.dot !== null && S.dot >= c.leds.length) S.dot = null;
      }
    }
    scheduleSave('lib'); renderSvg();
    if (e.type === 'change') { renderCompLeft(); renderCompRight(); }
  }
}
document.addEventListener('input', e => { if (e.target.closest('aside') && e.target.type !== 'checkbox' && e.target.tagName !== 'SELECT') onField(e); });
document.addEventListener('change', e => { if (e.target.closest('aside')) onField(e); });

// ------------------------------------------------------------------ canvas events
svg.addEventListener('pointerdown', e => {
  if (e.button !== 0 && e.button !== 1) return;
  svg.setPointerCapture(e.pointerId);
  const w = toWorld(e), v = S.view[S.tab];
  const pan = () => { drag = {type: 'pan', sx: e.clientX, sy: e.clientY, vx: v.x, vy: v.y}; };
  if (e.button === 1) return pan();
  if (S.tab === 'map') {
    const g = e.target.closest('[data-inst]');
    if (g) {
      const id = g.dataset.inst;
      if (e.shiftKey) { S.sel.has(id) ? S.sel.delete(id) : S.sel.add(id); renderAll(); return; }
      if (!S.sel.has(id)) S.sel = new Set([id]);
      drag = {type: 'move', start: w, primary: id, moved: false, snap: JSON.stringify(S.map),
        orig: new Map([...S.sel].map(i => [i, {x: instById(i).x, y: instById(i).y}]))};
      renderAll();
    } else {
      if (!e.shiftKey && S.sel.size) { S.sel.clear(); renderAll(); }
      pan();
    }
  } else {
    const c = compById(S.comp);
    const d = e.target.closest('[data-dot]');
    if (c && d) {
      S.dot = +d.dataset.dot;
      drag = {type: 'dot', moved: false, snap: JSON.stringify(S.lib)};
      renderCompRight(); renderSvg();
    } else if (c && S.addMode) {
      pushUndo('comp');
      const sn = c.params.snap || 5, p = [rnd(Math.round(w[0] / sn) * sn, 3), rnd(Math.round(w[1] / sn) * sn, 3)];
      const at = S.dot === null ? c.leds.length : S.dot + 1;
      c.leds.splice(at, 0, p); c.edited = true; S.dot = at;
      drag = {type: 'dot', moved: true, snap: null};
      scheduleSave('lib'); renderAll();
    } else pan();
  }
});

svg.addEventListener('pointermove', e => {
  if (!drag) return;
  const v = S.view[S.tab];
  if (drag.type === 'pan') {
    v.x = drag.vx - (e.clientX - drag.sx) / v.k; v.y = drag.vy - (e.clientY - drag.sy) / v.k;
    renderSvg(); return;
  }
  const w = toWorld(e);
  if (drag.type === 'move') {
    let dx = w[0] - drag.start[0], dy = w[1] - drag.start[1];
    if (!drag.moved && Math.hypot(dx, dy) * v.k < 3) return;
    drag.moved = true;
    const m = S.map, p0 = drag.orig.get(drag.primary);
    if (m.snapGrid && !e.altKey) {
      const g = m.grid || 10;
      dx = Math.round((p0.x + dx) / g) * g - p0.x; dy = Math.round((p0.y + dy) / g) * g - p0.y;
    }
    if (m.snapVertex && !e.altKey) {
      // snap any corner of the moved piece onto any corner of a non-selected piece
      const thr = 12 / v.k, prim = instById(drag.primary);
      const mine = geomOf({...prim, x: p0.x + (w[0] - drag.start[0]), y: p0.y + (w[1] - drag.start[1])}).outline;
      let best = null;
      for (const o of m.instances) {
        if (S.sel.has(o.id)) continue;
        for (const q of geomOf(o).outline) for (const p of mine) {
          const dd = Math.hypot(q[0] - p[0], q[1] - p[1]);
          if (dd < thr && (!best || dd < best.d)) best = {d: dd, x: q[0] - p[0], y: q[1] - p[1]};
        }
      }
      if (best) { dx = w[0] - drag.start[0] + best.x; dy = w[1] - drag.start[1] + best.y; }
    }
    for (const [id, o] of drag.orig) { const i = instById(id); i.x = rnd(o.x + dx, 3); i.y = rnd(o.y + dy, 3); }
    renderSvg();
  } else if (drag.type === 'dot') {
    const c = compById(S.comp); if (!c || S.dot === null) return;
    const sn = c.params.snap || 5;
    const p = e.altKey ? w : [Math.round(w[0] / sn) * sn, Math.round(w[1] / sn) * sn];
    c.leds[S.dot] = [rnd(p[0], 3), rnd(p[1], 3)]; c.edited = true; drag.moved = true;
    renderSvg();
  }
});

svg.addEventListener('pointerup', () => {
  if (!drag) return;
  if (drag.moved && drag.snap) {
    S.undo.push({tab: drag.type === 'move' ? 'map' : 'comp', s: drag.snap}); S.redo = [];
  }
  if (drag.moved) {
    if (drag.type === 'move') { scheduleSave('map'); renderMapRight(); }
    if (drag.type === 'dot') { scheduleSave('lib'); renderCompRight(); }
  }
  drag = null;
});

svg.addEventListener('wheel', e => {
  e.preventDefault();
  const v = S.view[S.tab], w = toWorld(e), r = svg.getBoundingClientRect();
  v.k = Math.min(200, Math.max(0.05, v.k * Math.exp(-e.deltaY * 0.0015)));
  v.x = w[0] - (e.clientX - r.left - r.width / 2) / v.k;
  v.y = w[1] - (e.clientY - r.top - r.height / 2) / v.k;
  renderSvg();
}, {passive: false});

window.addEventListener('resize', renderSvg);

document.addEventListener('keydown', e => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  const ctrl = e.ctrlKey || e.metaKey, key = e.key.toLowerCase();
  if (ctrl && key === 'z' && !typing) { e.preventDefault(); return e.shiftKey ? redo() : undo(); }
  if (ctrl && key === 'y' && !typing) { e.preventDefault(); return redo(); }
  if (ctrl && key === 's') { e.preventDefault(); flushSaves().then(() => setSaved('saved')); return; }
  if (typing || !$('modal').hidden) return;
  if (key === '0') return fitView();
  if (S.tab === 'map') {
    const step = e.shiftKey ? (S.map.grid || 10) * 5 : e.altKey ? 1 : (S.map.grid || 10);
    if (key === 'delete' || key === 'backspace') { e.preventDefault(); delSel(); }
    else if (key === 'r' && !ctrl) rotateSel(e.shiftKey ? -S.map.rotStep : S.map.rotStep);
    else if (key === 'f' && !ctrl && S.sel.size) {
      pushUndo('map'); for (const id of S.sel) { const i = instById(id); i.flip = !i.flip; }
      scheduleSave('map'); renderAll();
    }
    else if (ctrl && key === 'd') { e.preventDefault(); dupSel(); }
    else if (ctrl && key === 'a') { e.preventDefault(); S.sel = new Set(S.map.instances.map(i => i.id)); renderAll(); }
    else if (key === 'escape') { S.sel.clear(); renderAll(); }
    else if (key.startsWith('arrow')) {
      e.preventDefault();
      nudgeSel(key === 'arrowleft' ? -step : key === 'arrowright' ? step : 0, key === 'arrowup' ? -step : key === 'arrowdown' ? step : 0);
    }
  } else {
    const c = compById(S.comp); if (!c) return;
    if (key === 'a') compAction('add');
    else if ((key === 'delete' || key === 'backspace') && S.dot !== null) { e.preventDefault(); compAction('deldot'); }
    else if (key === 'escape') { S.addMode = false; S.dot = null; renderAll(); }
    else if (key.startsWith('arrow') && S.dot !== null) {
      e.preventDefault(); pushUndo('comp');
      const sn = e.altKey ? 0.5 : (c.params.snap || 5), p = c.leds[S.dot];
      if (key === 'arrowleft') p[0] -= sn; if (key === 'arrowright') p[0] += sn;
      if (key === 'arrowup') p[1] -= sn; if (key === 'arrowdown') p[1] += sn;
      c.edited = true; scheduleSave('lib'); renderSvg(); renderCompRight();
    }
  }
});

function setTab(t) {
  S.tab = t; localStorage.setItem('plm.tab', t); drag = null;
  if (t === 'comp' && !compById(S.comp)) S.comp = S.lib.components[0]?.id || null;
  renderAll();
  if (t === 'comp') fitView('comp');
}

// ------------------------------------------------------------------ header
$('unitSel').onchange = e => { S.unit = e.target.value; localStorage.setItem('plm.unit', S.unit); renderAll(); };
$('undoBtn').onclick = undo;
$('redoBtn').onclick = redo;
$('fitBtn').onclick = () => fitView();
$('mapSel').onchange = async e => { await flushSaves(); await openMap(e.target.value); };
$('mapNew').onclick = async () => {
  const name = (prompt('Name for the new map:', 'Layout ' + (S.maps.length + 1)) || '').trim();
  if (!name) return;
  if (S.maps.includes(name)) return alert('A map with that name already exists.');
  await flushSaves();
  S.map = newMap(name); S.mapName = name;
  await api('PUT', 'maps/' + encodeURIComponent(name), S.map);
  await refreshMapList(); await openMap(name);
};
$('mapRename').onclick = async () => {
  const name = (prompt('Rename map to:', S.mapName) || '').trim();
  if (!name || name === S.mapName) return;
  if (S.maps.includes(name)) return alert('A map with that name already exists.');
  await flushSaves();
  const old = S.mapName; S.map.name = name; S.mapName = name;
  await api('PUT', 'maps/' + encodeURIComponent(name), S.map);
  await api('DELETE', 'maps/' + encodeURIComponent(old));
  localStorage.setItem('plm.map', name); await refreshMapList();
};
$('mapDel').onclick = async () => {
  if (!confirm(`Delete map "${S.mapName}"? This can't be undone.`)) return;
  await api('DELETE', 'maps/' + encodeURIComponent(S.mapName));
  S.mapName = null; await refreshMapList();
  if (!S.maps.length) { const m = newMap('My layout'); await api('PUT', 'maps/My%20layout', m); await refreshMapList(); }
  await openMap(S.maps[0]); await refreshMapList();
};

// ------------------------------------------------------------------ export
function buildExport(o) {
  const m = S.map, G = mapGeometry(), warn = [];
  const placed = m.instances.filter(isAssigned);
  const un = m.instances.filter(i => !isAssigned(i));
  if (un.length) warn.push(`Not connected to an output (left out): ${un.map(i => i.name).join(', ')}`);
  const names = m.instances.map(i => i.name), dups = names.filter((n, i) => names.indexOf(n) !== i);
  if (dups.length) warn.push(`Duplicate piece names: ${[...new Set(dups)].join(', ')}`);
  const missing = placed.filter(i => !compById(i.comp));
  if (missing.length) warn.push(`Missing component: ${missing.map(i => i.name).join(', ')}`);
  if (!placed.length) warn.push('Nothing to export: place pieces and connect them to an output.');

  const all = [];
  for (const i of placed) { const g = G.get(i.id); all.push(...g.leds); if (o.outline) all.push(...g.outline); }
  const b = bounds(all) || {x0: 0, y0: 0, x1: 0, y1: 0};
  const W = b.x1 - b.x0, H = b.y1 - b.y0;
  const yUp = o.origin === 'bl' || o.origin === 'cu', centre = o.origin === 'c' || o.origin === 'cu';
  const ox = centre ? (b.x0 + b.x1) / 2 : b.x0;
  const oy = centre ? (b.y0 + b.y1) / 2 : (yUp ? b.y1 : b.y0);
  const rel = p => [p[0] - ox, (p[1] - oy) * (yUp ? -1 : 1)];

  let unitMM, unitLabel, dec = o.dec;
  if (UNITS[o.unit]) { unitMM = UNITS[o.unit]; unitLabel = o.unit; }
  else if (o.unit === 'norm') { unitMM = Math.max(W, H) || 1; unitLabel = 'normalized'; dec = Math.max(dec, 4); }
  else {
    // integer grid: quantise to the resolution, then divide by the GCD of every coordinate
    const q = Math.max(0.01, o.res), ints = [];
    for (const p of all) { const r = rel(p); ints.push(Math.round(r[0] / q), Math.round(r[1] / q)); }
    const g = ints.reduce((a, v) => v ? gcd(a, v) : a, 0) || 1;
    unitMM = q * g; unitLabel = 'grid'; dec = 0;
  }
  const cv = p => { const r = rel(p); return [rnd(r[0] / unitMM, dec), rnd(r[1] / unitMM, dec)]; };

  const out = {
    format: 'pixelmap-v1', generator: 'PixelLayoutMapper', name: m.name,
    units: unitLabel, unit_mm: rnd(unitMM, 6),
    origin: {tl: 'top-left', bl: 'bottom-left', c: 'center', cu: 'center'}[o.origin], y_axis: yUp ? 'up' : 'down',
    width: rnd(W / unitMM, dec), height: rnd(H / unitMM, dec), count: 0,
    outputs: [], groups: {}, pieces: {},
  };
  let idx = 0;
  const flat = [];
  m.outputs.forEach((op, oi) => {
    const ch = chainOf(oi), start = idx;
    for (const i of ch) {
      const g = G.get(i.id), c = g.comp;
      const piece = {type: c ? c.kind : 'custom', component: c ? c.name : null, group: i.group || null,
        output: oi, start: idx, leds: g.leds.length, closed: g.closed, pixels: g.leds.map(cv)};
      if (o.outline) piece.path = g.outline.map(cv);
      out.pieces[i.name] = piece;
      if (i.group) (out.groups[i.group] = out.groups[i.group] || []).push(i.name);
      (out.groups['type:' + piece.type] = out.groups['type:' + piece.type] || []).push(i.name);
      if (o.flat) flat.push(...piece.pixels);
      idx += g.leds.length;
    }
    out.outputs.push({pin: op.pin, max_ma: op.max_ma || 8000, start, count: idx - start, chain: ch.map(i => i.name)});
  });
  out.count = idx;
  if (o.flat) out.pixels = flat;
  return {json: out, warn, W, H};
}

function prettyJSON(obj) {
  // indent objects, but keep coordinate pairs / pixel lists compact
  let s = JSON.stringify(obj, null, 1);
  s = s.replace(/\[\s+(-?[\d.e+-]+),\s+(-?[\d.e+-]+)\s+\]/g, '[$1, $2]');
  s = s.replace(/\[((?:\s*\[[^\[\]]*\],?)+)\s*\]/g, (m, inner) => '[' + inner.replace(/\s*\n\s*/g, ' ').trim() + ']');
  s = s.replace(/("chain": )\[([^\]]*)\]/g, (m, a, b) => a + '[' + b.replace(/\s*\n\s*/g, ' ').trim() + ']');
  s = s.replace(/("[^"]+": )\[\s*("[^\]]*")\s*\]/g, (m, a, b) => a + '[' + b.replace(/\s*\n\s*/g, ' ') + ']');
  return s;
}

function exOpts() {
  return {unit: $('exUnit').value, res: parseFloat($('exRes').value) || 1, origin: $('exOrigin').value,
    dec: parseInt($('exDec').value, 10) || 0, flat: $('exFlat').checked, outline: $('exOutline').checked};
}
let lastExport = '';
function refreshExport() {
  const o = exOpts();
  localStorage.setItem('plm.export', JSON.stringify(o));
  $('exResL').style.display = o.unit === 'grid' ? '' : 'none';
  const r = buildExport(o);
  lastExport = prettyJSON(r.json) + '\n';
  const j = r.json;
  $('exSummary').textContent = `${j.count} LEDs on ${j.outputs.length} output(s) · ${Object.keys(j.pieces).length} pieces · ` +
    `size ${j.width} × ${j.height} ${j.units}${j.units === 'grid' ? ` (1 unit = ${j.unit_mm} mm)` : ''} · ${(lastExport.length / 1024).toFixed(1)} KB`;
  $('exWarn').textContent = r.warn.join('\n');
  $('exText').value = lastExport;
}
$('exportBtn').onclick = () => {
  try { const o = JSON.parse(localStorage.getItem('plm.export') || 'null');
    if (o) { $('exUnit').value = o.unit; $('exRes').value = o.res; $('exOrigin').value = o.origin; $('exDec').value = o.dec; $('exFlat').checked = o.flat; $('exOutline').checked = o.outline; } } catch (e) {}
  $('exFw').style.display = S.info.firmware_dir ? '' : 'none';
  $('modal').hidden = false; refreshExport();
};
['exUnit', 'exRes', 'exOrigin', 'exDec', 'exFlat', 'exOutline'].forEach(id => $(id).addEventListener('input', refreshExport));
$('exClose').onclick = () => { $('modal').hidden = true; };
$('modal').addEventListener('click', e => { if (e.target.id === 'modal') $('modal').hidden = true; });
$('exCopy').onclick = async () => { await navigator.clipboard.writeText(lastExport); $('exCopy').textContent = 'Copied'; setTimeout(() => $('exCopy').textContent = 'Copy', 1200); };
$('exDl').onclick = () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([lastExport], {type: 'application/json'}));
  a.download = (S.mapName || 'pixelmap').replace(/[^\w.-]+/g, '_') + '.json'; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
$('exSave').onclick = async () => {
  try { const r = await api('PUT', 'exports/' + encodeURIComponent(S.mapName), lastExport); alert('Saved to\n' + r.path); }
  catch (e) { alert('Save failed: ' + e.message); }
};
$('exFw').onclick = async () => {
  if (!confirm(`Write this as layout.json in\n${S.info.firmware_dir}\n\nThe current layout.json is kept as layout.backup.json.`)) return;
  try { const r = await api('PUT', 'firmware-layout', lastExport);
    alert('Written to\n' + r.path + (r.backup ? '\n\nPrevious version: ' + r.backup : '') + '\n\nUpload it to the Pico with MicroPico.'); }
  catch (e) { alert('Failed: ' + e.message); }
};

// ------------------------------------------------------------------ start
async function init() {
  try { S.info = await api('GET', 'info'); } catch (e) { S.info = {}; }
  S.lib = await api('GET', 'library');
  if (!S.lib.components || !S.lib.components.length) {
    const t = makeComponent('triangle'); t.name = 'Triangle 27 (9/side)';
    const l = makeComponent('line'); l.name = 'Line 19';
    S.lib = {components: [t, l]};
    await api('PUT', 'library', S.lib);
  }
  await refreshMapList();
  if (!S.maps.length) { await api('PUT', 'maps/My%20layout', newMap('My layout')); await refreshMapList(); }
  const want = localStorage.getItem('plm.map');
  await openMap(S.maps.includes(want) ? want : S.maps[0]);
  await refreshMapList();
  setTab(S.tab);
}
window.addEventListener('beforeunload', () => {
  if (Object.keys(timers).length) {
    fetch('/api/library', {method: 'PUT', body: JSON.stringify(S.lib), keepalive: true});
    if (S.mapName) fetch('/api/maps/' + encodeURIComponent(S.mapName), {method: 'PUT', body: JSON.stringify(S.map), keepalive: true});
  }
});
init().catch(e => { document.body.insertAdjacentHTML('afterbegin', `<p class="warn" style="padding:10px">Start-up failed: ${esc(e.message)} – is server.py running?</p>`); });
