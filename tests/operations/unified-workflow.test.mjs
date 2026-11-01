import test from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../../hair_ops/web/vendor/three.module.js';
import {DIYWorkbench} from '../../hair_ops/web/diy-workbench.js';
import {DIYStorage} from '../../hair_ops/web/diy-storage.mjs';
import {ProcessPlayer} from '../../hair_ops/web/process-viewer.js';
import {buildProcess,sampleOperation,operationAt} from '../../hair_ops/web/process-core.mjs';

function fixture(){
  const selection={strand_ids:[10]},cut={id:'cut',type:'cut_length',length_mm:150,selection},perm={id:'perm',type:'perm',rod_diameter_mm:24,time_s:900,selection};
  const dye={id:'dye',type:'dye',color:'#0000ff',strength:1,selection};
  const plan={schema_version:'1.0',asset_id:'tiny',units:'mm',coordinate_system:'blender_z_up_centered_v1',operations:[cut,perm,dye]};
  const arrays={p0:new Float32Array([0,0,.3,0,0,.1, .04,0,.3,.04,0,.1]),p1:new Float32Array([0,0,.3,0,0,.15, .04,0,.3,.04,0,.1]),
    p2:new Float32Array([0,0,.3,.06,0,.1625227, .04,0,.3,.04,0,.1]),off:new Uint32Array([0,2,4]),strand_ids:new Uint32Array([10,20]),
    base:new Float32Array([.3,.2,.1,.3,.2,.1]),dyed:new Float32Array([0,0,1,.3,.2,.1])};
  const descriptor={displayed_strands:2,total_strands:2,stages:[
    {current:'p0',rest:'p0',offsets:'off',colors:'base'}, {current:'p1',rest:'p1',offsets:'off',colors:'base'},
    {current:'p1',rest:'p2',offsets:'off',colors:'base'}, {current:'p1',rest:'p2',offsets:'off',colors:'dyed'}]};
  return {plan,arrays,descriptor};
}
test('appending dye keeps all earlier cut/perm operations and copies the active selection',async()=>{
  const {plan}=fixture(),before=structuredClone(plan);before.operations.pop();let edited=before,selected;
  const adapter={get plan(){return edited;},guard(){},draftSnapshot(){return {operation:edited.operations[1]};},commit(next,id){edited=next;selected=id;},async requestEditView(){}};
  await DIYWorkbench.prototype.appendStep.call(adapter,'dye');
  assert.deepEqual(edited.operations.map(op=>op.type),['cut_length','perm','dye']);
  assert.deepEqual(edited.operations.slice(0,2),before.operations);assert.deepEqual(edited.operations[2].selection,before.operations[1].selection);
  assert.notEqual(edited.operations[2].selection,before.operations[1].selection);assert.equal(selected,edited.operations[2].id);assert.equal(before.operations.length,2);
});
test('one saved plan restores one ordered timeline and all three visible tools',()=>{
  const {plan,arrays,descriptor}=fixture(),memory=new Map();
  const storage=new DIYStorage({getItem:k=>memory.get(k)??null,setItem:(k,v)=>memory.set(k,v)},['tiny']);
  const saved=storage.saveNamed('剪烫染整套流程',plan),restored=storage.readNamed(saved.id);
  const player=new ProcessPlayer(new THREE.Scene());const process=player.setData(descriptor,arrays,restored);player.setEnabled(true);
  assert.deepEqual(process.operations.map(op=>op.type),['cut_length','perm','dye']);
  for(const [i,tool] of ['scissors','iron','brush'].entries()){
    const op=process.operations[i];player.seek(op.start+op.intro+op.interval*.45);
    assert.equal(player.operation.index,i);assert.equal(player[tool].visible,true);
    for(const other of ['scissors','iron','brush'].filter(name=>name!==tool))assert.equal(player[other].visible,false);
    assert.ok(player.focusPoint);assert.ok(player[tool].position.toArray().every(Number.isFinite));
    if(i>0)assert.equal(op.start,process.operations[i-1].start+process.operations[i-1].duration);
  }
  player.seek(process.duration);assert.equal(player.brush.visible,false);player.play();assert.equal(player.time,0);player.tick(.01);assert.equal(player.operation.index,0);assert.equal(player.scissors.visible,true);
  assert.equal(operationAt(process,process.duration).complete,true);
});
test('dye follows the previous perm, brushes root to tip, and scrubs without losing geometry or colors',()=>{
  const {plan,arrays,descriptor}=fixture(),process=buildProcess(descriptor,arrays,plan),dye=process.operations[2],track=dye.tracks[0];
  const positions=new Float32Array(dye.vertexCount*3),colors=new Float32Array(positions.length),tails=new Float32Array(600);
  sampleOperation(dye,dye.intro+dye.interval*.45,positions,tails,colors);
  assert.deepEqual([...colors.slice(0,3)],[0,0,1]);
  assert.deepEqual([...colors.slice((track.n-1)*3,track.n*3)],[...arrays.base.slice(0,3)]);
  sampleOperation(dye,dye.duration,positions,tails,colors);assert.deepEqual([...positions.slice(0,track.n*3)],[...track.after]);
  for(let j=0;j<track.n;j++)assert.deepEqual([...colors.slice(j*3,j*3+3)],[0,0,1]);
  sampleOperation(dye,0,positions,tails,colors);assert.deepEqual([...colors.slice(0,3)],[...arrays.base.slice(0,3)]);
  assert.deepEqual([...positions.slice(0,track.n*3)],[...track.before]);
});
