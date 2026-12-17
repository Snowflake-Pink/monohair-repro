import test from 'node:test';
import assert from 'node:assert/strict';
import {createOperation, validateDIYPlan} from '../../hair_ops/web/diy-core.mjs';
import {fitOperationToSource} from '../../hair_ops/web/diy-fit.mjs';
import {referencePlane} from '../../hair_ops/web/diy-inspect.mjs';

const descriptor = {nose_z_m:.12, stages:[{current:'points', offsets:'offsets'}]};
const arrays = {
  points:new Float32Array([
    .06,0,.20, .07,0,.18, .08,0,.15,
    .07,0,.20, .08,0,.17, .09,0,.15,
    -.07,0,.20, -.08,0,.17, -.09,0,.15,
  ]),
  offsets:new Uint32Array([0,3,6,9]),
  strand_ids:new Uint32Array([2,15,21]),
  regions:new Int8Array([0,0,2]),
  root_normals:new Float32Array([1,0,0,1,0,0,-1,0,0]),
};

test('suggested plane reaches short strands whose tips are all above the nose', () => {
  const original = createOperation('cut_plane');
  const op = fitOperationToSource(descriptor,arrays,original);
  assert.ok(op.height_below_nose_mm < 0);
  const z = referencePlane(op, descriptor.nose_z_m).point[2];
  assert.ok(z>.15 && z<.18);
  assert.equal(original.height_below_nose_mm,85);
  assert.doesNotThrow(() => validateDIYPlan({
    schema_version:'1.0',asset_id:'short',units:'mm',coordinate_system:'blender_z_up_centered_v1',operations:[op],
  }));
});

test('short selections receive reachable lift, length and perm defaults', () => {
  const lift = fitOperationToSource(descriptor, arrays, createOperation('cut_lifted'));
  const [x] = lift.guide.point_mm;
  assert.ok(x > 70 + lift.min_keep_length_mm && x < 120);
  const length = fitOperationToSource(descriptor, arrays, createOperation('cut_length'));
  assert.ok(length.length_mm < 55 && length.length_mm >= length.min_keep_length_mm);
  const perm = fitOperationToSource(descriptor, arrays, createOperation('perm'));
  assert.ok(perm.rod_diameter_mm < 24 && perm.root_protect_mm < 20);
  assert.equal(fitOperationToSource(descriptor, arrays, {...length,selection:{strand_ids:[8]}}),null);
});
