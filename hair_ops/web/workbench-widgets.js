// Pure math helpers and haircut-native UI widgets for HAIR LAB workbench.

export const REGION_ITEMS = [
  ['all', '整顶'],
  ['front', '前区'],
  ['back', '后区'],
  ['left', '左区'],
  ['right', '右区'],
];

/** Clamp a numeric value safely into [min, max]. */
export function clampRange(value, min, max) {
  const n = Number(value);
  if (!Number.isFinite(n)) return min;
  return Math.max(min, Math.min(max, n));
}

/** Magnetic detent snap when value is within threshold of a preset stop. */
export function snapValue(value, stops = [], threshold = 2.5) {
  for (const stop of stops) {
    if (Math.abs(value - stop) <= threshold) return stop;
  }
  return value;
}

/** Normalize a value into [0, 1] across [min, max]. */
export function ratioForValue(value, min, max) {
  if (max <= min) return 0;
  return clampRange((value - min) / (max - min), 0, 1);
}

/** Map a [0, 1] ratio into [min, max] quantized to step. */
export function valueForRatio(ratio, min, max, step = 1) {
  const r = clampRange(ratio, 0, 1);
  const raw = min + r * (max - min);
  const stepped = Math.round(raw / step) * step;
  const decimals = String(step).includes('.') ? String(step).split('.')[1].length : 0;
  return clampRange(Number(stepped.toFixed(decimals)), min, max);
}

/**
 * Compute magnetic edge-snapping target offsets for draggable left/right panels.
 * @returns {{ snappedSide: 'left'|'right', targetX: number, targetY: number, snapLeft: boolean, snapRight: boolean }}
 */
export function computeEdgeSnap(homeLeft, dragX, dragY, panelW, panelH, vw, vh, threshold = 92) {
  const liveLeft = homeLeft + dragX;
  const liveRight = liveLeft + panelW;
  const snapLeft = liveLeft <= threshold;
  const snapRight = !snapLeft && (vw - liveRight) <= threshold;

  let targetX = dragX;
  let snappedSide = (liveLeft + panelW * 0.5) < vw * 0.5 ? 'left' : 'right';
  if (snapLeft) {
    targetX = 16 - homeLeft;
    snappedSide = 'left';
  } else if (snapRight) {
    targetX = (vw - 16 - panelW) - homeLeft;
    snappedSide = 'right';
  }

  let targetY = dragY;
  if (Math.abs(targetY) <= 36) {
    targetY = 0;
  } else {
    const minTopY = 16 - 80;
    const maxBotY = Math.max(minTopY, vh - 20 - panelH - 80);
    targetY = clampRange(targetY, minTopY, maxBotY);
  }

  return { snappedSide, targetX, targetY, snapLeft, snapRight };
}

/** Build SVG path strings for the 3-segment perm strand preview diagram. */
export function permStrandPaths(rodMm, rootProtectMm = 20, tipZoneMm = 60, totalHeight = 128) {
  const rod = clampRange(rodMm || 24, 4, 150);
  const prot = clampRange(rootProtectMm ?? 20, 0, 120);
  const tip = clampRange(tipZoneMm ?? 60, 10, 140);
  const protY = 8 + (prot / 120) * totalHeight * 0.65;
  const curlStartY = Math.max(protY + 8, 8 + totalHeight - (tip / 120) * totalHeight * 0.72);
  const endY = 8 + totalHeight;
  const rootPath = `M 36 8 L 36 ${Math.round(curlStartY)}`;

  const freq = clampRange(95 / rod, 2.0, 8.5);
  const amp = clampRange(6 + rod * 0.30, 7, 17);
  let curlPath = `M 36 ${curlStartY.toFixed(1)}`;
  for (let y = curlStartY; y <= endY; y += 2) {
    const t = (y - curlStartY) / Math.max(1, endY - curlStartY);
    const x = 36 + Math.sin(t * freq * Math.PI * 2) * amp * Math.min(1, t * 2);
    curlPath += ` L ${x.toFixed(1)} ${y.toFixed(1)}`;
  }
  return { rootPath, curlPath };
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

/** Interactive top-down Salon Head-Partition SVG Map + region pills. */
export function createHeadPartitionMap({ regions = ['all'], onToggle }) {
  const root = el('div', 'head-map-row');
  const svg = svgEl('svg', { class: 'head-partition-svg', viewBox: '0 0 100 100', 'aria-label': '头模分区图' });
  const parts = [
    ['front', 'M 50 50 L 22 22 A 40 40 0 0 1 78 22 Z', '前', 50, 21],
    ['right', 'M 50 50 L 78 22 A 40 40 0 0 1 78 78 Z', '右', 79, 50],
    ['back', 'M 50 50 L 78 78 A 40 40 0 0 1 22 78 Z', '后', 50, 79],
    ['left', 'M 50 50 L 22 78 A 40 40 0 0 1 22 22 Z', '左', 21, 50],
  ];
  const zoneNodes = new Map();
  for (const [key, d, label, tx, ty] of parts) {
    const p = svgEl('path', { class: 'part-zone', 'data-part': key, d, role: 'button', tabindex: '0', 'aria-label': `${label}区` });
    p.addEventListener('click', () => onToggle(key));
    p.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onToggle(key); } });
    const t = svgEl('text', { class: 'part-label', x: tx, y: ty });
    t.textContent = label;
    svg.append(p, t);
    zoneNodes.set(key, p);
  }
  const center = svgEl('circle', { class: 'part-zone', 'data-part': 'all', cx: 50, cy: 50, r: 16, role: 'button', tabindex: '0', 'aria-label': '整顶头发' });
  center.addEventListener('click', () => onToggle('all'));
  center.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onToggle('all'); } });
  const centerText = svgEl('text', { class: 'part-label', x: 50, y: 50 });
  centerText.textContent = '整顶';
  svg.append(center, centerText);
  zoneNodes.set('all', center);

  const pills = el('div', 'region-pills');
  pills.setAttribute('role', 'group');
  pills.setAttribute('aria-label', '快捷分区');
  const pillNodes = new Map();
  for (const [key, label] of REGION_ITEMS) {
    const btn = el('button', 'region-pill', label);
    btn.type = 'button';
    btn.dataset.region = key;
    btn.addEventListener('click', () => onToggle(key));
    pills.append(btn);
    pillNodes.set(key, btn);
  }

  root.append(svg, pills);

  function update(activeRegions) {
    const list = activeRegions?.length ? activeRegions : ['all'];
    for (const [k, node] of zoneNodes) node.setAttribute('aria-pressed', String(list.includes(k)));
    for (const [k, node] of pillNodes) node.setAttribute('aria-pressed', String(list.includes(k)));
  }
  update(regions);

  return { el: root, update };
}

/** Carbon Barber Comb-Teeth Precision Ruler with magnetic preset detents. */
export function createCombRuler({
  label,
  value,
  trackMin = 40,
  trackMax = 220,
  unit = 'mm',
  step = 1,
  presets = [],
  explain,
  onPreview,
  onCommit,
}) {
  const wrap = el('div', 'widget-block');
  const head = el('div', 'insp-label-row');
  const lbl = el('span', 'insp-label', label);
  const readout = el('span', 'insp-value');
  head.append(lbl, readout);

  const ruler = el('div', 'comb-ruler');
  ruler.setAttribute('role', 'slider');
  ruler.tabIndex = 0;
  ruler.setAttribute('aria-label', label);
  ruler.setAttribute('aria-valuemin', String(trackMin));
  ruler.setAttribute('aria-valuemax', String(trackMax));

  const spine = el('div', 'comb-spine');
  const teethHost = el('div', 'comb-teeth');
  const teeth = [];
  for (let i = 0; i < 29; i++) {
    const t = el('span', 'comb-tooth' + (i % 7 === 0 ? ' major' : ''));
    teethHost.append(t);
    teeth.push(t);
  }
  const cursor = el('div', 'comb-cursor');
  cursor.append(el('div', 'comb-notch'), el('div', 'comb-notch-line'));
  ruler.append(spine, teethHost, cursor);

  const chipsRow = el('div', 'preset-chips');
  const chipNodes = [];
  const stopValues = presets.map(p => p.value);
  for (const p of presets) {
    const b = el('button', 'preset-chip', p.label);
    b.type = 'button';
    b.addEventListener('click', () => {
      current = p.value;
      syncVisual(current);
      onCommit?.(current);
    });
    chipsRow.append(b);
    chipNodes.push([b, p.value]);
  }

  const explainEl = explain ? el('p', 'hint diy-value-explanation') : null;
  if (explainEl) explainEl.setAttribute('aria-live', 'polite');

  wrap.append(head, ruler);
  if (presets.length) wrap.append(chipsRow);
  if (explainEl) wrap.append(explainEl);

  let current = Number(value);

  function syncVisual(v) {
    const clamped = clampRange(v, trackMin, trackMax);
    const ratio = ratioForValue(clamped, trackMin, trackMax);
    const outOfRange = v < trackMin || v > trackMax;
    readout.textContent = `${Number(v.toFixed(1))} ${unit}${outOfRange ? ' (精调数值)' : ''}`;
    ruler.setAttribute('aria-valuenow', String(v));
    const width = ruler.clientWidth || 240;
    cursor.style.left = `${10 + ratio * Math.max(40, width - 20)}px`;
    const activeIdx = Math.round(ratio * (teeth.length - 1));
    teeth.forEach((t, i) => t.classList.toggle('is-near', Math.abs(i - activeIdx) <= 1));
    for (const [b, pv] of chipNodes) b.setAttribute('aria-pressed', String(v === pv));
    if (explainEl) explainEl.textContent = explain(v);
  }

  requestAnimationFrame(() => syncVisual(current));

  let dragging = false;
  function updateFromPointer(clientX) {
    const rect = ruler.getBoundingClientRect();
    const ratio = (clientX - rect.left - 10) / Math.max(1, rect.width - 20);
    let next = valueForRatio(ratio, trackMin, trackMax, step);
    next = snapValue(next, stopValues, (trackMax - trackMin) * 0.015);
    current = next;
    syncVisual(current);
    onPreview?.(current);
  }

  ruler.addEventListener('pointerdown', e => {
    dragging = true;
    ruler.setPointerCapture(e.pointerId);
    updateFromPointer(e.clientX);
  });
  ruler.addEventListener('pointermove', e => {
    if (dragging) updateFromPointer(e.clientX);
  });
  const finish = () => {
    if (!dragging) return;
    dragging = false;
    onCommit?.(current);
  };
  ruler.addEventListener('pointerup', finish);
  ruler.addEventListener('pointercancel', finish);
  ruler.addEventListener('keydown', e => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
      e.preventDefault();
      current = clampRange(current - step * 2, trackMin, trackMax);
      syncVisual(current);
      onCommit?.(current);
    } else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
      e.preventDefault();
      current = clampRange(current + step * 2, trackMin, trackMax);
      syncVisual(current);
      onCommit?.(current);
    }
  });

  return {
    el: wrap,
    update(v) { current = Number(v); syncVisual(current); },
  };
}

/** Tilt Shear Horizon widget for cut_plane front/back slope. */
export function createTiltHorizon({ value = 0, min = -2, max = 2, onPreview, onCommit }) {
  const wrap = el('div', 'widget-block');
  const head = el('div', 'insp-label-row');
  const lbl = el('span', 'insp-label', '前后剪线斜率（斜率仪）');
  const readout = el('span', 'insp-value');
  head.append(lbl, readout);

  const box = el('div', 'horizon-box');
  const svg = svgEl('svg', { width: 72, height: 42, viewBox: '0 0 72 42', 'aria-hidden': 'true' });
  svg.append(
    svgEl('circle', { cx: 36, cy: 13, r: 8, fill: 'var(--ink-muted)', opacity: '0.35' }),
    svgEl('path', { d: 'M25,17 Q22,33 20,38 M47,17 Q50,33 52,38', stroke: 'var(--ink-secondary)', 'stroke-width': 2, fill: 'none' }),
  );
  const line = svgEl('line', { x1: 8, y1: 28, x2: 64, y2: 28, stroke: 'var(--accent)', 'stroke-width': 2, 'stroke-dasharray': '4 3' });
  svg.append(line);

  const slider = el('input', 'studio-range');
  slider.type = 'range';
  slider.min = String(min);
  slider.max = String(max);
  slider.step = '0.05';
  slider.value = String(value);
  slider.setAttribute('aria-label', '前后剪线斜率');

  box.append(svg, slider);
  wrap.append(head, box);

  function syncVisual(v) {
    const num = Number(v);
    const desc = Math.abs(num) < 0.04 ? '齐平' : num > 0 ? '前长后短' : '前短后长';
    readout.textContent = `${num.toFixed(2)} · ${desc}`;
    const dy = clampRange(num, -1.5, 1.5) * 8;
    line.setAttribute('y1', String((28 - dy).toFixed(1)));
    line.setAttribute('y2', String((28 + dy).toFixed(1)));
  }
  syncVisual(value);

  slider.addEventListener('input', () => {
    syncVisual(slider.value);
    onPreview?.(Number(slider.value));
  });
  slider.addEventListener('change', () => onCommit?.(Number(slider.value)));

  return {
    el: wrap,
    update(v) { slider.value = String(v); syncVisual(v); },
  };
}

/** Semicircular 0-180° Elevation Protractor for cut_lifted. */
export function createElevationProtractor({ value = 90, presets = [45, 90, 135], onPreview, onCommit }) {
  const wrap = el('div', 'widget-block');
  const head = el('div', 'insp-label-row');
  const lbl = el('span', 'insp-label', '提拉角度 · 分度盘');
  const readout = el('span', 'insp-value');
  head.append(lbl, readout);

  const box = el('div', 'protractor-wrap');
  const svg = svgEl('svg', { class: 'protractor-svg', viewBox: '0 0 240 142', role: 'slider', tabindex: '0', 'aria-label': '提拉角度', 'aria-valuemin': 0, 'aria-valuemax': 180 });
  svg.append(
    svgEl('path', { d: 'M 35 122 A 85 85 0 0 1 205 122', fill: 'none', stroke: 'var(--border-strong)', 'stroke-width': 1.5, 'stroke-dasharray': '3 3' }),
    svgEl('path', { d: 'M 35 122 A 85 85 0 0 1 205 122', fill: 'none', stroke: 'var(--accent)', 'stroke-width': 2, opacity: '0.28' }),
    svgEl('path', { d: 'M 96 132 Q 120 108 144 132', fill: 'var(--glass-subtle)', stroke: 'var(--border-strong)', 'stroke-width': 1.5 }),
    svgEl('circle', { cx: 120, cy: 122, r: 4, fill: 'var(--ink-muted)' }),
  );
  const strand = svgEl('line', { x1: 120, y1: 122, x2: 120, y2: 37, stroke: 'var(--accent)', 'stroke-width': 4, 'stroke-linecap': 'round' });
  const shear = svgEl('line', { x1: 100, y1: 37, x2: 140, y2: 37, stroke: 'var(--mint)', 'stroke-width': 2, 'stroke-dasharray': '3 2' });
  const knob = svgEl('circle', { cx: 120, cy: 37, r: 8, fill: 'var(--accent)', stroke: 'var(--stage-bg-edge)', 'stroke-width': 2 });
  svg.append(strand, shear, knob);

  const chips = el('div', 'preset-chips');
  const chipNodes = [];
  for (const deg of presets) {
    const b = el('button', 'preset-chip', `${deg}°`);
    b.type = 'button';
    b.addEventListener('click', () => {
      current = deg;
      syncVisual(deg);
      onCommit?.(deg);
    });
    chips.append(b);
    chipNodes.push([b, deg]);
  }
  const explain = el('p', 'hint diy-value-explanation');

  box.append(svg, chips);
  wrap.append(head, box, explain);

  let current = clampRange(value, 0, 180);
  function syncVisual(deg) {
    const d = clampRange(deg, 0, 180);
    const tier = d < 45 ? '低层次' : d < 115 ? '均等层次' : '高层次';
    readout.textContent = `${Math.round(d)}° · ${tier}`;
    svg.setAttribute('aria-valuenow', String(Math.round(d)));
    const rad = ((180 - d) * Math.PI) / 180;
    const x = 120 + Math.cos(rad) * 85;
    const y = 122 - Math.sin(rad) * 85;
    strand.setAttribute('x2', x.toFixed(1));
    strand.setAttribute('y2', y.toFixed(1));
    knob.setAttribute('cx', x.toFixed(1));
    knob.setAttribute('cy', y.toFixed(1));
    const nx = -Math.sin(rad) * 18, ny = -Math.cos(rad) * 18;
    shear.setAttribute('x1', (x - nx).toFixed(1));
    shear.setAttribute('y1', (y - ny).toFixed(1));
    shear.setAttribute('x2', (x + nx).toFixed(1));
    shear.setAttribute('y2', (y + ny).toFixed(1));
    for (const [b, pd] of chipNodes) b.setAttribute('aria-pressed', String(Math.round(d) === pd));
    explain.textContent = `当前提拉 ${Math.round(d)}°。0° 沿下垂方向，90° 朝头皮外提起，180° 向上梳。`;
  }
  syncVisual(current);

  let dragging = false;
  function updateFromPointer(cx, cy) {
    const r = svg.getBoundingClientRect();
    const px = ((cx - r.left) / Math.max(1, r.width)) * 240;
    const py = ((cy - r.top) / Math.max(1, r.height)) * 142;
    let deg = 180 - (Math.atan2(122 - py, px - 120) * 180) / Math.PI;
    if (deg > 270) deg = 0;
    current = Math.round(snapValue(clampRange(deg, 0, 180), presets, 4));
    syncVisual(current);
    onPreview?.(current);
  }
  svg.addEventListener('pointerdown', e => { dragging = true; svg.setPointerCapture(e.pointerId); updateFromPointer(e.clientX, e.clientY); });
  svg.addEventListener('pointermove', e => { if (dragging) updateFromPointer(e.clientX, e.clientY); });
  const end = () => { if (!dragging) return; dragging = false; onCommit?.(current); };
  svg.addEventListener('pointerup', end);
  svg.addEventListener('pointercancel', end);
  svg.addEventListener('keydown', e => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') { e.preventDefault(); current = clampRange(current - 5, 0, 180); syncVisual(current); onCommit?.(current); }
    else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') { e.preventDefault(); current = clampRange(current + 5, 0, 180); syncVisual(current); onCommit?.(current); }
  });

  return { el: wrap, update(v) { current = clampRange(v, 0, 180); syncVisual(current); } };
}

/** Thinning Shear Density Widget with live 24-strand airy swatch. */
export function createThinningWidget({ value = 20, presets = [10, 20, 35], onPreview, onCommit }) {
  const wrap = el('div', 'widget-block');
  const head = el('div', 'insp-label-row');
  const lbl = el('span', 'insp-label', '牙剪打薄比例');
  const readout = el('span', 'insp-value');
  head.append(lbl, readout);

  const slider = el('input', 'studio-range');
  slider.type = 'range';
  slider.min = '0';
  slider.max = '100';
  slider.step = '1';
  slider.value = String(value);
  slider.setAttribute('aria-label', '随机打薄比例');

  const previewBox = el('div', 'thin-preview-box');
  const svg = svgEl('svg', { width: '100%', height: 64, viewBox: '0 0 260 64', 'aria-hidden': 'true' });
  previewBox.append(svg);

  const chips = el('div', 'preset-chips');
  const chipNodes = [];
  for (const pct of presets) {
    const b = el('button', 'preset-chip', `${pct}%`);
    b.type = 'button';
    b.addEventListener('click', () => {
      slider.value = String(pct);
      syncVisual(pct);
      onCommit?.(pct);
    });
    chips.append(b);
    chipNodes.push([b, pct]);
  }
  const explain = el('p', 'hint diy-value-explanation');

  wrap.append(head, slider, previewBox, chips, explain);

  function syncVisual(pct) {
    const p = clampRange(pct, 0, 100);
    readout.textContent = `${Math.round(p)}%`;
    svg.replaceChildren();
    for (let i = 0; i < 24; i++) {
      const thinned = ((i * 17 + 5) % 100) < p;
      const x = 10 + i * 10.4;
      const y2 = thinned ? 30 + (i % 3) * 6 : 58;
      svg.append(svgEl('line', {
        x1: x, y1: 6, x2: x, y2,
        stroke: thinned ? 'var(--accent)' : 'var(--ink-secondary)',
        'stroke-width': thinned ? 1.8 : 2.5,
        'stroke-linecap': 'round',
        opacity: thinned ? '0.95' : '0.42',
      }));
    }
    for (const [b, pp] of chipNodes) b.setAttribute('aria-pressed', String(Math.round(p) === pp));
    explain.textContent = `按 ${Math.round(p)}% 的概率挑选发丝修短，呈现轻盈层次；实际根数以计算结果为准。`;
  }
  syncVisual(value);

  slider.addEventListener('input', () => { syncVisual(Number(slider.value)); onPreview?.(Number(slider.value)); });
  slider.addEventListener('change', () => onCommit?.(Number(slider.value)));

  return { el: wrap, update(v) { slider.value = String(v); syncVisual(v); } };
}

/** Perm Rod Rings + 3-Segment Live Hair Strand Diagram. */
export function createPermRodAndStrandWidget({
  rod = 24,
  rootProtect = 20,
  tipZone = 60,
  onRodCommit,
  onRodPreview,
}) {
  const wrap = el('div', 'widget-block');
  const head = el('div', 'insp-label-row');
  head.append(el('span', 'insp-label', '卷杠口径 · 发丝分段预览'));
  const readout = el('span', 'insp-value');
  head.append(readout);

  const layout = el('div', 'perm-layout');
  const left = el('div');

  const rods = el('div', 'rod-selector');
  const rodPresets = [
    [16, '16 mm', '羊毛小卷'],
    [24, '24 mm', '法式复古'],
    [32, '32 mm', '慵懒大波'],
  ];
  const rodBtns = [];
  for (const [mm, title, sub] of rodPresets) {
    const b = el('button', 'rod-card');
    b.type = 'button';
    const ringBox = el('div', 'rod-ring-box');
    const ring = el('span', 'rod-ring');
    ring.style.width = `${mm}px`;
    ring.style.height = `${mm}px`;
    ringBox.append(ring);
    b.append(ringBox, el('strong', '', title), el('small', '', sub));
    b.addEventListener('click', () => {
      curRod = mm;
      slider.value = String(mm);
      syncVisual();
      onRodCommit?.(mm);
    });
    rods.append(b);
    rodBtns.push([b, mm]);
  }

  const slider = el('input', 'studio-range');
  slider.type = 'range';
  slider.min = '4';
  slider.max = '60';
  slider.step = '1';
  slider.value = String(clampRange(rod, 4, 60));
  slider.setAttribute('aria-label', '卷杠直径');

  left.append(rods, slider);

  const diagram = el('div', 'strand-zone-diagram');
  diagram.append(el('span', 'diagram-tag', '发根保护'));
  const svg = svgEl('svg', { width: 72, height: 142, viewBox: '0 0 72 142', 'aria-hidden': 'true' });
  const rootPath = svgEl('path', { fill: 'none', stroke: 'var(--ink-muted)', 'stroke-width': 2.5, 'stroke-linecap': 'round' });
  const curlPath = svgEl('path', { fill: 'none', stroke: 'var(--accent)', 'stroke-width': 2.8, 'stroke-linecap': 'round' });
  svg.append(rootPath, curlPath);
  diagram.append(svg, el('span', 'diagram-tag active', '卷曲段'));

  layout.append(left, diagram);
  wrap.append(head, layout);

  let curRod = Number(rod);
  let curProt = Number(rootProtect);
  let curTip = Number(tipZone);

  function syncVisual() {
    readout.textContent = `${curRod} mm · 作用 ${Math.round(curTip)} mm`;
    for (const [b, mm] of rodBtns) b.setAttribute('aria-pressed', String(curRod === mm));
    const paths = permStrandPaths(curRod, curProt, curTip, 128);
    rootPath.setAttribute('d', paths.rootPath);
    curlPath.setAttribute('d', paths.curlPath);
  }
  syncVisual();

  slider.addEventListener('input', () => {
    curRod = Number(slider.value);
    syncVisual();
    onRodPreview?.(curRod);
  });
  slider.addEventListener('change', () => onRodCommit?.(Number(slider.value)));

  return {
    el: wrap,
    update({ rod: r, rootProtect: rp, tipZone: tz }) {
      if (r !== undefined) { curRod = Number(r); slider.value = String(clampRange(curRod, 4, 60)); }
      if (rp !== undefined) curProt = Number(rp);
      if (tz !== undefined) curTip = Number(tz);
      syncVisual();
    },
  };
}

/** Salon Pigment Wells + Native-to-Target Gradient Strength Bar. */
export function createDyePigmentWidget({
  swatches,
  color,
  strength,
  onColorPreview,
  onColorCommit,
  onStrengthPreview,
  onStrengthCommit,
}) {
  const wrap = el('div', 'widget-block');
  const head = el('div', 'insp-label-row');
  head.append(el('span', 'insp-label', '沙龙色膏皿'));
  const readout = el('span', 'insp-value');
  head.append(readout);

  const grid = el('div', 'pigment-grid');
  grid.setAttribute('role', 'group');
  grid.setAttribute('aria-label', '常用发色');
  const swatchBtns = [];
  for (const [name, hex] of swatches) {
    const b = el('button', 'pigment-btn');
    b.type = 'button';
    b.style.setProperty('--swatch', hex);
    b.setAttribute('aria-label', `${name} ${hex}`);
    b.title = `${name} ${hex}`;
    const well = el('span', 'pigment-well');
    b.append(well, el('span', '', name));
    b.addEventListener('click', () => {
      well.classList.remove('is-rippling');
      void well.offsetWidth;
      well.classList.add('is-rippling');
      curColor = hex.toLowerCase();
      syncVisual();
      onColorCommit?.(curColor);
    });
    grid.append(b);
    swatchBtns.push([b, hex.toLowerCase()]);
  }

  const customRow = el('div', 'dye-custom-row');
  const picker = el('input');
  picker.type = 'color';
  picker.id = 'dye-color';
  picker.setAttribute('aria-label', '染发调色盘');
  const hexTag = el('span', 'dye-hex-tag');
  const strBadge = el('span', 'insp-value');
  strBadge.style.marginLeft = 'auto';
  customRow.append(picker, hexTag, strBadge);

  const gradBar = el('div', 'dye-gradient-bar');
  const strengthSlider = el('input', 'studio-range');
  strengthSlider.type = 'range';
  strengthSlider.id = 'dye-strength';
  strengthSlider.min = '0';
  strengthSlider.max = '100';
  strengthSlider.step = '1';
  strengthSlider.setAttribute('aria-label', '染色强度');

  wrap.append(head, grid, customRow, gradBar, strengthSlider);

  let curColor = String(color || '#a78bfa').toLowerCase();
  let curStrength = Math.round(clampRange((strength ?? 1) * 100, 0, 100));

  function syncVisual() {
    picker.value = curColor;
    hexTag.textContent = curColor.toUpperCase();
    strBadge.textContent = `${curStrength}%`;
    strengthSlider.value = String(curStrength);
    const match = swatches.find(([, h]) => h.toLowerCase() === curColor);
    readout.textContent = `${match ? match[0] : curColor.toUpperCase()} · ${curStrength}%`;
    gradBar.style.background = `linear-gradient(90deg, #4b3b30 0%, ${curColor} 100%)`;
    for (const [b, hex] of swatchBtns) b.setAttribute('aria-pressed', String(hex === curColor));
  }
  syncVisual();

  picker.addEventListener('input', () => {
    curColor = picker.value.toLowerCase();
    syncVisual();
    onColorPreview?.(curColor);
  });
  picker.addEventListener('change', () => {
    curColor = picker.value.toLowerCase();
    syncVisual();
    onColorCommit?.(curColor);
  });
  picker.addEventListener('blur', () => onColorPreview?.(null));

  strengthSlider.addEventListener('input', () => {
    curStrength = Number(strengthSlider.value);
    syncVisual();
    onStrengthPreview?.(curStrength / 100);
  });
  strengthSlider.addEventListener('change', () => {
    curStrength = Number(strengthSlider.value);
    syncVisual();
    onStrengthCommit?.(curStrength / 100);
  });
  strengthSlider.addEventListener('blur', () => onStrengthPreview?.(null));

  return {
    el: wrap,
    update({ color: c, strength: s }) {
      if (c !== undefined) curColor = String(c).toLowerCase();
      if (s !== undefined) curStrength = Math.round(clampRange(s * 100, 0, 100));
      syncVisual();
    },
  };
}

/** Scheme A Shear-Aperture Caliper controlling brush size & bundle radius. */
export function createShearCaliper({
  sizeInput,
  radiusSelect,
  triggerEl,
  popoverEl,
  previewRingEl,
  onSizeChange,
  onRadiusChange,
}) {
  const BUNDLE_NAMES = { '3': '小束', '6': '中束', '10': '大束', '15': '宽束' };
  const bladeA = popoverEl.querySelector('#scissor-blade-a');
  const bladeB = popoverEl.querySelector('#scissor-blade-b');
  const track = popoverEl.querySelector('#caliper-track');
  const thumb = popoverEl.querySelector('#caliper-thumb');
  const popVal = popoverEl.querySelector('#popover-size-val');
  const bundleBtns = [...popoverEl.querySelectorAll('[data-bundle]')];
  const trigReadout = triggerEl.querySelector('#caliper-readout');
  const trigBundle = triggerEl.querySelector('#caliper-bundle-tag');
  const miniDot = triggerEl.querySelector('#caliper-mini-dot');
  const previewLbl = previewRingEl?.querySelector('span');

  const ticks = [];
  for (let i = 0; i < 21; i++) {
    const t = el('span', 'caliper-tick' + (i % 5 === 0 ? ' major' : ''));
    track.append(t);
    ticks.push(t);
  }

  let open = false;

  function sync() {
    const size = clampRange(Number(sizeInput.value || 24), 12, 100);
    const ratio = ratioForValue(size, 12, 100);
    const rad = String(radiusSelect.value || '6');
    if (trigReadout) trigReadout.textContent = `${size} px`;
    if (popVal) popVal.textContent = `${size} px`;
    if (trigBundle) trigBundle.textContent = BUNDLE_NAMES[rad] || `${rad}mm`;
    if (miniDot) {
      const d = (3 + ratio * 8).toFixed(1);
      miniDot.style.width = `${d}px`;
      miniDot.style.height = `${d}px`;
    }
    const ang = 4 + ratio * 28;
    if (bladeA) bladeA.style.transform = `rotate(${-ang}deg)`;
    if (bladeB) bladeB.style.transform = `rotate(${ang}deg)`;
    const tw = track.clientWidth || 280;
    if (thumb) thumb.style.left = `${11 + ratio * (tw - 22)}px`;
    const activeTick = Math.round(ratio * (ticks.length - 1));
    ticks.forEach((t, i) => t.classList.toggle('is-active', i <= activeTick));
    bundleBtns.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.bundle === rad)));
    if (previewRingEl) {
      previewRingEl.style.width = `${size}px`;
      previewRingEl.style.height = `${size}px`;
      if (previewLbl) previewLbl.textContent = `${size} px`;
    }
  }

  function setSize(next) {
    const v = Math.round(clampRange(next, 12, 100) / 2) * 2;
    if (Number(sizeInput.value) === v) return;
    sizeInput.value = String(v);
    sizeInput.dispatchEvent(new Event('input', { bubbles: true }));
    onSizeChange?.(v);
    sync();
  }

  function setOpen(next) {
    open = Boolean(next);
    popoverEl.classList.toggle('is-open', open);
    triggerEl.setAttribute('aria-expanded', String(open));
    if (open) sync();
  }

  // Track scrub inside popover
  let draggingTrack = false;
  const scrubTrack = x => {
    const r = track.getBoundingClientRect();
    const ratio = (x - r.left - 11) / Math.max(1, r.width - 22);
    setSize(valueForRatio(ratio, 12, 100, 2));
  };
  track.addEventListener('pointerdown', e => { draggingTrack = true; track.setPointerCapture(e.pointerId); scrubTrack(e.clientX); });
  track.addEventListener('pointermove', e => { if (draggingTrack) scrubTrack(e.clientX); });
  const endTrack = () => { draggingTrack = false; };
  track.addEventListener('pointerup', endTrack);
  track.addEventListener('pointercancel', endTrack);

  // Direct horizontal blind scrub on dock trigger + click toggle
  let startX = null, startSize = 24, didDrag = false;
  triggerEl.addEventListener('pointerdown', e => {
    if (triggerEl.disabled) return;
    startX = e.clientX;
    startSize = Number(sizeInput.value || 24);
    didDrag = false;
    triggerEl.setPointerCapture(e.pointerId);
  });
  triggerEl.addEventListener('pointermove', e => {
    if (startX === null) return;
    const dx = e.clientX - startX;
    if (Math.abs(dx) > 4) {
      didDrag = true;
      previewRingEl?.classList.add('is-visible');
      setSize(startSize + dx * 0.55);
    }
  });
  const endTrig = () => {
    if (startX === null) return;
    previewRingEl?.classList.remove('is-visible');
    if (!didDrag) setOpen(!open);
    startX = null;
  };
  triggerEl.addEventListener('pointerup', endTrig);
  triggerEl.addEventListener('pointercancel', () => { previewRingEl?.classList.remove('is-visible'); startX = null; });

  bundleBtns.forEach(b => b.addEventListener('click', () => {
    radiusSelect.value = b.dataset.bundle;
    radiusSelect.dispatchEvent(new Event('change', { bubbles: true }));
    onRadiusChange?.(Number(b.dataset.bundle));
    sync();
  }));

  sizeInput.addEventListener('input', sync);
  radiusSelect.addEventListener('change', sync);
  sync();

  return { sync, setOpen, isOpen: () => open };
}

/** True FLIP glide animation when step cards reorder or delete. */
export function animateFlipList(listEl, prevRects, selector = 'li') {
  if (!listEl || !prevRects || typeof window === 'undefined') return;
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
  listEl.querySelectorAll(selector).forEach(node => {
    const id = node.dataset.stepId;
    if (!id) return;
    const prev = prevRects.get(id);
    if (!prev) {
      node.animate(
        [{ opacity: 0, transform: 'scale(0.95) translateY(6px)' }, { opacity: 1, transform: 'scale(1) translateY(0)' }],
        { duration: 200, easing: 'cubic-bezier(0.23, 1, 0.32, 1)' },
      );
      return;
    }
    const dy = prev.top - node.getBoundingClientRect().top;
    if (Math.abs(dy) > 0.5) {
      node.animate(
        [{ transform: `translateY(${dy}px)` }, { transform: 'translateY(0)' }],
        { duration: 220, easing: 'cubic-bezier(0.23, 1, 0.32, 1)' },
      );
    }
  });
}

/** Trigger crisp micro-animation on +剪发 / +烫发 / +染发 buttons. */
export function triggerToolPulse(btn, kind) {
  if (!btn || typeof window === 'undefined') return;
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
  const cls = kind === 'perm' ? 'is-twisting' : kind === 'dye' ? 'is-pulsing' : 'is-snipping';
  btn.classList.remove(cls);
  void btn.offsetWidth;
  btn.classList.add(cls);
  setTimeout(() => btn.classList.remove(cls), 260);
}
