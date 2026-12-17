import assert from 'node:assert/strict';
import test from 'node:test';
import {stepNavigation,retainConfirmed} from '../../hair_ops/web/workbench-steps.mjs';

const cut={id:'cut',type:'cut_plane',height_below_nose_mm:85};
const perm={id:'perm',type:'perm',rod_diameter_mm:24};
const dye={id:'dye',type:'dye',strength:.55};
const operations=[cut,perm,dye];

test('advance follows the actual plan and previews at the last step',()=>{
  assert.deepEqual(stepNavigation(operations,'cut'),{index:0,nextId:'perm',preview:false});
  assert.deepEqual(stepNavigation(operations,'perm'),{index:1,nextId:'dye',preview:false});
  assert.deepEqual(stepNavigation(operations,'dye'),{index:2,nextId:null,preview:true});
  assert.equal(stepNavigation([dye],'dye').preview,true);
  assert.equal(stepNavigation([],'missing'),null);
});

test('earlier confirmed steps survive an edit while dependent confirmations are cleared',()=>{
  const confirmed=new Set(['cut','perm','dye']);
  assert.deepEqual(retainConfirmed(operations,[cut,{...perm,rod_diameter_mm:27},dye],confirmed),new Set(['cut']));
  assert.deepEqual(retainConfirmed(operations,[perm,cut,dye],confirmed),new Set());
  assert.deepEqual(retainConfirmed(operations,[...operations,{...cut,id:'trim'}],confirmed),confirmed);
});
test('navigation never marks jumped over steps as confirmed',()=>{
  assert.deepEqual(retainConfirmed(operations,operations,new Set(['perm'])),new Set(['perm']));
});
