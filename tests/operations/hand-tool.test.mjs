import assert from 'node:assert/strict';
import test from 'node:test';
import {createOperation,validateDIYPlan} from '../../hair_ops/web/diy-core.mjs';
import {toolAtHit,primarySpec,setPrimary} from '../../hair_ops/web/hand-tool.mjs';

function check(op) {
  return validateDIYPlan({schema_version:'1.0',asset_id:'big_wavy1',units:'mm',coordinate_system:'blender_z_up_centered_v1',operations:[op]}).operations[0];
}
test('scissors place the existing sloped plane through the visible hit',()=>{
  const op={...createOperation('cut_plane'),slope:.3};
  const after=check(toolAtHit(op,{point:[.02,-.01,.19]},.33));
  assert.equal(after.height_below_nose_mm,137);
  assert.equal(after.slope,.3);
  assert.equal(op.height_below_nose_mm,85);
});
test('explicit scissors plane keeps its normal',()=>{
  const op=createOperation('cut_plane');
  delete op.height_below_nose_mm;delete op.slope;
  op.guide={type:'plane',point_mm:[0,0,50],normal:[1,0,1]};
  assert.deepEqual(check(toolAtHit(op,{point:[.1,.2,.3]})).guide,{type:'plane',point_mm:[100,200,300],normal:[1,0,1]});
});
test('rod keeps diameter and root protection while setting tip extent',()=>{
  const op=createOperation('perm');
  assert.deepEqual(check(toolAtHit(op,{along:.01,length:.23})).zone,{from_tip_mm:200});
  assert.equal(toolAtHit(op,{along:.01,length:.02}),null);
  assert.equal(primarySpec(op).label,'卷杠直径');
});
test('dye percentage and numeric limits remain valid',()=>{
  const op=createOperation('dye');
  assert.equal(check(setPrimary(op,73)).strength,.73);
  assert.equal(check(setPrimary(op,140)).strength,1);
  assert.equal(setPrimary(op,NaN),null);
});
