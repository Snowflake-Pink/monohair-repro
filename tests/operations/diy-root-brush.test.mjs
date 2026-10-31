import test from 'node:test';
import assert from 'node:assert/strict';
import {createOperation,validateDIYPlan,setOperationRootBrush,clearOperationRootBrushFilter,
  selectOperationRegion,duplicateOperation,PlanHistory,operationSummary,MAX_DIY_PLAN_BYTES} from '../../hair_ops/web/diy-core.mjs';
import {DIYWorkbench} from '../../hair_ops/web/diy-workbench.js';
import {DIYStorage} from '../../hair_ops/web/diy-storage.mjs';

const stamp=(mode='add',x=10)=>({center_mm:[x,20,300],radius_mm:8,mode});
const plan=()=>({schema_version:'1.0',asset_id:'big_wavy1',units:'mm',coordinate_system:'blender_z_up_centered_v1',operations:[createOperation('cut_plane')]});
const brush=p=>p.operations[0].selection.root_brush;
function workbench(p=plan()) {
  const api=Object.create(DIYWorkbench.prototype);
  api.activeAsset=p.asset_id;api.assets=['big_wavy1','short_curly1'];api.busy=false;api.jsonDirty=false;
  api.sessions=new Map([[p.asset_id,{history:new PlanHistory(p),selected:p.operations[0].id}]]);
  api.$=id=>id==='asset'?{value:api.activeAsset}:null;
  api.clearError=()=>{};api.render=()=>{};api.persist=()=>{api.persisted=(api.persisted||0)+1;};
  return api;
}

test('root brush validation keeps ordered add/subtract stamps and rejects malformed values',()=>{
  const p=plan();p.operations[0].selection.root_brush=[stamp(),stamp('subtract')];
  assert.deepEqual(brush(validateDIYPlan(p)),[stamp(),stamp('subtract')]);
  for(const invalid of [null,{},Array(129).fill(stamp()),[{...stamp(),radius_mm:0}],
    [{...stamp(),radius_mm:31}],[{...stamp(),radius_mm:NaN}],[{...stamp(),center_mm:[0,1]}],
    [{...stamp(),center_mm:[0,Infinity,2]}],[{...stamp(),mode:'replace'}],[{...stamp(),secret:true}],
    [{center_mm:[0,0,0],radius_mm:5}]]) {
    const next=plan();next.operations[0].selection.root_brush=invalid;
    assert.throws(()=>validateDIYPlan(next));
  }
});

test('explicit empty brush is different from returning to region selection',()=>{
  const p=plan(),id=p.operations[0].id;
  const empty=setOperationRootBrush(p,id,[]);
  assert.deepEqual(brush(empty),[]);
  assert.match(operationSummary(empty.operations[0]),/局部发束已清空/);
  const restored=clearOperationRootBrushFilter(empty,id);
  assert.equal(Object.hasOwn(restored.operations[0].selection,'root_brush'),false);
  assert.deepEqual(restored,p);
});

test('brush updates and region changes preserve all other intersected filters and caller data',()=>{
  const p=plan(),id=p.operations[0].id;
  p.operations[0].selection={regions:['back'],strand_ids:[1,7],root_height_mm:[0,1000],azimuth_deg:[0,360]};
  const stamps=[stamp(),stamp('subtract',11)],next=setOperationRootBrush(p,id,stamps);
  stamps[0].center_mm[0]=999;
  assert.equal(brush(next)[0].center_mm[0],10);
  assert.equal(Object.hasOwn(p.operations[0].selection,'root_brush'),false);
  const regional=selectOperationRegion(next,id,'left',{toggle:true});
  assert.deepEqual(regional.operations[0].selection.regions,['back','left']);
  assert.deepEqual(regional.operations[0].selection.strand_ids,[1,7]);
  assert.deepEqual(regional.operations[0].selection.root_height_mm,[0,1000]);
  assert.deepEqual(regional.operations[0].selection.azimuth_deg,[0,360]);
  assert.deepEqual(brush(regional),brush(next));
  assert.match(operationSummary(regional.operations[0]),/局部发束 2 个选点/);
  const duplicated=duplicateOperation(regional,id);
  duplicated.operations[1].selection.root_brush[0].center_mm[0]=123;
  assert.equal(brush(regional)[0].center_mm[0],10);
});

test('one completed stroke commits one history entry and one undo restores its full stamp sequence',()=>{
  const api=workbench(),id=api.session.selected,stamps=Array.from({length:8},(_,i)=>stamp('add',i));
  api.setRootBrush(stamps,{operationId:id,assetId:'big_wavy1'});
  assert.equal(api.persisted,1);assert.equal(brush(api.plan).length,8);
  api.session.history.undo();assert.equal(Object.hasOwn(api.plan.operations[0].selection,'root_brush'),false);
  assert.equal(api.session.history.canUndo,false);
  api.session.history.redo();assert.deepEqual(brush(api.plan),stamps);
  api.clearRootBrush();assert.deepEqual(brush(api.plan),[]);
  api.useRegionSelection();assert.equal(Object.hasOwn(api.plan.operations[0].selection,'root_brush'),false);
});

test('stale asset or operation strokes and locked drafts never enter history',()=>{
  const api=workbench(),before=api.plan;
  assert.throws(()=>api.setRootBrush([stamp()],{assetId:'short_curly1'}),/切换/);
  assert.throws(()=>api.setRootBrush([stamp()],{operationId:'different_step'}),/切换/);
  api.busy=true;assert.throws(()=>api.setRootBrush([stamp()]),/等待/);api.busy=false;
  api.jsonDirty=true;assert.throws(()=>api.clearRootBrush(),/JSON/);api.jsonDirty=false;
  assert.deepEqual(api.plan,before);assert.equal(api.session.history.canUndo,false);assert.equal(api.persisted,undefined);
});

test('oversized strokes are rejected atomically without mutating the draft or history',()=>{
  const p=plan();p.material={provenance:'x'.repeat(60000)};
  assert.ok(new TextEncoder().encode(JSON.stringify(p)).byteLength<MAX_DIY_PLAN_BYTES);
  const api=workbench(p),before=api.plan;
  assert.throws(()=>api.setRootBrush(Array.from({length:128},(_,i)=>stamp('add',i))),/60 KiB/);
  assert.deepEqual(api.plan,before);assert.equal(api.session.history.canUndo,false);assert.equal(api.persisted,undefined);
});

test('local selections survive JSON, asset drafts and named saves with detached geometry coordinates',()=>{
  const memory=new Map(),provider={getItem:key=>memory.get(key)??null,setItem:(key,value)=>memory.set(key,value)};
  const storage=new DIYStorage(provider,['big_wavy1','short_curly1']);
  const p=setOperationRootBrush(plan(),'cut_plane_1',[stamp(),stamp('subtract',11)]);
  assert.deepEqual(validateDIYPlan(JSON.parse(JSON.stringify(p))),p);
  storage.writeDraft(p);const short=plan();short.asset_id='short_curly1';storage.writeDraft(short);
  const saved=storage.saveNamed('局部发束',p),reloaded=new DIYStorage(provider,['big_wavy1','short_curly1']);
  assert.deepEqual(reloaded.readDraft('big_wavy1'),p);assert.deepEqual(reloaded.readDraft('short_curly1'),short);
  const loaded=reloaded.readNamed(saved.id);assert.deepEqual(loaded,p);
  loaded.operations[0].selection.root_brush[0].center_mm[0]=999;
  assert.equal(brush(reloaded.readNamed(saved.id))[0].center_mm[0],10);
});
