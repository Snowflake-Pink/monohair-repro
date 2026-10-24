import * as THREE from './vendor/three.module.js';
import { OrbitControls } from './vendor/OrbitControls.js';

// Every line vertex below is a vertex of the exported MonoHair curves. Cutting
// swaps to the saved endpoint topology; it never interpolates to a new haircut.
const HAIR_VERTEX = /* glsl */ `
  attribute vec3 afterPosition;
  attribute float cutFrame;
  attribute float strandRank;
  attribute float regionCode;
  attribute float selectedRegion;
  attribute vec3 curveTangent;
  attribute float strandTone;
  uniform float uFrame;
  uniform float uOriginal;
  varying float vRank;
  varying float vRegion;
  varying float vSelected;
  varying float vShade;
  varying vec3 vTangent;
  varying vec3 vWorldPosition;
  void main() {
    vec3 p = position;
    if (uOriginal < 0.5 && cutFrame >= 0.0 && uFrame >= cutFrame) p = afterPosition;
    vRank = strandRank;
    vRegion = regionCode;
    vSelected = selectedRegion;
    vShade = (0.83 + 0.17 * clamp((p.z + 0.04) / 0.52, 0.0, 1.0)) * strandTone;
    vTangent = normalize(mat3(modelMatrix) * curveTangent);
    vWorldPosition = (modelMatrix * vec4(p, 1.0)).xyz;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
  }
`;

const CLIP_VERTEX = /* glsl */ `
  attribute float cutFrame;
  attribute float strandRank;
  attribute float regionCode;
  attribute float selectedRegion;
  attribute vec2 driftDirection;
  attribute vec3 curveTangent;
  attribute float strandTone;
  uniform float uFrame;
  uniform float uFps;
  uniform float uGravity;
  uniform float uRadialSpeed;
  uniform float uFloor;
  varying float vRank;
  varying float vRegion;
  varying float vSelected;
  varying float vShade;
  varying float vHidden;
  varying vec3 vTangent;
  varying vec3 vWorldPosition;
  void main() {
    float age = max(0.0, uFrame - cutFrame) / uFps;
    vec3 p = position;
    p.xy += driftDirection * uRadialSpeed * age;
    p.z = max(p.z - 0.5 * uGravity * age * age, uFloor + 0.002);
    vRank = strandRank;
    vRegion = regionCode;
    vSelected = selectedRegion;
    vShade = 0.92 * strandTone;
    vTangent = normalize(mat3(modelMatrix) * curveTangent);
    vWorldPosition = (modelMatrix * vec4(p, 1.0)).xyz;
    vHidden = uFrame < cutFrame ? 1.0 : 0.0;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
  }
`;

const HAIR_FRAGMENT = /* glsl */ `
  uniform vec3 uColor;
  uniform float uDensity;
  uniform float uHighlight;
  uniform float uRegionColors;
  uniform float uSelectedCode;
  uniform float uGhost;
  uniform float uOpacity;
  varying float vRank;
  varying float vRegion;
  varying float vSelected;
  varying float vShade;
  varying vec3 vTangent;
  varying vec3 vWorldPosition;
  #ifdef CLIPPINGS
    varying float vHidden;
  #endif
  void main() {
    if (vRank >= uDensity) discard;
    #ifdef CLIPPINGS
      if (vHidden > 0.5) discard;
    #endif
    vec3 color = uColor;
    float selected = uSelectedCode < -0.5 ? 1.0 : (abs(vRegion - uSelectedCode) < 0.5 ? 1.0 : 0.0);
    if (uHighlight > 0.5) color = selected > 0.5 ? vec3(0.55, 0.16, 0.035) : vec3(0.025, 0.26, 0.30);
    if (uRegionColors > 0.5) {
      if (vRegion < 0.5) color = vec3(0.93, 0.48, 0.25);
      else if (vRegion < 1.5) color = vec3(0.90, 0.65, 0.19);
      else if (vRegion < 2.5) color = vec3(0.31, 0.70, 0.66);
      else color = vec3(0.53, 0.58, 0.93);
    }
    if (uGhost > 0.5) color = vec3(0.18, 0.39, 0.48);
    // Cylindrical diffuse and a restrained Kajiya-Kay highlight expose the
    // actual bends of each polyline. The tangent is derived from native points.
    vec3 tangent = normalize(vTangent);
    vec3 keyDirection = normalize(vec3(-0.48, -0.64, 0.76));
    vec3 fillDirection = normalize(vec3(0.70, 0.52, 0.38));
    vec3 viewDirection = normalize(cameraPosition - vWorldPosition);
    float keyDot = dot(tangent, keyDirection);
    float fillDot = dot(tangent, fillDirection);
    float cylindricalDiffuse = sqrt(max(0.0, 1.0 - keyDot * keyDot));
    float cylindricalFill = sqrt(max(0.0, 1.0 - fillDot * fillDot));
    float lighting = 0.28 + 0.65 * cylindricalDiffuse + 0.13 * cylindricalFill;
    vec3 halfDirection = normalize(keyDirection + viewDirection);
    float tangentHalf = dot(tangent, halfDirection);
    float specular = pow(sqrt(max(0.0, 1.0 - tangentHalf * tangentHalf)), 38.0) * 0.095;
    float depthShade = clamp(1.10 - 0.14 * length(cameraPosition - vWorldPosition), 0.70, 1.0);
    vec3 litColor = color * lighting * vShade * depthShade;
    litColor += vec3(0.58, 0.45, 0.32) * specular * (uHighlight > 0.5 || uRegionColors > 0.5 ? 0.5 : 1.0);
    gl_FragColor = vec4(litColor, uOpacity);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;

const DTYPES = { float32: Float32Array, uint32: Uint32Array, int32: Int32Array, int8: Int8Array, uint8: Uint8Array };
const clamp = (n, a, b) => Math.min(b, Math.max(a, n));
const finite = (value, fallback) => Number.isFinite(Number(value)) ? Number(value) : fallback;

function typedArrays(manifest, buffer) {
  const result = {};
  for (const [name, spec] of Object.entries(manifest.arrays || {})) {
    const Type = DTYPES[spec.dtype];
    if (!Type) throw new Error(`不支持的数据类型：${name}/${spec.dtype}`);
    const length = spec.shape.reduce((a, b) => a * b, 1);
    if (spec.byte_offset < 0 || spec.byte_offset + spec.byte_length > buffer.byteLength || length * Type.BYTES_PER_ELEMENT !== spec.byte_length) {
      throw new Error(`几何数据不完整：${name}`);
    }
    result[name] = new Type(buffer, spec.byte_offset, length);
  }
  for (const name of ['pos', 'after_pos_for_fixed_topology', 'off', 'counts', 'ids', 'cut_mask', 'cut_frame', 'region_labels', 'region_mask', 'bust_v', 'bust_f']) {
    if (!result[name]) throw new Error(`几何数据缺少 ${name}`);
  }
  if (result.pos.length !== result.after_pos_for_fixed_topology.length || result.off.length !== result.counts.length + 1 || result.off.at(-1) * 3 !== result.pos.length) {
    throw new Error('发丝点数与拓扑不一致');
  }
  return result;
}

function curveIndices(offsets) {
  let segments = 0;
  for (let i = 0; i < offsets.length - 1; i++) segments += Math.max(0, offsets[i + 1] - offsets[i] - 1);
  const index = new Uint32Array(segments * 2);
  let j = 0;
  for (let i = 0; i < offsets.length - 1; i++) {
    for (let p = offsets[i]; p + 1 < offsets[i + 1]; p++) {
      index[j++] = p;
      index[j++] = p + 1;
    }
  }
  return index;
}

function stableRanks(ids) {
  // A stable shuffled density sample avoids showing only the first native IDs.
  const order = Array.from(ids, (id, i) => {
    let hash = (id ^ 0x9e3779b9) >>> 0;
    hash = Math.imul(hash ^ (hash >>> 16), 0x85ebca6b) >>> 0;
    hash = Math.imul(hash ^ (hash >>> 13), 0xc2b2ae35) >>> 0;
    return [hash ^ (hash >>> 16), i];
  });
  order.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const ranks = new Uint32Array(ids.length);
  order.forEach((entry, i) => { ranks[entry[1]] = i; });
  return ranks;
}

function repeatedAttributes(data, ranks, clip = false) {
  const off = clip ? data.clip_off : data.off;
  const n = off.at(-1) || 0;
  const attrs = {
    cutFrame: new Float32Array(n), strandRank: new Float32Array(n),
    regionCode: new Float32Array(n), selectedRegion: new Float32Array(n),
    curveTangent: new Float32Array(n * 3), strandTone: new Float32Array(n),
  };
  if (clip) attrs.driftDirection = new Float32Array(n * 2);
  for (let i = 0; i < off.length - 1; i++) {
    const owner = clip ? data.clip_owner[i] : i;
    const start = off[i], end = off[i + 1];
    attrs.cutFrame.fill(clip ? data.clip_cut_frame[i] : data.cut_frame[i], start, end);
    attrs.strandRank.fill(ranks[owner], start, end);
    attrs.regionCode.fill(data.region_labels[owner], start, end);
    attrs.selectedRegion.fill(data.region_mask[owner], start, end);
    let toneHash = Math.imul((data.ids[owner] ^ 0x7f4a7c15) >>> 0, 0x85ebca6b) >>> 0;
    toneHash = Math.imul(toneHash ^ (toneHash >>> 13), 0xc2b2ae35) >>> 0;
    attrs.strandTone.fill(0.86 + 0.28 * toneHash / 0xffffffff, start, end);
    const positions = clip ? data.clip_pos : data.pos;
    for (let p = start; p < end; p++) {
      const a = Math.max(start, p - 1), b = Math.min(end - 1, p + 1);
      const x = positions[b * 3] - positions[a * 3];
      const y = positions[b * 3 + 1] - positions[a * 3 + 1];
      const z = positions[b * 3 + 2] - positions[a * 3 + 2];
      const length = Math.hypot(x, y, z);
      attrs.curveTangent[p * 3] = length > 1e-12 ? x / length : 0;
      attrs.curveTangent[p * 3 + 1] = length > 1e-12 ? y / length : 0;
      attrs.curveTangent[p * 3 + 2] = length > 1e-12 ? z / length : 1;
    }
    if (clip) {
      const x = data.clip_centers[i * 3], y = data.clip_centers[i * 3 + 1];
      const radius = Math.max(Math.hypot(x, y), 1e-12);
      for (let p = start; p < end; p++) {
        attrs.driftDirection[p * 2] = x / radius;
        attrs.driftDirection[p * 2 + 1] = y / radius;
      }
    }
  }
  return attrs;
}

function makeUniforms(meta, original = false) {
  return {
    uFrame: { value: 1 }, uOriginal: { value: original ? 1 : 0 },
    uDensity: { value: 6000 }, uHighlight: { value: 0 }, uRegionColors: { value: 0 }, uSelectedCode: { value: -1 },
    uColor: { value: new THREE.Color('#76503b') }, uGhost: { value: 0 }, uOpacity: { value: 1 },
    uFps: { value: meta.fps || 24 }, uGravity: { value: meta.gravity_m_s2 ?? 1.6 },
    uRadialSpeed: { value: meta.radial_speed_m_s ?? 0.12 }, uFloor: { value: meta.floor_z_m ?? -0.045 },
  };
}

function makeHair(data, ranks, meta, original = false, clip = false) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(clip ? data.clip_pos : data.pos, 3));
  if (!clip) geometry.setAttribute('afterPosition', new THREE.BufferAttribute(data.after_pos_for_fixed_topology, 3));
  const attrs = repeatedAttributes(data, ranks, clip);
  for (const [name, values] of Object.entries(attrs)) {
    geometry.setAttribute(name, new THREE.BufferAttribute(values, name === 'driftDirection' ? 2 : name === 'curveTangent' ? 3 : 1));
  }
  geometry.setIndex(new THREE.BufferAttribute(curveIndices(clip ? data.clip_off : data.off), 1));
  geometry.computeBoundingSphere();
  const material = new THREE.ShaderMaterial({
    uniforms: makeUniforms(meta, original), vertexShader: clip ? CLIP_VERTEX : HAIR_VERTEX,
    fragmentShader: HAIR_FRAGMENT, defines: clip ? { CLIPPINGS: 1 } : {},
    transparent: true, depthTest: true, depthWrite: !clip,
  });
  const object = new THREE.LineSegments(geometry, material);
  object.frustumCulled = !clip;
  object.renderOrder = clip ? 3 : original ? 1 : 2;
  object.name = clip ? 'Detached original tails' : original ? 'Original native strands' : 'Exact saved haircut';
  return object;
}

function disposeObject(root) {
  const geometries = new Set(), materials = new Set();
  root?.traverse(object => {
    if (object.geometry) geometries.add(object.geometry);
    for (const material of Array.isArray(object.material) ? object.material : [object.material]) {
      if (material) materials.add(material);
    }
  });
  geometries.forEach(geometry => geometry.dispose());
  materials.forEach(material => material.dispose());
}

export class HairViewer {
  constructor(host, { onStats = () => {}, onError = () => {} } = {}) {
    if (!host) throw new Error('缺少 3D 画布容器');
    this.host = host;
    this.onStats = onStats;
    this.onError = onError;
    this.mode = 'split';
    this.frame = 1;
    this.density = 6000;
    this.highlight = false;
    this.regionColors = false;
    this.bustVisible = true;
    this.clippingsVisible = true;
    this.guideVisible = false;
    this.scissorsVisible = true;
    this.autoRotate = false;
    this.disposed = false;
    this.loadToken = 0;
    this.referenceToken = 0;
    this.useSavedReference = false;
    this.referenceManifest = null;
    this.draft = null;
    this.visible = true;
    this.needsRender = true;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, preserveDrawingBuffer: true, powerPreference: 'high-performance' });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.5));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.1;
    this.renderer.setClearColor('#181b1d', 1);
    this.renderer.domElement.className = 'hair-viewer-canvas';
    this.renderer.domElement.setAttribute('aria-label', '真实 MonoHair 头发交互视图，可拖动旋转、滚轮缩放、右键平移');
    this.renderer.domElement.addEventListener('webglcontextlost', event => {
      event.preventDefault();
      this.onError(new Error('显卡画布已暂停，请刷新页面重新加载。可先降低显示密度。'));
    });
    host.appendChild(this.renderer.domElement);
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#181b1d');
    this.camera = new THREE.PerspectiveCamera(31, 1, 0.005, 30);
    this.camera.up.set(0, 0, 1);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.onControlsChange = () => { this.needsRender = true; };
    this.controls.addEventListener('change', this.onControlsChange);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.09;
    this.controls.minDistance = 0.18;
    this.controls.maxDistance = 3.5;
    this.controls.autoRotateSpeed = 0.6;
    this.controls.target.set(0, 0, 0.24);
    this.camera.position.set(-0.83, -1.35, 0.52);
    this.stage = this.createStage();
    this.scene.add(this.stage);
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(host);
    this.intersectionObserver = new IntersectionObserver(entries => {
      this.visible = entries[0]?.isIntersecting ?? true;
      if (this.visible) this.needsRender = true;
    });
    this.intersectionObserver.observe(host);
    this.lastStatsAt = 0;
    this.lastTick = performance.now();
    this.tick = time => {
      if (this.disposed) return;
      this.raf = requestAnimationFrame(this.tick);
      const dt = Math.min((time - this.lastTick) / 1000, 0.1);
      this.lastTick = time;
      if (document.hidden || !this.visible || this.width < 2 || this.height < 2) return;
      const cameraChanged = this.controls.update(dt);
      if (cameraChanged || this.needsRender || this.autoRotate) this.render();
      if (time - this.lastStatsAt > 900) {
        this.lastStatsAt = time;
        this.onStats(this.getStats());
      }
    };
    this.resize();
    this.raf = requestAnimationFrame(this.tick);
  }

  createStage() {
    const group = new THREE.Group();
    group.name = 'Studio';
    group.add(new THREE.HemisphereLight('#fff3df', '#66625d', 1.6));
    const key = new THREE.DirectionalLight('#ffead1', 2.0);
    key.position.set(-0.8, -1.2, 1.5);
    group.add(key);
    const fill = new THREE.DirectionalLight('#ccd5d8', 0.7);
    fill.position.set(1.2, 0.8, 0.9);
    group.add(fill);
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(12, 12), new THREE.MeshStandardMaterial({ color: '#202325', roughness: 1 }));
    floor.position.z = -0.045;
    group.add(floor);
    const grid = new THREE.GridHelper(1.3, 26, '#3b3f41', '#2c3032');
    grid.rotation.x = Math.PI / 2;
    grid.position.z = -0.0448;
    grid.material.transparent = true;
    grid.material.opacity = 0.42;
    group.add(grid);
    const circle = new THREE.Mesh(new THREE.CircleGeometry(0.31, 80), new THREE.MeshBasicMaterial({ color: '#101213', transparent: true, opacity: 0.37, depthWrite: false }));
    circle.position.z = -0.0446;
    group.add(circle);
    return group;
  }

  async load(manifestUrl) {
    const token = ++this.loadToken;
    this.referenceToken++;
    this.referenceAbortController?.abort();
    this.abortController?.abort();
    const abort = new AbortController();
    this.abortController = abort;
    const url = new URL(manifestUrl, location.href);
    const response = await fetch(url, { signal: abort.signal });
    if (!response.ok) throw new Error(`读取模型说明失败 (${response.status})`);
    const manifest = await response.json();
    const binaryUrl = new URL(manifest.binary_file || 'geometry.bin', url);
    const geometryResponse = await fetch(binaryUrl, { signal: abort.signal });
    if (!geometryResponse.ok) throw new Error(`读取模型几何失败 (${geometryResponse.status})`);
    const buffer = await geometryResponse.arrayBuffer();
    if (token !== this.loadToken || this.disposed) return null;
    if (manifest.bytes != null && buffer.byteLength !== manifest.bytes) throw new Error('几何文件长度校验失败');
    const data = typedArrays(manifest, buffer);
    const meta = manifest.meta || manifest.metadata || {};
    const ranks = stableRanks(data.ids);
    const group = new THREE.Group();
    const original = makeHair(data, ranks, meta, true);
    const result = makeHair(data, ranks, meta);
    group.add(original, result);
    let clippings = null;
    if (data.clip_pos?.length && data.clip_off?.length > 1) {
      clippings = makeHair(data, ranks, meta, false, true);
      group.add(clippings);
    }
    const bustGeometry = new THREE.BufferGeometry();
    bustGeometry.setAttribute('position', new THREE.BufferAttribute(data.bust_v, 3));
    bustGeometry.setIndex(new THREE.BufferAttribute(new Uint32Array(data.bust_f), 1));
    bustGeometry.computeVertexNormals();
    const bust = new THREE.Mesh(bustGeometry, new THREE.MeshStandardMaterial({ color: '#b8b2a7', roughness: 0.76, metalness: 0.02, side: THREE.DoubleSide }));
    bust.name = 'Original MonoHair head mesh';
    group.add(bust);
    const scissors = this.createScissors();
    group.add(scissors);
    if (this.model) {
      this.scene.remove(this.model);
      disposeObject(this.model);
    }
    this.model = group;
    this.original = original;
    this.result = result;
    this.clippings = clippings;
    this.bust = bust;
    this.scissors = scissors;
    this.data = data;
    this.ranks = ranks;
    this.manifest = manifest;
    this.meta = meta;
    this.useSavedReference = false;
    this.referenceManifest = null;
    this.scene.add(group);
    this.guide = null;
    this.draft = null;
    this.rebuildGuide();
    this.syncUniforms();
    this.updateTool();
    this.onStats(this.getStats());
    this.render();
    return manifest;
  }

  async loadReference(manifestUrl = null) {
    const token = ++this.referenceToken;
    const mainToken = this.loadToken;
    this.referenceAbortController?.abort();
    if (!this.data || !this.model) {
      if (manifestUrl == null) return null;
      throw new Error('请先加载右侧剪发结果，再选择左侧对比结果');
    }
    if (manifestUrl == null) {
      if (this.useSavedReference) {
        const original = makeHair(this.data, this.ranks, this.meta, true);
        this.model.remove(this.original);
        disposeObject(this.original);
        this.original = original;
        this.model.add(original);
      }
      this.useSavedReference = false;
      this.referenceManifest = null;
      this.syncUniforms();
      this.render();
      this.onStats(this.getStats());
      return null;
    }
    const mainData = this.data;
    const abort = new AbortController();
    this.referenceAbortController = abort;
    const url = new URL(manifestUrl, location.href);
    const response = await fetch(url, { signal: abort.signal });
    if (!response.ok) throw new Error(`读取对比模型说明失败 (${response.status})`);
    const manifest = await response.json();
    const geometryResponse = await fetch(new URL(manifest.binary_file || 'geometry.bin', url), { signal: abort.signal });
    if (!geometryResponse.ok) throw new Error(`读取对比模型几何失败 (${geometryResponse.status})`);
    const buffer = await geometryResponse.arrayBuffer();
    if (this.disposed || token !== this.referenceToken || mainToken !== this.loadToken || mainData !== this.data) return null;
    if (manifest.bytes != null && buffer.byteLength !== manifest.bytes) throw new Error('对比几何文件长度校验失败');
    const meta = manifest.meta || manifest.metadata || {};
    const currentAsset = this.manifest.asset_id || this.meta.asset_id;
    const referenceAsset = manifest.asset_id || meta.asset_id;
    if (!currentAsset || referenceAsset !== currentAsset) throw new Error('只能比较同一个原始头发资产的结果');
    const data = typedArrays(manifest, buffer);
    // Comparing aligned native IDs and coordinates also catches a changed seed,
    // strand sample, source file or coordinate transform behind the same name.
    for (const name of ['ids', 'off', 'counts', 'pos']) {
      const a = mainData[name], b = data[name];
      if (a.length !== b.length) throw new Error('对比结果的原始发丝采样不一致，请使用相同资产与显示采样');
      for (let i = 0; i < a.length; i++) {
        if (a[i] !== b[i]) throw new Error('对比结果的原始发丝坐标或编号不一致');
      }
    }
    const reference = makeHair(data, this.ranks, meta, false);
    reference.name = 'Saved reference haircut';
    this.model.remove(this.original);
    disposeObject(this.original);
    this.original = reference;
    this.model.add(reference);
    this.useSavedReference = true;
    this.referenceManifest = manifest;
    this.syncUniforms();
    this.render();
    this.onStats(this.getStats());
    return manifest;
  }

  resize() {
    this.width = Math.max(1, this.host.clientWidth);
    this.height = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(this.width, this.height, false);
    this.updateAspect();
  }

  updateAspect() {
    this.camera.aspect = (this.mode === 'split' ? this.width / 2 : this.width) / this.height;
    this.camera.updateProjectionMatrix();
    this.needsRender = true;
  }

  syncUniforms() {
    this.needsRender = true;
    this.highlightActive = this.highlight && (this.draft !== null ||
      (this.frame >= 25 && this.frame <= (this.meta?.sweep_end || 216)));
    for (const object of [this.original, this.result, this.clippings]) {
      if (!object) continue;
      const uniforms = object.material.uniforms;
      uniforms.uFrame.value = this.frame;
      uniforms.uDensity.value = this.density;
      uniforms.uHighlight.value = this.highlightActive ? 1 : 0;
      uniforms.uRegionColors.value = this.regionColors ? 1 : 0;
      const selection = this.draft?.region || this.meta?.selected_region || 'all';
      uniforms.uSelectedCode.value = ({ right: 0, back: 1, left: 2, front: 3 })[selection] ?? -1;
      if (this.hairColor) uniforms.uColor.value.set(this.hairColor);
    }
    if (this.original) {
      const ghost = this.mode === 'overlay';
      this.original.material.uniforms.uFrame.value = this.useSavedReference
        ? (this.referenceManifest?.meta?.frames || this.referenceManifest?.metadata?.frames || 288)
        : this.frame;
      this.original.material.uniforms.uOriginal.value = this.useSavedReference ? 0 : 1;
      if (this.useSavedReference) this.original.material.uniforms.uHighlight.value = 0;
      this.original.material.uniforms.uGhost.value = ghost ? 1 : 0;
      this.original.material.uniforms.uOpacity.value = ghost ? 0.16 : 1;
      this.original.material.depthWrite = !ghost;
    }
    if (this.bust) this.bust.visible = this.bustVisible;
  }

  render() {
    if (this.disposed || !this.width || !this.height) return;
    const renderer = this.renderer;
    this.updateTool();
    renderer.setScissorTest(false);
    renderer.setViewport(0, 0, this.width, this.height);
    renderer.clear();
    if (this.mode === 'split') {
      const half = Math.floor(this.width / 2);
      renderer.setScissorTest(true);
      renderer.setViewport(0, 0, half, this.height);
      renderer.setScissor(0, 0, half, this.height);
      this.showComparisonSide(true);
      renderer.render(this.scene, this.camera);
      renderer.setViewport(half, 0, this.width - half, this.height);
      renderer.setScissor(half, 0, this.width - half, this.height);
      this.showComparisonSide(false);
      renderer.render(this.scene, this.camera);
      renderer.setScissorTest(false);
    } else {
      renderer.setViewport(0, 0, this.width, this.height);
      this.showComparisonSide(false);
      if (this.original) this.original.visible = this.mode === 'overlay';
      renderer.render(this.scene, this.camera);
    }
    this.needsRender = false;
  }

  showComparisonSide(original) {
    if (!this.model) return;
    this.original.visible = original;
    this.result.visible = !original;
    if (this.clippings) this.clippings.visible = !original && this.clippingsVisible;
    if (this.guide) this.guide.visible = !original && this.guideVisible;
    if (this.scissors) this.scissors.visible = !original && this.scissorsVisible && this.hasCuts && this.frame >= (this.meta.sweep_start || 49) && this.frame <= (this.meta.sweep_end || 216);
  }

  createScissors() {
    const root = new THREE.Group();
    root.name = 'Schematic scissors';
    const steel = new THREE.MeshStandardMaterial({ color: '#d1dee4', roughness: 0.24, metalness: 0.8 });
    const dark = new THREE.MeshStandardMaterial({ color: '#e8a552', roughness: 0.37, metalness: 0.3 });
    const blades = [];
    for (const side of [-1, 1]) {
      const bladeGroup = new THREE.Group();
      const shape = new THREE.Shape();
      shape.moveTo(0, -0.003);
      shape.lineTo(0.09, -0.0007);
      shape.lineTo(0.099, 0);
      shape.lineTo(0.09, 0.0015);
      shape.lineTo(0, 0.003);
      shape.closePath();
      const blade = new THREE.Mesh(new THREE.ExtrudeGeometry(shape, { depth: 0.0012, bevelEnabled: false }), steel);
      blade.position.z = side * 0.0007;
      bladeGroup.add(blade);
      const ring = new THREE.Mesh(new THREE.TorusGeometry(0.012, 0.0025, 8, 24), dark);
      ring.position.set(-0.036, side * 0.010, 0);
      bladeGroup.add(ring);
      const shank = new THREE.Mesh(new THREE.BoxGeometry(0.033, 0.004, 0.002), steel);
      shank.position.set(-0.015, side * 0.005, 0);
      shank.rotation.z = -side * 0.19;
      bladeGroup.add(shank);
      root.add(bladeGroup);
      blades.push(bladeGroup);
    }
    const pivot = new THREE.Mesh(new THREE.SphereGeometry(0.0035, 12, 8), dark);
    root.add(pivot);
    root.userData.blades = blades;
    return root;
  }

  rebuildGuide() {
    if (!this.data) return;
    if (this.guide) {
      this.model.remove(this.guide);
      disposeObject(this.guide);
    }
    const meta = this.meta;
    const saved = this.manifest.parameters || meta.parameters || {};
    const params = { ...saved, ...(this.draft || {}) };
    let plane = finite(meta.plane_z_m ?? this.manifest.plane_z_m, NaN);
    const slopeSaved = finite(saved.cut_slope, 0.18);
    if (!Number.isFinite(plane)) {
      const values = [];
      for (let i = 0; i < this.data.cut_mask.length; i++) if (this.data.cut_mask[i]) values.push(this.data.cut_points[i * 3 + 2] - slopeSaved * this.data.cut_points[i * 3 + 1]);
      values.sort((a, b) => a - b);
      plane = values.length ? values[Math.floor(values.length / 2)] : 0.2;
    }
    const savedHeight = finite(saved.cut_below_nose_mm ?? saved.cut_height_mm, 105);
    const draftHeight = finite(params.cut_below_nose_mm ?? params.cut_height_mm, savedHeight);
    plane += (savedHeight - draftHeight) / 1000;
    const slope = finite(params.cut_slope, slopeSaved);
    const center = meta.sweep_center_xy_m || meta.partition?.center_xy_m || [0, 0];
    const region = params.region || meta.selected_region || 'all';
    const codes = { right: 0, back: 1, left: 2, front: 3 };
    const span = region === 'all' ? Math.PI * 2 : Math.PI / 2;
    const phi0 = region === 'all' ? (meta.phi0 ?? -Math.PI / 2) : (codes[region] ?? 0) * Math.PI / 2 + Math.PI / 4;
    const bins = 96;
    const envelope = Array.from({ length: bins }, () => []);
    for (let i = 0; i < this.data.cut_mask.length; i++) {
      if (!this.data.cut_mask[i]) continue;
      const x = this.data.cut_points[i * 3] - center[0], y = this.data.cut_points[i * 3 + 1] - center[1];
      const sameRegion = region === (meta.selected_region || 'all');
      const phase = sameRegion && this.data.sweep_u
        ? this.data.sweep_u[i]
        : ((phi0 - Math.atan2(y, x)) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2) / span;
      if (region !== 'all' && phase > 1) continue;
      envelope[Math.min(bins - 1, Math.floor(phase * bins))].push(Math.hypot(x, y));
    }
    const radii = envelope.map(values => {
      values.sort((a, b) => a - b);
      return values.length ? values[Math.floor((values.length - 1) * 0.97)] + 0.014 : NaN;
    });
    const valid = radii.map((r, i) => Number.isFinite(r) ? i : -1).filter(i => i >= 0);
    for (let i = 0; i < bins; i++) {
      if (Number.isFinite(radii[i])) continue;
      if (!valid.length) { radii[i] = 0.15; continue; }
      let nearest = valid[0];
      for (const j of valid) if (Math.abs(j - i) < Math.abs(nearest - i)) nearest = j;
      radii[i] = radii[nearest];
    }
    const smoothed = radii.map((_, i) => {
      let sum = 0;
      for (let j = -3; j <= 3; j++) sum += radii[region === 'all' ? (i + j + bins) % bins : clamp(i + j, 0, bins - 1)];
      return sum / 7;
    });
    this.path = { center, phi0, span, radii: smoothed, plane, slope };
    this.hasCuts = this.data.cut_mask.some(value => value > 0);
    const guide = new THREE.Group();
    const points = [];
    for (let i = 0; i <= bins; i++) {
      const phi = phi0 - i / bins * span;
      const r = smoothed[Math.min(i, bins - 1)];
      const x = center[0] + Math.cos(phi) * r, y = center[1] + Math.sin(phi) * r;
      points.push(new THREE.Vector3(x, y, plane + slope * y));
    }
    const arc = new THREE.Line(new THREE.BufferGeometry().setFromPoints(points), new THREE.LineDashedMaterial({ color: '#e6b86d', dashSize: 0.008, gapSize: 0.005, transparent: true, opacity: 0.85 }));
    arc.computeLineDistances();
    guide.add(arc);
    const planeGeometry = new THREE.BufferGeometry();
    const size = 0.29;
    const verts = [-size, -size, size, -size, size, size, -size, size].flatMap((_, i, array) => i % 2 ? [] : [array[i], array[i + 1], plane + slope * array[i + 1]]);
    planeGeometry.setAttribute('position', new THREE.Float32BufferAttribute(verts, 3));
    planeGeometry.setIndex([0, 1, 2, 0, 2, 3]);
    planeGeometry.computeVertexNormals();
    const reference = new THREE.Mesh(planeGeometry, new THREE.MeshBasicMaterial({ color: '#d2a66b', transparent: true, opacity: 0.07, side: THREE.DoubleSide, depthWrite: false }));
    guide.add(reference);
    guide.name = 'Draft reference plane and cutting arc';
    this.guide = guide;
    this.model.add(guide);
    this.needsRender = true;
  }

  updateTool() {
    if (!this.scissors || !this.path) return;
    const { phi0, span, radii, center, plane, slope } = this.path;
    const begin = this.meta.sweep_start || 49, end = this.meta.sweep_end || 216;
    const u = clamp((this.frame - begin) / Math.max(1, end - begin), 0, 1);
    const phi = phi0 - u * span;
    const sample = u * (radii.length - 1), i = Math.floor(sample);
    const radius = radii[i] * (1 - (sample - i)) + radii[Math.min(i + 1, radii.length - 1)] * (sample - i) + 0.026;
    const x = center[0] + radius * Math.cos(phi), y = center[1] + radius * Math.sin(phi);
    this.scissors.position.set(x, y, plane + slope * y + 0.002);
    const normal = new THREE.Vector3(0, -slope, 1).normalize();
    const forward = new THREE.Vector3(-Math.cos(phi), -Math.sin(phi), -slope * Math.sin(phi)).normalize();
    const across = new THREE.Vector3().crossVectors(normal, forward).normalize();
    forward.crossVectors(across, normal).normalize();
    this.scissors.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(forward, across, normal));
    const opening = THREE.MathUtils.degToRad(17) * (0.5 + 0.5 * Math.sin(2 * Math.PI * (this.frame - begin) / 8));
    this.scissors.userData.blades.forEach((blade, i) => { blade.rotation.z = opening * (i ? 1 : -1); });
  }

  setMode(mode) {
    if (!['split', 'single', 'overlay'].includes(mode)) return;
    this.mode = mode;
    this.updateAspect();
    this.syncUniforms();
  }
  setFrame(frame) {
    const next = clamp(Math.round(finite(frame, 1)), 1, this.meta?.frames || 288);
    if (next === this.frame) return;
    this.frame = next;
    this.syncUniforms();
  }
  setRegionHighlight(value) { this.highlight = Boolean(value); this.syncUniforms(); }
  setRegionColors(value) { this.regionColors = Boolean(value); this.syncUniforms(); }
  setDensity(value) { this.density = clamp(Math.round(finite(value, 6000)), 1, this.data?.counts.length || 12000); this.syncUniforms(); this.onStats(this.getStats()); }
  setBustVisible(value) { this.bustVisible = Boolean(value); this.syncUniforms(); }
  setClippingsVisible(value) { this.clippingsVisible = Boolean(value); this.needsRender = true; }
  setGuideVisible(value) { this.guideVisible = Boolean(value); this.needsRender = true; }
  setScissorsVisible(value) { this.scissorsVisible = Boolean(value); this.needsRender = true; }
  setHairColor(color) { this.hairColor = color; this.syncUniforms(); }
  setDraft(parameters = null) { this.draft = parameters; this.rebuildGuide(); this.syncUniforms(); }
  setAutoRotate(value) { this.autoRotate = Boolean(value); this.controls.autoRotate = this.autoRotate; this.needsRender = true; }

  setView(name) {
    const target = new THREE.Vector3(0, 0, 0.25);
    const distance = 1.32;
    const positions = {
      front: [0, -distance, 0.30], back: [0, distance, 0.30],
      left: [-distance, 0, 0.30], right: [distance, 0, 0.30],
      threeQuarter: this.meta?.selected_region === 'back' ? [-0.78, 1.15, 0.44] : [-0.78, -1.15, 0.44],
      rearQuarter: [-0.78, 1.15, 0.44], top: [0, 0, 1.5],
    };
    const position = positions[name] || positions.threeQuarter;
    this.controls.target.copy(target);
    this.camera.up.set(0, 0, 1);
    this.camera.position.set(...position);
    this.controls.update();
    this.needsRender = true;
  }

  reset() { this.setView('threeQuarter'); this.controls.saveState(); }

  getStats() {
    const data = this.data;
    let active = 0, sampledCuts = 0;
    if (data) {
      for (let i = 0; i < data.counts.length; i++) {
        if (this.ranks[i] >= this.density) continue;
        if (data.cut_mask[i]) sampledCuts++;
        if (data.cut_mask[i] && this.frame >= data.cut_frame[i]) active++;
      }
    }
    return {
      displayedStrands: data?.counts.length || 0,
      displayedPoints: data?.pos.length / 3 || 0,
      displayedCutStrands: sampledCuts,
      renderedCutStrands: active,
      density: Math.min(this.density, data?.counts.length || 0),
      frame: this.frame,
      fps: this.meta?.fps || 24,
      totalFrames: this.meta?.frames || 288,
      selectedRegion: this.meta?.selected_region || 'all',
      useSavedReference: this.useSavedReference,
      referenceAssetId: this.referenceManifest?.asset_id || this.referenceManifest?.meta?.asset_id || null,
      highlightActive: Boolean(this.highlightActive && !this.regionColors),
      regionColorsActive: this.regionColors,
      renderCalls: this.renderer.info.render.calls,
      webgl: this.renderer.capabilities.isWebGL2 ? 'WebGL 2' : 'WebGL',
    };
  }

  screenshot() { this.render(); return this.renderer.domElement.toDataURL('image/png'); }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.loadToken++;
    this.referenceToken++;
    this.abortController?.abort();
    this.referenceAbortController?.abort();
    cancelAnimationFrame(this.raf);
    this.resizeObserver.disconnect();
    this.intersectionObserver.disconnect();
    this.controls.removeEventListener('change', this.onControlsChange);
    this.controls.dispose();
    disposeObject(this.scene);
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
