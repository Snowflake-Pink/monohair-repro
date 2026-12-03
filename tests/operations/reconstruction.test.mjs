import test from 'node:test';
import assert from 'node:assert/strict';
import * as core from '../../hair_ops/web/reconstruction-core.mjs';
const {mergeEvents,stageState,completedAsset,parseHeadGLB}=core;

test('events are deduplicated and retained in server sequence order',()=>{
 const before=[{sequence:2,message:'two'}];
 assert.deepEqual(mergeEvents(before,[{sequence:3},{sequence:2,message:'duplicate'}]),[{sequence:2,message:'two'},{sequence:3}]);
 assert.equal(before.length,1);
});
const confirmed={status:'confirmed',selected_revision_id:'r001',confirmed_revision_id:'r001',asset_id:'head_a'};
test('only explicitly confirmed selected revisions with installed assets can activate editor',()=>{
 const job={status:'completed',asset_id:'head_a',review:confirmed};
 assert.equal(completedAsset({...job,status:'running'},['head_a']),null);
 assert.equal(completedAsset({...job,review:undefined},['head_a']),null);
 assert.equal(completedAsset({...job,review:{...confirmed,status:'unconfirmed'}},['head_a']),null);
 assert.equal(completedAsset({...job,review:{...confirmed,selected_revision_id:'r002'}},['head_a']),null);
 assert.equal(completedAsset({...job,review:{...confirmed,asset_id:'other'}},['head_a']),null);
 assert.equal(completedAsset(job,[]),null);
 assert.equal(completedAsset(job,['head_a']),'head_a');
});
const review={status:'unconfirmed',selected_revision_id:'r001',revisions:[{id:'r000',passed:true},{id:'r001',parent_id:'r000',passed:true},{id:'bad',passed:false}],adjustment:null};
test('review selection preserves immutable versions and comparison never selects the original',()=>{
 const state=core.reviewState(null,{type:'load',review});
 const comparison=core.reviewState(state,{type:'compare',original:true});
 assert.equal(comparison.review.selected_revision_id,'r001');
 assert.equal(comparison.original,true);
 const selected=core.reviewState(comparison,{type:'select',revision_id:'r000'});
 assert.equal(selected.review.selected_revision_id,'r000');
 assert.equal(selected.original,false);
 assert.deepEqual(review.revisions,selected.review.revisions);
 assert.equal(review.selected_revision_id,'r001');
 assert.throws(()=>core.reviewState(state,{type:'select',revision_id:'bad'}),/版本/);
 assert.throws(()=>core.reviewState(state,{type:'select',revision_id:'foreign'}),/版本/);
});
test('only passed selected revisions without active adjustments can be accepted',()=>{
 assert.equal(core.reviewCanAccept(review),true);
 for(const status of ['queued','running','cancelling'])assert.equal(core.reviewCanAccept({...review,adjustment:{status}}),false);
 assert.equal(core.reviewCanAccept({...review,selected_revision_id:'bad'}),false);
 assert.equal(core.reviewCanAccept({...review,selected_revision_id:null}),false);
});
test('unknown engine progress remains indeterminate instead of fake completion',()=>{
 assert.equal(stageState({stage:'scalp',progress:null}).percent,null);
 assert.equal(stageState({stage:'reconstruct',progress:.34}).percent,34);
 assert.equal(stageState({stage:'reconstruct',progress:NaN}).percent,null);
});
test('malformed binary heads are refused before creating GPU objects',()=>{
 assert.throws(()=>parseHeadGLB(new ArrayBuffer(12)),/GLB/);
});
test('review pose is detached and preserves native direction when mapped to the editor',()=>{
 const pose={position:[2,3,5],target:[1,1,2]},copy=core.reviewPose(pose);
 assert.deepEqual(copy,pose);copy.position[0]=100;assert.equal(pose.position[0],2);
 const direction=core.reviewEditorDirection(pose),length=Math.hypot(1,2,3);
 assert.deepEqual(direction,[1/length,-3/length,2/length]);
 for(const invalid of [null,{position:[0,0,0],target:[0,0,0]},{position:[NaN,1,2],target:[0,0,0]},{position:[1,2],target:[0,0,0]}]){
  assert.equal(core.reviewPose(invalid),null);assert.equal(core.reviewEditorDirection(invalid),null);
 }
});
test('trial hairstyle becomes bounded finite line segments only for the requested revision',()=>{
 const hair={revision_id:'r001',kind:'fitted_sample',curves:[[[0,0,0],[1,2,3],[4,5,6]]],sampled_strands:1,total_strands:100};
 assert.deepEqual([...core.reviewHairSegments(hair,'r001')],[0,0,0,1,2,3,1,2,3,4,5,6]);
 assert.throws(()=>core.reviewHairSegments(hair,'r000'),/试戴/);
 assert.throws(()=>core.reviewHairSegments({...hair,curves:[[[0,0,0],[NaN,0,0]]]},'r001'),/试戴/);
 assert.throws(()=>core.reviewHairSegments({...hair,curves:[Array.from({length:33},()=>[0,0,0])]},'r001'),/试戴/);
 assert.throws(()=>core.reviewHairSegments({...hair,curves:Array.from({length:1201},()=>[[0,0,0],[1,1,1]])},'r001'),/试戴/);
 assert.throws(()=>core.reviewHairSegments({...hair,kind:'observed'},'r001'),/试戴/);
});
