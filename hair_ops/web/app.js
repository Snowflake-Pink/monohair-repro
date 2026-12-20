import {DemoMode} from './demo-mode.js';
import {renderInstrument,toolName} from './hand-instrument.js';
import {installGestures} from './hand-gestures.js';
import {supportsDirect} from './hand-tool.mjs';
import * as THREE from './vendor/three.module.js';
import { headMesh, hairSourceNotice } from './head-surface.js';
import { OrbitControls } from './vendor/OrbitControls.js';
import { ProcessPlayer } from './process-viewer.js';
import { DIYWorkbench } from './diy-workbench.js';
import { fitOperationToSource } from './diy-fit.mjs';
import { DIYInspector } from './diy-inspector.js';
import { OP_LABELS } from './diy-core.mjs';
import { LocalBrush } from './diy-local-brush.js';
import { stageColors, pointColors } from './hair-color.mjs';
import { fiberAttributes, strandDisplayOrder, strandLineIndices, strandsForDensity } from './strand-render-core.mjs';
import { strandMaterial } from './strand-material.js';
import { ReconstructionFlow } from './reconstruction.js';
import { completedAsset, reviewEditorDirection } from './reconstruction-core.mjs';
import { RestylePanel } from './restyle-panel.js';
import {
  LiquidGlassOptics,
  LiquidGlassSegmented,
  DragManager,
  HoverAutoCollapse,
} from './workbench-glass.js';
import { createShearCaliper } from './workbench-widgets.js';

const $ = id => document.getElementById(id);
const names = {
  cut_plane: '自然姿态齐剪',
  cut_lifted: '提拉剪切',
  cut_length: '长度控制',
  thin: '确定性打薄',
  perm: '卷杠定型',
  dye: '发束染色',
};
const fmt = value => Number(value).toLocaleString('zh-CN');
const clone = value => JSON.parse(JSON.stringify(value));
const THEME_STORAGE_KEY = 'hair-ops.theme.v1';

let catalog, loaded, stageIndex = 0, pose = 'rest', loadGeneration = 0, diy;
let mode = 'edit', player, follow = true, busy = false, lastTime = 0, inspector, editScene, sourceData, draftSnapshot;
let resultStatus = '尚未预览当前方案', sourceQueue = Promise.resolve();
const sourceLoads = new Map();
const densityInput = $('hair-density');
const densityPresets = document.querySelectorAll('[data-hair-density]');
let hairDensity = densityInput.valueAsNumber;
let detailSize = { width: 230, height: 180 };
let localBrush, brushLocked = false, brushLockState;
let toastTimer = null;

// UI enhancement controllers (initialized after DOM & DIYWorkbench)
const glassOptics = new LiquidGlassOptics();
glassOptics.initPointerGlint();
let modeSeg = null, toolSeg = null, poseSeg = null;
let dragManager = null, hoverAutoCollapse = null, caliper = null;

let demo, handGestures, stepTransition;
const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
const reportTool=(message,failed=false)=>{
  $('hand-feedback').textContent=message;$('hand-feedback').classList.toggle('brush-error',failed);
};
function directIndicator(){
  const toggle=$('hand-direct'),op=draftSnapshot?.operation;
  const enabled=mode==='edit'&&!busy&&supportsDirect(op)&&sourceData?.descriptor.asset_id===draftSnapshot?.plan.asset_id;
  toggle.disabled=!enabled;
  if(!enabled)toggle.setAttribute('aria-pressed','false');
  const armed=toggle.getAttribute('aria-pressed')==='true';
  renderer?.domElement.classList.toggle('hand-armed',armed);
  toggle.textContent=armed?'返回旋转模型':'在模型上使用'+(op?toolName(op):'工具');
  if(mode==='edit'){
    $('viewer-help').textContent=armed?'在选中的发丝上拖动 · Esc 取消本次操作':
      $('selection-tool').value==='region'?'拖动旋转 · 滚轮缩放':'左键涂选 · 右键旋转 · 滚轮缩放';
  }
}
function disarm(){
  $('hand-direct').setAttribute('aria-pressed','false');directIndicator();
}

const fail = error => {
  if (diy) diy.showError(error);
  else console.error(error);
};

async function request(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let message;
    try {
      message = (await response.json()).error;
    } catch {
      message = response.statusText;
    }
    throw new Error(message || `HTTP ${response.status}`);
  }
  return response;
}
async function json(url, options) { return (await request(url, options)).json(); }
const validateRemote = async plan => (await json('/api/validate', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ asset_id: plan.asset_id, plan }),
})).plan;
const exportRemote = plan => json('/api/export-plan', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ asset_id: plan.asset_id, plan }),
});

/* ---------------- Dual Theme (Dark Salon / Light Studio) ---------------- */
function applyTheme(theme) {
  const next = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  if ($('theme-label')) $('theme-label').textContent = next === 'light' ? '明亮工作室' : '暗色沙龙';
  try { window.localStorage?.setItem(THEME_STORAGE_KEY, next); } catch {}
  modeSeg?.rebuildStrip();
  toolSeg?.rebuildStrip();
  poseSeg?.rebuildStrip();
}

(function initTheme() {
  let saved = 'dark';
  try {
    const raw = window.localStorage?.getItem(THEME_STORAGE_KEY);
    if (raw === 'light' || raw === 'dark') saved = raw;
  } catch {}
  applyTheme(saved);
})();

$('btn-theme')?.addEventListener('click', () => {
  const current = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  applyTheme(current === 'light' ? 'dark' : 'light');
});

/* ---------------- Utility Drawer (3 Tabs) ---------------- */
function isDrawerOpen() {
  const drawer = $('utility-drawer');
  return Boolean(drawer && !drawer.hidden && drawer.classList.contains('is-open'));
}

function switchDrawerTab(tabName) {
  document.querySelectorAll('[data-dtab]').forEach(btn => {
    btn.setAttribute('aria-selected', String(btn.dataset.dtab === tabName));
  });
  document.querySelectorAll('[data-dpanel]').forEach(panel => {
    panel.hidden = panel.dataset.dpanel !== tabName;
  });
}

function openDrawer(tabName) {
  const drawer = $('utility-drawer');
  const backdrop = $('drawer-backdrop');
  if (!drawer) return;
  if (tabName) switchDrawerTab(tabName);
  drawer.hidden = false;
  backdrop?.classList.add('is-open');
  requestAnimationFrame(() => {
    drawer.classList.add('is-open');
    hoverAutoCollapse?.sync();
    $('drawer-close')?.focus();
  });
}

function closeDrawer() {
  const drawer = $('utility-drawer');
  const backdrop = $('drawer-backdrop');
  if (!drawer || drawer.hidden) return;
  drawer.classList.remove('is-open');
  backdrop?.classList.remove('is-open');
  hoverAutoCollapse?.sync();
  setTimeout(() => {
    if (!drawer.classList.contains('is-open')) drawer.hidden = true;
  }, 260);
}

$('btn-drawer')?.addEventListener('click', () => {
  if (isDrawerOpen()) closeDrawer();
  else openDrawer();
});
$('drawer-close')?.addEventListener('click', closeDrawer);
$('drawer-backdrop')?.addEventListener('click', closeDrawer);
document.querySelectorAll('[data-dtab]').forEach(btn => {
  btn.addEventListener('click', () => switchDrawerTab(btn.dataset.dtab));
});

function showToast(msg) {
  const toast = $('toast');
  if (!toast) return;
  if ($('toast-msg')) $('toast-msg').textContent = msg;
  toast.classList.add('is-open');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove('is-open'), 6000);
}

$('toast-action')?.addEventListener('click', () => {
  $('toast')?.classList.remove('is-open');
  openDrawer('results');
});

/* ---------------- View Options Popover & Mobile Sheets ---------------- */
function setViewOptsOpen(next) {
  const pop = $('view-opts-popover');
  const btn = $('btn-view-opts');
  if (!pop || !btn) return;
  const open = Boolean(next);
  if (open) caliper?.setOpen(false);
  pop.classList.toggle('is-open', open);
  btn.setAttribute('aria-expanded', String(open));
}

$('btn-view-opts')?.addEventListener('click', e => {
  e.stopPropagation();
  const isOpen = $('view-opts-popover')?.classList.contains('is-open');
  setViewOptsOpen(!isOpen);
});

document.addEventListener('pointerdown', e => {
  const target = e.target;
  if ($('caliper-popover')?.classList.contains('is-open') && !target.closest?.('#caliper-popover, #caliper-trigger')) {
    caliper?.setOpen(false);
  }
  if ($('view-opts-popover')?.classList.contains('is-open') && !target.closest?.('#view-opts-popover, #btn-view-opts')) {
    setViewOptsOpen(false);
  }
});

document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  if ($('caliper-popover')?.classList.contains('is-open')) caliper?.setOpen(false);
  if ($('view-opts-popover')?.classList.contains('is-open')) setViewOptsOpen(false);
  if (isDrawerOpen()) closeDrawer();
});

function closeMobileSheets() {
  $('step-rail')?.classList.remove('is-mobile-open');
  $('inspector-card')?.classList.remove('is-mobile-open');
  $('jump-steps').setAttribute('aria-expanded', 'false');
  $('jump-editor').setAttribute('aria-expanded', 'false');
}

function openMobileSheet(panel, trigger) {
  closeMobileSheets();
  $(panel).classList.add('is-mobile-open');
  $(trigger).setAttribute('aria-expanded', 'true');
}

/* ---------------- Three.js Viewer ---------------- */
let renderer, camera, controls, scenes, hairObjects = [], target, radius;
let viewportDirty = true, viewportFrame = 0;
function invalidateViewport() { viewportDirty = true; }

function renderViewport() {
  viewportDirty = false;
  renderer.setScissorTest(false);
  renderer.clear();
  renderer.setScissorTest(true);
  const w = renderer.domElement.clientWidth;
  const h = renderer.domElement.clientHeight;
  const split = mode === 'compare';
  const width = split ? w / 2 : w;
  camera.aspect = width / Math.max(1, h);
  camera.updateProjectionMatrix();
  const render = (scene, x) => {
    renderer.setViewport(x, 0, width, h);
    renderer.setScissor(x, 0, width, h);
    renderer.render(scene, camera);
  };
  if (split) {
    render(scenes[0], 0);
    render(scenes[1], width);
  } else {
    render(mode === 'edit' ? editScene : scenes[1], 0);
    if (mode === 'process') player.renderDetail(renderer, w, h, detailSize);
  }
  viewportFrame++;
}

function initViewer() {
  renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
  renderer.setClearColor(0x000000, 0);
  renderer.autoClear = false;
  $('viewport').prepend(renderer.domElement);
  renderer.domElement.setAttribute('aria-label', '原始头发与编辑结果的三维对比');

  camera = new THREE.PerspectiveCamera(34, 1, 0.005, 30);
  camera.up.set(0, 0, 1);
  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.12;
  controls.addEventListener('change', invalidateViewport);
  renderer.domElement.addEventListener('webglcontextrestored', invalidateViewport);
  controls.addEventListener('start', () => {
    if (mode === 'process') {
      follow = false;
      $('process-follow').setAttribute('aria-pressed', 'false');
    }
  });

  scenes = [new THREE.Scene(), new THREE.Scene()];
  editScene = new THREE.Scene();
  for (const scene of [...scenes, editScene]) {
    const ambient = new THREE.HemisphereLight(0xd6e9ed, 0x343239, 2.1);
    ambient.layers.enable(1);
    scene.add(ambient);
    const light = new THREE.DirectionalLight(0xffead0, 2.8);
    light.position.set(-1, -2, 3);
    light.layers.enable(1);
    scene.add(light);
  }
  inspector = new DIYInspector(editScene, invalidateViewport);
  player = new ProcessPlayer(scenes[1], updateTransport);
  inspector.setDensity(hairDensity);
  player.setDensity(hairDensity);

  new ResizeObserver(() => {
    const rect = $('viewport').getBoundingClientRect();
    renderer.setSize(rect.width, rect.height, false);
    invalidateViewport();
    if (target) {
      const direction = camera.position.clone().sub(controls.target).normalize();
      camera.position.copy(controls.target).addScaledVector(direction, fittedDistance());
    }
    modeSeg?.measure();
    toolSeg?.measure();
    poseSeg?.measure();
  }).observe($('viewport'));

  new ResizeObserver(entries => {
    const box = entries[0].contentRect;
    if (box.width > 0 && box.height > 0) {
      detailSize = { width: box.width, height: box.height };
      invalidateViewport();
    }
  }).observe($('process-detail'));

  renderer.setAnimationLoop(now => {
    const dt = lastTime ? (now - lastTime) / 1000 : 0;
    lastTime = now;
    player.tick(dt);
    if (mode === 'process' && follow && player.focusPoint && target) {
      const focus = player.focusPoint;
      const look = target.clone().lerp(focus, 0.25);
      const radial = focus.clone().sub(new THREE.Vector3(...player.process.center));
      radial.z = 0;
      if (radial.lengthSq() < 0.00001) radial.set(0, -1, 0);
      radial.normalize();
      // Orbit around the head instead of lerping through it on a front/back
      // jump. Keep camera distance while interpolating the shortest yaw arc.
      const offset = camera.position.clone().sub(controls.target);
      const distance = offset.length();
      const yaw = Math.atan2(offset.y, offset.x);
      const wanted = Math.atan2(radial.y, radial.x);
      const delta = Math.atan2(Math.sin(wanted - yaw), Math.cos(wanted - yaw));
      const elevation = Math.atan2(offset.z, Math.hypot(offset.x, offset.y));
      const blend = 1 - Math.exp(-Math.min(dt, 0.06) * 3);
      const nextYaw = yaw + delta * blend;
      const nextElevation = elevation + (Math.atan2(0.28, 3.1) - elevation) * blend;
      const nextDistance = distance + (fittedDistance() - distance) * blend;
      controls.target.lerp(look, blend);
      camera.position.copy(controls.target).add(
        new THREE.Vector3(Math.cos(nextYaw) * Math.cos(nextElevation), Math.sin(nextYaw) * Math.cos(nextElevation), Math.sin(nextElevation)).multiplyScalar(nextDistance),
      );
    }
    if (!brushLocked) controls.update();
    if (viewportDirty) renderViewport();

    // Drive iOS 26 Liquid Glass spring droplets & live WebGL background refraction
    const clampedDt = Math.min(dt || 0.016, 0.05);
    dragManager?.tickTilt(clampedDt);
    modeSeg?.tick(clampedDt);
    toolSeg?.tick(clampedDt);
    poseSeg?.tick(clampedDt);
    const isLight = document.documentElement.dataset.theme === 'light';
    glassOptics.renderAllPanels(renderer.domElement, isLight, dragManager?.tiltX || 0, dragManager?.tiltY || 0, viewportFrame);
  });

  let pointerStart;
  renderer.domElement.addEventListener('pointerdown', event => {
    pointerStart = { x: event.clientX, y: event.clientY };
  });
  renderer.domElement.addEventListener('pointerup', event => {
    if (
      mode !== 'edit'
      || busy
      || $('selection-tool').value !== 'region'
      || event.button !== 0
      || !inspector.enabled
      || sourceData?.descriptor.asset_id !== draftSnapshot?.plan.asset_id
      || !pointerStart
      || Math.hypot(event.clientX - pointerStart.x, event.clientY - pointerStart.y) > 5
    ) return;
    const rect = renderer.domElement.getBoundingClientRect();
    const region = inspector.pickRegion(
      new THREE.Vector2((event.clientX - rect.left) / rect.width * 2 - 1, -(event.clientY - rect.top) / rect.height * 2 + 1),
      camera,
    );
    if (region) {
      try {
        diy.selectRegion(region, { toggle: event.ctrlKey || event.metaKey });
      } catch (error) {
        fail(error);
      }
    }
  });

  handGestures = installGestures({canvas:renderer.domElement,host:$('hand-host'),toggle:$('hand-direct'),
    getState:()=>({diy,mode,busy,camera,controls,inspector,sourceData,draftSnapshot,brushLocked}),
    renderInspection:op=>renderInspection(op,{forceGuides:!!op}),report:reportTool});
  localBrush = new LocalBrush(renderer.domElement, {
    tool: $('selection-tool'),
    size: $('brush-size'),
    radius: $('root-brush-radius'),
    cursor: $('brush-cursor'),
    getContext: () => {
      if (mode !== 'edit' || busy) return null;
      diy.guard();
      if (!inspector.enabled || sourceData?.descriptor.asset_id !== draftSnapshot?.plan.asset_id) {
        throw new Error('请等待当前原始模型载入后再涂选。');
      }
      return {
        assetId: draftSnapshot.plan.asset_id,
        operationId: draftSnapshot.operation.id,
        operation: clone(draftSnapshot.operation),
        source: sourceData,
      };
    },
    isCurrent: context => mode === 'edit' && !busy && sourceData === context.source && draftSnapshot.plan.asset_id === context.assetId && draftSnapshot.operation.id === context.operationId,
    pick: (point, selection) => inspector.pickBrush(point, camera, selection),
    preview: (context, stamps) => {
      const op = clone(context.operation);
      op.selection = { ...op.selection, root_brush: stamps };
      renderInspection(op);
    },
    commit: (context, stamps) => diy.setRootBrush(stamps, { operationId: context.operationId, assetId: context.assetId }),
    restore: () => renderInspection(),
    lock: lockBrush,
    message: (message, isError = false) => {
      $('brush-feedback').textContent = message;
      $('brush-feedback').classList.toggle('brush-error', isError);
    },
  });
}

function lockBrush(value) {
  brushLocked = value;
  controls.enabled = !value;
  const elements = [
    $('step-rail'),
    $('inspector-card'),
    document.querySelector('.top-header'),
    $('bottom-dock-wrap'),
  ].filter(Boolean);
  if (value) {
    brushLockState = elements.map(el => el.inert);
    elements.forEach(el => { el.inert = true; });
  } else {
    elements.forEach((el, i) => { el.inert = brushLockState?.[i] || false; });
  }
  hoverAutoCollapse?.sync();
}

function dispose(object) {
  object.traverse(node => {
    node.geometry?.dispose();
    if (Array.isArray(node.material)) node.material.forEach(x => x.dispose());
    else node.material?.dispose();
  });
  object.removeFromParent();
}

function parseArrays(descriptor, buffer) {
  const result = {};
  const types = { '<f4': Float32Array, '<u4': Uint32Array, '|i1': Int8Array, '|u1': Uint8Array };
  for (const [key, item] of Object.entries(descriptor.arrays)) {
    const Type = types[item.dtype];
    const count = item.shape.reduce((a, b) => a * b, 1);
    if (!Type || !Number.isSafeInteger(count) || item.byte_length !== count * Type.BYTES_PER_ELEMENT || item.byte_offset % Type.BYTES_PER_ELEMENT || item.byte_offset < 0 || item.byte_offset + item.byte_length > buffer.byteLength) {
      throw new Error('预览二进制描述不合法：' + key);
    }
    result[key] = new Type(buffer, item.byte_offset, count);
  }
  return result;
}

function curves(points, offsets, color, colors, order, ids) {
  const {indices, ends} = strandLineIndices(offsets, order);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(points, 3));
  geometry.setAttribute('fiber', new THREE.BufferAttribute(fiberAttributes(points, offsets, ids), 4));
  geometry.setIndex(new THREE.BufferAttribute(indices, 1));
  if (colors) geometry.setAttribute('color', new THREE.BufferAttribute(pointColors(colors, offsets), 3));
  const object = new THREE.LineSegments(
    geometry,
    strandMaterial(colors ? 0xffffff : color, !!colors),
  );
  object.userData.strandEnds = ends;
  return object;
}

function updateComparisonDensity() {
  for (const object of hairObjects) {
    const ends = object.userData.strandEnds;
    const count = Math.min(ends.length - 1, strandsForDensity(loaded.descriptor.total_strands, hairDensity));
    object.geometry.setDrawRange(0, ends[count]);
  }
}

function updateSampleNote() {
  const d = (mode === 'edit' ? sourceData : loaded)?.descriptor;
  $('sample-note').textContent = d
    ? `显示 ${fmt(Math.min(d.displayed_strands, strandsForDensity(d.total_strands, hairDensity)))} / ${fmt(d.total_strands)} 根发丝`
    : '';
}

function setHairDensity(value) {
  hairDensity = value;
  densityInput.value = String(value);
  $('hair-density-value').value = `${hairDensity}%`;
  densityInput.setAttribute('aria-valuetext', `${hairDensity}%`);
  for (const button of densityPresets) {
    button.setAttribute('aria-pressed', String(Number(button.dataset.hairDensity) === hairDensity));
  }
  inspector?.setDensity(hairDensity);
  player?.setDensity(hairDensity);
  updateComparisonDensity();
  updateSampleNote();
  invalidateViewport();
}
densityInput.addEventListener('input', () => setHairDensity(densityInput.valueAsNumber));
for (const button of densityPresets) {
  button.addEventListener('click', () => setHairDensity(Number(button.dataset.hairDensity)));
}

function setStage(index) {
  if (!loaded) return;
  stageIndex = index;
  invalidateViewport();
  for (const object of hairObjects) dispose(object);
  hairObjects = [];
  const { descriptor: d, arrays: a } = loaded;
  const original = d.stages[0];
  const selected = d.stages[index];
  if (mode === 'compare') {
    const {order} = loaded.displayOrder ??= strandDisplayOrder(a.strand_ids);
    hairObjects = [
      curves(a[original.current], a[original.offsets], 0xa38c75, original.colors ? stageColors(original, a, d.displayed_strands) : null, order, a.strand_ids),
      curves(a[selected[pose]], a[selected.offsets], 0xd2a976, selected.colors ? stageColors(selected, a, d.displayed_strands) : null, order, a.strand_ids),
    ];
    updateComparisonDensity();
    scenes.forEach((scene, i) => scene.add(hairObjects[i]));
  }
  $('stage-label').textContent = index === 0 ? '原始参考' : `${String(index).padStart(2, '0')} · ${selected.label}`;
  $('pose-label').textContent = pose === 'rest' ? '静止形状 · 未计重力与接触' : '剪后当前姿态 · 尚未松弛';
  $('stages').replaceChildren(...d.stages.map((stage, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = i === 0 ? '00 · 输入' : `${String(i).padStart(2, '0')} · ${stage.label}`;
    b.classList.toggle('active', i === index);
    b.onclick = () => setStage(i);
    return b;
  }));
}

function view(name) {
  if (name === 'detail' && sourceData) {
    const d = sourceData.descriptor;
    const a = sourceData.arrays;
    const box = new THREE.Box3().setFromArray(a[d.stages[0].current]);
    const size = box.getSize(new THREE.Vector3());
    const focus = box.getCenter(new THREE.Vector3()).add(new THREE.Vector3(size.x * 0.25, -size.y * 0.22, size.z * 0.22));
    controls.target.copy(focus);
    camera.position.copy(focus).add(new THREE.Vector3(0.12, -1, 0.08).normalize().multiplyScalar(fittedDistance() * 0.22));
    controls.update();
    return;
  }
  if (!target) return;
  const directions = { front: [0, -1, 0.08], back: [0, 1, 0.08], side: [1, 0, 0.08], right: [1, 0, 0.08], left: [-1, 0, 0.08], reset: [0.12, -1, 0.14] };
  camera.position.copy(target).add(new THREE.Vector3(...directions[name]).normalize().multiplyScalar(fittedDistance()));
  controls.target.copy(target);
  controls.update();
}

function fittedDistance() {
  const rect = $('viewport').getBoundingClientRect();
  const aspect = Math.max(0.15, rect.width / (mode === 'compare' ? 2 : 1) / Math.max(1, rect.height));
  const angle = Math.atan(Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * Math.min(1, aspect));
  return radius / Math.sin(angle) * 1.16;
}

function setMode(next) {
  invalidateViewport();
  if (next !== 'edit') {
    handGestures?.cancel();
    closeMobileSheets();
    localBrush?.cancel();
    $('selection-tool').value = 'region';
    toolSeg?.setValue('region', { silent: true });
    controls.mouseButtons.RIGHT = THREE.MOUSE.PAN;
    $('brush-cursor').hidden = true;
    renderer.domElement.classList.remove('brush-active');
    caliper?.setOpen(false);
    setViewOptsOpen(false);
  }
  mode = next;
  document.body.classList.toggle('is-editing', next === 'edit');
  for (const key of ['edit', 'process', 'compare']) {
    $('mode-' + key).classList.toggle('active', next === key);
    $('mode-' + key).setAttribute('aria-pressed', String(next === key));
  }
  modeSeg?.setValue(next, { silent: true });
  modeSeg?.refreshStates();

  $('viewport').classList.toggle('process-mode', next === 'process');
  $('viewport').classList.toggle('edit-mode', next === 'edit');
  renderer.domElement.setAttribute(
    'aria-label',
    next === 'edit' ? '原始头发参考、当前步骤选区和参考剪线'
      : next === 'process' ? '剪发、烫发与逐束染色的三维操作过程'
        : '原始头发与编辑结果的三维对比',
  );

  $('dock-edit').hidden = next !== 'edit';
  $('dock-process').hidden = next !== 'process';
  $('dock-compare').hidden = next !== 'compare';
  syncBrushTool();

  camera.layers.set(0);
  if (next === 'process') camera.layers.enable(1);
  player.setEnabled(next === 'process');
  inspector.setEnabled(next === 'edit');
  if (next === 'compare') {
    if (loaded && !hairObjects.length) setStage(stageIndex);
  } else {
    hairObjects.forEach(dispose);
    hairObjects = [];
  }
  $('process-detail').hidden = next !== 'process' || !player.visibleCount || !player.focusPoint;

  $('viewer-help').textContent = next === 'edit'
    ? ($('selection-tool').value === 'region' ? '点击发丝选区 · 拖动旋转 · 滚轮缩放' : '按住左键涂选 · 右键旋转 · 滚轮缩放')
    : next === 'process'
      ? '拖动旋转 · 滚轮缩放 · 发尾下落为展示动画'
      : '拖动旋转 · 滚轮缩放 · 右键平移';

  const data = next === 'edit' ? sourceData : loaded;
  if (data) fitData(data);
  updateSampleNote();
  refreshDisplayState();
  hoverAutoCollapse?.setMode(next);
  requestAnimationFrame(() => {
    modeSeg?.measure();
    if (next === 'edit') toolSeg?.measure();
    if (next === 'compare') poseSeg?.measure();
  });
  directIndicator(); demo?.onModeChange(mode);
}

function fitData(data) {
  const d = data.descriptor;
  const a = data.arrays;
  const box = data.bounds ??= new THREE.Box3().setFromArray(a[d.stages[0].current]).expandByPoint(new THREE.Vector3(0, 0, 0));
  target = box.getCenter(new THREE.Vector3());
  radius = box.getSize(new THREE.Vector3()).length() / 2;
}

function syncBrushTool() {
  const tool = $('selection-tool').value;
  controls.mouseButtons.RIGHT = tool === 'region' ? THREE.MOUSE.PAN : THREE.MOUSE.ROTATE;
  renderer.domElement.classList.toggle('brush-active', tool !== 'region');
  toolSeg?.setValue(tool, { silent: true });
  document.querySelectorAll('[data-brush-tool]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.brushTool === tool)));
  if (tool === 'region') $('brush-cursor').hidden = true;
}

function refreshDisplayState() {
  $('display-state').textContent = mode === 'edit'
    ? (draftSnapshot?.operation.type === 'dye' ? '即时染发试色 · 可继续涂选与调色' : '原始输入参考 · 修改后点快速预览')
    : resultStatus;
}

function renderInspection(operationOverride, {forceGuides = false} = {}) {
  if (!sourceData || !draftSnapshot || sourceData.descriptor.asset_id !== draftSnapshot.plan.asset_id) return;
  if (mode === 'edit') invalidateViewport();
  const { selectedIndex } = draftSnapshot;
  const operation = operationOverride || draftSnapshot.operation;
  $('inspect-asset').textContent = '原始头发 · '
    + ({ big_wavy1: '长卷发', short_curly1: '短卷发' }[sourceData.descriptor.asset_id] || catalog.asset_names?.[sourceData.descriptor.asset_id] || sourceData.descriptor.asset_id)
    + hairSourceNotice(sourceData.descriptor);
  const result = inspector.setOperation(operation, {
    showGuides: forceGuides || $('inspect-guides').checked,
    showSelection: $('inspect-highlight').checked,
    operations: [...draftSnapshot.plan.operations.slice(0, selectedIndex), operation],
  });
  $('inspect-title').textContent = `第 ${selectedIndex + 1} 步 · ${OP_LABELS[operation.type]}`;
  $('inspect-selection-count').textContent = `选区 ${fmt(result.selected)} / ${fmt(result.total)} 根发丝`;
  $('inspect-description').textContent = result.hint;
  $('inspect-reference-note').textContent = selectedIndex > 0
    ? '这里显示原始头发；前面步骤造成的变化，请通过快速预览查看。'
    : '这里只调整选区和参考参数；点快速预览后才执行剪烫。';
  const local = operation.selection?.root_brush;
  $('local-selection-status').textContent = local === undefined
    ? '当前使用区域选择；选择“涂选”画笔即可创建更小的局部选区。'
    : local.length === 0
      ? '局部选区已清空：本步骤不会处理任何发丝。'
      : `局部选区 · ${fmt(result.selected)} 根发丝`;
  $('brush-clear').disabled = busy || !local?.length;
  $('brush-region').disabled = busy || local === undefined;
  refreshDisplayState();
}

async function ensureSource(assetId) {
  if (!sourceLoads.has(assetId)) {
    const task = sourceQueue.catch(() => {}).then(async () => {
      const { job_id } = await json('/api/source-preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ asset_id: assetId, all_strands: true }),
      });
      for (;;) {
        const job = await json('/api/jobs/' + job_id);
        if (job.status === 'failed') throw new Error(job.error);
        if (job.status === 'completed') {
          const base = '/runs/' + encodeURIComponent(job.preview_run_id) + '/';
          const d = await json(base + 'preview.json');
          const buffer = await (await request(base + 'preview.bin')).arrayBuffer();
          if (!d.source_only || d.asset_id !== assetId) throw new Error('原始模型参考与所选资产不一致。');
          return { descriptor: d, arrays: parseArrays(d, buffer) };
        }
        await new Promise(resolve => setTimeout(resolve, 500));
      }
    });
    sourceQueue = task;
    sourceLoads.set(assetId, task);
    task.catch(() => sourceLoads.delete(assetId));
  }
  return sourceLoads.get(assetId);
}

async function showSource(assetId) {
  $('source-loading').hidden = false;
  $('source-error').hidden = true;
  if (sourceData?.descriptor.asset_id !== assetId) inspector.setEnabled(false);
  try {
    const data = await ensureSource(assetId);
    if (draftSnapshot.plan.asset_id !== assetId) return;
    sourceData = data;
    inspector.setSource(data.descriptor, data.arrays);
    sourceData.bounds = inspector.bounds.clone().expandByPoint(new THREE.Vector3(0, 0, 0));
    diy.fitInitialSource();
    renderInspection();
    $('empty').hidden = true;
    if (mode === 'edit') {
      inspector.setEnabled(true);
      fitData(data);
      view('front');
      setMode('edit');
    }
  } catch (error) {
    if (draftSnapshot.plan.asset_id === assetId) {
      $('source-error').hidden = false;
      $('source-error').textContent = '原始模型未能载入：' + error.message + '。请在「视图 ⚙」点击“重新载入参考”重试。';
    }
  } finally {
    if (draftSnapshot.plan.asset_id === assetId) $('source-loading').hidden = true;
  }
}

function draftChanged(snapshot) {
  handGestures?.cancel();localBrush?.cancel();
  const previous=draftSnapshot;
  const sameStep=previous?.operation.id===snapshot.operation.id&&!snapshot.assetChanged&&previous?.operation.type===snapshot.operation.type;
  draftSnapshot=snapshot;
  if(!sameStep){disarm();reportTool('');}
  renderInstrument($('hand-host'),{operation:snapshot.operation,diy,report:reportTool});
  if(!sameStep){
    stepTransition?.cancel();
    if(previous&&!snapshot.assetChanged&&mode==='edit'&&!reducedMotion.matches){
      const offset=snapshot.selectedIndex<previous.selectedIndex?-5:5;
      stepTransition=document.querySelector('.selected-editor').animate(
        [{opacity:.55,transform:`translateY(${offset}px)`},{opacity:1,transform:'translateY(0)'}],
        {duration:160,easing:'cubic-bezier(.23,1,.32,1)'}
      );
    }
  }
  directIndicator();
  if (snapshot.assetChanged) {
    setMode('edit');
    showSource(snapshot.plan.asset_id);
  } else {
    renderInspection();
  }
  if ($('workflow-example')) $('workflow-example').disabled = busy || !diy?.combinedExample;
  demo?.onDraft(snapshot);
}

async function inspectStep() {
  if (busy) return;
  setMode('edit');
  if (!sourceData || sourceData.descriptor.asset_id !== draftSnapshot.plan.asset_id) {
    await showSource(draftSnapshot.plan.asset_id);
  }
  renderInspection();
  closeMobileSheets();
}

function updateTransport(state) {
  if (mode === 'process') invalidateViewport();
  $('process-seek').max = state.duration;
  $('process-seek').value = state.time;
  $('process-time').textContent = `${state.time.toFixed(1)} / ${state.duration.toFixed(1)} s`;
  $('process-play').textContent = state.playing ? '暂停' : state.complete ? '重放' : state.time > 0 ? '继续' : '播放';
  $('process-play').setAttribute('aria-pressed', String(state.playing));
  $('process-phase').textContent = state.complete ? '本次操作完成' : state.phase.label;
  $('process-operation').textContent = state.complete
    ? '完成 · 查看结果或重播'
    : `${String(state.operation.index + 1).padStart(2, '0')} · ${names[state.operation.type]} / ${state.operation.isDye ? '染发刷' : state.operation.isPerm ? '烫发棒与卷杠' : '剪刀'}`;
  $('process-description').textContent = state.complete ? '点击“前后对比”检查最终造型，或拖动时间线回看。' : state.phase.detail;
  const affected = loaded?.descriptor.stages[state.operation.index+1]?.affected;
  if (!state.complete && affected?.changed_strands === 0) {
    $('process-description').textContent = affected.selected_strands
      ? '当前参数未改变任何选中发丝。可回到编辑视图匹配参数，或调整选区。'
      : '当前选区内没有可处理的发丝。';
  }
  $('process-detail').hidden = mode !== 'process' || !state.showFocus;
  $('detail-tool').textContent = state.operation.isDye ? '染发刷 / 逐束刷染' : state.operation.isPerm ? '卷杠缠绕 / 拆杠' : '张开 / 闭合 / 剪落';
  $('playback-status').textContent = state.playing ? '正在播放 · 可随时暂停或拖动进度' : state.complete ? '操作过程已播放完成' : '拖动时间线，查看工具接触与发束变化';
  document.querySelectorAll('#process-milestones button[data-operation]').forEach(button => {
    button.classList.toggle('active', Number(button.dataset.operation) === state.operation.index);
  });
  demo?.onTransport(state);
}

function setupProcess(data, { autoplay = false, keepState = false } = {}) {
  const resume = keepState && player.process ? { time: player.time, playing: player.playing } : null;
  const process = player.setData(data.descriptor, data.arrays, data.plan, data.manifest || {});
  $('mode-process').disabled = false;
  $('mode-compare').disabled = false;
  modeSeg?.refreshStates();
  $('process-play').disabled = false;
  $('process-seek').disabled = false;
  $('process-milestones').replaceChildren(...process.operations.map(op => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = `${String(op.index + 1).padStart(2, '0')} · ${OP_LABELS[op.type]}`;
    const affected = data.descriptor.stages[op.index+1]?.affected;
    if (affected) button.title = `改变 ${fmt(affected.changed_strands)} / ${fmt(affected.selected_strands)} 根`;
    button.dataset.operation = op.index;
    button.onclick = () => { setMode('process'); player.pause(); player.seek(op.start); };
    return button;
  }));
  const end = document.createElement('button');
  end.type = 'button';
  end.textContent = '完成';
  end.onclick = () => { setMode('process'); player.pause(); player.seek(process.duration); };
  $('process-milestones').append(end);
  $('process-validation').textContent = data.preview
    ? `${data.descriptor.displayed_strands === data.descriptor.total_strands ? '全发丝效果预览' : '抽样效果预览'} · ${data.previewOnly ? '未执行全量验收' : '完整资产正在计算'}`
    : '完整资产已校验 · 工具路径与下落为过程示意';
  setMode(mode);
  if (resume) {
    player.seek(resume.time);
    if (resume.playing) player.play();
  } else if (autoplay) {
    setMode('process');
    view('front');
    player.play();
  }
  player.dirty = true;
}

function installBust(d, a) {
  for (const scene of scenes) for (const child of [...scene.children]) if (child.userData.asset) dispose(child);
  for (const scene of scenes) {
    const bust = headMesh(a, invalidateViewport);
    bust.userData.asset = true;
    scene.add(bust);
  }
  const box = new THREE.Box3().setFromArray(a[d.stages[0].current]);
  box.expandByPoint(new THREE.Vector3(0, 0, 0));
  target = box.getCenter(new THREE.Vector3());
  radius = box.getSize(new THREE.Vector3()).length() / 2;
}

async function loadPreview(id, plan, { previewOnly = false } = {}) {
  const generation = ++loadGeneration;
  const base = '/runs/' + encodeURIComponent(id) + '/';
  const d = await json(base + 'preview.json');
  const buffer = await (await request(base + 'preview.bin')).arrayBuffer();
  if (generation !== loadGeneration) return;
  const a = parseArrays(d, buffer);
  loaded = { id, descriptor: d, arrays: a, plan: clone(plan), preview: true, previewOnly };
  installBust(d, a);
  setStage(d.stages.length - 1);
  setupProcess(loaded, { autoplay: true });
  $('empty').hidden = true;
  $('process-waiting').hidden = true;
  $('loaded-asset').textContent = '输入 · ' + d.asset_id + hairSourceNotice(d);
  $('total').textContent = fmt(d.total_strands);
  $('cut-count').textContent = previewOnly ? '—' : '计算中';
  $('perm-count').textContent = previewOnly ? '—' : '计算中';
  $('dye-count').textContent = previewOnly ? '—' : '计算中';
  $('verified').textContent = previewOnly ? '未验收' : '等待';
  $('verified').style.color = '#bbac88';
  $('status').textContent = d.displayed_strands === d.total_strands ? '全发丝预览' : '抽样预览';
  $('operation-records').textContent = plan.operations.map((op, i) => {
    const count = d.stages[i+1]?.affected?.changed_strands;
    return `${i + 1}. ${OP_LABELS[op.type]}${count === undefined ? '' : ` ${fmt(count)} 根`}`;
  }).join(' → ')
    + (previewOnly ? '。这里只试效果，生成完整结果后才能查看全量指标和下载。' : '。完整发丝正在后台计算与检查。');
  $('downloads').replaceChildren();
  $('use-result-plan').disabled = busy;
  diy.setDisplayed(loaded);
}

async function loadResult(id, options = {}) {
  const generation = ++loadGeneration;
  $('status').textContent = '读取中';
  $('error').hidden = true;
  let rebuilding = false;
  try {
    const base = '/runs/' + encodeURIComponent(id) + '/';
    const [descriptor, manifest, verification, resultPlan] = await Promise.all([
      json(base + 'preview.json'),
      json(base + 'manifest.json'),
      json(base + 'verification.json'),
      json(base + 'plan.json'),
    ]);
    if (generation !== loadGeneration) return;
    if (verification.passed !== true || manifest.status !== 'ready') throw new Error('这份完整结果尚未通过独立检查。');
    const alreadyDisplayed = loaded?.id === '_preview_' + id && descriptor.all_strands;
    if (alreadyDisplayed) {
      Object.assign(loaded, { id, manifest, verification, preview: false, previewOnly: false });
      $('process-validation').textContent = '完整资产已校验 · 工具路径与下落为过程示意';
    } else {
      let d = descriptor, displayBase = base;
      if (!d.all_strands && d.displayed_strands < d.total_strands) {
        rebuilding = true;
        lock(true);
        $('job').hidden = false;
        $('progress').value = 0;
        $('job-text').textContent = '正在为历史结果准备全发丝显示';
        const {job_id} = await json('/api/result-preview', {
          method: 'POST',
          headers: {'Content-Type':'application/json'},
          body: JSON.stringify({run_id:id}),
        });
        for (;;) {
          const job = await json('/api/jobs/' + job_id);
          if (job.status === 'failed') throw new Error(job.error);
          if (job.status === 'completed') {
            displayBase = '/runs/' + encodeURIComponent(job.preview_run_id) + '/';
            d = await json(displayBase + 'preview.json');
            break;
          }
          await new Promise(resolve => setTimeout(resolve, 650));
        }
      }
      const buffer = await (await request(displayBase + 'preview.bin')).arrayBuffer();
      if (generation !== loadGeneration) return;
      const a = parseArrays(d, buffer);
      loaded = { id, descriptor: d, arrays: a, manifest, plan: resultPlan, verification };
      if (mode === 'edit') setMode('process');
      installBust(d, a);
      if (!options.keepState) view('front');
      setStage(d.stages.length - 1);
      setupProcess(loaded, options);
    }
    $('empty').hidden = true;
    $('process-waiting').hidden = true;
    diy.setDisplayed(loaded);
    $('use-result-plan').disabled = busy;
    $('loaded-asset').textContent = '输入 · ' + manifest.asset_id + hairSourceNotice(loaded.descriptor);
    $('total').textContent = fmt(manifest.total_strands);
    $('cut-count').textContent = fmt(manifest.changed_length_strands);
    $('perm-count').textContent = fmt(manifest.operations.filter(x => x.type === 'perm').reduce((s, x) => s + x.changed_strands, 0));
    $('dye-count').textContent = fmt(manifest.operations.filter(x => x.type === 'dye').reduce((s, x) => s + x.changed_strands, 0));
    $('verified').textContent = verification.passed ? '通过' : '失败';
    $('verified').style.color = verification.passed ? '#83d5bd' : '#ffb8a1';
    $('status').textContent = verification.passed ? '结果已检查' : '检查失败';
    $('operation-records').replaceChildren(...manifest.operations.map((op, i) => {
      const row = document.createElement('div');
      row.className = 'record';
      const detail = document.createElement('div');
      const title = document.createElement('div');
      const sub = document.createElement('small');
      const value = document.createElement('strong');
      title.textContent = `${String(i + 1).padStart(2, '0')} · ${op.id} / ${names[op.type]}`;
      sub.textContent = `${op.elapsed_seconds.toFixed(1)} 秒 · 原始 ID 连续保留` + (op.type === 'perm' ? ` · 有效定型 ${(100 * op.effective_setting).toFixed(1)}%` : '');
      value.textContent = `${fmt(op.changed_strands)} 根`;
      detail.append(title, sub);
      row.append(detail, value);
      return row;
    }));
    const files = {
      'plan.json': '操作方案',
      'current.hair': '当前发丝',
      'rest.hair': '静止发丝',
      'rod_state.npz': '物理交接',
      'length_map.npz': '保留长度图',
      'material.json': '材料参数',
      'manifest.json': '执行记录',
      'verification.json': '检查报告',
    };
    if (manifest.files?.['strand_colors.npz']) files['strand_colors.npz'] = '发丝颜色';
    $('downloads').replaceChildren(...Object.entries(files).map(([file, label]) => {
      const link = document.createElement('a');
      link.href = base + file + '?download=1';
      link.textContent = label;
      link.download = file;
      return link;
    }));
  } catch (error) {
    fail(error);
    $('status').textContent = '读取失败';
    throw error;
  } finally {
    if (rebuilding) {
      lock(false);
      $('job').hidden = true;
    }
  }
}

function history() {
  $('history').replaceChildren(...catalog.history.map(item => {
    const button = document.createElement('button');
    button.type = 'button';
    const label = document.createElement('div');
    const sub = document.createElement('small');
    label.textContent = `${item.asset_id} · ${item.operations.map(x => names[x.type]).join(' → ')}`;
    sub.textContent = `${fmt(item.total_strands)} 根 · ${new Date(item.created_at).toLocaleString('zh-CN')} · ${item.id.slice(0, 12)}`;
    button.append(label, sub);
    button.disabled = busy;
    button.onclick = () => {
      if (!busy) {
        loadResult(item.id).then(() => closeDrawer()).catch(fail);
      }
    };
    return button;
  }));
  if (!catalog.history.length) $('history').textContent = '完整生成并检查通过的结果会保存在这里，快速预览不计入。';
}

async function refresh() {
  catalog = await json('/api/catalog');
  history();
}

function lock(value) {
  busy = value;
  diy.setBusy(value);
  if ($('history')) $('history').inert = value;
  if ($('refresh')) $('refresh').disabled = value;
  if ($('dye-shortcut')) $('dye-shortcut').disabled = value;
  if ($('inspect-retry')) $('inspect-retry').disabled = value;
  if ($('caliper-trigger')) $('caliper-trigger').disabled = value;
  if ($('btn-view-opts')) $('btn-view-opts').disabled = value;
  if ($('dock-edit')) $('dock-edit').inert = value;
  if ($('caliper-popover')) $('caliper-popover').inert = value;
  for (const id of ['selection-tool', 'brush-size', 'root-brush-radius', 'brush-clear', 'brush-region']) {
    if ($(id)) $(id).disabled = value;
  }
  if (!value) renderInspection();
  $('history')?.querySelectorAll('button').forEach(button => { button.disabled = value; });
  if ($('use-result-plan')) $('use-result-plan').disabled = value || !loaded;
  if ($('workflow-example')) $('workflow-example').disabled = value || !diy?.combinedExample;
  directIndicator(); demo?.onBusy(value);
}

async function run(previewOnly = false) {
  handGestures?.cancel();
  localBrush?.cancel();
  if (mode === 'edit' && $('selection-tool').value !== 'region' && draftSnapshot?.operation.selection?.root_brush === undefined) {
    fail(new Error('请先在头发上涂出局部选区，或切回“旋转”后按区域运行。'));
    return false;
  }
  if (busy) return false;
  busy = true;
  diy.clearError();
  let previewLoaded = false;
  try {
    const plan = await diy.submissionPlan();
    lock(true);
    ++loadGeneration;
    await sourceQueue.catch(() => {});
    await validateRemote(plan);
    $('job').hidden = false;
    $('progress').value = 0;
    $('job-percent').textContent = '';
    follow = true;
    $('process-follow').setAttribute('aria-pressed', 'true');
    player.pause();
    $('process-waiting').hidden = false;
    $('job-text').textContent = previewOnly ? '正在准备全发丝预览' : '正在准备剪烫过程与完整资产计算';
    closeMobileSheets();

    const { job_id } = await json(previewOnly ? '/api/preview' : '/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ asset_id: plan.asset_id, plan }),
    });
    for (;;) {
      const job = await json('/api/jobs/' + job_id);
      $('job-text').textContent = job.message;
      $('job-percent').textContent = Math.round(100 * job.progress) + '%';
      $('progress').value = job.progress;
      if (job.status === 'failed') throw new Error(job.error);
      if (job.preview_run_id && !previewLoaded) {
        await loadPreview(job.preview_run_id, plan, { previewOnly });
        previewLoaded = true;
      }
      if (job.status === 'completed') {
        if (!previewOnly) {
          await refresh();
          await loadResult(job.run_id, { keepState: previewLoaded, autoplay: !previewLoaded });
          showToast('完整发型已生成并通过检查');
        }
        $('job').hidden = true;
        break;
      }
      await new Promise(resolve => setTimeout(resolve, 650));
    }
    return true;
  } catch (error) {
    fail(error);
    $('job-text').textContent = '本次没有完成，请修正后重试';
    if (previewLoaded) {
      $('process-validation').textContent = '当前为过程预览 · 本次完整结果未通过';
      $('cut-count').textContent = '—';
      $('perm-count').textContent = '—';
      $('dye-count').textContent = '—';
      $('verified').textContent = '未验收';
      $('verified').style.color = '#bbac88';
      $('status').textContent = '本次未完成';
      $('operation-records').textContent = '已保留本次过程预览。完整生成通过检查后可下载产物。';
      $('downloads').replaceChildren();
      loaded.previewOnly = true;
      diy.setDisplayed(loaded);
    }
    return false;
  } finally {
    lock(false);
    $('process-waiting').hidden = true;
  }
}

/* ---------------- Initialize Workbench & Liquid Glass Controllers ---------------- */
diy = new DIYWorkbench(document.querySelector('.controls'), {
  onRun: run,
  validateRemote,
  exportRemote,
  onDraftChange: draftChanged,
  onInspect: inspectStep,
  fitOperation: operation => sourceData?.descriptor.asset_id === draftSnapshot?.plan.asset_id && sourceData
    ? fitOperationToSource(sourceData.descriptor, sourceData.arrays, operation) : null,
  onColorPreview: operation => { if (mode === 'edit') renderInspection(operation); },
  onStatus: text => {
    resultStatus = text;
    refreshDisplayState();
  },
});

modeSeg = new LiquidGlassSegmented($('mode-switcher'), {
  initialValue: 'edit',
  onChange: val => {
    if (val === 'edit') diy.requestEditView().catch(fail);
    else { setMode(val); view('front'); }
  },
});

toolSeg = new LiquidGlassSegmented($('tool-switcher'), {
  initialValue: 'region',
  onChange: val => {
    if (busy) return;
    localBrush?.cancel();
    $('selection-tool').value = val;
    $('selection-tool').onchange();
  },
});

poseSeg = new LiquidGlassSegmented($('pose-tabs'), {
  initialValue: 'rest',
  onChange: val => {
    pose = val;
    for (const p of ['rest', 'current']) $('show-' + p).classList.toggle('active', p === val);
    setStage(stageIndex);
  },
});

dragManager = new DragManager({
  resetButton: $('btn-reset-panels'),
  snapGuideLeft: $('snap-guide-left'),
  snapGuideRight: $('snap-guide-right'),
  onSnapChange: () => hoverAutoCollapse?.sync(),
});
dragManager.register($('step-rail'), $('grip-left'), { edgeSnap: true, homeSide: 'left' });
dragManager.register($('inspector-card'), $('grip-right'), { edgeSnap: true, homeSide: 'right' });
document.querySelectorAll('[data-dock-grip]').forEach(grip => {
  dragManager.register($('bottom-dock-wrap'), grip, { edgeSnap: false });
});
dragManager.register($('process-detail'), $('process-detail'), { edgeSnap: false });
$('btn-reset-panels')?.addEventListener('click', () => dragManager.resetAll());

hoverAutoCollapse = new HoverAutoCollapse({
  leftRail: $('step-rail'),
  rightRail: $('inspector-card'),
  leftTab: $('edge-tab-left'),
  rightTab: $('edge-tab-right'),
  dragManager,
  isBusyOrBlocked: () => brushLocked || isDrawerOpen(),
});

caliper = createShearCaliper({
  sizeInput: $('brush-size'),
  radiusSelect: $('root-brush-radius'),
  triggerEl: $('caliper-trigger'),
  popoverEl: $('caliper-popover'),
  previewRingEl: $('center-size-preview'),
  onSizeChange: v => { $('brush-size-value').textContent = v + ' px'; },
  onRadiusChange: () => {},
});
caliper.sync();
$('caliper-trigger')?.addEventListener('click', () => {
  if ($('caliper-popover')?.classList.contains('is-open')) setViewOptsOpen(false);
});

/* ---------------- UI Event Bindings ---------------- */
for (const [trigger, panel] of [['jump-steps', 'step-rail'], ['jump-editor', 'inspector-card']]) {
  $(trigger).onclick = () => {
    if ($(panel).classList.contains('is-mobile-open')) closeMobileSheets();
    else openMobileSheet(panel, trigger);
  };
}
$('jump-viewer').onclick = closeMobileSheets;

async function continueResult() {
  if (busy || !loaded) return;
  try {
    await diy.adopt(loaded.plan);
    await diy.requestEditView();
    closeDrawer();
  } catch (error) {
    fail(error);
  }
}
$('use-result-plan').onclick = continueResult;
$('workflow-example').onclick = () => diy.loadCombinedExample().then(() => closeDrawer()).catch(fail);

for (const key of ['rest', 'current']) {
  $('show-' + key).onclick = e => {
    if (e.detail === 0) poseSeg?.setValue(key);
  };
}
$('mode-edit').onclick = e => { if (e.detail === 0) modeSeg?.setValue('edit'); };
$('mode-process').onclick = e => { if (e.detail === 0) modeSeg?.setValue('process'); };
$('mode-compare').onclick = e => { if (e.detail === 0) modeSeg?.setValue('compare'); };

$('inspect-guides').onchange = () => renderInspection();
$('inspect-highlight').onchange = () => renderInspection();
$('dye-shortcut').onclick = async () => {
  try {
    await diy.openDye();
    if (window.innerWidth <= 720) openMobileSheet('inspector-card', 'jump-editor');
  } catch (error) { fail(error); }
};
$('inspect-retry').onclick = () => {
  if (busy) return;
  sourceLoads.delete(draftSnapshot.plan.asset_id);
  showSource(draftSnapshot.plan.asset_id);
};

$('brush-size').addEventListener('input', () => {
  $('brush-size-value').textContent = $('brush-size').value + ' px';
  caliper?.sync();
});
$('root-brush-radius').addEventListener('change', () => caliper?.sync());

$('hand-direct').onclick = () => {
  if ($('hand-direct').disabled) return;
  handGestures?.cancel(); localBrush?.cancel();
  $('selection-tool').value = 'region'; syncBrushTool(); toolSeg?.setValue('region', {silent:true});
  const armed = $('hand-direct').getAttribute('aria-pressed') !== 'true';
  $('hand-direct').setAttribute('aria-pressed', String(armed)); directIndicator();
  reportTool(armed ? '在选中的发丝上拖动，松手写入本步。' : '已放下工具，可以旋转模型。');
  demo?.onDraft(draftSnapshot);
};
$('selection-tool').onchange = () => {
  handGestures?.cancel(); disarm();
  syncBrushTool();
  $('viewer-help').textContent = $('selection-tool').value === 'region'
    ? '点击发丝选区 · 拖动旋转 · 滚轮缩放'
    : '按住左键涂选 · 右键旋转 · 滚轮缩放';
  $('brush-feedback').textContent = $('selection-tool').value === 'region'
    ? ''
    : $('selection-tool').value === 'add'
      ? '用画笔涂过头发，松手保存这一笔；可用 [ / ] 调整粗细。'
      : '涂过已选发束可以减去；未选中的部分不会新增。';
};

document.querySelectorAll('[data-brush-tool]').forEach(button => {
  button.onclick = e => {
    if (e.detail === 0 && !busy) toolSeg?.setValue(button.dataset.brushTool);
  };
});

$('brush-clear').onclick = () => {
  try {
    localBrush.cancel();
    diy.clearRootBrush();
    $('brush-feedback').textContent = '局部选区已清空；撤销可以恢复。';
  } catch (error) {
    fail(error);
  }
};
$('brush-region').onclick = () => {
  try {
    localBrush.cancel();
    diy.useRegionSelection();
    $('selection-tool').value = 'region';
    syncBrushTool();
    $('viewer-help').textContent = '点击发丝选区 · 拖动旋转 · 滚轮缩放';
    $('brush-feedback').textContent = '已返回当前区域选择，局部限制已移除。';
  } catch (error) {
    fail(error);
  }
};

$('inspect-focus').onclick = () => {
  const regions = draftSnapshot?.operation.selection?.regions || ['all'];
  view(regions.length === 1 && regions[0] !== 'all' ? regions[0] : 'reset');
};
$('process-play').onclick = () => {
  if (!player.process) return;
  if (player.playing) player.pause();
  else player.play();
};
$('process-replay').onclick = () => {
  if (!player.process) return;
  setMode('process');
  player.seek(0);
  player.play();
};
$('process-seek').oninput = () => {
  const seconds = Number($('process-seek').value);
  player.pause();
  player.seek(seconds);
};
$('process-speed').onchange = () => { player.speed = Number($('process-speed').value); };
$('process-follow').onclick = () => {
  follow = !follow;
  $('process-follow').setAttribute('aria-pressed', String(follow));
};
document.querySelectorAll('[data-view]').forEach(button => {
  button.onclick = () => {
    follow = false;
    $('process-follow').setAttribute('aria-pressed', 'false');
    view(button.dataset.view);
  };
});
$('refresh').onclick = () => refresh().catch(fail);

try {
  initViewer();
  await refresh();
  setMode('edit');
} catch (error) {
  fail(error);
}

// Target-driven planning (planner or agent) and procedure films; reaches the editor only through these callbacks
new RestylePanel($('restyle-panel'), {
  catalog: () => catalog,
  activeAsset: () => diy.activeAsset,
  request: json,
  onError: fail,
  adopt: async plan => {
    if (busy) throw new Error('正在计算，请稍后再载入方案');
    await diy.adopt(plan);
    await diy.requestEditView();
    closeDrawer();
  },
  editorPlan: () => diy.checkedSnapshot(),
});

const reconstruction = new ReconstructionFlow({
  canOpen: () => !busy,
  onSample: async () => {
    await refresh();
    if (!diy.activeAsset) diy.install(catalog);
    await diy.requestEditView();
  },
  onReady: async job => {
    await refresh();
    const assetId = completedAsset(job, catalog.assets);
    if (!assetId) throw new Error('当前头部版本尚未确认或资产尚未登记，请返回检查页确认后重试。');
    sourceLoads.delete(assetId);
    diy.install(catalog, { activeAsset: assetId });
    await diy.requestEditView();
    const direction = reviewEditorDirection(job.review_camera);
    if (direction && target) {
      controls.target.copy(target);
      camera.position.copy(target).add(new THREE.Vector3(...direction).multiplyScalar(fittedDistance()));
      controls.update();
    }
  },
});
$('rebuild-head').onclick = () => { if (!busy) reconstruction.show(); };

// ?adopt=<job id>: a plan from the step demo page (lab.html), loaded into the editor
const params = new URLSearchParams(location.search);
const adoptJob = params.get('adopt');
if (adoptJob && /^[a-f0-9]{32}$/.test(adoptJob)) {
  try {
    const job = await json('/api/restyle/jobs/' + adoptJob);
    const plan = job.kind === 'plan' ? job.summary?.editable_plan : await json(`/restyle/${adoptJob}/plan.json`);
    if (!plan) throw new Error('这份方案没有可以在编辑器里运行的步骤');
    if (!catalog.assets.includes(plan.asset_id)) throw new Error(`这台机器没有安装 ${plan.asset_id}，不能载入这份方案`);
    await reconstruction.ready;
    reconstruction.stopPoll();
    reconstruction.hide();
    diy.install(catalog, { activeAsset: plan.asset_id });
    await diy.adopt(plan);
    await diy.requestEditView();
  } catch (error) {
    fail(error);
  }
}

const requestedAsset = params.get('asset');
if (requestedAsset && catalog.assets.includes(requestedAsset)) {
  await reconstruction.ready;
  reconstruction.stopPoll();
  reconstruction.hide();
  diy.install(catalog, { activeAsset: requestedAsset });
  await diy.requestEditView();
}

// ?restyle=<job id>: auto-open drawer to Restyle tab when jumping back with a restyle id
if (params.has('restyle')) {
  await reconstruction.ready;
  reconstruction.stopPoll();
  reconstruction.hide();
  if (!diy.activeAsset && catalog?.assets.length) diy.install(catalog);
  openDrawer('restyle');
}

// Ensure glass droplets measure cleanly after fonts & layout settle
requestAnimationFrame(() => {
  modeSeg?.measure();
  toolSeg?.measure();
  poseSeg?.measure();
});

// Demo initialization follows reconstruction initialization so URL rehearsals can dismiss it.
demo = new DemoMode({
  catalog: () => catalog, diy, request: json, validateRemote,
  isBusy: () => busy, getMode: () => mode, setMode, view, setStage, setHairDensity,
  getHairDensity: () => hairDensity,
  hairDensityStats: () => {
    const d = (mode === 'edit' ? sourceData : loaded)?.descriptor;
    return d && {total: d.total_strands, available: d.displayed_strands,
                 visible: Math.min(d.displayed_strands, strandsForDensity(d.total_strands, hairDensity))};
  },
  stageCount: () => loaded?.descriptor.stages.length ?? 0, player: () => player, loaded: () => loaded,
  waitForSource: async () => {
    if (sourceData?.descriptor.asset_id !== diy.activeAsset)
      await showSource(diy.activeAsset);
    if (sourceData?.descriptor.asset_id !== diy.activeAsset || !inspector)
      throw new Error('原始头发未能载入');
  },
  runPreview: async () => {
    if (!(await run(true)))
      throw new Error('预览没有完成');
  }, loadResult,
  armTool: on => {
    if (on !== ($('hand-direct').getAttribute('aria-pressed') === 'true')) {
      if (on)
        $('hand-direct').click();
      else {
        handGestures?.cancel();
        disarm();
      }
    }
  },
  toolState: () => ({
    available: !$('hand-direct').disabled, armed: $('hand-direct').getAttribute('aria-pressed') === 'true', name: draftSnapshot?.operation ? toolName(draftSnapshot.operation) : '工具'
  }),
  closeDrawer, toast: showToast, fail,
});
$('btn-demo').onclick = () => demo.openLauncher();
window.hairDemo = demo;                          // for debugging from the console, like lab.js's window.hairLab
if (params.has('demo')) {
  await reconstruction.ready;
  reconstruction.stopPoll();
  reconstruction.hide();
  if (!diy.activeAsset)
    diy.install(catalog);
  const value = params.get('demo'), style = params.get('style') || 'auto';
  if (value === '1')
    demo.openLauncher();
  else {
    const parts = value.split(':');
    await demo.start({
      source: parts[0] === 'plan' ? {
        kind: 'plan', assetId: parts[1], template: parts.slice(2).join(':') || '__draft'
      } : {
        kind: 'sample', key: value
      }, style
    });
  }
}
