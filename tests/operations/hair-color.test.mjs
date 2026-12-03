import test from 'node:test';
import assert from 'node:assert/strict';
import {hexToLinear,stageColors,applyDyeSamples,pointColors,referenceColors} from '../../hair_ops/web/hair-color.mjs';
import {createOperation,validateDIYPlan,PlanHistory} from '../../hair_ops/web/diy-core.mjs';
import {buildProcess,sampleOperation} from '../../hair_ops/web/process-core.mjs';
import {DIYStorage} from '../../hair_ops/web/diy-storage.mjs';

const plan=operations=>({schema_version:'1.0',asset_id:'tiny',units:'mm',coordinate_system:'blender_z_up_centered_v1',operations});
test('palette codes and plan validation reject invalid or nonfinite dye data',()=>{
  const dye=createOperation('dye');assert.equal(validateDIYPlan(plan([dye])).operations[0].color,'#a78bfa');
  for(const patch of [{color:'#abc'},{color:'red'},{color:'#ffffff',strength:NaN},{strength:2},{strength:true}])assert.throws(()=>validateDIYPlan(plan([{...dye,...patch}])));
  assert.deepEqual(hexToLinear('#ffffff'),[1,1,1]);assert.deepEqual(hexToLinear('#000000'),[0,0,0]);
});
test('blending preserves unselected original IDs and does not mutate its input',()=>{
  const input=new Float32Array([1,0,0, 1,0,0]);const result=applyDyeSamples(input,[1],'#0000ff',.5);
  assert.deepEqual([...result],[1,0,0,.5,0,.5]);assert.deepEqual([...input],[1,0,0,1,0,0]);
  assert.deepEqual([...pointColors(result,new Uint32Array([0,2,3]))],[1,0,0,1,0,0,.5,0,.5]);
  assert.equal(stageColors({}, {},2).length,6);
});
function fixture(){
  const points=new Float32Array([0,0,.1,0,0,0, .02,0,.1,.02,0,0]);
  const offsets=new Uint32Array([0,2,4]),base=new Float32Array([1,0,0,1,0,0]),after=applyDyeSamples(base,[0],'#0000ff');
  const stages=[{current:'p',rest:'p',offsets:'off',colors:'base'},{current:'p',rest:'p',offsets:'off',colors:'after'}];
  return {d:{stages,displayed_strands:2,total_strands:2},a:{p:points,off:offsets,base,after,strand_ids:new Uint32Array([10,20]),regions:new Int8Array([1,1])}};
}
test('reference selection and execution replay agree, including backwards seek',()=>{
  const {d,a}=fixture(),op={id:'dye',type:'dye',color:'#0000ff',selection:{strand_ids:[10]}};
  assert.deepEqual([...referenceColors(d,a,[op])],[...a.after]);
  const process=buildProcess(d,a,plan([op])),operation=process.operations[0];
  assert.equal(operation.isDye,true);assert.equal(operation.tracks.filter(t=>t.changed).length,1);
  const positions=new Float32Array(operation.vertexCount*3),colors=new Float32Array(positions.length),tails=new Float32Array(100);
  let end=sampleOperation(operation,operation.duration,positions,tails,colors);assert.equal(end.tailCount,0);
  for(const t of operation.tracks)for(let j=0;j<t.n;j++)assert.deepEqual([...colors.slice((t.offset+j)*3,(t.offset+j+1)*3)],t.afterColor);
  sampleOperation(operation,0,positions,tails,colors);
  assert.deepEqual([...colors.slice(0,3)],[1,0,0]);
  assert.equal(operation.tracks[0].tail,undefined);
});
test('dye plans keep the brush and colors through undo and saved-plan recovery',()=>{
  const p=plan([{...createOperation('dye'),selection:{root_brush:[]}}]),history=new PlanHistory(p),changed=structuredClone(p);changed.operations[0].color='#e477a9';history.commit(changed);
  assert.equal(history.undo().operations[0].color,'#a78bfa');assert.equal(history.redo().operations[0].color,'#e477a9');
  const memory=new Map(),store={getItem:k=>memory.get(k)??null,setItem:(k,v)=>memory.set(k,v),removeItem:k=>memory.delete(k)};
  const storage=new DIYStorage(store,['tiny']);storage.writeDraft(changed);assert.deepEqual(storage.readDraft('tiny'),changed);
  const saved=storage.saveNamed('局部挑染',changed);assert.deepEqual(storage.readNamed(saved.id),changed);
});
test('later cuts retain dyed colors on both retained hair and falling tails',()=>{
  const {d,a}=fixture();a.cut=new Float32Array([0,0,.1,0,0,.05, .02,0,.1,.02,0,0]);
  d.stages.push({current:'cut',rest:'cut',offsets:'off',colors:'after'});
  const process=buildProcess(d,a,plan([{id:'dye',type:'dye',color:'#0000ff'},{id:'cut',type:'cut_length',length_mm:50}]));
  const op=process.operations[1],p=new Float32Array(op.vertexCount*3),c=new Float32Array(p.length),tails=new Float32Array(600),tailColors=new Float32Array(600);
  const result=sampleOperation(op,op.intro+op.interval*.75,p,tails,c,tailColors);
  assert.ok(result.tailCount>0);assert.deepEqual([...c.slice(0,3)],[0,0,1]);
  for(let i=0;i<result.tailCount;i++)assert.deepEqual([...tailColors.slice(i*3,i*3+3)],[0,0,1]);
});
