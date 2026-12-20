/** Browser-independent DIY plan editing. The Python schema remains authoritative. */
export const OP_LABELS = Object.freeze({
  cut_plane: '平面修剪', cut_lifted: '提拉剪发', cut_length: '按长度修剪',
  thin: '局部打薄', perm: '卷杠烫发', dye: '画笔染发',
});
export const OP_DESCRIPTIONS = Object.freeze({
  cut_plane: '设置参考剪线，修短越过剪线的发尾；可以加一点长短差。',
  cut_lifted: '把选中的发束提起，按角度和引导位置决定保留多长。',
  cut_length: '从发根沿着发丝量长度，只剪掉超出的部分。',
  thin: '按固定种子挑出一部分发丝剪短，让你比较发量分布的变化。',
  perm: '设置卷杠大小、方向和作用范围，观察发尾静止卷曲的变化。',
  dye: '用画笔或分区选中发束，选择发色并即时试色；颜色随方案保存。',
});
export const REGION_LABELS = Object.freeze({all:'全头', front:'前区', back:'后区', left:'左区', right:'右区'});
export const MAX_DIY_PLAN_BYTES = 60 * 1024;
export const MAX_ROOT_BRUSH_STAMPS = 128;

const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const copy = value => JSON.parse(JSON.stringify(value));
const fault = text => { throw new Error(text); };
const NUMBER_FIELDS = {
  min_keep_length_mm:[.1,2000], jitter_mm:[0,30], seed:[0,2147483647,true],
  height_below_nose_mm:[-600,600], slope:[-2,2], elevation_deg:[0,180], overdirection_deg:[-180,180],
  length_mm:[.1,2000], probability:[0,1], rod_diameter_mm:[4,150], pitch_mm:[0,100],
  time_s:[0,14400], washes:[0,1000,true], tau_set_s:[.01,1e7], max_setting:[0,1],
  wash_decay_cycles:[.01,1e6], springback_fraction:[0,.95], transition_mm:[0,100],
  root_protect_mm:[0,1000], step_mm:[.1,5],
  strength:[0,1],
};
const COMMON = ['id','type','selection','min_keep_length_mm','jitter_mm','seed'];
const OP_FIELDS = {
  dye:['id','type','selection','color','strength'],
  cut_plane:[...COMMON,'height_below_nose_mm','slope','guide','pose'],
  cut_lifted:[...COMMON,'elevation_deg','overdirection_deg','guide'],
  cut_length:[...COMMON,'length_mm','length_map'],
  thin:[...COMMON,'probability','keep_fraction_range'],
  perm:['id','type','selection','rod_diameter_mm','wrap','pitch_mm','handedness','direction','time_s',
    'washes','tau_set_s','max_setting','wash_decay_cycles','springback_fraction','transition_mm',
    'root_protect_mm','step_mm','zone','calibration_file'],
};

function fields(value, allowed, label) {
  if (!isObject(value)) fault(`${label}必须是对象。`);
  for (const key of Object.keys(value)) if (!allowed.includes(key)) fault(`${label}含不支持的字段：${key}。`);
}
function number(value, minimum, maximum, label, integer=false) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < minimum || value > maximum || (integer && !Number.isInteger(value))) {
    fault(`${label}应为 ${minimum}～${maximum} 范围内的${integer?'整数':'数字'}。`);
  }
}
function vector(value, size, label, minimum=-Infinity, maximum=Infinity) {
  if (!Array.isArray(value) || value.length !== size) fault(`${label}需要 ${size} 个数字。`);
  value.forEach(n => number(n, minimum, maximum, label));
}
function oneOf(value, options, label) {
  if (!options.includes(value)) fault(`${label}不在支持的选项中。`);
}
function jsonOnly(value, seen=new WeakSet()) {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return;
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) fault('方案不能包含 NaN 或无穷大。');
    return;
  }
  if (typeof value !== 'object') fault('方案只能包含 JSON 支持的数据。');
  if (seen.has(value)) fault('方案不能包含循环引用，请导入普通 JSON。');
  seen.add(value);
  for (const [key, child] of Object.entries(value)) {
    if (['__proto__','prototype','constructor'].includes(key)) fault('方案含不支持的对象字段。');
    jsonOnly(child, seen);
  }
  seen.delete(value);
}
function validateSelection(selection, label) {
  fields(selection, ['regions','strand_ids','root_height_mm','azimuth_deg','root_brush'], `${label}的选区`);
  if (own(selection, 'regions')) {
    const regions = selection.regions;
    if (!Array.isArray(regions) || regions.length < 1 || new Set(regions).size !== regions.length) fault(`${label}需要至少一个不重复的区域。`);
    regions.forEach(region => oneOf(region, Object.keys(REGION_LABELS), '区域'));
    if (regions.includes('all') && regions.length !== 1) fault('全头不能与其他区域同时选择。');
  }
  if (own(selection, 'strand_ids')) {
    const ids = selection.strand_ids;
    if (!Array.isArray(ids) || new Set(ids).size !== ids.length) fault('发丝 ID 必须为不重复的整数数组。');
    ids.forEach(id => number(id, 0, Number.MAX_SAFE_INTEGER, '发丝 ID', true));
  }
  if (own(selection, 'root_height_mm')) vector(selection.root_height_mm, 2, '发根高度范围');
  if (own(selection, 'azimuth_deg')) vector(selection.azimuth_deg, 2, '方位角范围', -360, 360);
  if (own(selection, 'root_brush')) {
    if (!Array.isArray(selection.root_brush) || selection.root_brush.length > MAX_ROOT_BRUSH_STAMPS) fault('每一步局部选区最多保留 128 个画笔选点，请清理后再绘制。');
    for (const stamp of selection.root_brush) {
      fields(stamp, ['center_mm','radius_mm','mode'], '画笔选点');
      vector(stamp.center_mm, 3, '画笔中心');
      number(stamp.radius_mm, 1, 30, '画笔发束半径');
      oneOf(stamp.mode, ['add','subtract'], '画笔模式');
    }
  }
}
function validateGuide(guide, lifted) {
  const stationary = guide?.type === 'stationary';
  fields(guide, stationary ? ['type','point_mm'] : ['type','point_mm','normal'], '引导位置');
  oneOf(guide.type, lifted ? ['plane','stationary'] : ['plane'], '引导方式');
  vector(guide.point_mm, 3, '引导点坐标');
  if (!stationary) {
    vector(guide.normal, 3, '引导平面法向');
    if (guide.normal.reduce((s,x) => s+x*x, 0) < 1e-16) fault('引导平面法向不能为零。');
  }
}
function validateZone(zone) {
  if (!isObject(zone)) fault('烫发范围必须是对象。');
  const keys = Object.keys(zone);
  if (keys.length===1 && own(zone,'from_tip_mm')) number(zone.from_tip_mm,.1,2000,'发尾作用长度');
  else if (keys.length===2 && own(zone,'start_fraction') && own(zone,'end_fraction')) {
    number(zone.start_fraction,0,1,'起始比例');number(zone.end_fraction,0,1,'结束比例');
    if (zone.start_fraction>=zone.end_fraction) fault('烫发范围的起点必须小于终点。');
  } else if (keys.length===2 && own(zone,'start_mm') && own(zone,'end_mm')) {
    number(zone.start_mm,0,3000,'起始弧长');number(zone.end_mm,0,3000,'结束弧长');
    if (zone.start_mm>=zone.end_mm) fault('烫发范围的起点必须小于终点。');
  } else fault('烫发范围只能选择发尾长度、长度比例或弧长区间中的一种。');
}

/** Validate a browser-editable plan and return a detached copy, never normalize it. */
export function validateDIYPlan(plan, allowedAssetIds) {
  jsonOnly(plan);
  fields(plan, ['schema_version','asset_id','units','coordinate_system','operations','material'], '方案');
  if (plan.schema_version !== '1.0') fault('方案版本应为 1.0。');
  if (plan.units !== 'mm') fault('方案长度单位必须为 mm。');
  if (plan.coordinate_system !== 'blender_z_up_centered_v1') fault('方案的工作坐标约定不匹配。');
  if (typeof plan.asset_id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(plan.asset_id)) fault('请选择合法的头发资产。');
  if (allowedAssetIds !== undefined && !Array.from(allowedAssetIds).includes(plan.asset_id)) fault('方案中的头发资产与本机可用资产不匹配。');
  if (!Array.isArray(plan.operations) || plan.operations.length < 1 || plan.operations.length > 32) fault('方案需要 1～32 个操作。');
  const ids = new Set();
  plan.operations.forEach((op, index) => {
    const label = `第 ${index+1} 步`;
    if (!isObject(op) || !own(OP_FIELDS,op.type)) fault(`${label}的操作类型不受支持。`);
    fields(op, OP_FIELDS[op.type], label);
    if (typeof op.id !== 'string' || !/^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(op.id)) fault(`${label}的编号应以英文字母开头，只含字母、数字、下划线和短横线，最多 64 字符。`);
    if (ids.has(op.id)) fault(`操作编号 ${op.id} 重复，请使用不同编号。`);
    ids.add(op.id);
    if (own(op,'length_map') || own(op,'calibration_file')) fault('网页 DIY 不读取服务器文件路径；长度图和标定文件请使用 CLI。');
    for (const [key,range] of Object.entries(NUMBER_FIELDS)) if (own(op,key)) number(op[key],range[0],range[1],`${label}的 ${key}`,range[2]);
    if (own(op,'selection')) validateSelection(op.selection, label);
    if (own(op,'guide')) validateGuide(op.guide,op.type==='cut_lifted');
    if (op.type==='dye' && (typeof op.color!=='string'||!/^#[0-9a-fA-F]{6}$/.test(op.color))) fault('染发颜色需要 #RRGGBB 格式，例如 #a78bfa。');
    if (op.type==='cut_plane') {
      if (own(op,'guide') === own(op,'height_below_nose_mm') || (own(op,'guide') && own(op,'slope'))) fault(`${label}应选基准高度或显式引导平面，不能混用。`);
      if (own(op,'pose')) oneOf(op.pose,['current','rest_preview'],'剪切姿态');
    }
    if (op.type==='cut_lifted') {
      if (!own(op,'guide')) fault('提拉剪发需要引导平面或固定引导点。');
      if (op.guide.type==='stationary' && (own(op,'elevation_deg') || own(op,'overdirection_deg'))) fault('固定引导点已经决定方向，请移除提拉和偏移角度。');
    }
    if (op.type==='cut_length' && !own(op,'length_mm')) fault('按长度修剪需要填写保留长度。');
    if (op.type==='thin') {
      if (!own(op,'probability')) fault('打薄需要填写选中概率。');
      vector(op.keep_fraction_range,2,'打薄保留比例',.01,1);
      if (op.keep_fraction_range[0]>op.keep_fraction_range[1]) fault('打薄最小保留比例不能大于最大值。');
    }
    if (op.type==='perm') {
      if (!own(op,'rod_diameter_mm') || !own(op,'time_s')) fault('烫发需要填写卷杠直径和处理时间。');
      if (own(op,'wrap')) oneOf(op.wrap,['planar','spiral'],'缠绕方式');
      if (own(op,'handedness')) oneOf(op.handedness,[-1,1],'卷曲旋向');
      if (own(op,'direction')) oneOf(op.direction,['inward','outward'],'卷曲方向');
      if ((op.wrap || 'planar')==='planar' && (op.pitch_mm || 0)!==0) fault('平卷的每圈螺距应为 0。');
      if (own(op,'zone')) validateZone(op.zone);
    }
  });
  if (own(plan,'material')) {
    fields(plan.material,['radius_um','young_gpa','density_kg_m3','provenance'],'材料参数');
    for (const [key,min,max] of [['radius_um',5,200],['young_gpa',.001,20],['density_kg_m3',100,3000]]) if (own(plan.material,key)) number(plan.material[key],min,max,`材料 ${key}`);
    if (own(plan.material,'provenance') && (typeof plan.material.provenance!=='string' || !plan.material.provenance.length)) fault('材料来源需要非空文字。');
  }
  return copy(plan);
}

function nextId(type, operations) {
  const ids = new Set(operations.map(op=>op.id));
  let suffix=1;
  while(ids.has(`${type}_${suffix}`)) suffix++;
  return `${type}_${suffix}`;
}
export function createOperation(type, existingOperations=[]) {
  if (!own(OP_LABELS,type)) fault('不支持这种剪烫操作。');
  const base={id:nextId(type,existingOperations),type,selection:{regions:['all']}};
  if (type==='dye') return {...base,color:'#a78bfa',strength:1};
  if (type==='perm') return {...base,rod_diameter_mm:24,wrap:'planar',pitch_mm:0,handedness:1,direction:'inward',time_s:900,washes:0,zone:{from_tip_mm:70},root_protect_mm:30,transition_mm:10,tau_set_s:600,max_setting:.85,wash_decay_cycles:20,springback_fraction:0,step_mm:2};
  const cut={...base,min_keep_length_mm:30,jitter_mm:0,seed:7};
  if (type==='cut_plane') return {...cut,height_below_nose_mm:85,slope:0};
  if (type==='cut_lifted') return {...cut,selection:{regions:['right']},elevation_deg:90,overdirection_deg:20,guide:{type:'plane',point_mm:[210,0,0],normal:[1,0,0]}};
  if (type==='cut_length') return {...cut,length_mm:150};
  return {...cut,probability:.25,keep_fraction_range:[.65,.9]};
}

function editable(plan) { return validateDIYPlan(plan); }
function indexOf(plan,id) {
  const index=plan.operations.findIndex(op=>op.id===id);
  if(index<0) fault('找不到选中的操作。');
  return index;
}
export function addOperation(plan,type) {
  const result=editable(plan);
  if(result.operations.length===32) fault('最多可安排 32 个操作，请先删除不需要的步骤。');
  result.operations.push(createOperation(type,result.operations));return result;
}
export function removeOperation(plan,id) {
  const result=editable(plan),index=indexOf(result,id);
  if(result.operations.length===1) fault('请至少保留一个操作。');
  result.operations.splice(index,1);return result;
}
export function duplicateOperation(plan,id) {
  const result=editable(plan),index=indexOf(result,id);
  if(result.operations.length===32) fault('最多可安排 32 个操作，请先删除不需要的步骤。');
  const duplicate=copy(result.operations[index]);duplicate.id=nextId(duplicate.type,result.operations);
  result.operations.splice(index+1,0,duplicate);return result;
}
export function moveOperation(plan,id,direction) {
  const result=editable(plan),index=indexOf(result,id);
  if(direction!==-1 && direction!==1) fault('步骤移动方向只能是上一项或下一项。');
  const destination=index+direction;
  if(destination<0 || destination>=result.operations.length) return result;
  const [item]=result.operations.splice(index,1);result.operations.splice(destination,0,item);return result;
}

/** Change only the region filter; precise ID/height/azimuth filters stay intact. */
export function selectOperationRegion(plan,id,region,{toggle=false}={}) {
  if(!own(REGION_LABELS,region)) fault('请选择前、后、左、右区或整顶头发。');
  const result=editable(plan),operation=result.operations[indexOf(result,id)];
  const selection=operation.selection||{},previous=selection.regions||['all'];
  let regions=[region];
  if(toggle&&region!=='all'&&!previous.includes('all')) {
    regions=previous.includes(region)?previous.filter(item=>item!==region):[...previous,region];
    if(!regions.length)regions=['all'];
  }
  operation.selection={...selection,regions};
  return result;
}

function brushPlanSize(plan) {
  if(new TextEncoder().encode(JSON.stringify(plan)).byteLength>MAX_DIY_PLAN_BYTES) fault('局部选区使方案超过 60 KiB，请减少选点、步骤或指定发丝 ID；这次修改未保存。');
  return plan;
}

/** A stroke replaces its final stamp sequence once, so undo restores the whole stroke. */
export function setOperationRootBrush(plan,id,stamps) {
  const result=editable(plan),operation=result.operations[indexOf(result,id)];
  operation.selection={...operation.selection,root_brush:stamps};
  return brushPlanSize(editable(result));
}

/** Removing the brush filter restores the remaining region/ID/height filters. */
export function clearOperationRootBrushFilter(plan,id) {
  const result=editable(plan),operation=result.operations[indexOf(result,id)];
  if(operation.selection)delete operation.selection.root_brush;
  return brushPlanSize(result);
}

/** Respect native field editing, IME composition and unavailable workbench states. */
export function historyActionForKey(event,{editable=false,busy=false,jsonDirty=false}={}) {
  if(editable||busy||jsonDirty||event.defaultPrevented||event.isComposing||event.altKey||!(event.ctrlKey||event.metaKey))return null;
  const key=String(event.key||'').toLowerCase();
  if(key==='z')return event.shiftKey?'redo':'undo';
  if(key==='y'&&!event.shiftKey)return 'redo';
  return null;
}

/** A bounded undo stack. Each read and write is detached from caller objects. */
export class PlanHistory {
  constructor(plan,{limit=80}={}) {
    if(!Number.isInteger(limit) || limit<2 || limit>500) fault('历史记录容量应为 2～500。');
    this._limit=limit;this.reset(plan);
  }
  get plan() { return copy(this._entries[this._cursor]); }
  get canUndo() { return this._cursor>0; }
  get canRedo() { return this._cursor<this._entries.length-1; }
  commit(plan) {
    const value=editable(plan);
    if(JSON.stringify(value)===JSON.stringify(this._entries[this._cursor])) return this.plan;
    this._entries=this._entries.slice(0,this._cursor+1);this._entries.push(value);
    if(this._entries.length>this._limit) this._entries.shift();
    this._cursor=this._entries.length-1;return this.plan;
  }
  undo() { if(this.canUndo)this._cursor--;return this.plan; }
  redo() { if(this.canRedo)this._cursor++;return this.plan; }
  reset(plan) { this._entries=[editable(plan)];this._cursor=0;return this.plan; }
}

const show = value => Number(Number(value).toFixed(3)).toString();
function regionSummary(op) {
  const selection=op.selection || {},regions=selection.regions || ['all'];
  let text=regions.map(region=>REGION_LABELS[region]||region).join('、');
  if(selection.strand_ids) text+=` · 指定 ${selection.strand_ids.length} 根发丝`;
  if(selection.root_height_mm) text+=' · 按发根高度筛选';
  if(selection.azimuth_deg) text+=' · 按方位筛选';
  if(own(selection,'root_brush')) text+=selection.root_brush.length?` · 局部发束 ${selection.root_brush.length} 个选点`:' · 局部发束已清空';
  return text;
}
export function operationSummary(op) {
  if(!op || !own(OP_LABELS,op.type)) return '请选一个剪烫操作。';
  const area=regionSummary(op);let detail='';
  if(op.type==='dye')detail=`${op.color.toUpperCase()} · 强度 ${show((op.strength??1)*100)}%`;
  if(op.type==='cut_plane') detail=op.guide?'沿指定引导平面修剪':op.height_below_nose_mm===0?'剪线平鼻尖':`鼻尖${op.height_below_nose_mm<0?'上':'下'} ${show(Math.abs(op.height_below_nose_mm))} mm`;
  if(op.type==='cut_lifted') detail=op.guide?.type==='stationary'?'梳向固定引导点':`提拉 ${show(op.elevation_deg??90)}° · 偏移 ${show(op.overdirection_deg??0)}°`;
  if(op.type==='cut_length') detail=`沿发丝保留 ${show(op.length_mm)} mm`;
  if(op.type==='thin') detail=`抽取 ${show((op.probability??0)*100)}% 发丝 · 保留 ${show((op.keep_fraction_range?.[0]??0)*100)}～${show((op.keep_fraction_range?.[1]??0)*100)}% 长度`;
  if(op.type==='perm') {
    const zone=op.zone||{from_tip_mm:60};
    const interval=own(zone,'from_tip_mm')?`发尾 ${show(zone.from_tip_mm)} mm`:own(zone,'start_fraction')?`${show(zone.start_fraction*100)}～${show(zone.end_fraction*100)}% 长度段`:`弧长 ${show(zone.start_mm)}～${show(zone.end_mm)} mm`;
    detail=`${op.wrap==='spiral'?'螺旋卷':'平卷'} · 卷杠 ${show(op.rod_diameter_mm)} mm · ${interval}`;
  }
  if(op.type!=='perm' && op.jitter_mm>0) detail+=` · 发尾变化 ${show(op.jitter_mm)} mm`;
  return `${area} · ${detail}`;
}
