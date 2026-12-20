import test from 'node:test';
import assert from 'node:assert/strict';
import * as d from '../../hair_ops/web/demo-core.mjs';
test('fingerprint recursively sorts objects but preserves array order',()=>{
 assert.equal(d.planFingerprint({b:2,a:[{z:1,b:0}]}),d.planFingerprint({a:[{b:0,z:1}],b:2}));
 assert.notEqual(d.planFingerprint([1,2]),d.planFingerprint([2,1]));assert.equal(d.planFingerprint(null),'null');
});
test('plan and track navigation models preserve identities and confirmations',()=>{
 assert.deepEqual(d.demoStepsForPlan({operations:[{id:'a',type:'perm'}]},['a']),[{index:0,id:'a',type:'perm',label:'卷杠烫发',confirmed:true}]);
 assert.equal(d.demoStepsForPlan({operations:[{id:'b',type:'dye'}]})[0].confirmed,false);
 assert.deepEqual(d.demoStepsForPlan({operations:[]}),[]);
 assert.deepEqual(d.demoStepsForTrack([{kind:'intro',title:'总览',start:0}]),[{index:0,kind:'intro',label:'总览',start:0}]);assert.deepEqual(d.demoStepsForTrack([]),[]);
});
test('stepAfter includes result and respects both boundaries and zero operations',()=>{
 for(const [current,count,delta,result] of [[0,3,-1,null],[0,3,1,1],[2,3,1,'result'],['result',3,-1,2],['result',3,1,null],['result',0,-1,null],['result',0,1,null],['result',0,0,'result']])assert.equal(d.stepAfter(current,count,delta),result);
});
test('time lookup includes tolerance, before first and after last',()=>{
 for(const [t,i] of [[-2,0],[0,0],[1.9995,1],[2,1],[3,1],[9,2]])assert.equal(d.stepAtTime([0,2,5],t),i);
 assert.equal(d.stepAtTime([],3),0);
});
test('keyboard map filters editable controls and modifiers',()=>{
 for(const [key,action] of [['ArrowRight','next'],['PageDown','next'],['ArrowLeft','prev'],['PageUp','prev'],['Home','first'],['End','last'],[' ','toggle']])assert.deepEqual(d.keyAction({key}),{action});
 for(const key of ['1','9'])assert.deepEqual(d.keyAction({key}),{action:'jump',index:Number(key)-1});
 for(const key of ['0','Escape','x'])assert.equal(d.keyAction({key}),null);
 for(const field of ['altKey','ctrlKey','metaKey','targetEditable'])assert.equal(d.keyAction({key:'ArrowRight',[field]:true}),null);
 for(const targetTag of ['INPUT','TEXTAREA','SELECT'])assert.equal(d.keyAction({key:' ',targetTag}),null);
});
test('track to plan mapping only accepts an equal count and valid integer',()=>{
 assert.equal(d.mapTrackStepToPlan(3,3,2),2);
 for(const args of [[4,3,2],[3,3,-1],[3,3,3],[0,0,0],[3,3,1.5],[3,3,undefined]])assert.equal(d.mapTrackStepToPlan(...args),0);
});
test('launcher checks geometry availability and editor/restyle plan capabilities',()=>{
 const catalog={assets:['yes','no'],asset_names:{yes:'可用'},asset_ready:{yes:true,no:false}};
 const samples=[{key:'a',asset_id:'yes',kind:'editor',track_id:'t'},{key:'b',asset_id:'no',kind:'editor',track_id:'t'},{key:'c',asset_id:'yes',kind:'restyle',plan_id:'p'},{key:'d',asset_id:'yes',kind:'restyle',track_id:'t'},{key:'e',asset_id:'missing',kind:'editor'}];
 const m=d.launcherModel(catalog,samples);
 assert.deepEqual(m.assets,[{id:'yes',label:'可用',ready:true},{id:'no',label:'no',ready:false}]);
 assert.deepEqual(m.samples.map(s=>[s.canManual,s.canAuto]),[[true,true],[false,true],[true,false],[false,true],[false,false]]);
 assert.match(m.samples[1].manualReason,/本机没有 no/);assert.equal(m.samples[2].autoReason,'这个样例没有 3D 步骤数据');
 assert.equal(d.launcherModel({assets:['yes']},samples).assets[0].ready,true);
 assert.equal(d.launcherModel({assets:['yes'],asset_ready:{}},samples).assets[0].ready,false);
 assert.deepEqual(d.launcherModel({assets:[]},[]),{assets:[],samples:[]});
});
test('Space stays native on buttons and links, while demo navigation stays available',()=>{
 for(const targetTag of ['BUTTON','A']){
  assert.equal(d.keyAction({key:' ',targetTag}),null);
  assert.equal(d.keyAction({key:'Enter',targetTag}),null);
  assert.deepEqual(d.keyAction({key:'ArrowRight',targetTag}),{action:'next'});
  assert.deepEqual(d.keyAction({key:'1',targetTag}),{action:'jump',index:0});
 }
 assert.deepEqual(d.keyAction({key:' ',targetTag:'SECTION'}),{action:'toggle'});
});

test('hand playback plan drops dye, fills planar pitch and refuses cuts after a perm', () => {
  const cut = {id: 'c', type: 'cut_plane'}, perm = {id: 'p', type: 'perm', wrap: 'planar'}, dye = {id: 'd', type: 'dye'};
  const ok = d.handTrackPlan({asset_id: 'a', operations: [cut, perm, dye]});
  assert.deepEqual(ok.plan.operations.map(op => op.id), ['c', 'p']);
  assert.equal(ok.plan.operations[1].pitch_mm, 0);
  assert.equal(perm.pitch_mm, undefined);                       // the editor's plan is not changed
  assert.deepEqual(ok.skipped, ['d']);
  assert.equal(d.handTrackPlan({operations: [{...perm, wrap: 'spiral', pitch_mm: 8}]}).plan.operations[0].pitch_mm, 8);
  assert.equal(d.handTrackPlan({operations: [dye]}).plan, null);
  assert.match(d.handTrackPlan({operations: [perm, cut]}).reason, /烫发之后/);
  assert.ok(d.handTrackPlan({operations: [perm, {id: 't', type: 'cut_length', length_map: 'm.npz'}]}).plan);
  assert.ok(d.handTrackPlan({operations: [{id: 'x', type: 'thin'}]}).plan);
});

test('track steps and plan operations map by id, the combined perm step and the nearest earlier step', () => {
  const ops = [{id: 'c1', type: 'cut_plane'}, {id: 'p1', type: 'perm'}, {id: 'p2', type: 'perm'}, {id: 'd', type: 'dye'}];
  const steps = [{id: 'c1', type: 'cut_plane'}, {id: 'perm', type: 'perm', kind: 'perm'}];
  assert.equal(d.trackStepToPlanIndex(ops, steps[0]), 0);
  assert.equal(d.trackStepToPlanIndex(ops, steps[1]), 1);
  assert.equal(d.trackStepToPlanIndex(ops, {id: 'other', type: 'cut_lifted'}), -1);
  assert.equal(d.trackStepToPlanIndex(ops, undefined), -1);
  assert.deepEqual([0, 1, 2, 3].map(i => d.planIndexToTrackStep(steps, ops, i)), [0, 1, 1, 1]);
  assert.equal(d.planIndexToTrackStep([], ops, 2), -1);
  assert.equal(d.planIndexToTrackStep(steps, ops, 9), 1);
});

test('manual note names what a planner sample leaves to its playback', () => {
  const cuts = {editable_plan: {operations: [{type: 'cut_lifted'}]}};
  assert.equal(d.sampleManualNote({...cuts, has_styling: true, has_dry_trim: true, perm: false}),
    '手动只含 1 步剪发，吹干定型、干剪修形只在自动回放里；「结果」看的是回放里的剪前 / 剪后');
  // with a perm the film has no blow-dry, only the dry trim is left out
  assert.match(d.sampleManualNote({editable_plan: {operations: [{type: 'cut_length'}, {type: 'perm'}, {type: 'perm'}]},
    has_styling: true, has_dry_trim: true, perm: true}), /^手动只含 1 步剪发和 2 步烫发，干剪修形只在/);
  assert.equal(d.sampleManualNote({...cuts, has_styling: false, has_dry_trim: false}), '');
  assert.equal(d.sampleManualNote(null), '');
  assert.equal(d.sampleManualNote({editable_plan: null}), '');
});
