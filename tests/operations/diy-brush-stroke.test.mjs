import test from 'node:test';
import assert from 'node:assert/strict';
import {appendBrushCenters,strokeSamples} from '../../hair_ops/web/diy-brush-stroke.mjs';
const stamp=(mode,radius=6)=>({center_mm:[0,0,0],radius_mm:radius,mode});
test('covered same-action stamps are skipped but add after erasing is retained',()=>{
  assert.deepEqual(appendBrushCenters([stamp('add')],[[0,0,0]],6,'add'),[stamp('add')]);
  assert.equal(appendBrushCenters([stamp('add')],[[2,0,0]],6,'add').length,1);
  const original=[stamp('add'),stamp('subtract')];
  assert.equal(appendBrushCenters(original,[[0,0,0]],6,'add').length,3);
  assert.equal(original.length,2);
});
test('small sphere fully inside last same-sign sphere is redundant, overlap is not',()=>{
  assert.equal(appendBrushCenters([stamp('add',10)],[[1,0,0]],6,'add').length,1);
  assert.equal(appendBrushCenters([stamp('add',10)],[[6,0,0]],6,'add').length,2);
});
test('exceeding a stroke capacity leaves the original selection unchanged',()=>{
  const original=[stamp('add')];
  assert.throws(()=>appendBrushCenters(original,[[20,0,0],[40,0,0]],6,'add',{limit:2}),/本笔未保存/);
  assert.deepEqual(original,[stamp('add')]);
});
test('fast pointer paths are interpolated with no brush-sized gaps and exact endpoint',()=>{
  const samples=strokeSamples({x:0,y:0},{x:100,y:20},20);
  assert.deepEqual(samples.at(-1),{x:100,y:20});
  for(let i=1;i<samples.length;i++)assert.ok(Math.hypot(samples[i].x-samples[i-1].x,samples[i].y-samples[i-1].y)<=14+1e-9);
});
