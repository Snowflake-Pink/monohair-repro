// One operation's visual editor: haircut-native widgets on surface + progressive "理发师 · 专业精调" layer.
import { DYE_SWATCHES } from './hair-color.mjs';
import {
  createHeadPartitionMap,
  createCombRuler,
  createTiltHorizon,
  createElevationProtractor,
  createThinningWidget,
  createPermRodAndStrandWidget,
  createDyePigmentWidget,
} from './workbench-widgets.js';

const clone = value => JSON.parse(JSON.stringify(value));
const PRO_STORAGE_KEY = 'hair-ops.pro-open.v1';

const GUIDES = {
  right: { label: '右侧引导面 · X = 210 mm', point_mm: [210, 0, 0], normal: [1, 0, 0] },
  left: { label: '左侧引导面 · X = −210 mm', point_mm: [-210, 0, 0], normal: [-1, 0, 0] },
  front: { label: '前侧引导面 · Y = −240 mm', point_mm: [0, -240, 0], normal: [0, -1, 0] },
  back: { label: '后侧引导面 · Y = 240 mm', point_mm: [0, 240, 0], normal: [0, 1, 0] },
  top: { label: '顶部引导面 · Z = 600 mm', point_mm: [0, 0, 600], normal: [0, 0, 1] },
};

const EXTRA_SELECTION_LABELS = {
  strand_ids: '指定发丝编号',
  root_height_mm: '发根高度',
  azimuth_deg: '方位角',
  root_brush: '局部画笔',
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function readProOpen() {
  try {
    return window.localStorage?.getItem(PRO_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

function writeProOpen(open) {
  try {
    window.localStorage?.setItem(PRO_STORAGE_KEY, open ? '1' : '0');
  } catch {
    // Ignore storage unavailability (private mode / sandboxed contexts).
  }
}

export function renderOperationEditor(container, operation, onChange, { onPreview, onFit } = {}) {
  let current = clone(operation);
  container.replaceChildren();

  const error = element('p', '', 'editor-error');
  error.hidden = true;
  error.setAttribute('role', 'alert');
  container.append(error);

  function showError(reason, input) {
    const message = reason instanceof Error ? reason.message : String(reason);
    const target = container.querySelector('.editor-error') || error;
    if (!target.isConnected && !container.contains(target)) container.prepend(target);
    target.textContent = message;
    target.hidden = false;
    if (input) {
      input.setCustomValidity(message);
      if (input.isConnected) input.reportValidity();
    }
  }

  function localCheck(next) {
    if (next.guide?.type === 'plane' && next.guide.normal.reduce((sum, n) => sum + n * n, 0) < 1e-16) {
      throw new Error('引导面的方向不能全部为 0。');
    }
    if (next.type === 'thin' && next.keep_fraction_range[0] > next.keep_fraction_range[1]) {
      throw new Error('保留比例的下限不能大于上限；请先调整上限。');
    }
    const z = next.zone;
    if (z && (('start_fraction' in z && z.start_fraction >= z.end_fraction) || ('start_mm' in z && z.start_mm >= z.end_mm))) {
      throw new Error('作用区间的起点必须小于终点；请先调整终点。');
    }
  }

  function commit(change, input = null, redraw = false, afterAccepted) {
    try {
      const next = clone(current);
      change(next);
      localCheck(next);
      const accepted = onChange(next);
      const finish = result => {
        if (result === false) {
          showError(new Error('这次修改没有保存，请检查参数。'), input);
          return;
        }
        current = next;
        if (input) input.setCustomValidity('');
        if (![...container.querySelectorAll('input')].some(field => !field.validity.valid)) error.hidden = true;
        afterAccepted?.();
        if (redraw) renderOperationEditor(container, next, onChange, { onPreview, onFit });
      };
      if (accepted && typeof accepted.then === 'function') {
        accepted.then(finish).catch(reason => showError(reason, input));
      } else {
        finish(accepted);
      }
    } catch (reason) {
      showError(reason, input);
    }
  }

  function hint(parent, text) {
    parent.append(element('p', text, 'hint'));
  }

  function section(title, parent = container) {
    const wrapper = element('fieldset', undefined, 'editor-fieldset');
    wrapper.append(element('legend', title));
    parent.append(wrapper);
    return wrapper;
  }

  function createProDisclosure(parent = container, title = '理发师 · 专业精调') {
    const disclosure = element('div', undefined, 'pro-disclosure');
    const toggle = element('button', undefined, 'pro-toggle');
    toggle.type = 'button';

    const labelSpan = element('span');
    const tag = element('span', 'PRO', 'pro-tag');
    labelSpan.append(tag, document.createTextNode(` ${title}`));
    const chevron = element('span', '▾', 'pro-chevron');
    toggle.append(labelSpan, chevron);

    const body = element('div', undefined, 'pro-body');
    const inner = element('div', undefined, 'pro-body-inner');
    const fieldsEl = element('div', undefined, 'pro-fields');
    inner.append(fieldsEl);
    body.append(inner);

    const setOpen = isOpen => {
      toggle.setAttribute('aria-expanded', String(isOpen));
      body.classList.toggle('is-open', isOpen);
      body.inert = !isOpen;
      writeProOpen(isOpen);
    };
    setOpen(readProOpen());

    toggle.addEventListener('click', () => {
      setOpen(!body.classList.contains('is-open'));
    });

    disclosure.append(toggle, body);
    parent.append(disclosure);

    return {
      fieldsEl,
      open() { setOpen(true); },
    };
  }

  function proNumber(parent, label, value, fallback, minimum, maximum, setter, options = {}) {
    const wrapper = element('label', label, 'pro-field' + (options.full ? ' full' : ''));
    const input = element('input');
    input.type = 'number';
    input.required = true;
    input.value = String(value ?? fallback);
    input.min = String(minimum);
    input.max = String(maximum);
    input.step = options.integer ? '1' : 'any';
    input.setAttribute('aria-label', label);
    input.disabled = Boolean(options.disabled);
    input.addEventListener('input', () => input.setCustomValidity(''));

    const accept = () => {
      input.setCustomValidity('');
      const v = input.valueAsNumber;
      if (!Number.isFinite(v) || v < minimum || v > maximum || (options.integer && !Number.isInteger(v))) {
        showError(new Error(`${label}请输入 ${minimum}～${maximum} 范围内的${options.integer ? '整数' : '数字'}。`), input);
        return;
      }
      commit(next => setter(next, v), input, Boolean(options.redraw), () => options.onAccepted?.(v));
    };
    input.addEventListener('change', accept);
    wrapper.append(input);
    parent.append(wrapper);
    return input;
  }

  function proSelect(parent, label, value, choices, setter, { redraw = true, full = false } = {}) {
    const wrapper = element('label', label, 'pro-field' + (full ? ' full' : ''));
    const input = element('select');
    input.setAttribute('aria-label', label);
    for (const [key, text] of choices) {
      const item = element('option', text);
      item.value = String(key);
      input.append(item);
    }
    input.value = String(value);
    input.addEventListener('change', () => commit(next => setter(next, input.value), input, redraw));
    wrapper.append(input);
    parent.append(wrapper);
    return input;
  }

  function proVector(parent, label, values, setter, normal = false) {
    const wrapper = element('div', undefined, 'pro-field full');
    wrapper.append(element('span', label));
    const row = element('div', undefined, 'diy-vector-fields');
    ['X', 'Y', 'Z'].forEach((axis, index) => {
      const input = element('input');
      input.type = 'number';
      input.required = true;
      input.step = 'any';
      const min = normal ? -1000000 : -10000000;
      const max = normal ? 1000000 : 10000000;
      input.min = String(min);
      input.max = String(max);
      input.value = String(values?.[index] ?? (normal && index === 2 ? 1 : 0));
      input.setAttribute('aria-label', `${label} ${axis}`);
      input.title = `${axis} (${label})`;
      input.addEventListener('input', () => input.setCustomValidity(''));
      input.addEventListener('change', () => {
        input.setCustomValidity('');
        const v = input.valueAsNumber;
        if (!Number.isFinite(v) || v < min || v > max) {
          showError(new Error(`${label} ${axis} 请输入 ${min}～${max} 范围内的数字。`), input);
          return;
        }
        commit(next => setter(next, index, v), input);
      });
      row.append(input);
    });
    wrapper.append(row);
    parent.append(wrapper);
  }

  function proNote(parent, text) {
    const p = element('p', text, 'hint');
    p.style.gridColumn = '1 / -1';
    parent.append(p);
  }

  function addCutProtectionFields(proFields, withJitter = true) {
    proNumber(proFields, '每根最短保留 / mm', current.min_keep_length_mm, 20, 0.1, 2000, (next, v) => {
      next.min_keep_length_mm = v;
    });
    if (withJitter) {
      proNumber(proFields, '发尾长短变化 / mm', current.jitter_mm, 0, 0, 30, (next, v) => {
        next.jitter_mm = v;
      });
    }
    proNumber(proFields, '随机种子（同数字可复现）', current.seed, 7, 0, 2147483647, (next, v) => {
      next.seed = v;
    }, { integer: true, full: !withJitter });
    proNote(proFields, '最短保留按发根起沿发丝量；目标比保护长度短时，这根发丝保持原样。');
  }

  function addGuideProFields(proFields, lifted) {
    const guide = current.guide || { type: 'plane', point_mm: [210, 0, 0], normal: [1, 0, 0] };
    if (lifted) {
      proSelect(proFields, '引导方式', guide.type, [['plane', '引导平面'], ['stationary', '固定引导点']], (next, value) => {
        const point = next.guide?.point_mm || [210, 0, 0];
        if (value === 'stationary') {
          next.guide = { type: value, point_mm: [...point] };
          delete next.elevation_deg;
          delete next.overdirection_deg;
        } else {
          next.guide = { type: value, point_mm: [...point], normal: [1, 0, 0] };
          next.elevation_deg = 90;
          next.overdirection_deg = 0;
        }
      }, { full: true });
    }
    if (guide.type === 'plane') {
      proSelect(proFields, '快速设置引导面', '', [
        ['', '保持当前引导面'],
        ...Object.entries(GUIDES).map(([key, value]) => [key, value.label]),
      ], (next, key) => {
        if (!GUIDES[key]) return;
        next.guide = {
          type: 'plane',
          point_mm: [...GUIDES[key].point_mm],
          normal: GUIDES[key].normal.map(n => (lifted ? n : -n)),
        };
      }, { full: true });
    }
    proVector(
      proFields,
      guide.type === 'stationary' ? '引导点位置 / mm' : '引导面经过的位置 / mm',
      guide.point_mm,
      (next, index, value) => {
        next.guide = { ...(next.guide || guide), point_mm: [...(next.guide?.point_mm || guide.point_mm)] };
        next.guide.point_mm[index] = value;
      },
    );
    if (guide.type === 'plane') {
      proVector(proFields, '引导面方向（不必归一化）', guide.normal, (next, index, value) => {
        next.guide = { ...(next.guide || guide), normal: [...(next.guide?.normal || guide.normal)] };
        next.guide.normal[index] = value;
      }, true);
    }
    proNote(
      proFields,
      guide.type === 'stationary'
        ? '把发丝梳向同一个固定点，保留长度由发根到该点的距离决定。'
        : '引导面使用模型工作坐标。射线与引导面平行、反向或够不到时，对应发丝不剪。',
    );
  }

  // 1. Region Section (Salon Head-Partition SVG Map + Extra Selection Filter Pill)
  const regionSection = section('这一步作用在哪里');
  let headMap = null;
  headMap = createHeadPartitionMap({
    regions: current.selection?.regions || ['all'],
    onToggle: region => commit(next => {
      const regions = next.selection?.regions || ['all'];
      let changed;
      if (region === 'all') changed = ['all'];
      else if (regions.includes('all')) changed = [region];
      else changed = regions.includes(region) ? regions.filter(name => name !== region) : [...regions, region];
      if (!changed.length) throw new Error('请至少选择一个区域；也可以选“整顶头发”。');
      next.selection = { ...(next.selection || {}), regions: changed };
    }, null, true),
  });
  regionSection.append(headMap.el);
  hint(regionSection, '可同时选择多个区域。前后左右按模型坐标划分，也可在底部切换涂选画笔。');

  const extraSelection = Object.keys(current.selection || {}).filter(key => key !== 'regions');
  if (extraSelection.length) {
    const badge = element('div', undefined, 'extra-selection-badge');
    const summary = element(
      'span',
      `已叠加局部筛选（${extraSelection.map(k => EXTRA_SELECTION_LABELS[k] || k).join('、')}），与分区取交集。`,
    );
    const clearBtn = element('button', '清除额外筛选，只按区域选择');
    clearBtn.type = 'button';
    clearBtn.addEventListener('click', () => commit(next => {
      next.selection = { regions: [...(next.selection?.regions || ['all'])] };
    }, null, true));
    badge.append(summary, clearBtn);
    regionSection.append(badge);
  }

  // 2. Per-operation Surface Haircut-Native Widgets + Pro Disclosure
  if (current.type === 'dye') {
    const group = section('沙龙调色与染色强度');
    let hexInput = null;
    let strengthNumInput = null;

    const dyeWidget = createDyePigmentWidget({
      swatches: DYE_SWATCHES,
      color: current.color,
      strength: current.strength ?? 1,
      onColorPreview: hex => {
        if (hexInput) hexInput.value = hex.toUpperCase();
        onPreview?.({ ...clone(current), color: hex });
      },
      onColorCommit: hex => {
        commit(next => { next.color = hex.toLowerCase(); }, null, false, () => {
          if (hexInput) hexInput.value = current.color.toUpperCase();
        });
      },
      onStrengthPreview: ratio => {
        if (strengthNumInput) strengthNumInput.value = String(Math.round(ratio * 100));
        onPreview?.({ ...clone(current), strength: ratio });
      },
      onStrengthCommit: ratio => {
        commit(next => { next.strength = ratio; }, null, false, () => {
          if (strengthNumInput) strengthNumInput.value = String(Math.round((current.strength ?? 1) * 100));
        });
      },
    });
    group.append(dyeWidget.el);

    const picker = dyeWidget.el.querySelector('#dye-color');
    const strengthSlider = dyeWidget.el.querySelector('#dye-strength');
    picker?.addEventListener('blur', () => onPreview?.(current));
    strengthSlider?.addEventListener('blur', () => onPreview?.(current));

    hint(group, '选色膏皿或用画笔涂选发束即可在 3D 视图即时试色；强度 0% 保持原色，100% 为目标发色。');

    const pro = createProDisclosure(container);
    const hexField = element('label', '颜色代码 (#RRGGBB)', 'pro-field');
    hexInput = element('input');
    hexInput.type = 'text';
    hexInput.value = String(current.color || '#a78bfa').toUpperCase();
    hexInput.pattern = '#[0-9a-fA-F]{6}';
    hexInput.required = true;
    hexInput.maxLength = 7;
    hexInput.setAttribute('aria-label', '染发颜色代码');
    hexInput.addEventListener('input', () => hexInput.setCustomValidity(''));
    hexInput.addEventListener('change', () => {
      const value = hexInput.value.trim();
      if (!/^#[0-9a-fA-F]{6}$/.test(value)) {
        showError(new Error('请输入完整的 #RRGGBB 颜色代码。'), hexInput);
        return;
      }
      hexInput.setCustomValidity('');
      commit(next => { next.color = value.toLowerCase(); }, hexInput, false, () => {
        dyeWidget.update({ color: current.color });
        hexInput.value = current.color.toUpperCase();
      });
    });
    hexField.append(hexInput);
    pro.fieldsEl.append(hexField);

    strengthNumInput = proNumber(
      pro.fieldsEl,
      '染色强度 / %',
      Math.round((current.strength ?? 1) * 100),
      100,
      0,
      100,
      (next, v) => { next.strength = v / 100; },
      {
        integer: true,
        onAccepted: v => dyeWidget.update({ strength: v / 100 }),
      },
    );
    proNote(pro.fieldsEl, '添加多步染发可做不同颜色的分层或挑染。');
    return;
  }

  if (onFit && current.type !== 'dye') {
    const fit = element('button', '按原发选区匹配参数', 'pro-inline-btn');
    fit.type = 'button';
    fit.title = '根据当前选区的原始发丝给出参数，应用到这一步';
    fit.addEventListener('click', onFit);
    container.append(fit);
  }

  if (current.type === 'cut_plane') {
    const group = section('平面齐剪');
    let heightNumInput = null;
    let slopeNumInput = null;
    let ruler = null;
    let horizon = null;

    if (current.guide) {
      hint(group, '当前使用「自定义三维引导面」定位剪口；可在下方「理发师 · 专业精调」中调整平面坐标与法线。');
      const backBtn = element('button', '切回“按鼻尖基准”可视化调整', 'pro-inline-btn');
      backBtn.type = 'button';
      backBtn.addEventListener('click', () => commit(next => {
        delete next.guide;
        next.height_below_nose_mm = 85;
        next.slope = 0;
      }, null, true));
      group.append(backBtn);
    } else {
      ruler = createCombRuler({
        label: '剪线高度（鼻尖为 0）',
        value: current.height_below_nose_mm ?? 85,
        trackMin: -200,
        trackMax: 300,
        unit: 'mm',
        step: 1,
        presets: [-100, -50, 0, 85, 140].map(value => ({
          value, label: value === 0 ? '平鼻尖' : `${value<0?'上':'下'} ${Math.abs(value)} mm`,
        })),
        explain: v => v === 0 ? '剪线与鼻尖齐平。往负值方向移动可抬高剪线。'
          : `剪线在鼻尖${v<0?'上':'下'}方 ${Math.abs(v)} mm。`,
        onPreview: v => { if (heightNumInput) heightNumInput.value = String(v); },
        onCommit: v => commit(next => { next.height_below_nose_mm = v; }, null, false, () => {
          if (heightNumInput) heightNumInput.value = String(v);
        }),
      });
      horizon = createTiltHorizon({
        value: current.slope ?? 0,
        min: -2,
        max: 2,
        onPreview: v => { if (slopeNumInput) slopeNumInput.value = String(v); },
        onCommit: v => commit(next => { next.slope = v; }, null, false, () => {
          if (slopeNumInput) slopeNumInput.value = String(v);
        }),
      });
      group.append(ruler.el, horizon.el);
      hint(group, '基准越小通常剪得越短；正斜率让前面略长、后面略短。');
    }

    const pro = createProDisclosure(container);
    proSelect(pro.fieldsEl, '剪线定义', current.guide ? 'plane' : 'height', [
      ['height', '按鼻尖基准设置'],
      ['plane', '使用自定义引导面'],
    ], (next, value) => {
      if (value === 'height') {
        delete next.guide;
        next.height_below_nose_mm = 85;
        next.slope = 0;
      } else {
        delete next.height_below_nose_mm;
        delete next.slope;
        next.guide = { type: 'plane', point_mm: [0, 0, 250], normal: [0, 0, 1] };
      }
    }, { full: true });

    if (current.guide) {
      addGuideProFields(pro.fieldsEl, false);
    } else {
      heightNumInput = proNumber(pro.fieldsEl, '剪线相对鼻尖 / mm（负值在上）', current.height_below_nose_mm, 85, -600, 600, (next, v) => {
        next.height_below_nose_mm = v;
      }, {
        onAccepted: v => ruler?.update(v),
      });
      slopeNumInput = proNumber(pro.fieldsEl, '前后剪线斜率', current.slope, 0, -2, 2, (next, v) => {
        next.slope = v;
      }, {
        onAccepted: v => horizon?.update(v),
      });
    }

    proSelect(pro.fieldsEl, '在哪种姿态下定位剪口', current.pose || 'current', [
      ['current', '当前姿态（默认）'],
      ['rest_preview', '烫后的静止形状'],
    ], (next, value) => {
      next.pose = value;
    }, { redraw: false, full: true });

    addCutProtectionFields(pro.fieldsEl, true);
  } else if (current.type === 'cut_length') {
    const group = section('按每根保留长度剪发');
    let lenNumInput = null;
    let ruler = null;

    if (current.length_map) {
      hint(group, '这一步引用外部长度图，已原样保留。网页不能读取该文件；请用 CLI，或明确改成统一长度。');
      const convertBtn = element('button', '改为统一保留长度 160 mm', 'pro-inline-btn');
      convertBtn.type = 'button';
      convertBtn.addEventListener('click', () => commit(next => {
        delete next.length_map;
        next.length_mm = 160;
      }, null, true));
      group.append(convertBtn);
    } else {
      const length = current.length_mm ?? 160;
      const stops = length < 80
        ? [...new Set([.65,.85,1].map(ratio => Math.max(2, Math.round(length*ratio))))]
        : [80,120,160];
      ruler = createCombRuler({
        label: '每根保留弧长',
        value: length,
        trackMin: 2,
        trackMax: length < 80 ? Math.max(60, Math.ceil(length*2/10)*10) : 360,
        unit: 'mm',
        step: 1,
        presets: stops.map(value => ({ value, label: `${value} mm` })),
        explain: v => `沿每根发丝从发根保留 ${v} mm；原本更短的发丝不会变长。`,
        onPreview: v => { if (lenNumInput) lenNumInput.value = String(v); },
        onCommit: v => commit(next => { next.length_mm = v; }, null, false, () => {
          if (lenNumInput) lenNumInput.value = String(v);
        }),
      });
      group.append(ruler.el);
      hint(group, '沿每根发丝从发根量长度；原本不足这个长度的头发不增长。');
    }

    const pro = createProDisclosure(container);
    if (!current.length_map) {
      lenNumInput = proNumber(pro.fieldsEl, '每根保留弧长 / mm', current.length_mm, 160, 0.1, 2000, (next, v) => {
        next.length_mm = v;
      }, {
        full: true,
        onAccepted: v => ruler?.update(v),
      });
    }
    addCutProtectionFields(pro.fieldsEl, true);
  } else if (current.type === 'cut_lifted') {
    const group = section('提拉与偏移剪发');
    let elevNumInput = null;
    let overNumInput = null;
    let protractor = null;
    let overRuler = null;

    if (current.guide?.type !== 'stationary') {
      protractor = createElevationProtractor({
        value: current.elevation_deg ?? 90,
        presets: [45, 90, 135],
        onPreview: v => { if (elevNumInput) elevNumInput.value = String(v); },
        onCommit: v => commit(next => { next.elevation_deg = v; }, null, false, () => {
          if (elevNumInput) elevNumInput.value = String(v);
        }),
      });
      overRuler = createCombRuler({
        label: '偏移角度',
        value: current.overdirection_deg ?? 0,
        trackMin: -180,
        trackMax: 180,
        unit: '°',
        step: 5,
        presets: [
          { value: -45, label: '−45° 前移' },
          { value: 0, label: '0° 垂直' },
          { value: 45, label: '+45° 后移' },
        ],
        explain: v => `当前偏移 ${v}°；提拉与偏移只用来计算剪口位置，不永久拉直头发。`,
        onPreview: v => { if (overNumInput) overNumInput.value = String(v); },
        onCommit: v => commit(next => { next.overdirection_deg = v; }, null, false, () => {
          if (overNumInput) overNumInput.value = String(v);
        }),
      });
      group.append(protractor.el, overRuler.el);
      hint(group, '0° 沿自然下垂方向，90° 向头皮外侧垂直提起，180° 向上梳起。');
    } else {
      hint(group, '当前使用「固定引导点」：把选中发丝梳向同一个固定点，可在下方「理发师 · 专业精调」修改坐标。');
    }

    const pro = createProDisclosure(container);
    if (current.guide?.type !== 'stationary') {
      elevNumInput = proNumber(pro.fieldsEl, '提拉角度 / °', current.elevation_deg, 90, 0, 180, (next, v) => {
        next.elevation_deg = v;
      }, { onAccepted: v => protractor?.update(v) });
      overNumInput = proNumber(pro.fieldsEl, '偏移角度 / °', current.overdirection_deg, 0, -180, 180, (next, v) => {
        next.overdirection_deg = v;
      }, { onAccepted: v => overRuler?.update(v) });
    }
    addGuideProFields(pro.fieldsEl, true);
    addCutProtectionFields(pro.fieldsEl, true);
  } else if (current.type === 'thin') {
    const group = section('可复现的打薄');
    let probNumInput = null;
    const range = current.keep_fraction_range || [0.7, 0.9];

    const thinWidget = createThinningWidget({
      value: current.probability === undefined ? 20 : Math.round(current.probability * 100),
      presets: [10, 20, 35],
      onPreview: pct => { if (probNumInput) probNumInput.value = String(pct); },
      onCommit: pct => commit(next => { next.probability = pct / 100; }, null, false, () => {
        if (probNumInput) probNumInput.value = String(pct);
      }),
    });
    group.append(thinWidget.el);

    const pro = createProDisclosure(container);
    probNumInput = proNumber(
      pro.fieldsEl,
      '随机处理比例 / %',
      current.probability === undefined ? undefined : current.probability * 100,
      20,
      0,
      100,
      (next, v) => { next.probability = v / 100; },
      { full: true, onAccepted: v => thinWidget.update(v) },
    );
    proNumber(pro.fieldsEl, '保留比例下限 / %', range[0] * 100, 70, 1, 100, (next, v) => {
      next.keep_fraction_range = [...(next.keep_fraction_range || range)];
      next.keep_fraction_range[0] = v / 100;
    });
    proNumber(pro.fieldsEl, '保留比例上限 / %', range[1] * 100, 90, 1, 100, (next, v) => {
      next.keep_fraction_range = [...(next.keep_fraction_range || range)];
      next.keep_fraction_range[1] = v / 100;
    });
    proNote(pro.fieldsEl, '例如处理 20%、保留 70%～90%：随机挑部分发丝剪去长度的一小部分。');
    addCutProtectionFields(pro.fieldsEl, false);
  } else if (current.type === 'perm') {
    const group = section('卷杠与作用段');
    const zone = current.zone || { from_tip_mm: 60 };
    const zoneKind = 'from_tip_mm' in zone ? 'tip' : 'start_fraction' in zone ? 'fraction' : 'mm';

    let rodNumInput = null;
    let tipNumInput = null;
    let protNumInput = null;

    const initialTipPreview = zoneKind === 'tip'
      ? (zone.from_tip_mm ?? 60)
      : zoneKind === 'fraction'
        ? Math.max(15, (1 - (zone.start_fraction ?? 0.6)) * 120)
        : Math.max(15, (zone.end_mm ?? 170) - (zone.start_mm ?? 100));

    const permWidget = createPermRodAndStrandWidget({
      rod: current.rod_diameter_mm ?? 24,
      rootProtect: current.root_protect_mm ?? 20,
      tipZone: initialTipPreview,
      onRodPreview: v => { if (rodNumInput) rodNumInput.value = String(v); },
      onRodCommit: v => commit(next => { next.rod_diameter_mm = v; }, null, false, () => {
        if (rodNumInput) rodNumInput.value = String(v);
      }),
    });
    group.append(permWidget.el);

    let tipRuler = null;
    if (zoneKind === 'tip') {
      tipRuler = createCombRuler({
        label: '发尾卷烫长度',
        value: zone.from_tip_mm ?? 60,
        trackMin: 2,
        trackMax: 180,
        unit: 'mm',
        step: 2,
        presets: [30, 60, 90].map(value => ({ value, label: `${value} mm` })),
        explain: v => `从发尾往上量 ${v} mm 作为烫发区间，仍受发根保护与可用段长限制。`,
        onPreview: v => {
          permWidget.update({ tipZone: v });
          if (tipNumInput) tipNumInput.value = String(v);
        },
        onCommit: v => commit(next => {
          next.zone = { ...(next.zone || zone), from_tip_mm: v };
        }, null, false, () => {
          permWidget.update({ tipZone: v });
          if (tipNumInput) tipNumInput.value = String(v);
        }),
      });
      group.append(tipRuler.el);
    } else {
      hint(
        group,
        zoneKind === 'fraction'
          ? `当前按整根发丝比例烫发：${Math.round((zone.start_fraction ?? 0.6) * 100)}% ～ ${Math.round((zone.end_fraction ?? 1) * 100)}%，可在下方专业精调里修改。`
          : `当前从发根沿曲线量取：${zone.start_mm ?? 100} ～ ${zone.end_mm ?? 170} mm，可在下方专业精调里修改。`,
      );
    }
    hint(group, '卷杠直径越小卷曲越紧；0% 是发根，100% 是发尾，保护区内的发丝不会被烫卷。');

    const pro = createProDisclosure(container);
    rodNumInput = proNumber(pro.fieldsEl, '卷杠直径 / mm', current.rod_diameter_mm, 24, 4, 150, (next, v) => {
      next.rod_diameter_mm = v;
    }, { onAccepted: v => permWidget.update({ rod: v }) });

    proSelect(pro.fieldsEl, '缠绕方式', current.wrap || 'planar', [
      ['planar', '平卷'],
      ['spiral', '螺旋卷'],
    ], (next, value) => {
      next.wrap = value;
      next.pitch_mm = value === 'planar' ? 0 : (next.pitch_mm || 8);
    });

    proSelect(pro.fieldsEl, '卷曲朝向', current.direction || 'inward', [
      ['inward', '向内卷'],
      ['outward', '向外卷'],
    ], (next, value) => { next.direction = value; }, { redraw: false });

    proSelect(pro.fieldsEl, '螺旋旋向', current.handedness ?? 1, [
      [1, '正向'],
      [-1, '反向'],
    ], (next, value) => { next.handedness = Number(value); }, { redraw: false });

    if ((current.wrap || 'planar') === 'spiral') {
      proNumber(pro.fieldsEl, '每圈螺距 / mm', current.pitch_mm, 8, 0, 100, (next, v) => {
        next.pitch_mm = v;
      }, { full: true });
    }

    proNumber(pro.fieldsEl, '处理时间 / s', current.time_s, 900, 0, 14400, (next, v) => {
      next.time_s = v;
    });
    proNumber(pro.fieldsEl, '洗涤次数', current.washes, 0, 0, 1000, (next, v) => {
      next.washes = v;
    }, { integer: true });

    proSelect(pro.fieldsEl, '烫发作用区间方式', zoneKind, [
      ['tip', '从发尾往上量'],
      ['fraction', '按整根发丝的百分比'],
      ['mm', '从发根沿曲线量'],
    ], (next, value) => {
      next.zone = value === 'tip'
        ? { from_tip_mm: 60 }
        : value === 'fraction'
          ? { start_fraction: 0.6, end_fraction: 1 }
          : { start_mm: 100, end_mm: 170 };
    }, { full: true });

    if (zoneKind === 'tip') {
      tipNumInput = proNumber(pro.fieldsEl, '发尾作用长度 / mm', zone.from_tip_mm, 60, 0.1, 2000, (next, v) => {
        next.zone = { ...(next.zone || zone), from_tip_mm: v };
      }, {
        full: true,
        onAccepted: v => {
          tipRuler?.update(v);
          permWidget.update({ tipZone: v });
        },
      });
    } else {
      const fraction = zoneKind === 'fraction';
      const scale = fraction ? 100 : 1;
      const startKey = fraction ? 'start_fraction' : 'start_mm';
      const endKey = fraction ? 'end_fraction' : 'end_mm';
      proNumber(pro.fieldsEl, fraction ? '从发根起点 / %' : '从发根起点 / mm', zone[startKey] * scale, 0, 0, fraction ? 100 : 3000, (next, v) => {
        next.zone = { ...(next.zone || zone), [startKey]: v / scale };
      });
      proNumber(pro.fieldsEl, fraction ? '从发根终点 / %' : '从发根终点 / mm', zone[endKey] * scale, fraction ? 100 : 170, 0, fraction ? 100 : 3000, (next, v) => {
        next.zone = { ...(next.zone || zone), [endKey]: v / scale };
      });
    }

    protNumInput = proNumber(pro.fieldsEl, '发根附近不烫 / mm', current.root_protect_mm, 20, 0, 1000, (next, v) => {
      next.root_protect_mm = v;
    }, { onAccepted: v => permWidget.update({ rootProtect: v }) });
    proNumber(pro.fieldsEl, '入口平滑过渡 / mm', current.transition_mm, 10, 0, 100, (next, v) => {
      next.transition_mm = v;
    });

    if (current.calibration_file) {
      proNote(pro.fieldsEl, '已保留外部标定文件路径；该计划应通过 CLI 运行，网页不会读取服务器路径。');
    }
    proNumber(pro.fieldsEl, '定型时间尺度 τ / s', current.tau_set_s, 600, 0.01, 10000000, (next, v) => {
      next.tau_set_s = v;
    });
    proNumber(pro.fieldsEl, '定型上限', current.max_setting, 0.85, 0, 1, (next, v) => {
      next.max_setting = v;
    });
    proNumber(pro.fieldsEl, '洗后衰减尺度 / 次', current.wash_decay_cycles, 20, 0.01, 1000000, (next, v) => {
      next.wash_decay_cycles = v;
    });
    proNumber(pro.fieldsEl, '经验回弹损失', current.springback_fraction, 0, 0, 0.95, (next, v) => {
      next.springback_fraction = v;
    });
    proNumber(pro.fieldsEl, '曲线采样步长 / mm', current.step_mm, 2, 0.1, 5, (next, v) => {
      next.step_mm = v;
    }, { full: true });
    proNote(pro.fieldsEl, '默认值是未实测标定的演示假设。这里改变静止形状，不求解真实受力回弹。');
  } else {
    hint(container, '当前操作类型不支持可视化编辑，请检查完整方案 JSON。');
  }
}
