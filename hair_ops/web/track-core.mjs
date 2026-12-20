// A 3D step track (python -m hair_ops.film.track) read and timed for the browser player. No DOM, no WebGL: the arrays,
// the film's timeline and camera, where the comb, the hand, the scissors and the rods are at a moment, and the words
// that go with it. Ported from hair_ops/film/{scene,render,perm,overlay}.py; the numbers must stay the same as there.

export const CURVES_PER_ROW = 32;
export const TEX_W = 1024;                       // per-strand state textures are this wide, one texel per strand
export const FLAGS = {SELECTED: 1, CUT: 2, MOVING: 4, HELD: 8, CLIPPED: 16, PERM: 32, PERMED: 64};
const TYPES = {float32: Float32Array, int16: Int16Array, uint8: Uint8Array, uint32: Uint32Array};

// ---- small vector and matrix helpers (matrices are column-major, as WebGL wants them) --------------------------
export const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scale = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
export const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export function unit(a, fallback = [0, 0, 1]) {
  const n = Math.hypot(a[0], a[1], a[2]);
  return n > 1e-12 ? [a[0] / n, a[1] / n, a[2] / n] : fallback.slice();
}
export const ease = x => { x = Math.min(1, Math.max(0, x)); return x * x * (3 - 2 * x); };
export const clamp = (x, a, b) => Math.min(b, Math.max(a, x));

export function mul(a, b) {                      // a · b
  const out = new Float64Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
    let s = 0;
    for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
    out[c * 4 + r] = s;
  }
  return out;
}
export function identity() { const m = new Float64Array(16); m[0] = m[5] = m[10] = m[15] = 1; return m; }
export function frame(x, y, z, origin, k = 1) {  // a model matrix with these axes (scaled) and this origin
  return Float64Array.of(x[0] * k, x[1] * k, x[2] * k, 0, y[0] * k, y[1] * k, y[2] * k, 0, z[0] * k, z[1] * k, z[2] * k, 0,
                         origin[0], origin[1], origin[2], 1);
}
export function lookAt(eye, target, up = [0, 0, 1]) {
  const f = unit(sub(target, eye)), s = unit(cross(f, up), [1, 0, 0]), u = cross(s, f);
  return Float64Array.of(s[0], u[0], -f[0], 0, s[1], u[1], -f[1], 0, s[2], u[2], -f[2], 0, -dot(s, eye), -dot(u, eye), dot(f, eye), 1);
}
export function perspective(fovDeg, aspect, near, far) {
  const f = 1 / Math.tan(fovDeg * Math.PI / 360), m = new Float64Array(16);
  m[0] = f / aspect; m[5] = f; m[10] = (far + near) / (near - far); m[11] = -1; m[14] = 2 * far * near / (near - far);
  return m;
}
export function orthographic(half, near, far) {
  const m = identity();
  m[0] = m[5] = 1 / half; m[10] = -2 / (far - near); m[14] = -(far + near) / (far - near);
  return m;
}
export function project(point, mvp, width, height) {      // to canvas pixels, or null behind the camera
  const x = mvp[0] * point[0] + mvp[4] * point[1] + mvp[8] * point[2] + mvp[12];
  const y = mvp[1] * point[0] + mvp[5] * point[1] + mvp[9] * point[2] + mvp[13];
  const w = mvp[3] * point[0] + mvp[7] * point[1] + mvp[11] * point[2] + mvp[15];
  return w <= 0 ? null : [(x / w * .5 + .5) * width, (.5 - y / w * .5) * height];
}

// ---- the container ------------------------------------------------------------------------------------------
export async function inflate(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

export class Track {
  constructor(manifest, buffer) {
    if (manifest.format !== 1) throw new Error(`这份 3D 演示数据的版本（${manifest.format}）不受支持`);
    this.m = manifest; this.buffer = buffer; this.cache = new Map();
  }
  has(name) { return Object.hasOwn(this.m.arrays, name); }
  array(name) {                                  // a typed array, unpacked once
    if (!this.cache.has(name)) {
      const entry = this.m.arrays[name];
      if (!entry) throw new Error(`3D 演示数据里没有 ${name}`);
      this.cache.set(name, inflate(new Uint8Array(this.buffer, entry.offset, entry.bytes)).then(raw => {
        const Type = TYPES[entry.dtype];
        return new Type(raw.buffer, raw.byteOffset, raw.byteLength / Type.BYTES_PER_ELEMENT);
      }));
    }
    return this.cache.get(name);
  }
  shape(name) { return this.m.arrays[name].shape; }
}

// Curves come as int16 offsets from the root, delta-coded along the strand. The texture packs several strands into each row.
export function curveTexture(delta, roots, count, samples, metres) {
  const width = CURVES_PER_ROW * samples, rows = Math.ceil(count / CURVES_PER_ROW), data = new Float32Array(width * rows * 4);
  const acc = new Int16Array(3);
  for (let id = 0, i = 0; id < count; id++) {
    let at = (Math.floor(id / CURVES_PER_ROW) * width + (id % CURVES_PER_ROW) * samples) * 4;
    acc[0] = acc[1] = acc[2] = 0;
    const rx = roots[id * 4], ry = roots[id * 4 + 1], rz = roots[id * 4 + 2];
    for (let k = 0; k < samples; k++, at += 4) {
      acc[0] += delta[i++]; acc[1] += delta[i++]; acc[2] += delta[i++];          // Int16Array wraps like the encoder
      data[at] = rx + acc[0] * metres; data[at + 1] = ry + acc[1] * metres; data[at + 2] = rz + acc[2] * metres;
    }
  }
  return {data, width, rows};
}

export function strandTexture(values, count) {   // rows of four floats per strand, padded to whole texture rows
  const rows = Math.max(1, Math.ceil(count / TEX_W));
  if (values.length === rows * TEX_W * 4) return {data: values, rows};
  const data = new Float32Array(rows * TEX_W * 4);
  data.set(values.subarray(0, count * 4));
  return {data, rows};
}

// No step in progress: every strand ends at keep[i], in its settled curl where permed[i] (see render.static_state).
export function staticState(length, keep, never, permed = null, postLength = null) {
  const n = length.length, a = new Float32Array(n * 4), b = new Float32Array(n * 4), c = new Float32Array(n * 4);
  const p = permed ? new Float32Array(n * 4) : null;
  for (let i = 0; i < n; i++) {
    a[i * 4 + 3] = never;
    b[i * 4] = b[i * 4 + 1] = keep[i]; b[i * 4 + 2] = permed && permed[i] ? FLAGS.PERMED : 0; b[i * 4 + 3] = length[i];
    c[i * 4] = c[i * 4 + 1] = never; c[i * 4 + 2] = 1;
    if (p) p[i * 4 + 3] = postLength[i];
  }
  return p ? {a, b, c, p} : {a, b, c};
}

// ---- the timeline -------------------------------------------------------------------------------------------
export function stepStarts(m) {
  const starts = [];
  let t = m.constants.INTRO + m.constants.SECTIONS;
  for (const step of m.steps) { starts.push(t); t += step.duration; }
  return starts;
}

// Which beat a time falls in: intro, sections, a step (with seconds into it) or the outro.
export function moment(m, t) {
  const {INTRO, SECTIONS} = m.constants;
  if (t < INTRO) return {kind: 'intro', step: null, local: t};
  if (t < INTRO + SECTIONS) return {kind: 'sections', step: null, local: t - INTRO};
  let local = t - INTRO - SECTIONS;
  for (const step of m.steps) {
    if (local < step.duration) return {kind: 'step', step, local};
    local -= step.duration;
  }
  return {kind: 'outro', step: null, local};
}

export function cameraAt(keys, t) {              // azimuth, elevation (deg), look-at point, framed radius; eased between keys
  const pick = k => ({azimuth: k[1], elevation: k[2], target: [k[3], k[4], k[5]], framed: k[6]});
  if (t <= keys[0][0]) return pick(keys[0]);
  for (let i = 1; i < keys.length; i++) {
    const a = keys[i - 1], b = keys[i];
    if (t <= b[0]) {
      const w = ease((t - a[0]) / Math.max(b[0] - a[0], 1e-6)), mixed = a.map((v, j) => v + w * (b[j] - v));
      return pick(mixed);
    }
  }
  return pick(keys[keys.length - 1]);
}

export const FOV = 25, ROOM = 1.14;              // a little farther back than the film: captions and controls lie over the picture
export function viewOf(camera, aspect) {
  const a = camera.azimuth * Math.PI / 180, e = camera.elevation * Math.PI / 180;
  const narrow = Math.max(1, 1.25 / aspect);                    // a tall canvas: step back so the head still fits across
  const reach = camera.framed / Math.sin(FOV * Math.PI / 360) * 1.2 * ROOM * narrow;
  const outward = [Math.cos(e) * Math.cos(a), Math.cos(e) * Math.sin(a), Math.sin(e)];
  const eye = add(camera.target, scale(outward, reach)), view = lookAt(eye, camera.target);
  return {eye, outward, view, mvp: mul(perspective(FOV, aspect, reach * .08, reach * 4), view), reach};
}

// Key, fill and rim light travel with the camera, so every side of the head is lit the same way.
export function lights(m, view) {
  const {outward, view: v} = view, right = [v[0], v[4], v[8]], up = [v[1], v[5], v[9]];
  const key = unit(add(add(scale(outward, .62), scale(right, -.55)), scale(up, .62)));
  const fill = unit(add(add(scale(outward, .5), scale(right, .8)), scale(up, .1)));
  const rim = unit(add(add(scale(outward, -.8), scale(up, .55)), scale(right, .2)));
  const half = m.radius * 2.6;
  const light = mul(orthographic(half, .5, 2.5 + half), lookAt(add(m.center, scale(key, 1.5 + half * .5)), m.center, up));
  return {key, fill, rim, light, range: 2 + half};
}

// ---- passes and props ---------------------------------------------------------------------------------------
export const passAt = (C, p, nominal) => p.start + (p.clipped ? C.DROP : 0) * p.scale + nominal * p.scale;
export const passEnd = (C, p) => passAt(C, p, C.RELEASE) + .9 * p.scale + .5;
const nominal = (C, p, u) => (u - passAt(C, p, 0)) / p.scale;

// Model matrices of comb, hand and scissors halves for a pass at step-local time u (absent ones are null). The hand
// reaches in from whichever end of the finger line is farther from the camera, so it does not cover the hair.
export function props(C, p, u, kind, eye = null) {
  const tau = nominal(C, p, u), out = {comb: null, hand: null, scissors: null};
  let A = p.axis, N = p.normal;
  const D = p.hair, F = p.finger, hw = p.half_width;
  if (eye && dot(scale(A, -1), sub(eye, F)) > 0) { A = scale(A, -1); N = scale(N, -1); }
  if (kind !== 'point') {
    if (C.COMB[0] - .12 < tau && tau < C.FINGERS[1] + .25) {
      const enter = ease((tau - C.COMB[0] + .12) / .2), leave = ease((tau - C.FINGERS[1]) / .25);
      const steps = p.comb_path.length / 3, progress = ease((tau - C.COMB[0]) / (C.COMB[1] - C.COMB[0])) * (steps - 1);
      const i = Math.min(Math.floor(progress), steps - 2), w = progress - i;
      const here = [0, 1, 2].map(k => p.comb_path[i * 3 + k] * (1 - w) + p.comb_path[i * 3 + 3 + k] * w);
      out.comb = frame(A, N, D, add(here, scale(N, .06 * (1 - enter) + .09 * leave)));
    }
    if (C.FINGERS[0] < tau && tau < C.RELEASE + .4) {
      const enter = ease((tau - C.FINGERS[0]) / (C.FINGERS[1] - C.FINGERS[0])), leave = ease((tau - C.RELEASE) / .4);
      const size = clamp((2 * hw + .024) / .075, .8, 1.05);
      const knuckles = add(add(sub(F, scale(A, hw + .014)), scale(A, -(.11 * (1 - enter) + .14 * leave))), scale(D, .025 * (1 - enter) + .03 * leave));
      out.hand = frame(A, N, D, knuckles, size);
    }
  }
  if (C.CUT[0] - .3 < tau && tau < C.CUT[1] + .25) {
    const enter = ease((tau - C.CUT[0] + .3) / .3), leave = ease((tau - C.CUT[1]) / .25);
    const travel = ease((tau - C.CUT[0]) / (C.CUT[1] - C.CUT[0])), cutting = C.CUT[0] <= tau && tau <= C.CUT[1];
    const opening = (5 + (cutting ? 24 * (.5 + .5 * Math.sin(2 * Math.PI * 3.2 * tau)) : 16)) * Math.PI / 180;
    let forward, side, axis, pivot;
    if (kind === 'point') {                      // tips pointing up into the ends
      forward = scale(D, -1); side = N; axis = A;
      pivot = add(add(F, scale(D, .075 * C.SCISSORS)), scale(A, -hw + 2 * hw * travel));
    } else {
      forward = A; side = N; axis = D;
      pivot = add(add(F, scale(D, p.cut_offset + .003)), scale(A, -hw - .055 * C.SCISSORS + 2 * hw * travel));
    }
    pivot = add(pivot, scale(D, .08 * (1 - enter) + .1 * leave));
    const base = frame(forward, side, axis, pivot, C.SCISSORS);
    out.scissors = [1, -1].map(sign => {
      const c = Math.cos(sign * opening / 2), s = Math.sin(sign * opening / 2);
      const turn = identity(); turn[0] = c; turn[1] = s; turn[4] = -s; turn[5] = c;
      const lift = identity(); lift[14] = sign * .0012;
      const flip = identity(); flip[5] = sign;
      return mul(mul(mul(base, lift), turn), flip);
    });
  }
  return out;
}

export function rodCentre(rod, local) {          // a rod's centre at step-local time, or null when it is not on the head
  if (local < rod.t_wind - .08 || local > rod.t_remove + .35) return null;
  const w = ease((local - rod.t_wind) / rod.wind_time), d = rod.reach + (rod.start_arc - rod.reach) * w;
  let centre = add(add(rod.root, scale(rod.direction, d)), scale(rod.side, rod.radius));
  if (local > rod.t_remove) centre = add(centre, scale(rod.axis, (rod.half_width + .03) * ease((local - rod.t_remove) / .35)));
  return centre;
}

const COMB_COLOUR = [.025, .025, .028], BLADE = [.36, .38, .41], RING = [.07, .07, .08];

// The meshes on stage at a moment: [{mesh: 'hand' | 'comb' | 'blade' | 'ring' | 'rod', model, colour, metal, skin}].
export function stage(m, step, local, eye) {
  const C = m.constants, out = [];
  if (!step) return out;
  const put = (mesh, model, colour, metal = 0, skin = 0) => out.push({mesh, model, colour, metal, skin});
  if (step.kind === 'perm') {
    for (const rod of step.perm.rods) {
      const centre = rodCentre(rod, local);
      if (!centre) continue;
      const length = 2 * rod.half_width + .016, third = unit(cross(rod.axis, rod.side));
      put('rod', Float64Array.of(...scale(rod.axis, length), 0, ...scale(rod.side, rod.radius), 0, ...scale(third, rod.radius), 0, ...centre, 1), rod.colour);
    }
    for (const p of step.passes) {
      if (!(passAt(C, p, 0) - .2 < local && local < passAt(C, p, C.WIND[0]) + .3)) continue;
      const parts = props(C, p, local, 'held', eye);
      if (parts.comb) put('comb', parts.comb, COMB_COLOUR, .15);
      if (parts.hand && nominal(C, p, local) < C.WIND[0] + .1) put('hand', parts.hand, m.colors.skin, 0, 1);
    }
    return out;
  }
  for (const p of step.passes) {
    if (!(passAt(C, p, 0) - .2 < local && local < passEnd(C, p))) continue;
    const parts = props(C, p, local, step.kind, eye);
    if (parts.comb) put('comb', parts.comb, COMB_COLOUR, .15);
    if (parts.hand) put('hand', parts.hand, m.colors.skin, 0, 1);
    for (const half of parts.scissors || []) { put('blade', half, BLADE, 1); put('ring', half, RING, .35); }
  }
  return out;
}

// What the hair shader is told about the moment: section tint, dimming of the rest, zone colours, wet look, trim marks.
export function shading(m, at) {
  const C = m.constants, {kind, step, local} = at;
  const out = {tint: 0, dim: 1, zone: 0, wet: 0, excess: 0};
  if (kind === 'sections') out.zone = .8 * Math.min(ease((local - .3) / .8), ease((C.SECTIONS - .2 - local) / .8));
  if (!step) return out;
  if (step.beat === 'trim') out.excess = ease((local - C.STEP_INTRO + .4) / .5);
  if (step.beat === 'perm') out.wet = ease((local - step.perm.process[0]) / .8) * (1 - ease((local - step.perm.removal - 1) / 1.5));
  const enter = ease(local / 1.2), leave = ease((step.duration - local) / .9), flash = step.selected_share > .9 ? 0 : 1;
  out.tint = flash * Math.min(enter, leave) * (1 - ease((local - C.STEP_INTRO) / .8)) * .9;
  out.dim = 1 - .3 * flash * Math.min(enter, leave);
  return out;
}

// Lines, glows and labels drawn over the hair during a cut: the perimeter or guide point, the cut line at the
// fingers, the elevation of a lifted subsection.
export function guides(m, step, local) {
  const C = m.constants, G = m.colors.guide, lines = [], glows = [], labels = [];
  if (!step || step.kind === 'perm') return {lines, glows, labels};
  const strength = Math.min(ease((local - .5) / .7), ease((step.duration - .6 - local) / .6));
  if (step.guide && strength > 0) {
    if (step.guide.type === 'line') lines.push({points: step.guide.points, loop: step.guide.closed, strip: true, colour: [...G, .55 * strength], width: 2});
    else glows.push({at: step.guide.at, alpha: .95 * strength, size: 30});
  }
  for (const p of step.passes) {
    const tau = nominal(C, p, local);
    if (C.FINGERS[1] - .15 < tau && tau < C.CUT[1] + .2 && p.cuts) {
      const fade = Math.min(ease((tau - C.FINGERS[1] + .15) / .2), ease((C.CUT[1] + .2 - tau) / .2));
      const base = add(p.finger, scale(p.hair, p.cut_offset));
      lines.push({points: [...sub(base, scale(p.axis, p.half_width)), ...add(base, scale(p.axis, p.half_width))], colour: [...G, .95 * fade], width: 3});
    }
    if (p.detail && step.kind === 'held' && C.COMB[1] - .1 < tau && tau < C.RELEASE) {
      const fade = Math.min(ease((tau - C.COMB[1] + .1) / .3), ease((C.RELEASE - tau) / .3));
      const across = unit(sub(p.lift, scale(p.fall, dot(p.lift, p.fall))), p.lift), arc = [];
      for (let i = 0; i < 24; i++) {
        const a = p.elevation * Math.PI / 180 * i / 23;
        arc.push(add(p.root, scale(unit(add(scale(p.fall, Math.cos(a)), scale(across, Math.sin(a)))), .045)));
      }
      lines.push({points: [...p.root, ...add(p.root, scale(p.fall, .07))], colour: [1, 1, 1, .55 * fade], width: 1});
      lines.push({points: [...p.root, ...add(p.root, scale(p.lift, .09))], colour: [...G, .9 * fade], width: 2});
      lines.push({points: arc.flat(), strip: true, colour: [...G, .9 * fade], width: 2});
      const mid = arc[12];
      labels.push({kind: 'angle', at: add(mid, scale(unit(sub(mid, p.root)), .02)), text: `${p.elevation.toFixed(0)}°`, alpha: fade});
      labels.push({kind: 'zero', at: add(p.root, scale(p.fall, .08)), text: '0°', alpha: fade * .8});
    }
  }
  return {lines, glows, labels};
}

// ---- words ---------------------------------------------------------------------------------------------------
export function formatTime(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
export const share = value => value < .1 ? `${(value * 100).toFixed(1)}%` : `${Math.round(value * 100)}%`;

function currentPass(step, local) {              // the latest pass that has started (the first one before any has)
  let current = step.passes[0] || null;
  for (const p of step.passes) if (p.start <= local) current = p;
  return current;
}

// What is happening in a step right now, as the film's captions say it: {now, fast, swatch, clock, done: {big, lines}}.
export function stepStatus(m, step, local) {
  const C = m.constants, out = {now: '', fast: '', swatch: null, clock: '', done: null};
  const finished = local >= step.duration - C.SETTLE - .2, fast = `×${Math.round(1 / C.FAST)} 加速`;
  if (step.kind !== 'perm') {
    const current = currentPass(step, local);
    if (current && local >= C.STEP_INTRO - .2) {
      out.now = `第 ${current.index + 1} / ${step.passes.length} 片`;
      if (current.index === 0 && step.kind === 'fall' && step.passes.length > 1) out.now += '（定长度的基准）';
      if (!current.detail) out.fast = fast;
    }
    if (finished) out.done = {big: share(step.share), lines: ['的发丝被剪短', `平均剪去 ${Math.round(step.removed_mm)} mm`]};
    return out;
  }
  const perm = step.perm;
  if (perm.styling) {
    if (local >= C.STEP_INTRO - .2) out.now = '顺着目标发流吹干定型，从脸前绕头一周';
    if (finished) out.done = {big: `${Math.round(step.share * 100)}%`, lines: ['的发丝改成了目标的走向']};
    return out;
  }
  if (local < perm.wound) {
    const current = currentPass(step, local);
    if (!current || local < C.STEP_INTRO - .2) return out;
    const rod = perm.rods[current.index];
    out.now = `上卷杠 第 ${current.index + 1} / ${step.passes.length} 根 · ${rod.diameter_mm.toFixed(0)} mm`;
    out.swatch = rod.colour;
    if (!current.detail) out.fast = fast;
    return out;
  }
  if (local < perm.process[1]) {
    const elapsed = ease((local - perm.process[0]) / (perm.process[1] - perm.process[0])) * perm.time_s;
    out.now = '药水作用中';
    out.clock = `${String(Math.floor(elapsed / 60)).padStart(2, '0')}:${String(Math.floor(elapsed % 60)).padStart(2, '0')} / ${Math.round(perm.time_s / 60)} 分钟（加速）`;
    return out;
  }
  if (local < perm.rinse[1]) { out.now = '冲水 · 上中和剂 · 再冲水'; return out; }
  out.now = perm.styled ? '拆卷杠，顺着目标发流吹干定型' : '拆卷杠：后上的先拆，每一片落成卷';
  if (finished) out.done = {big: `${Math.round(step.share * 100)}%`, lines: ['的发丝烫出了卷', perm.rod_mm ? `卷杠 ${perm.rod_mm[0].toFixed(0)}–${perm.rod_mm[1].toFixed(0)} mm` : '']};
  return out;
}

// The beats of the timeline for a step list: [{kind, title, phase, start, end, step}].
export function beats(m) {
  const C = m.constants, starts = stepStarts(m), out = [];
  out.push({kind: 'intro', title: '方案总览', phase: '', start: 0, end: C.INTRO, step: null});
  out.push({kind: 'sections', title: '分区', phase: '准备', start: C.INTRO, end: C.INTRO + C.SECTIONS, step: null});
  m.steps.forEach((step, i) => out.push({kind: step.beat, title: step.title, phase: step.phase, start: starts[i], end: starts[i] + step.duration, step}));
  const end = out[out.length - 1].end;
  out.push({kind: 'outro', title: m.summary.styling_only ? '剪前 / 剪后（定型）' : m.summary.permed ? '剪烫前 / 剪烫后' : '剪前 / 剪后', phase: '完成', start: end, end: m.duration, step: null});
  return out;
}

export function beatDetail(beat) {               // one line under a step in the list
  const step = beat.step;
  if (!step) return '';
  if (beat.kind === 'styling') return `${share(step.share)} 的发丝改了走向`;
  if (beat.kind === 'perm') return `${share(step.share)} 的发丝上了卷杠`;
  return step.share > 0 ? `${share(step.share)} 的发丝 · 剪去 ${Math.round(step.removed_mm)} mm` : '';
}

// Silhouette classes (0 nothing, 1 target only, 2 prediction only, 3 both) as RGBA pixels in the report's colours.
export const MASK_COLOURS = {ground: [32, 40, 48], target: [106, 176, 236], prediction: [242, 200, 103], overlap: [238, 236, 232]};
export function maskPixels(classes) {
  const palette = [MASK_COLOURS.ground, MASK_COLOURS.target, MASK_COLOURS.prediction, MASK_COLOURS.overlap];
  const out = new Uint8ClampedArray(classes.length * 4);
  for (let i = 0; i < classes.length; i++) {
    const c = palette[classes[i] & 3];
    out[i * 4] = c[0]; out[i * 4 + 1] = c[1]; out[i * 4 + 2] = c[2]; out[i * 4 + 3] = 255;
  }
  return out;
}
