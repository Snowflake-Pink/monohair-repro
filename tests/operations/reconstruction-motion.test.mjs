import test from 'node:test';
import assert from 'node:assert/strict';
import * as motion from '../../hair_ops/web/reconstruction-motion-core.mjs';

test('motion elapsed time is identical on 30 and 60 Hz displays',()=>{
 const run=fps=>{let clock={time:0,last:0};for(let i=1;i<=fps;i++)clock=motion.advanceClock(clock,i*1000/fps,{});return clock.time;};
 assert.ok(Math.abs(run(30)-1)<1e-8);assert.ok(Math.abs(run(30)-run(60))<1e-8);
});
test('pause, hidden and inactive states freeze elapsed time without resume catch-up',()=>{
 for(const options of [{paused:true},{hidden:true},{active:false},{reduced:true}]){
  let clock=motion.advanceClock({time:2,last:1000},12000,options);
  assert.equal(clock.time,2);clock=motion.advanceClock(clock,12016,{});assert.ok(Math.abs(clock.time-2.016)<1e-8);
 }
});
test('missing phase progress and counts stay unknown rather than becoming synthetic metrics',()=>{
 const state=motion.presentationState({stage:'reconstruct',status:'running',progress:null,counts:{selected:178}});
 assert.equal(state.progress,null);assert.equal(state.metrics.registered,null);assert.equal(state.metrics.selected,178);
 assert.equal(motion.presentationState({stage:'mask',progress:NaN}).progress,null);
});
const job={id:'a',status:'completed',stage:'completed',progress:1,counts:{extracted:99,registered:88},
 artifacts:{f0:{kind:'frame'},f1:{kind:'frame'},scan:{kind:'scan'},head:{kind:'head'},'review-r000':{kind:'review'}},
 events:[{sequence:1,at:1,stage:'extract',artifact:'f0',kind:'frame',video_index:0,time_seconds:0},
 {sequence:2,at:2,stage:'extract',artifact:'f1',kind:'frame',video_index:1,time_seconds:1},
 {sequence:3,at:3,stage:'reconstruct',progress:.8,counts:{registered:8}},
 {sequence:4,at:4,stage:'export',artifact:'scan',kind:'scan'},
 {sequence:5,at:5,stage:'scalp',artifact:'head',kind:'head'},
 {sequence:6,at:6,stage:'completed',progress:1}]};
test('real-history replay never exposes future meshes or final counts',()=>{
 const track=motion.buildReplay(job),start=motion.replaySnapshot(job,track,0);
 assert.equal(start.replay,true);assert.equal(start.finished_at,1);assert.equal(start.status,'running');assert.equal(start.artifacts.head,undefined);assert.equal(start.counts.registered,undefined);
 const reconstruct=track.chapters.find(c=>c.stage==='reconstruct');
 const mid=motion.replaySnapshot(job,track,reconstruct.start+.01);
 assert.equal(mid.progress,.8);assert.equal(mid.counts.registered,8);assert.equal(mid.artifacts.scan,undefined);
 const exporting=track.chapters.find(c=>c.stage==='export');
 const scan=motion.replaySnapshot(job,track,exporting.start+.01);
 assert.equal(scan.progress,null);assert.equal(scan.artifacts.scan.kind,'scan');assert.equal(scan.artifacts.head,undefined);
 const end=motion.replaySnapshot(job,track,track.duration);
 assert.equal(end.status,'completed');assert.equal(end.artifacts.head.kind,'head');assert.equal(end.artifacts['review-r000'],undefined);
 assert.equal(job.counts.registered,88);assert.equal(job.events.length,6);
});
test('replay seek backwards restores only earlier evidence and preserves source events',()=>{
 const track=motion.buildReplay(job);motion.replaySnapshot(job,track,track.duration);
 const earlier=motion.replaySnapshot(job,track,0);assert.equal(earlier.events.length,1);assert.deepEqual(Object.keys(earlier.artifacts),['f0']);
 assert.ok(track.duration>0&&track.duration<=90);assert.equal(track.chapters[0].stage,'extract');
});
test('spatial observations sample all three source videos with bounded unique textures',()=>{
 const events=Array.from({length:300},(_,i)=>({kind:'frame',artifact:'f'+i,sequence:i,video_index:Math.floor(i/100),time_seconds:i%100}));
 const sample=motion.sampleObservations(events,36);assert.equal(sample.length,36);assert.equal(new Set(sample.map(e=>e.artifact)).size,36);
 assert.deepEqual([...new Set(sample.map(e=>e.video_index))],[0,1,2]);
 assert.ok(sample.some(e=>e.artifact==='f99'));assert.ok(sample.some(e=>e.artifact==='f299'));
 assert.deepEqual(motion.sampleObservations([],36),[]);
});

test('observation cards occupy a sphere and face radially in different directions',()=>{
 assert.equal(typeof motion.sphericalObservation,'function');
 const poses=[];
 for(let video=0;video<3;video++)for(let index=0;index<12;index++){
  const pose=motion.sphericalObservation(video,index),delta=pose.position.map((p,i)=>p-pose.center[i]);
  assert.ok(Math.abs(Math.hypot(...delta)-pose.radius)<1e-10);
  assert.ok(Math.abs(Math.hypot(...pose.normal)-1)<1e-10);
  assert.ok(delta.reduce((sum,p,i)=>sum+p*pose.normal[i],0)>pose.radius-.000001);
  poses.push(pose);
 }
 assert.ok(poses[12].position[1]>poses[0].position[1]);
 assert.ok(poses[24].position[1]<poses[0].position[1]);
 assert.ok(poses[0].normal.reduce((sum,p,i)=>sum+p*poses[6].normal[i],0)<-.99);
 assert.equal(new Set(poses.map(p=>p.position.map(n=>n.toFixed(5)).join(','))).size,36);
});
