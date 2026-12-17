// One operation's visual editor. Plans, history and persistence belong to app.js.
import {DYE_SWATCHES} from './hair-color.mjs';
const clone = value => JSON.parse(JSON.stringify(value));
const REGIONS = [['all', '整顶头发'], ['front', '前区'], ['back', '后区'], ['left', '左区'], ['right', '右区']];
const GUIDES = {
  right: {label:'右侧引导面 · X = 210 mm', point_mm:[210,0,0], normal:[1,0,0]},
  left: {label:'左侧引导面 · X = −210 mm', point_mm:[-210,0,0], normal:[-1,0,0]},
  front: {label:'前侧引导面 · Y = −240 mm', point_mm:[0,-240,0], normal:[0,-1,0]},
  back: {label:'后侧引导面 · Y = 240 mm', point_mm:[0,240,0], normal:[0,1,0]},
  top: {label:'顶部引导面 · Z = 600 mm', point_mm:[0,0,600], normal:[0,0,1]},
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function renderOperationEditor(container, operation, onChange, {onPreview,showRegions=true}={}) {
  let current = clone(operation);
  container.replaceChildren();
  const error = element('p', '', 'editor-error');
  error.hidden = true; error.setAttribute('role', 'alert');
  container.append(error);

  function showError(reason, input) {
    const message = reason instanceof Error ? reason.message : String(reason);
    const target = container.querySelector('.editor-error') || error;
    if (!target.isConnected && !container.contains(target)) container.prepend(target);
    target.textContent = message; target.hidden = false;
    if (input) {
      input.setCustomValidity(message);
      if (input.isConnected) input.reportValidity();
    }
  }
  function localCheck(next) {
    if (next.guide?.type === 'plane' && next.guide.normal.reduce((sum, n) => sum + n*n, 0) < 1e-16)
      throw new Error('引导面的方向不能全部为 0。');
    if (next.type === 'thin' && next.keep_fraction_range[0] > next.keep_fraction_range[1])
      throw new Error('保留比例的下限不能大于上限；请先调整上限。');
    const z = next.zone;
    if (z && (('start_fraction' in z && z.start_fraction >= z.end_fraction) || ('start_mm' in z && z.start_mm >= z.end_mm)))
      throw new Error('作用区间的起点必须小于终点；请先调整终点。');
  }
  function commit(change, input, redraw = false, afterAccepted) {
    try {
      const next = clone(current);
      change(next); localCheck(next);
      const accepted = onChange(next);
      const finish = result => {
        if (result === false) {showError(new Error('这次修改没有保存，请检查参数。'), input); return;}
        current = next;
        if (input) input.setCustomValidity('');
        if (![...container.querySelectorAll('input')].some(field => !field.validity.valid)) error.hidden = true;
        afterAccepted?.();
        if (redraw) renderOperationEditor(container, next, onChange);
      };
      if (accepted && typeof accepted.then === 'function') accepted.then(finish).catch(reason => showError(reason, input));
      else finish(accepted);
    } catch (reason) {showError(reason, input);}
  }
  function hint(parent, text) {parent.append(element('p', text, 'hint'));}
  function section(title, parent = container, details = false) {
    const wrapper = element(details ? 'details' : 'fieldset', undefined, 'editor-fieldset');
    wrapper.append(element(details ? 'summary' : 'legend', title)); parent.append(wrapper); return wrapper;
  }
  function pair(parent) {const p = element('div', undefined, 'two'); parent.append(p); return p;}
  function number(parent, label, value, fallback, minimum, maximum, setter, options = {}) {
    const control = element('div', undefined, 'diy-number-control');
    const wrapper = element('label', label), input = element('input');
    input.type = 'number'; input.required = true; input.value = String(value ?? fallback);
    input.min = String(minimum); input.max = String(maximum); input.step = options.integer ? '1' : 'any';
    input.setAttribute('aria-label', label);
    input.disabled = Boolean(options.disabled);
    input.addEventListener('input', () => {input.setCustomValidity('');});
    let refreshQuickValues = () => {};
    const accept = () => {
      input.setCustomValidity('');
      const v = input.valueAsNumber;
      if (!Number.isFinite(v) || v < minimum || v > maximum || (options.integer && !Number.isInteger(v))) {
        showError(new Error(`${label}请输入 ${minimum}～${maximum} 范围内的${options.integer ? '整数' : '数字'}。`), input); return;
      }
      commit(next => setter(next, v), input, Boolean(options.redraw), () => refreshQuickValues(v));
    };
    input.addEventListener('change', accept);
    wrapper.append(input); control.append(wrapper);
    const choices = [];
    if (options.quickValues) {
      const row = element('div', undefined, 'diy-quick-values');
      row.setAttribute('role', 'group'); row.setAttribute('aria-label', `${label} 快捷设置`);
      for (const choice of options.quickValues) {
        const b = button(row, choice.label, () => {input.value = String(choice.value); accept();});
        b.disabled = input.disabled; choices.push([b, choice.value]);
      }
      control.append(row);
    }
    const explanation = options.explain ? element('p', '', 'hint diy-value-explanation') : null;
    if (explanation) {explanation.setAttribute('aria-live', 'polite'); control.append(explanation);}
    refreshQuickValues = acceptedValue => {
      for (const [b, quickValue] of choices) b.setAttribute('aria-pressed', String(acceptedValue === quickValue));
      if (explanation) explanation.textContent = options.explain(acceptedValue);
    };
    refreshQuickValues(Number(value ?? fallback));
    parent.append(control); return input;
  }
  function select(parent, label, value, choices, setter, redraw = true) {
    const wrapper = element('label', label), input = element('select'); input.setAttribute('aria-label', label);
    for (const [key, text] of choices) {const item = element('option', text); item.value = String(key); input.append(item);}
    input.value = String(value);
    input.addEventListener('change', () => commit(next => setter(next, input.value), input, redraw));
    wrapper.append(input); parent.append(wrapper); return input;
  }
  function button(parent, label, callback) {
    const b = element('button', label); b.type = 'button'; b.addEventListener('click', callback); parent.append(b); return b;
  }
  function vector(parent, label, values, setter, normal = false) {
    const group = section(label, parent), row = element('div', undefined, 'diy-vector-fields'); group.append(row);
    ['X','Y','Z'].forEach((axis, index) => number(row, `${label} ${axis}`, values?.[index], normal && index === 2 ? 1 : 0,
      normal ? -1000000 : -10000000, normal ? 1000000 : 10000000,
      (next, value) => setter(next, index, value)));
  }

  const regionSection = showRegions?section('这一步作用在哪里'):null;
  if(regionSection){
    const regionButtons = element('div', undefined, 'diy-region-buttons'); regionButtons.setAttribute('aria-label', '当前步骤操作区域');
    regionSection.append(regionButtons);
    const selected = current.selection?.regions || ['all'];
    for (const [region, label] of REGIONS) {
      const b = button(regionButtons, label, () => commit(next => {
        const regions = next.selection?.regions || ['all'];
        let changed;
        if (region === 'all') changed = ['all'];
        else if (regions.includes('all')) changed = [region];
        else changed = regions.includes(region) ? regions.filter(name => name !== region) : [...regions, region];
        if (!changed.length) throw new Error('请至少选择一个区域；也可以选“整顶头发”。');
        next.selection = {...(next.selection || {}), regions: changed};
      }, null, true));
      b.setAttribute('aria-pressed', String(selected.includes(region)));
    }
    hint(regionSection, '可以同时选择多个区域。前后左右按模型坐标划分。');
  }
  const extraSelection = Object.keys(current.selection || {}).filter(key => key !== 'regions');
  if (extraSelection.length) {
    const filters=regionSection||section('已应用的发束筛选');
    hint(filters, `还保留了局部或精细筛选（${extraSelection.map(key => ({strand_ids:'指定发丝编号',root_height_mm:'发根高度',azimuth_deg:'方位角',root_brush:'局部画笔'}[key] || key)).join('、')}），与上面的区域取交集。`);
    button(filters, '清除额外筛选，只按区域选择', () => commit(next => {
      next.selection = {regions: [...(next.selection?.regions || ['all'])]};
    }, null, true));
  }

  if(current.type==='dye') {
    const group=section('选择发色'),row=element('div',undefined,'dye-color-row');group.append(row);
    const pickerLabel=element('label','调色盘'),picker=element('input');picker.type='color';picker.value=current.color;picker.id='dye-color';picker.setAttribute('aria-label','染发调色盘');pickerLabel.append(picker);row.append(pickerLabel);
    const hexLabel=element('label','颜色代码'),hex=element('input');hex.type='text';hex.value=current.color.toUpperCase();hex.pattern='#[0-9a-fA-F]{6}';hex.required=true;hex.maxLength=7;hex.setAttribute('aria-label','染发颜色代码');hexLabel.append(hex);row.append(hexLabel);
    const swatches=element('div',undefined,'dye-swatches');swatches.setAttribute('role','group');swatches.setAttribute('aria-label','常用发色');group.append(swatches);
    const items=[];
    function syncColor(value){picker.value=value;hex.value=value.toUpperCase();for(const [b,color] of items)b.setAttribute('aria-pressed',String(color===value.toLowerCase()));}
    function acceptColor(value,input){
      if(!/^#[0-9a-fA-F]{6}$/.test(value)){showError(new Error('请输入完整的 #RRGGBB 颜色代码。'),input);return;}
      hex.setCustomValidity('');picker.setCustomValidity('');
      commit(next=>{next.color=value.toLowerCase();},input,false,()=>syncColor(current.color));
    }
    for(const [name,color] of DYE_SWATCHES){const b=button(swatches,name,()=>acceptColor(color,hex));b.style.setProperty('--swatch',color);b.setAttribute('aria-label',`${name} ${color}`);b.title=`${name} ${color}`;items.push([b,color]);}
    picker.addEventListener('input',()=>{syncColor(picker.value);onPreview?.({...clone(current),color:picker.value});});
    picker.addEventListener('change',()=>acceptColor(picker.value,picker));
    picker.addEventListener('blur',()=>onPreview?.(current));
    hex.addEventListener('input',()=>hex.setCustomValidity(''));
    hex.addEventListener('change',()=>acceptColor(hex.value.trim(),hex));syncColor(current.color);
    const strengthLabel=element('label','染色强度'),strength=element('input'),amount=element('output');
    strength.type='range';strength.min='0';strength.max='100';strength.step='1';strength.value=String(Math.round((current.strength??1)*100));strength.id='dye-strength';strength.setAttribute('aria-label','染色强度');amount.textContent=strength.value+'%';amount.setAttribute('aria-live','polite');strengthLabel.append(strength,amount);group.append(strengthLabel);
    strength.addEventListener('input',()=>{amount.textContent=strength.value+'%';onPreview?.({...clone(current),strength:Number(strength.value)/100});});
    strength.addEventListener('change',()=>commit(next=>{next.strength=Number(strength.value)/100;},strength));
    strength.addEventListener('blur',()=>onPreview?.(current));
    hint(group,'先用画笔添加／减去选发束，再选颜色，模型会即时试色。也可直接按前、后、左、右区染发。');
    hint(group,'整根选中发束上色；强度 0% 保持原色，100% 使用所选颜色。添加多步染发可做不同颜色的挑染。');
    return;
  }

  function cutProtection(parent = container, withJitter = true) {
    const group = section('保留与发尾细节', parent), row = pair(group);
    number(row, '每根最短保留 / mm', current.min_keep_length_mm, 20, .1, 2000, (next, v) => {next.min_keep_length_mm = v;});
    if (withJitter) number(row, '发尾长短变化 / mm', current.jitter_mm, 0, 0, 30, (next, v) => {next.jitter_mm = v;});
    number(group, '随机种子（相同数字可复现）', current.seed, 7, 0, 2147483647, (next, v) => {next.seed = v;}, {integer:true});
    hint(group, '最短保留按发根起沿发丝量；目标比保护长度短时，这根发丝保持原样。');
  }
  function guideFields(parent, lifted) {
    const guide = current.guide || {type:'plane', point_mm:[210,0,0], normal:[1,0,0]};
    if (lifted) select(parent, '引导方式', guide.type, [['plane','引导平面'],['stationary','固定引导点']], (next, value) => {
      const point = next.guide?.point_mm || [210,0,0];
      if (value === 'stationary') {next.guide = {type:value, point_mm:[...point]}; delete next.elevation_deg; delete next.overdirection_deg;}
      else {next.guide = {type:value, point_mm:[...point], normal:[1,0,0]}; next.elevation_deg = 90; next.overdirection_deg = 0;}
    });
    if (guide.type === 'plane') {
      select(parent, '快速设置引导面', '', [['','保持当前引导面'], ...Object.entries(GUIDES).map(([key, value]) => [key, value.label])], (next, key) => {
        if (!GUIDES[key]) return;
        next.guide = {type:'plane', point_mm:[...GUIDES[key].point_mm], normal:GUIDES[key].normal.map(n => lifted ? n : -n)};
      });
    }
    vector(parent, guide.type === 'stationary' ? '引导点位置 / mm' : '引导面经过的位置 / mm', guide.point_mm, (next, index, value) => {
      next.guide = {...(next.guide || guide), point_mm:[...(next.guide?.point_mm || guide.point_mm)]}; next.guide.point_mm[index] = value;
    });
    if (guide.type === 'plane') vector(parent, '引导面方向（不必归一化）', guide.normal, (next, index, value) => {
      next.guide = {...(next.guide || guide), normal:[...(next.guide?.normal || guide.normal)]}; next.guide.normal[index] = value;
    }, true);
    hint(parent, guide.type === 'stationary' ? '把发丝梳向同一个固定点，保留长度由发根到该点的距离决定。' : '引导面使用模型工作坐标。射线与引导面平行、反向或够不到时，对应发丝不剪。');
  }

  if (current.type === 'cut_plane') {
    const group = section('平面齐剪');
    select(group, '剪线定义', current.guide ? 'plane' : 'height', [['height','按鼻尖基准设置'],['plane','使用自定义引导面']], (next, value) => {
      if (value === 'height') {delete next.guide; next.height_below_nose_mm = 85; next.slope = 0;}
      else {delete next.height_below_nose_mm; delete next.slope; next.guide = {type:'plane',point_mm:[0,0,250],normal:[0,0,1]};}
    });
    if (current.guide) guideFields(group, false);
    else {
      const row = pair(group);
      number(row, '鼻尖下方基准 / mm', current.height_below_nose_mm, 85, 0, 600, (next, v) => {next.height_below_nose_mm = v;}, {
        quickValues:[80,110,140].map(value => ({value,label:`${value} mm`})),
        explain:v => `鼻尖下方 ${v} mm 是参考剪线的基准位置，不是剪掉的长度。`,
      });
      number(row, '前后剪线斜率', current.slope, 0, -2, 2, (next, v) => {next.slope = v;});
      hint(group, '基准越小通常剪得越短；正斜率让前面略长、后面略短。基准不是剪掉的长度。');
    }
    select(group, '在哪种姿态下定位剪口', current.pose || 'current', [['current','当前姿态（默认）'],['rest_preview','烫后的静止形状']], (next, value) => {next.pose = value;}, false);
    cutProtection();
  } else if (current.type === 'cut_length') {
    const group = section('按每根保留长度剪发');
    if (current.length_map) {
      hint(group, '这一步引用外部长度图，已原样保留。网页不能读取该文件；请用 CLI，或明确改成统一长度。');
      button(group, '改为统一保留长度 160 mm', () => commit(next => {delete next.length_map; next.length_mm = 160;}, null, true));
    } else number(group, '每根保留弧长 / mm', current.length_mm, 160, .1, 2000, (next, v) => {next.length_mm = v;}, {
      quickValues:[80,120,160].map(value => ({value,label:`${value} mm`})),
      explain:v => `沿每根发丝从发根保留 ${v} mm；原本更短的发丝不会变长。`,
    });
    hint(group, '沿每根发丝从发根量长度；原本不足这个长度的头发不增长。');
    cutProtection();
  } else if (current.type === 'cut_lifted') {
    const group = section('提拉与偏移剪发');
    if (current.guide?.type !== 'stationary') {
      const row = pair(group);
      number(row, '提拉角度 / °', current.elevation_deg, 90, 0, 180, (next, v) => {next.elevation_deg = v;}, {
        quickValues:[45,90,135].map(value => ({value,label:`${value}°`})),
        explain:v => `当前提拉 ${v}°。90° 朝头皮外提起，0° 沿下垂方向。`,
      });
      number(row, '偏移角度 / °', current.overdirection_deg, 0, -180, 180, (next, v) => {next.overdirection_deg = v;});
      hint(group, '0° 为下垂方向，90° 向头皮外提起，180° 向上梳。提拉只用来算剪口，不永久拉直头发。');
    }
    guideFields(group, true); cutProtection();
  } else if (current.type === 'thin') {
    const group = section('可复现的打薄');
    number(group, '选中发丝中随机处理的比例 / %', current.probability === undefined ? undefined : current.probability*100, 20, 0, 100, (next, v) => {next.probability = v/100;}, {
      quickValues:[10,20,35].map(value => ({value,label:`${value}%`})),
      explain:v => `按 ${v}% 的概率挑选发丝再修短；实际处理根数以计算结果为准。`,
    });
    const row = pair(group), range = current.keep_fraction_range || [.7,.9];
    number(row, '处理后保留比例下限 / %', range[0]*100, 70, 1, 100, (next, v) => {next.keep_fraction_range = [...(next.keep_fraction_range || range)]; next.keep_fraction_range[0] = v/100;});
    number(row, '处理后保留比例上限 / %', range[1]*100, 90, 1, 100, (next, v) => {next.keep_fraction_range = [...(next.keep_fraction_range || range)]; next.keep_fraction_range[1] = v/100;});
    hint(group, '例如处理 20%，保留 70%～90%：随机挑部分发丝，剪去它们长度的一小部分。这是长度扰动近似。');
    cutProtection(container, false);
  } else if (current.type === 'perm') {
    const group = section('卷杠与定型'), row = pair(group);
    number(row, '卷杠直径 / mm', current.rod_diameter_mm, 24, 4, 150, (next, v) => {next.rod_diameter_mm = v;}, {
      quickValues:[{value:16,label:'16 mm · 小卷杠'},{value:24,label:'24 mm · 中卷杠'},{value:32,label:'32 mm · 大卷杠'}],
      explain:v => `直径 ${v} mm（${Number((v/10).toFixed(3))} cm）；数值越小，演示卷曲通常越紧。`,
    });
    select(row, '缠绕方式', current.wrap || 'planar', [['planar','平卷'],['spiral','螺旋卷']], (next, value) => {
      next.wrap = value;
      next.pitch_mm = value === 'planar' ? 0 : (next.pitch_mm || 8);
    });
    const orientation = pair(group);
    select(orientation, '卷曲朝向', current.direction || 'inward', [['inward','向内卷'],['outward','向外卷']], (next, value) => {next.direction = value;}, false);
    select(orientation, '螺旋旋向', current.handedness ?? 1, [[1,'正向'],[-1,'反向']], (next, value) => {next.handedness = Number(value);}, false);
    if ((current.wrap || 'planar') === 'spiral') number(group, '每圈螺距 / mm', current.pitch_mm, 8, 0, 100, (next, v) => {next.pitch_mm = v;});
    const timing = pair(group);
    number(timing, '处理时间 / s', current.time_s, 900, 0, 14400, (next, v) => {next.time_s = v;});
    number(timing, '洗涤次数', current.washes, 0, 0, 1000, (next, v) => {next.washes = v;}, {integer:true});
    hint(group, '卷杠直径越小通常卷得越紧；处理时间控制演示模型中的定型程度。');
    const zone = current.zone || {from_tip_mm:60};
    const zoneKind = 'from_tip_mm' in zone ? 'tip' : 'start_fraction' in zone ? 'fraction' : 'mm';
    const zoneGroup = section('只烫发丝的哪一段');
    select(zoneGroup, '烫发作用区间', zoneKind, [['tip','从发尾往上量'],['fraction','按整根发丝的百分比'],['mm','从发根沿曲线量']], (next, value) => {
      next.zone = value === 'tip' ? {from_tip_mm:60} : value === 'fraction' ? {start_fraction:.6,end_fraction:1} : {start_mm:100,end_mm:170};
    });
    if (zoneKind === 'tip') number(zoneGroup, '发尾作用长度 / mm', zone.from_tip_mm, 60, .1, 2000, (next, v) => {next.zone = {...(next.zone || zone), from_tip_mm:v};}, {
      quickValues:[30,60,90].map(value => ({value,label:`${value} mm`})),
      explain:v => `从发尾往上量 ${v} mm 作为烫发区间，仍受发根保护与可用段长限制。`,
    });
    else {
      const range = pair(zoneGroup), fraction = zoneKind === 'fraction', scale = fraction ? 100 : 1;
      const start = fraction ? 'start_fraction' : 'start_mm', end = fraction ? 'end_fraction' : 'end_mm';
      number(range, fraction ? '从发根起点 / %' : '从发根起点 / mm', zone[start]*scale, 0, 0, fraction ? 100 : 3000, (next, v) => {next.zone = {...(next.zone || zone), [start]:v/scale};});
      number(range, fraction ? '从发根终点 / %' : '从发根终点 / mm', zone[end]*scale, fraction ? 100 : 170, 0, fraction ? 100 : 3000, (next, v) => {next.zone = {...(next.zone || zone), [end]:v/scale};});
    }
    const protect = pair(zoneGroup);
    number(protect, '发根附近不烫 / mm', current.root_protect_mm, 20, 0, 1000, (next, v) => {next.root_protect_mm = v;});
    number(protect, '入口平滑过渡 / mm', current.transition_mm, 10, 0, 100, (next, v) => {next.transition_mm = v;});
    hint(zoneGroup, '0% 是发根，100% 是发尾。受发根保护或段长太短的发丝可能不处理。');
    const kinetics = section('定型模型参数（进阶）', container, true);
    if (current.calibration_file) hint(kinetics, '已保留外部标定文件路径；该计划应通过 CLI 运行，网页不会读取服务器路径。');
    const setting = pair(kinetics);
    number(setting, '定型时间尺度 τ / s', current.tau_set_s, 600, .01, 10000000, (next, v) => {next.tau_set_s = v;});
    number(setting, '定型上限', current.max_setting, .85, 0, 1, (next, v) => {next.max_setting = v;});
    const decay = pair(kinetics);
    number(decay, '洗后衰减尺度 / 次', current.wash_decay_cycles, 20, .01, 1000000, (next, v) => {next.wash_decay_cycles = v;});
    number(decay, '经验回弹损失', current.springback_fraction, 0, 0, .95, (next, v) => {next.springback_fraction = v;});
    number(kinetics, '曲线采样步长 / mm', current.step_mm, 2, .1, 5, (next, v) => {next.step_mm = v;});
    hint(kinetics, '默认值是未实测标定的演示假设。这里改变静止形状，不求解真实受力回弹。');
  } else hint(container, '当前操作类型不支持可视化编辑，请检查完整方案 JSON。');
}
