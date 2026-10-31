import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,readdirSync} from 'node:fs';
import {
  OP_LABELS, OP_DESCRIPTIONS, REGION_LABELS, createOperation, validateDIYPlan,
  addOperation, removeOperation, duplicateOperation, moveOperation, PlanHistory, operationSummary,
  selectOperationRegion, historyActionForKey,
} from '../../hair_ops/web/diy-core.mjs';

const plan=(operations=[createOperation('cut_plane')],asset='big_wavy1')=>({
  schema_version:'1.0',asset_id:asset,units:'mm',coordinate_system:'blender_z_up_centered_v1',operations,
});
const changed=(original,key,value)=>({...structuredClone(original),[key]:value});

test('all operation factories have distinct legal IDs and readable descriptions',()=>{
  const operations=[];
  for(const type of Object.keys(OP_LABELS)) {
    for(let n=0;n<2;n++)operations.push(createOperation(type,operations));
    assert.ok(OP_DESCRIPTIONS[type].length>10);
  }
  assert.equal(new Set(operations.map(op=>op.id)).size,10);
  assert.deepEqual(validateDIYPlan(plan(operations),['big_wavy1']),plan(operations));
  const lifted=operations.find(op=>op.type==='cut_lifted');
  assert.deepEqual(lifted.guide,{type:'plane',point_mm:[210,0,0],normal:[1,0,0]});
  assert.deepEqual(lifted.selection.regions,['right']);
  assert.equal(lifted.elevation_deg,90);
  assert.equal(lifted.overdirection_deg,20);
});

test('all shipped numeric presets remain valid without erasing advanced fields',()=>{
  const folder=new URL('../../examples/operations/',import.meta.url);
  for(const file of readdirSync(folder).filter(name=>name.endsWith('.json'))) {
    const preset=JSON.parse(readFileSync(new URL(file,folder),'utf8'));
    if(!preset.operations)continue;
    assert.deepEqual(validateDIYPlan(preset,['big_wavy1','short_curly1']),preset,file);
  }
});

test('asset, coordinate, units and operation-count mismatches are rejected',()=>{
  for(const [key,value] of [['schema_version','2.0'],['units','m'],['coordinate_system','native'],['asset_id','../secret'],['operations',[]]]) {
    assert.throws(()=>validateDIYPlan(changed(plan(),key,value),['big_wavy1']));
  }
  assert.throws(()=>validateDIYPlan(plan(),['short_curly1']),/资产/);
  assert.throws(()=>validateDIYPlan(plan(),[]),/资产/);
  assert.throws(()=>validateDIYPlan(plan([createOperation('cut_plane')]),new Set(['short_curly1'])),/资产/);
  assert.throws(()=>createOperation('delete'));
});

test('invalid or duplicate operation IDs and unsupported operations cannot enter a draft',()=>{
  for(const id of ['', '1_cut', '../cut', 'a'.repeat(65)]) {
    const p=plan();p.operations[0].id=id;assert.throws(()=>validateDIYPlan(p),/编号/);
  }
  const p=plan();p.operations.push(structuredClone(p.operations[0]));
  assert.throws(()=>validateDIYPlan(p),/重复/);
  for(const type of ['delete', '__proto__', null]) {
    const p=plan();p.operations[0].type=type;assert.throws(()=>validateDIYPlan(p));
  }
});

test('malformed JSON values, prototype fields and browser-side auxiliary paths are rejected',()=>{
  for(const value of [NaN,Infinity,-Infinity,true,'85',undefined]) {
    const p=plan();p.operations[0].height_below_nose_mm=value;assert.throws(()=>validateDIYPlan(p));
  }
  const p=plan();p.extra=p;assert.throws(()=>validateDIYPlan(p),/循环/);
  const malicious=JSON.parse(JSON.stringify(plan()).replace('"slope":0','"slope":0,"__proto__":{"polluted":true}'));
  assert.throws(()=>validateDIYPlan(malicious));assert.equal({}.polluted,undefined);
  const map=plan([createOperation('cut_length')]);map.operations[0].length_map='../../.env';
  assert.throws(()=>validateDIYPlan(map),/CLI/);
  const perm=plan([createOperation('perm')]);perm.operations[0].calibration_file='/etc/secrets';
  assert.throws(()=>validateDIYPlan(perm),/CLI/);
});

test('multi-region and advanced intersected selections survive validation and edits',()=>{
  const p=plan();p.operations[0].selection={regions:['front','left'],strand_ids:[0,3,7],root_height_mm:[10,400],azimuth_deg:[-45,90]};
  p.operations[0].pose='rest_preview';
  p.material={radius_um:35,young_gpa:3,density_kg_m3:1300,provenance:'assumed_demo'};
  assert.deepEqual(validateDIYPlan(p),p);
  const result=duplicateOperation(p,p.operations[0].id);
  assert.deepEqual(result.operations[1].selection,p.operations[0].selection);
  assert.equal(result.operations[1].pose,'rest_preview');
  assert.deepEqual(result.material,p.material);
  assert.match(operationSummary(result.operations[1]),/前区、左区/);
  assert.match(operationSummary(result.operations[1]),/指定 3 根发丝/);
  assert.match(operationSummary(result.operations[1]),/高度筛选/);
});

test('selection enums, uniqueness, all-region combination and original IDs are checked',()=>{
  for(const selection of [
    {regions:[]},{regions:['all','back']},{regions:['back','back']},{regions:['crown']},
    {strand_ids:[-1]},{strand_ids:[1.5]},{strand_ids:[1,1]},{root_height_mm:[0]},
    {azimuth_deg:[0,361]},
  ]) {
    const p=plan();p.operations[0].selection=selection;assert.throws(()=>validateDIYPlan(p));
  }
  const empty=plan();empty.operations[0].selection={strand_ids:[]};
  assert.deepEqual(validateDIYPlan(empty),empty);
});

test('guide switches preserve valid explicit planes or stationary guide points',()=>{
  const p=plan();delete p.operations[0].height_below_nose_mm;delete p.operations[0].slope;
  p.operations[0].guide={type:'plane',point_mm:[0,0,200],normal:[0,0,1]};
  assert.deepEqual(validateDIYPlan(p),p);
  p.operations[0].guide.normal=[0,0,0];assert.throws(()=>validateDIYPlan(p),/法向/);
  const lifted=plan([createOperation('cut_lifted')]);lifted.operations[0].guide={type:'stationary',point_mm:[200,0,200]};
  assert.throws(()=>validateDIYPlan(lifted),/角度/);
  delete lifted.operations[0].elevation_deg;delete lifted.operations[0].overdirection_deg;
  assert.deepEqual(validateDIYPlan(lifted),lifted);
  assert.match(operationSummary(lifted.operations[0]),/固定引导点/);
});

test('perm intervals, winding and scalar limits match the editable parameter ranges',()=>{
  for(const zone of [{from_tip_mm:0},{start_fraction:.8,end_fraction:.4},{start_mm:100,end_mm:100},{start_mm:0,end_mm:4000},{from_tip_mm:60,start_mm:0}]) {
    const p=plan([createOperation('perm')]);p.operations[0].zone=zone;assert.throws(()=>validateDIYPlan(p));
  }
  for(const [key,value] of [['rod_diameter_mm',3],['time_s',14401],['washes',.5],['wrap','unknown'],['handedness',0],['direction','up'],['pitch_mm',1]]) {
    const p=plan([createOperation('perm')]);p.operations[0][key]=value;assert.throws(()=>validateDIYPlan(p));
  }
  const spiral=plan([createOperation('perm')]);Object.assign(spiral.operations[0],{wrap:'spiral',pitch_mm:8,handedness:-1,zone:{start_fraction:.6,end_fraction:1}});
  assert.deepEqual(validateDIYPlan(spiral),spiral);
  assert.match(operationSummary(spiral.operations[0]),/螺旋卷/);
});

test('thinning ranges and integer seeds are enforced without changing the original',()=>{
  const p=plan([createOperation('thin')]);
  for(const [key,value] of [['probability',1.1],['keep_fraction_range',[.9,.1]],['seed',7.5]]) {
    const q=structuredClone(p);q.operations[0][key]=value;assert.throws(()=>validateDIYPlan(q));
  }
  assert.match(operationSummary(p.operations[0]),/25%/);
  assert.deepEqual(validateDIYPlan(p),p);
});

test('add, duplicate, reorder and remove are immutable and keep all advanced values',()=>{
  const original=plan([createOperation('perm')]);original.operations[0].zone={start_mm:120,end_mm:180};
  const originalText=JSON.stringify(original);
  const added=addOperation(original,'cut_length');
  const duplicated=duplicateOperation(added,original.operations[0].id);
  assert.equal(duplicated.operations.length,3);
  assert.deepEqual(duplicated.operations[1].zone,{start_mm:120,end_mm:180});
  assert.notEqual(duplicated.operations[1].id,duplicated.operations[0].id);
  const reordered=moveOperation(duplicated,duplicated.operations[2].id,-1);
  assert.equal(reordered.operations[1].type,'cut_length');
  const removed=removeOperation(reordered,reordered.operations[0].id);
  assert.equal(removed.operations.length,2);
  assert.deepEqual(removed.operations[1].zone,{start_mm:120,end_mm:180});
  assert.equal(JSON.stringify(original),originalText);
  reordered.operations[0].zone.start_mm=999;
  assert.equal(duplicated.operations[0].zone.start_mm,120);
  assert.throws(()=>removeOperation(original,original.operations[0].id),/至少/);
  assert.throws(()=>moveOperation(original,'missing',1),/找不到/);
  assert.throws(()=>moveOperation(original,original.operations[0].id,2),/方向/);
  assert.deepEqual(moveOperation(original,original.operations[0].id,-1),original);
});

test('32-operation limit includes duplicates and cannot be exceeded',()=>{
  let p=plan();while(p.operations.length<32)p=addOperation(p,'cut_length');
  assert.equal(validateDIYPlan(p).operations.length,32);
  assert.throws(()=>addOperation(p,'perm'),/32/);
  assert.throws(()=>duplicateOperation(p,p.operations[0].id),/32/);
  const oversized=structuredClone(p);oversized.operations.push({...createOperation('perm'),id:'last_extra'});
  assert.throws(()=>validateDIYPlan(oversized),/32/);
});

test('undo and redo restore plan order and new edits discard the redo branch',()=>{
  const initial=plan(),history=new PlanHistory(initial);
  assert.equal(history.canUndo,false);assert.equal(history.canRedo,false);
  const two=history.commit(addOperation(history.plan,'perm'));
  const three=history.commit(addOperation(history.plan,'thin'));
  assert.equal(history.plan.operations.length,3);
  assert.deepEqual(history.undo(),two);assert.equal(history.canRedo,true);
  assert.deepEqual(history.undo(),initial);assert.equal(history.canUndo,false);
  assert.deepEqual(history.undo(),initial);
  assert.deepEqual(history.redo(),two);
  const replacement=history.commit(addOperation(history.plan,'cut_lifted'));
  assert.equal(history.canRedo,false);assert.notDeepEqual(replacement,three);
  assert.deepEqual(history.redo(),replacement);
});

test('history snapshots are detached, duplicate commits are ignored and reset clears history',()=>{
  const original=plan(),history=new PlanHistory(original);
  original.operations[0].height_below_nose_mm=400;
  assert.equal(history.plan.operations[0].height_below_nose_mm,85);
  const exposed=history.plan;exposed.operations[0].height_below_nose_mm=250;
  assert.equal(history.plan.operations[0].height_below_nose_mm,85);
  history.commit(history.plan);assert.equal(history.canUndo,false);
  const newValue=addOperation(history.plan,'perm');history.commit(newValue);
  newValue.operations[1].rod_diameter_mm=100;
  assert.equal(history.plan.operations[1].rod_diameter_mm,24);
  const reset=history.reset(plan([createOperation('cut_length')],'short_curly1'));
  assert.equal(reset.asset_id,'short_curly1');assert.equal(history.canUndo,false);assert.equal(history.canRedo,false);
});

test('bounded history keeps the newest edits and invalid edits leave it unchanged',()=>{
  const history=new PlanHistory(plan(),{limit:3});
  for(let height=90;height<=120;height+=10){const p=history.plan;p.operations[0].height_below_nose_mm=height;history.commit(p);}
  assert.equal(history.undo().operations[0].height_below_nose_mm,110);
  assert.equal(history.undo().operations[0].height_below_nose_mm,100);
  assert.equal(history.canUndo,false);
  const before=history.plan;const invalid=history.plan;invalid.operations=[];
  assert.throws(()=>history.commit(invalid));assert.deepEqual(history.plan,before);
  assert.throws(()=>new PlanHistory(plan(),{limit:1}));
});

test('operation summaries use plain region names, important settings and no HTML',()=>{
  assert.equal(REGION_LABELS.back,'后区');
  const op=createOperation('cut_plane');op.selection={regions:['back']};op.jitter_mm=6;
  assert.match(operationSummary(op),/后区/);assert.match(operationSummary(op),/85 mm/);assert.match(operationSummary(op),/6 mm/);
  assert.match(operationSummary(createOperation('cut_length')),/150 mm/);
  assert.match(operationSummary(createOperation('perm')),/24 mm/);
  assert.equal(operationSummary(null),'请选一个剪烫操作。');
});

test('3D region changes preserve precise filters and cannot create empty region selections',()=>{
  const p=plan();p.operations[0].selection={regions:['back'],strand_ids:[3,7],root_height_mm:[20,300],azimuth_deg:[-45,90]};
  const original=structuredClone(p),id=p.operations[0].id;
  const left=selectOperationRegion(p,id,'left');
  assert.deepEqual(left.operations[0].selection,{...p.operations[0].selection,regions:['left']});
  assert.deepEqual(p,original);
  const both=selectOperationRegion(left,id,'front',{toggle:true});
  assert.deepEqual(both.operations[0].selection.regions,['left','front']);
  const front=selectOperationRegion(both,id,'left',{toggle:true});
  const all=selectOperationRegion(front,id,'front',{toggle:true});
  assert.deepEqual(all.operations[0].selection.regions,['all']);
  assert.deepEqual(selectOperationRegion(all,id,'right',{toggle:true}).operations[0].selection.regions,['right']);
  assert.deepEqual(selectOperationRegion(both,id,'all',{toggle:true}).operations[0].selection.regions,['all']);
  assert.throws(()=>selectOperationRegion(p,id,'top'),/请选择/);
  assert.throws(()=>selectOperationRegion(p,'missing','back'),/找不到/);
});

test('history shortcuts preserve text editing, IME, existing handlers and locked drafts',()=>{
  const ctrl={key:'z',ctrlKey:true};
  assert.equal(historyActionForKey(ctrl),'undo');
  assert.equal(historyActionForKey({key:'Z',metaKey:true,shiftKey:true}),'redo');
  assert.equal(historyActionForKey({key:'y',ctrlKey:true}),'redo');
  for(const event of [{key:'z'},{...ctrl,altKey:true},{...ctrl,isComposing:true},{...ctrl,defaultPrevented:true},{key:'y',metaKey:true,shiftKey:true}])assert.equal(historyActionForKey(event),null);
  for(const options of [{editable:true},{busy:true},{jsonDirty:true}])assert.equal(historyActionForKey(ctrl,options),null);
});
