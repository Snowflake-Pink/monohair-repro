import test from 'node:test';
import assert from 'node:assert/strict';
import {headGeometry,hairSourceNotice} from '../../hair_ops/web/head-surface.js';

test('photo UV seams split display vertices but preserve shared smooth normals and winding',()=>{
  const a={bust_v:new Float32Array([0,0,0,1,0,0,0,1,0,0,0,1]),
    bust_f:new Uint32Array([0,1,2,0,3,1]),
    bust_uv:new Float32Array([0,0,1,0,1,1,.4,.6,1,1,1,0]),bust_texture_png:new Uint8Array([1])};
  const g=headGeometry(a);
  assert.equal(g.index,null);assert.equal(g.attributes.position.count,6);
  assert.deepEqual([...g.attributes.uv.array],[...a.bust_uv]);
  assert.deepEqual([...g.attributes.position.array.slice(0,3)],[...g.attributes.position.array.slice(9,12)]);
  assert.deepEqual([...g.attributes.normal.array.slice(0,3)],[...g.attributes.normal.array.slice(9,12)]);
  assert.deepEqual([...a.bust_f],[0,1,2,0,3,1]);g.dispose();
});

test('legacy assets remain indexed and have no photo UVs',()=>{
  const g=headGeometry({bust_v:new Float32Array([0,0,0,1,0,0,0,1,0]),bust_f:new Uint32Array([0,1,2])});
  assert.equal(g.index.count,3);assert.equal(g.attributes.uv,undefined);g.dispose();
  assert.equal(hairSourceNotice({}),'');
  assert.match(hairSourceNotice({input_hair_kind:'procedural_test'}),/非本人头发重建/);
});
