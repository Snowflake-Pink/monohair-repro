import test from 'node:test';
import assert from 'node:assert/strict';
import {fiberAttributes} from '../../hair_ops/web/strand-render-core.mjs';
test('fiber lighting follows each original strand and never joins neighbouring curves',()=>{
  const points=new Float32Array([0,0,0,0,0,1,0,0,2, 9,0,0,10,0,0]);
  const offsets=new Uint32Array([0,3,5]),ids=new Uint32Array([173000,12]);
  const a=fiberAttributes(points,offsets,ids);
  assert.equal(a.length,20);
  for(let i=0;i<3;i++){assert.deepEqual([...a.slice(i*4,i*4+3)],[0,0,1]);assert.equal(a[i*4+3],a[3]);}
  for(let i=3;i<5;i++)assert.deepEqual([...a.slice(i*4,i*4+3)],[1,0,0]);
  assert.notEqual(a[3],a[15]);assert.ok(a.every(Number.isFinite));
  assert.deepEqual(a,fiberAttributes(points,offsets,ids));
  const isolated=fiberAttributes(points.slice(9),new Uint32Array([0,2]),ids.slice(1));
  assert.equal(isolated[3],a[15]);
});
test('duplicate points produce finite lighting directions',()=>{
  const a=fiberAttributes(new Float32Array(6),new Uint32Array([0,2]),new Uint32Array([0]));
  assert.ok(a.every(Number.isFinite));assert.deepEqual([...a.slice(0,3)],[0,0,1]);
});
