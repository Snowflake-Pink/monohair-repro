import test from 'node:test';
import assert from 'node:assert/strict';
import {arc,resample,rodGeometry,buildProcess,operationAt,sampleOperation,phaseAt} from '../../hair_ops/web/process-core.mjs';

const curve=(x,length,n=41)=>new Float32Array(Array.from({length:n},(_,i)=>[x,0,.4-length*i/(n-1)]).flat());
function fixture(operations=[{id:'cut',type:'cut_length',length_mm:180},{id:'perm',type:'perm',rod_diameter_mm:24,time_s:900,zone:{from_tip_mm:70}}]) {
  const original=[curve(0,.4),curve(.08,.35)],cut=[curve(0,.18,19),original[1]],perm=[cut[0].slice(),cut[1]];
  for(let j=9;j<19;j++)perm[0][j*3]=Math.sin((j-9)/9*Math.PI)*.025;
  const arrays={strand_ids:new Uint32Array([7,31]),root_normals:new Float32Array([1,0,0,1,0,0])};
  const stages=[original,cut,perm].slice(0,operations.length+1).map((curves,i)=>{
    arrays['p'+i]=new Float32Array(curves.flatMap(q=>Array.from(q)));
    arrays['o'+i]=new Uint32Array([0,curves[0].length/3,curves.reduce((s,q)=>s+q.length/3,0)]);
    return {current:'p'+i,rest:'p'+i,offsets:'o'+i};
  });
  return {descriptor:{stages,total_strands:100},arrays,plan:{operations}};
}
function equalWithin(a,b,tolerance=1e-7){assert.equal(a.length,b.length);for(let j=0;j<a.length;j++)assert.ok(Math.abs(a[j]-b[j])<=tolerance,`coordinate ${j}`);}

test('arclength resampling preserves both endpoints, including duplicate points',()=>{
  const points=new Float32Array([0,0,0,0,0,0,0,0,.2]);const sampled=resample(points,20);
  equalWithin(sampled.subarray(0,3),[0,0,0]);equalWithin(sampled.subarray(-3),[0,0,.2]);
  assert.ok(Math.abs(arc(sampled).at(-1)-.2)<1e-7);
});

test('cut animation uses changed original IDs, keeps other strands unchanged and reaches exact sampled result',()=>{
  const f=fixture(),process=buildProcess(f.descriptor,f.arrays,f.plan),op=process.operations[0],positions=new Float32Array(op.vertexCount*3),tails=new Float32Array(10000);
  assert.deepEqual(op.tracks.filter(t=>t.changed).map(t=>t.id),[7]);
  sampleOperation(op,0,positions,tails);equalWithin(positions.subarray(0,op.tracks[0].before.length),op.tracks[0].before);
  sampleOperation(op,op.duration,positions,tails);
  for(const t of op.tracks)equalWithin(positions.subarray(t.offset*3,(t.offset+t.n)*3),t.after);
  const untouched=op.tracks[1];equalWithin(untouched.before,untouched.after);
});

test('cut happens at blade closure and the detached tail falls deterministically when scrubbing',()=>{
  const f=fixture(),process=buildProcess(f.descriptor,f.arrays,f.plan),op=process.operations[0],p=new Float32Array(op.vertexCount*3),tails=new Float32Array(10000);
  const event=op.intro+.5*op.interval;
  assert.equal(sampleOperation(op,event-.001,p,tails).tailCount,0);
  assert.ok(sampleOperation(op,event+.03,p,tails).tailCount>0);const first=tails.slice();
  sampleOperation(op,op.duration,p,tails);sampleOperation(op,event+.03,p,tails);equalWithin(tails,first);
  assert.ok(tails[2]<op.tracks[0].cutPoint[2]);
});

test('hiding a strand also hides its detached tail without changing animation geometry',()=>{
  const f=fixture(),op=buildProcess(f.descriptor,f.arrays,f.plan).operations[0];
  const positions=new Float32Array(op.vertexCount*3),tails=new Float32Array(10000);
  const time=op.intro+.5*op.interval+.03;
  assert.ok(sampleOperation(op,time,positions,tails).tailCount>0);
  const expected=positions.slice();
  assert.equal(sampleOperation(op,time,positions,tails,null,null,track=>track.id!==7).tailCount,0);
  equalWithin(positions,expected);
});

test('perming returns the computed rest result after release and never edits an unselected strand',()=>{
  const f=fixture(),process=buildProcess(f.descriptor,f.arrays,f.plan),op=process.operations[1],p=new Float32Array(op.vertexCount*3);
  assert.deepEqual(op.tracks.filter(t=>t.changed).map(t=>t.id),[7]);
  for(const fraction of [0,.25,.5,.75,1]) {
    sampleOperation(op,op.duration*fraction,p,null);
    const t=op.tracks[1];equalWithin(p.subarray(t.offset*3,(t.offset+t.n)*3),t.before);
  }
  sampleOperation(op,op.duration,p,null);for(const t of op.tracks)equalWithin(p.subarray(t.offset*3,(t.offset+t.n)*3),t.after);
});

test('wound guide really lies on the requested cylindrical rod, for both helix handednesses',()=>{
  for(const handedness of [1,-1]) {
    const input=curve(0,.2,201),rod=rodGeometry(input,{rod_diameter_mm:24,wrap:'spiral',pitch_mm:8,handedness,root_protect_mm:0,zone:{from_tip_mm:200}},[1,0,0]);
    for(let j=0;j<201;j++) {
      const delta=[0,1,2].map(k=>rod.wrapped[j*3+k]-rod.center[k]),along=delta.reduce((s,x,k)=>s+x*rod.axis[k],0);
      const distance=Math.hypot(...delta.map((x,k)=>x-along*rod.axis[k]));assert.ok(Math.abs(distance-.012)<1e-7);
    }
    equalWithin(rod.wrapped.subarray(0,3),input.subarray(0,3));
  }
});

test('timeline has ordered operations and real wrap, setting and release phases',()=>{
  const f=fixture(),process=buildProcess(f.descriptor,f.arrays,f.plan),[cut,perm]=process.operations;
  assert.equal(perm.start,cut.duration);assert.equal(operationAt(process,perm.start).operation.id,'perm');
  assert.match(phaseAt(perm,perm.intro+.3*perm.interval).label,/缠绕/);
  assert.match(phaseAt(perm,perm.intro+.55*perm.interval).label,/定型/);
  assert.match(phaseAt(perm,perm.intro+.8*perm.interval).label,/拆杠/);
  assert.ok(operationAt(process,process.duration).complete);
});

test('zero-change operations do not pretend that a tool has cut or permed hair',()=>{
  const f=fixture([{id:'none',type:'cut_length',length_mm:800}]);f.descriptor.stages[1]=f.descriptor.stages[0];
  const process=buildProcess(f.descriptor,f.arrays,f.plan),op=process.operations[0];
  assert.equal(op.groups.length,0);assert.match(phaseAt(op,1).label,/没有发束/);
});
