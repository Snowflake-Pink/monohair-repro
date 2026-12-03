import { HairViewer } from './viewer.js';

const $ = (id) => document.getElementById(id);
const format = new Intl.NumberFormat('zh-CN');
const regionNames = { all: '全头', front: '前区', back: '后区', left: '左区', right: '右区' };
const state = { asset: 'big_wavy1', selected: 'regional_c02', catalog: null, result: null,
  manifest: null, frame: 288, playing: false, speed: 1, busy: false, region: 'back', tab: 'library',
  mode: 'split', reference: 'original', lastTime: 0, toastTimer: null, activeLoad: 0, draftDirty: false, legendKey: '' };
let viewer;

function notify(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4200);
}

function showError(error) {
  $('error-message').textContent = error?.message || String(error);
  $('error-panel').hidden = false;
  $('job-indicator').hidden = true;
  console.error(error);
}

function setBusy(busy) {
  state.busy = busy;
  document.querySelectorAll('.action-button, .preset-item, #asset-select, #reference-select').forEach((button) => { button.disabled = busy; });
  $('job-indicator').hidden = !busy;
  if (!busy) $('job-percent').textContent = '';
}

async function api(path, body) {
  const response = await fetch(path, body === undefined ? { cache: 'no-store' } : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  let data;
  try { data = await response.json(); } catch { throw new Error(`本地服务返回了无法读取的结果（${response.status}）`); }
  if (!response.ok) throw new Error(data.error || data.message || `本地服务错误 ${response.status}`);
  return data;
}

async function refreshCatalog() {
  state.catalog = await api('/api/catalog');
  renderPresets();
  renderReferences();
}

function renderReferences() {
  const presets = state.catalog?.presets.filter((p) => p.asset_id === state.asset && !p.is_original) || [];
  if (state.reference !== 'original' && !presets.some((p) => p.id === state.reference)) state.reference = 'original';
  const select = $('reference-select'); select.replaceChildren();
  const original = document.createElement('option'); original.value = 'original'; original.textContent = '原始头发'; select.append(original);
  for (const preset of presets) { const option = document.createElement('option'); option.value = preset.id; option.textContent = preset.label; select.append(option); }
  select.value = state.reference;
  const label = $('before-label'); label.replaceChildren(document.createTextNode(state.reference === 'original' ? '剪前 ' : '参照 '));
  const description = document.createElement('small'); description.textContent = state.reference === 'original' ? '原始参考' : presets.find((p) => p.id === state.reference)?.label || '已保存结果'; label.append(description);
  $('scene-wrapper').dataset.reference = state.reference;
}

async function submitAndWait(path, payload) {
  const submitted = await api(path, payload);
  let job;
  do {
    job = await api(`/api/jobs/${submitted.job_id}`);
    $('job-message').textContent = job.message || '本地计算中';
    if (Number.isFinite(job.progress)) {
      const progress = Math.round(job.progress <= 1 ? job.progress * 100 : job.progress);
      $('job-progress').value = progress;
      $('job-percent').textContent = `${progress}%`;
    }
    if (job.status === 'failed') throw new Error(job.error || job.message || '计算未完成');
    if (job.status !== 'completed') await new Promise((resolve) => setTimeout(resolve, 800));
  } while (job.status !== 'completed');
  return job.result;
}

function subtitle(preset) {
  if (preset.is_original) return '未经剪发 · 三维参考';
  const p = preset.parameters || {};
  const height = p.cut_below_nose_mm;
  const region = regionNames[p.region || 'all'];
  const status = preset.metrics?.target_status;
  return [region, height === undefined ? null : `${height} mm`, status === 'fail' ? '未达目标' : status === 'partial' ? '部分达成' : null].filter(Boolean).join(' · ');
}

function presetSummary(preset) {
  const summaries = {
    big_wavy_original: '还没剪过的长卷发，用来对照剪前的样子。',
    big_wavy_flat85: '沿同一条水平线剪短，发尾比较整齐，可与柔和版对比。',
    big_wavy_soft85: '剪短后保留卷曲，发尾略有长短差，看起来更柔和。',
    simulated_c01: '先少剪一点、多留些长度，这次还没达到预定效果。',
    simulated_c02: '根据试剪反馈调整，做成前长后短、发尾柔和的样子。',
    regional_c01: '先少剪一些后面的头发，前面和两侧保持原样。',
    regional_c02: '只把后面的头发修短，前面和两侧保留原来的长发。',
    short_curly_original: '还没剪过的短卷发，用来对照原来的长度和卷曲。',
    short_curly_bob: '只修齐少量较长的发尾，大多数短卷发保持原样。',
    short_curly_protected: '优先保留长度，不够长的发丝先不剪，整体变化较小。',
  };
  if (summaries[preset.id]) return summaries[preset.id];
  const p = preset.parameters || {};
  const region = p.region || preset.region || 'all';
  const areas = { all: '整顶头发', front: '前面的头发', back: '后面的头发', left: '左边的头发', right: '右边的头发' };
  const area = areas[region] || '选中区域的头发';
  if (/_c01$/.test(preset.id)) return `先多留一点长度，试剪${area}${region === 'all' ? '。' : '，其他区域不动。'}`;
  if (/_c0[2-5]$/.test(preset.id)) return `根据反馈再次试剪${area}${region === 'all' ? '。' : '，其他区域不动。'}`;
  const action = region === 'all' ? '按你的设置修剪整顶头发' : `只修剪${area}，其他区域不动`;
  const soft = (p.operation || p.op) === 'cut_soft' || p.softness_mm !== undefined;
  return `${action}；${soft ? '发尾略有长短差' : '发尾沿参考剪线修齐'}。`;
}

function renderPresets() {
  if (!state.catalog) return;
  const presets = state.catalog.presets.filter((p) => p.asset_id === state.asset);
  $('preset-count').textContent = `${presets.length} 个方案`;
  $('preset-list').replaceChildren();
  presets.forEach((preset, index) => {
    const button = document.createElement('button');
    button.className = `preset-item${preset.id === state.selected ? ' active' : ''}`;
    button.dataset.preset = preset.id;
    button.setAttribute('aria-pressed', String(preset.id === state.selected));
    button.disabled = state.busy || preset.available === false;
    const number = document.createElement('span'); number.className = 'preset-number'; number.textContent = String(index).padStart(2, '0');
    const content = document.createElement('span');
    const label = document.createElement('strong'); label.textContent = preset.label;
    const summary = document.createElement('span'); summary.className = 'preset-summary'; summary.textContent = presetSummary(preset);
    const sub = document.createElement('small'); sub.textContent = subtitle(preset);
    const dot = document.createElement('span'); dot.className = 'preset-dot';
    content.append(label, summary, sub); button.append(number, content, dot);
    button.addEventListener('click', () => loadPreset(preset.id));
    $('preset-list').append(button);
  });
}

async function runJob(path, payload, { exportOnly = false, referenceOnly = false } = {}) {
  if (state.busy) { notify('当前计算完成后，即可开始下一次操作。'); return null; }
  setBusy(true);
  $('error-panel').hidden = true;
  $('job-message').textContent = path === '/api/load' ? '读取真实模型与本地缓存' : '正在提交本地任务';
  $('job-progress').removeAttribute('value');
  const sequence = ++state.activeLoad;
  try {
    const result = await submitAndWait(path, payload);
    if (sequence !== state.activeLoad) return null;
    if (referenceOnly) {
      await viewer.loadReference(result.descriptor_url || result.dataset_url);
      state.reference = result.preset_id;
      renderReferences();
      return result;
    }
    if (exportOnly) {
      const existing = state.result?.downloads || [];
      if (state.result) state.result.downloads = [...new Map([...existing, ...(result.downloads || [])].map((d) => [d.url, d])).values()];
      renderDownloads(state.result?.downloads || result.downloads || []);
      notify(result.reused ? '已有 Blender 场景已列在下载区。' : 'Blender 场景已生成，可在下载区保存。');
      return result;
    }
    $('job-message').textContent = '数据已核验，正在创建三维画面';
    $('job-progress').value = 98;
    await showResult(result);
    return result;
  } catch (error) {
    showError(error);
    if (referenceOnly) $('reference-select').value = state.reference;
    return null;
  } finally { setBusy(false); }
}

async function loadPreset(id) {
  if (state.busy) return;
  const preset = state.catalog?.presets.find((p) => p.id === id);
  if (preset) { state.asset = preset.asset_id; $('asset-select').value = state.asset; }
  stopPlayback();
  await runJob('/api/load', { preset_id: id });
}

async function showResult(result) {
  const manifest = await viewer.load(result.descriptor_url || result.dataset_url);
  state.result = result;
  state.manifest = manifest;
  state.selected = result.preset_id;
  state.asset = result.preset?.asset_id || manifest.asset_id;
  $('asset-select').value = state.asset;
  $('scene-empty').hidden = true;
  $('scene-wrapper').dataset.loaded = 'true';
  $('scene-wrapper').dataset.preset = state.selected;
  if (result.preset && state.catalog && !state.catalog.presets.some((p) => p.id === state.selected)) state.catalog.presets.push(result.preset);
  await refreshCatalog();
  if (state.reference !== 'original') {
    const reference = await submitAndWait('/api/load', { preset_id: state.reference });
    await viewer.loadReference(reference.descriptor_url || reference.dataset_url);
    renderReferences();
  }
  const parameters = result.parameters || manifest.parameters || {};
  copyParameters(parameters);
  applySceneSettings();
  // Keep the user's chosen view after each edit; default shows the posterior cut.
  const activeView = document.querySelector('#camera-options [aria-pressed="true"]')?.dataset.view;
  viewer.setView(activeView || 'threeQuarter');
  state.draftDirty = false;
  viewer.setDraft(null);
  stopPlayback();
  setFrame(288);
  renderResult(result, manifest);
  renderWorkflow(result);
  renderDownloads(result.downloads || []);
  const full = manifest.meta?.source_strands || result.metrics?.total_strands;
  const displayed = manifest.meta?.displayed_strands || 6000;
  $('sample-note').textContent = `显示 ${format.format(Math.min(Number($('density-select').value), displayed))} 根固定抽样 / 完整结果 ${full ? format.format(full) : '全部'} 根`;
}

function renderResult(result, manifest) {
  const metrics = result.metrics || {};
  const original = result.preset?.is_original;
  const status = original ? 'original' : metrics.target_status;
  const badge = $('result-badge');
  badge.className = `status-badge ${['pass', 'fail', 'partial'].includes(status) ? status : ''}`;
  badge.textContent = { pass: '目标通过', fail: '未达目标', partial: '部分达成', original: '原始参考' }[status] || '几何已生成';
  $('result-title').textContent = result.preset?.label || '自定义剪发';
  $('result-description').textContent = result.preset ? presetSummary(result.preset) : '实际剪发后经独立检查，完整结果可下载。';
  const total = metrics.total_strands || manifest.meta?.source_strands || 0;
  $('metric-cut').textContent = original ? '0' : Number.isFinite(metrics.cut_strands) ? format.format(metrics.cut_strands) : '–';
  const regional = (metrics.selected_region || result.parameters?.region || 'all') !== 'all';
  $('metric-kept-label').textContent = regional ? '区外保留' : '未被剪短';
  $('metric-kept').textContent = format.format(regional ? metrics.excluded_region_strands || 0 : total - (metrics.cut_strands || 0));
  $('metric-roots').textContent = Number.isFinite(metrics.max_root_displacement_mm) ? Number(metrics.max_root_displacement_mm.toFixed(4)).toString() : '–';
  $('metric-coverage').textContent = Number.isFinite(metrics.target_coverage) && metrics.target_coverage_applicable !== false ? `${(metrics.target_coverage * 100).toFixed(metrics.target_coverage === 1 ? 0 : 1)}%` : '–';
  $('coverage-caption').textContent = original ? '原始参考不做剪发验收' : metrics.protected_strands ? `${format.format(metrics.protected_strands)} 根受保护` : '完整数据验收';
  const afterLabel = $('after-label');
  afterLabel.replaceChildren(document.createTextNode(original ? '参考副本 ' : '剪后 '));
  const label = document.createElement('small'); label.textContent = result.preset?.label || '自定义结果'; afterLabel.append(label);
  $('metrics-json').textContent = JSON.stringify({ parameters: result.parameters, metrics, displayed_sample: {
    strands: manifest.meta?.displayed_strands, source_strands: manifest.meta?.source_strands,
    source: '同一批原始发丝编号，未重采样曲线',
  }, model_calls: result.model_calls ?? 0, api_called: result.api_called ?? false }, null, 2);
}

function renderWorkflow(result) {
  const target = $('workflow-content'); target.replaceChildren();
  const candidates = result.candidates || result.workflow?.candidates || [];
  if (!candidates.length) {
    const p = document.createElement('p');
    p.textContent = result.preset?.is_original ? '这是未剪发的原始参考。选择模拟流程方案，或在自由剪发中运行一轮模拟。' : '直接剪发使用一份已确认目标，并保留真实独立验收指标。可在自由剪发中运行模拟流程。';
    target.append(p); return;
  }
  const introduction = document.createElement('p'); introduction.className = 'workflow-message'; introduction.textContent = '按预设策略试剪、读取反馈并选定结果。点击候选即可切换三维效果。'; target.append(introduction);
  candidates.forEach((candidate, i) => {
    const button = document.createElement('button'); button.className = 'workflow-step';
    const name = document.createElement('span'); name.textContent = i === 0 ? '01 · 保守试剪' : `${String(i + 1).padStart(2, '0')} · 反馈调整`;
    const status = document.createElement('small'); status.textContent = { pass: '通过', fail: '未达目标', partial: '部分达成' }[candidate.metrics?.target_status] || '已记录';
    button.append(name, status); button.disabled = !candidate.preset_id;
    if (candidate.preset_id) button.addEventListener('click', () => loadPreset(candidate.preset_id));
    target.append(button);
    const m = candidate.metrics;
    if (m && Number.isFinite(m.cut_strands)) {
      const info = document.createElement('p'); info.className = 'workflow-message';
      info.textContent = `剪短 ${format.format(m.cut_strands)} 根${Number.isFinite(m.target_coverage) ? ` · 可达目标覆盖 ${(m.target_coverage * 100).toFixed(m.target_coverage === 1 ? 0 : 2)}%` : ''}`;
      target.append(info);
    }
  });
}

function renderDownloads(downloads) {
  const target = $('download-links'); target.replaceChildren();
  const labels = { hair: '发丝 .hair', json: null, npz: '分区标签', mp4: '过程视频', gif: '动画 GIF', blend: null, md: '流程说明' };
  downloads.forEach((file) => {
    const a = document.createElement('a');
    a.href = file.download_url || `${file.url}?download=1`;
    a.textContent = labels[file.kind] || file.label || file.filename;
    a.title = `${file.label || file.filename}${file.bytes ? ` · ${(file.bytes / 1024 / 1024).toFixed(1)} MB` : ''}`;
    a.setAttribute('download', file.filename || '');
    target.append(a);
  });
  if (!downloads.length) { const span = document.createElement('span'); span.className = 'muted'; span.textContent = '此方案暂无导出文件'; target.append(span); }
}

function readParameters() {
  const operation = $('operation-select').value;
  const result = { asset_id: state.asset, operation, region: state.region,
    cut_below_nose_mm: Number($('height-range').value), cut_slope: Number($('slope-range').value),
    min_keep_length_mm: Number($('keep-range').value) };
  if (operation === 'cut_soft') Object.assign(result, { softness_mm: Number($('softness-range').value), seed: Number($('seed-input').value) });
  return result;
}

function copyParameters(parameters) {
  const operation = parameters.operation || parameters.op || (parameters.softness_mm === undefined ? 'cut_plane' : 'cut_soft');
  if (Object.keys(parameters).length) $('operation-select').value = operation;
  const fields = { cut_below_nose_mm: 'height-range', cut_slope: 'slope-range', min_keep_length_mm: 'keep-range', softness_mm: 'softness-range', seed: 'seed-input' };
  Object.entries(fields).forEach(([key, id]) => { if (Number.isFinite(parameters[key])) $(id).value = parameters[key]; });
  if (parameters.region) state.region = parameters.region;
  updateParameterLabels(false);
}

function updateParameterLabels(updateDraft = true) {
  $('height-value').textContent = $('height-range').value;
  const slope = Number($('slope-range').value); $('slope-value').textContent = `${slope > 0 ? '+' : ''}${slope.toFixed(2)}`;
  $('keep-value').textContent = $('keep-range').value;
  $('softness-value').textContent = $('softness-range').value;
  const soft = $('operation-select').value === 'cut_soft'; $('softness-field').hidden = !soft; $('seed-input').disabled = !soft;
  document.querySelectorAll('#region-options button').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.region === state.region)));
  if (updateDraft && state.tab === 'custom' && viewer) {
    stopPlayback();
    state.draftDirty = true;
    viewer.setDraft(readParameters());
    viewer.setScissorsVisible(false);
    $('timeline-description').textContent = '草稿参考线；当前发型仍为上次结果';
    updateLegend();
  }
}

function selectTab(tab) {
  state.tab = tab;
  $('library-content').hidden = tab !== 'library'; $('custom-content').hidden = tab !== 'custom';
  $('library-tab').setAttribute('aria-selected', String(tab === 'library'));
  $('custom-tab').setAttribute('aria-selected', String(tab === 'custom'));
  viewer?.setDraft(tab === 'custom' && state.draftDirty ? readParameters() : null);
  viewer?.setScissorsVisible(!(tab === 'custom' && state.draftDirty));
  $('timeline-description').textContent = tab === 'custom' ? '预览参考剪线，点击应用后重新剪发' : '拖动时间线，查看修剪过程';
  updateLegend();
}

function updateLegend() {
  const four = $('zones-toggle').checked;
  const active = $('highlight-toggle').checked && ((state.frame >= 25 && state.frame <= 216) || (state.tab === 'custom' && state.draftDirty));
  const key = four ? 'four' : active ? 'two' : 'none';
  $('color-legend').hidden = key === 'none';
  if (state.legendKey === key) return;
  state.legendKey = key;
  const entries = four ? [['右区', '#d29172'], ['后区', '#d4ba72'], ['左区', '#8dbfb4'], ['前区', '#adb4d5']] : [['待剪区域', '#d6a06c'], ['保留区域', '#77b0b5']];
  $('color-legend').replaceChildren();
  for (const [label, color] of entries) { const span = document.createElement('span'); const dot = document.createElement('i'); dot.style.background = color; span.append(dot, document.createTextNode(label)); $('color-legend').append(span); }
}

function setFrame(value) {
  state.frame = Math.max(1, Math.min(288, Math.round(value)));
  viewer?.setFrame(state.frame);
  if (viewer?.data) updateStats(viewer.getStats());
  $('timeline-range').value = state.frame;
  $('time-seconds').textContent = ((state.frame - 1) / 24).toFixed(2);
  $('stage-label').textContent = state.frame <= 24 ? '剪前 · 原始长发' : state.frame <= 48 ? '确认区域与剪线' : state.frame <= 216 ? '逐步修剪 · 发尾下落' : '完成 · 最终造型';
  updateLegend();
  $('scene-wrapper').dataset.frame = state.frame;
}

function updateStats(stats) {
  $('fps-note').textContent = `${format.format(stats.renderedCutStrands || 0)} / ${format.format(stats.displayedCutStrands || 0)} 根显示发丝已剪`;
}

function stopPlayback() {
  state.playing = false; state.lastTime = 0;
  $('play-button').textContent = '播放'; $('play-button').setAttribute('aria-pressed', 'false');
}

function togglePlayback() {
  if (!state.manifest) { notify('模型准备好后即可播放。'); return; }
  if (state.playing) { stopPlayback(); return; }
  if (state.frame >= 288) setFrame(1);
  state.playing = true; state.lastTime = 0;
  $('play-button').textContent = '暂停'; $('play-button').setAttribute('aria-pressed', 'true');
}

let fractionalFrame = 0;
function animate(time) {
  if (state.playing) {
    if (!state.lastTime) { state.lastTime = time; fractionalFrame = state.frame; }
    const delta = Math.min((time - state.lastTime) / 1000, .1); state.lastTime = time;
    fractionalFrame += delta * 24 * state.speed;
    if (Math.min(288, Math.round(fractionalFrame)) !== state.frame) setFrame(fractionalFrame);
    if (fractionalFrame >= 288) stopPlayback();
  }
  requestAnimationFrame(animate);
}

function applySceneSettings() {
  if (!viewer) return;
  viewer.setMode(state.mode);
  viewer.setRegionHighlight($('highlight-toggle').checked);
  viewer.setRegionColors($('zones-toggle').checked);
  viewer.setBustVisible($('bust-toggle').checked);
  viewer.setClippingsVisible($('clippings-toggle').checked);
  viewer.setGuideVisible($('guide-toggle').checked);
  viewer.setAutoRotate($('rotate-toggle').checked);
  viewer.setScissorsVisible(!(state.tab === 'custom' && state.draftDirty));
  viewer.setDensity(Number($('density-select').value));
  viewer.setHairColor($('hair-color').value);
}

function attachEvents() {
  $('library-tab').addEventListener('click', () => selectTab('library'));
  $('custom-tab').addEventListener('click', () => selectTab('custom'));
  $('asset-select').addEventListener('change', () => { state.asset = $('asset-select').value; renderPresets(); loadPreset(state.asset === 'big_wavy1' ? 'regional_c02' : 'short_curly_bob'); });
  $('reference-select').addEventListener('change', async () => {
    const id = $('reference-select').value;
    if (!state.manifest || state.busy) return;
    if (id === 'original') { await viewer.loadReference(null); state.reference = 'original'; renderReferences(); return; }
    await runJob('/api/load', { preset_id: id }, { referenceOnly: true });
  });
  document.querySelectorAll('#region-options button').forEach((button) => button.addEventListener('click', () => { state.region = button.dataset.region; updateParameterLabels(); }));
  ['height-range', 'slope-range', 'keep-range', 'softness-range', 'seed-input', 'operation-select'].forEach((id) => $(id).addEventListener('input', () => updateParameterLabels()));
  $('cut-form').addEventListener('submit', async (event) => { event.preventDefault(); if (!$('cut-form').reportValidity()) return; stopPlayback(); const result = await runJob('/api/cut', readParameters()); if (result) notify('真实剪发与独立检查完成，新结果已加入方案库。'); });
  $('simulate-button').addEventListener('click', async () => { if (!$('cut-form').reportValidity()) return; stopPlayback(); const result = await runJob('/api/simulate', readParameters()); if (result) { $('workflow-details').open = true; notify('模拟流程完成，展开候选即可比较每次试剪。'); } });
  document.querySelectorAll('#compare-modes button').forEach((button) => button.addEventListener('click', () => {
    state.mode = button.dataset.mode; viewer?.setMode(state.mode);
    document.querySelectorAll('#compare-modes button').forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
    $('view-divider').hidden = state.mode !== 'split';
    $('view-labels').style.gridTemplateColumns = state.mode === 'split' ? '1fr 1fr' : '1fr';
    $('view-labels').firstElementChild.hidden = state.mode !== 'split';
  }));
  document.querySelectorAll('#camera-options button').forEach((button) => button.addEventListener('click', () => { viewer?.setView(button.dataset.view); document.querySelectorAll('#camera-options button').forEach((b) => b.setAttribute('aria-pressed', String(b === button))); }));
  ['highlight-toggle', 'zones-toggle', 'bust-toggle', 'clippings-toggle', 'guide-toggle', 'rotate-toggle', 'density-select', 'hair-color'].forEach((id) => $(id).addEventListener('input', () => {
    applySceneSettings(); setFrame(state.frame);
    if (state.manifest) { const full = state.manifest.meta.source_strands; $('sample-note').textContent = `显示 ${format.format(Number($('density-select').value))} 根固定抽样 / 完整结果 ${format.format(full)} 根`; }
  }));
  $('play-button').addEventListener('click', togglePlayback);
  $('start-button').addEventListener('click', () => { stopPlayback(); setFrame(1); });
  $('end-button').addEventListener('click', () => { stopPlayback(); setFrame(288); });
  $('timeline-range').addEventListener('input', () => { stopPlayback(); setFrame(Number($('timeline-range').value)); });
  document.querySelectorAll('[data-frame]').forEach((button) => button.addEventListener('click', () => { stopPlayback(); setFrame(Number(button.dataset.frame)); }));
  $('speed-select').addEventListener('change', () => { state.speed = Number($('speed-select').value); });
  $('reset-button').addEventListener('click', () => { viewer?.reset(); document.querySelectorAll('#camera-options button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === 'threeQuarter'))); });
  $('screenshot-button').addEventListener('click', () => { if (!state.manifest) return; const link = document.createElement('a'); link.download = `monohair_${state.selected}_frame${state.frame}.png`; link.href = viewer.screenshot(); link.click(); notify('当前三维画面已保存。'); });
  $('blender-button').addEventListener('click', () => state.result && runJob('/api/blender', { preset_id: state.selected }, { exportOnly: true }));
  $('metrics-button').addEventListener('click', () => $('metrics-dialog').showModal());
  $('help-button').addEventListener('click', () => $('help-dialog').showModal());
  document.querySelectorAll('[data-close-dialog]').forEach((button) => button.addEventListener('click', () => button.closest('dialog').close()));
  document.querySelectorAll('dialog').forEach((dialog) => dialog.addEventListener('click', (event) => { if (event.target === dialog) { const r = dialog.getBoundingClientRect(); if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) dialog.close(); } }));
  $('retry-button').addEventListener('click', () => loadPreset(state.selected));
  document.addEventListener('keydown', (event) => { if (event.code === 'Space' && !['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON'].includes(event.target.tagName) && !document.querySelector('dialog[open]')) { event.preventDefault(); togglePlayback(); } });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stopPlayback(); });
}

async function boot() {
  try {
    viewer = new HairViewer($('viewer'), { onError: showError, onStats: updateStats });
    attachEvents();
    updateParameterLabels(false);
    requestAnimationFrame(animate);
    await refreshCatalog();
    await loadPreset(state.selected);
  } catch (error) { showError(error); }
}

boot();
