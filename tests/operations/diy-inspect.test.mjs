import test from 'node:test';
import assert from 'node:assert/strict';
import {selectedSamples,referencePlane,curveLengths,pointAtLength,zoneInterval,rootBrushContains,closestScreenSegment} from '../../hair_ops/web/diy-inspect.mjs';
const d={stages:[{current:'p',offsets:'o'}],region_center_m:[0,0,0]};
const a={p:new Float32Array([1,0,.1,1,0,.2,0,1,.2,0,1,.3,-1,0,.3,-1,0,.4,0,-1,.4,0,-1,.5]),o:new Uint32Array([0,2,4,6,8]),strand_ids:new Uint32Array([10,20,30,40]),regions:new Int8Array([0,1,2,3])};
test('sample selection uses original IDs and intersects root-based region filters',()=>{
  assert.deepEqual(selectedSamples(d,a,{regions:['left','back'],strand_ids:[10,20]}),[1]);
  assert.deepEqual(selectedSamples(d,a,{regions:['all'],strand_ids:[999]}),[]);
});
test('root height is in millimetres and azimuth has wrapped half-open intervals',()=>{
  assert.deepEqual(selectedSamples(d,a,{root_height_mm:[150,350]}),[1,2]);
  assert.deepEqual(selectedSamples(d,a,{azimuth_deg:[270,90]}),[0,3]);
  assert.deepEqual(selectedSamples(d,a,{azimuth_deg:[0,360]}),[0,1,2,3]);
  assert.deepEqual(selectedSamples(d,a,{azimuth_deg:[90,90]}),[]);
});
test('plane uses the operators nose-relative slope and custom working coordinates',()=>{
  const p=referencePlane({type:'cut_plane',height_below_nose_mm:100,slope:.2},.4);
  assert.ok(Math.abs(p.point[2]-.3)<1e-12);
  assert.ok(Math.abs(p.normal.reduce((s,n,i)=>s+n*([0,1,.5][i]-p.point[i]),0))<1e-12);
  assert.deepEqual(referencePlane({type:'cut_lifted',guide:{type:'plane',point_mm:[210,0,0],normal:[2,0,0]}},0),{point:[.21,0,0],normal:[1,0,0]});
});
test('incomplete metadata never invents a nose-relative reference plane',()=>{
  assert.equal(referencePlane({type:'cut_plane',height_below_nose_mm:80},undefined),null);
  assert.throws(()=>selectedSamples({...d,region_center_m:undefined},a,{azimuth_deg:[0,90]}),/分区中心/);
});
test('length markers follow polyline arclength and tolerate repeated points',()=>{
  const points=new Float32Array([0,0,0,0,0,0,.03,0,0,.03,.04,0]),s=curveLengths(points,0,4);
  const p=pointAtLength(points,0,s,.05);
  assert.ok(Math.abs(p[0]-.03)<1e-7&&Math.abs(p[1]-.02)<1e-7);
  assert.deepEqual(pointAtLength(points,0,s,0),[0,0,0]);
});
test('perm zones support tip, fractional and absolute arc ranges with endpoint clamping',()=>{
  assert.deepEqual(zoneInterval({from_tip_mm:60},.1),[.04000000000000001,.1]);
  assert.deepEqual(zoneInterval({start_fraction:.2,end_fraction:.8},.1),[.020000000000000004,.08000000000000002]);
  assert.deepEqual(zoneInterval({start_mm:20,end_mm:500},.1),[.02,.1]);
});
test('root painting starts empty, uses millimetres and applies ordered add/subtract stamps',()=>{
  const add={center_mm:[0,0,0],radius_mm:10,mode:'add'},subtract={center_mm:[0,0,0],radius_mm:5,mode:'subtract'};
  assert.equal(rootBrushContains([0,0,0],[]),false);
  assert.equal(rootBrushContains([0,0,0],[subtract]),false);
  assert.equal(rootBrushContains([.01,0,0],[add]),true);
  assert.equal(rootBrushContains([.0101,0,0],[add]),false);
  assert.equal(rootBrushContains([0,0,0],[add,subtract]),false);
  assert.equal(rootBrushContains([.008,0,0],[add,subtract]),true);
  assert.equal(rootBrushContains([0,0,0],[add,subtract,add]),true);
});
test('root painting remains intersected with region, original IDs and height filters',()=>{
  const brush=[{center_mm:[1000,0,100],radius_mm:10,mode:'add'}];
  assert.deepEqual(selectedSamples(d,a,{root_brush:brush}),[0]);
  assert.deepEqual(selectedSamples(d,a,{root_brush:brush,regions:['back']}),[]);
  assert.deepEqual(selectedSamples(d,a,{root_brush:brush,strand_ids:[20]}),[]);
  assert.deepEqual(selectedSamples(d,a,{root_brush:brush,root_height_mm:[200,300]}),[]);
  assert.deepEqual(selectedSamples(d,a,{root_brush:[]}),[]);
  assert.deepEqual(selectedSamples(d,a,{}),[0,1,2,3]);
});
test('brush hit checks line segments rather than only discrete vertices',()=>{
  assert.deepEqual(closestScreenSegment(5,1,0,0,10,0),{t:.5,distance2:1,x:5,y:0});
  assert.deepEqual(closestScreenSegment(-2,0,0,0,10,0),{t:0,distance2:4,x:0,y:0});
  assert.deepEqual(closestScreenSegment(4,5,1,1,1,1),{t:0,distance2:25,x:1,y:1});
});
test('3D brush hits a curve between its vertices, ignores the old paint mask and respects other filters',async()=>{
  const THREE=await import('../../hair_ops/web/vendor/three.module.js');
  const {DIYInspector}=await import('../../hair_ops/web/diy-inspector.js');
  const scene=new THREE.Scene(),inspector=new DIYInspector(scene);
  const descriptor={stages:[{current:'p',offsets:'o'}],region_center_m:[0,0,0]};
  const arrays={p:new Float32Array([-.3,0,0,.3,0,0]),o:new Uint32Array([0,2]),strand_ids:new Uint32Array([17]),regions:new Int8Array([0]),
    bust_v:new Float32Array([-1,-1,-1,1,-1,-1,0,1,-1]),bust_f:new Uint32Array([0,1,2])};
  inspector.setSource(descriptor,arrays);scene.updateMatrixWorld(true);
  const camera=new THREE.PerspectiveCamera(60,1,.1,10);camera.position.set(0,0,3);camera.lookAt(0,0,0);
  const brush={x:100,y:100,radius:5,width:200,height:200};
  const centers=inspector.pickBrush(brush,camera,{root_brush:[]});
  assert.equal(centers.length,1);assert.ok(Math.abs(centers[0][0]+300)<.001);
  assert.deepEqual(inspector.pickBrush(brush,camera,{regions:['back']}),[]);
  assert.deepEqual(inspector.pickBrush(brush,camera,{strand_ids:[18]}),[]);
  assert.deepEqual(inspector.pickBrush({...brush,y:160},camera),[]);
  // Looking from the opposite side puts the head triangle in front of this hair.
  camera.position.set(0,0,-3);camera.lookAt(0,0,0);
  assert.deepEqual(inspector.pickBrush(brush,camera),[]);
  inspector.setEnabled(false);camera.position.set(0,0,3);camera.lookAt(0,0,0);
  assert.deepEqual(inspector.pickBrush(brush,camera),[]);
});
