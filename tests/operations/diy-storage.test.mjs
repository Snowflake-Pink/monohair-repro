import test from 'node:test';
import assert from 'node:assert/strict';
import {DIYStorage,DIY_STORAGE_KEYS,MAX_PLAN_BYTES} from '../../hair_ops/web/diy-storage.mjs';
import {createOperation} from '../../hair_ops/web/diy-core.mjs';

class MemoryStorage {
  constructor(){this.values=new Map();}
  getItem(key){return this.values.get(key)??null;}
  setItem(key,value){this.values.set(key,String(value));}
}
const assets=['big_wavy1','short_curly1'];
const plan=(asset='big_wavy1',height=85)=>({schema_version:'1.0',asset_id:asset,units:'mm',coordinate_system:'blender_z_up_centered_v1',operations:[{...createOperation('cut_plane'),height_below_nose_mm:height}]});
const api=storage=>new DIYStorage(storage,assets);
const put=(storage,key,value)=>storage.setItem(key,JSON.stringify(value));
const record=(id='sample',p=plan())=>({id,name:'试剪',saved_at:'2026-10-26T10:00:00.000Z',plan:p});

test('drafts are asset-specific and survive constructing a new browser storage client',()=>{
  const memory=new MemoryStorage(),storage=api(memory);
  assert.equal(storage.readDraft('big_wavy1'),null);
  storage.writeDraft(plan('big_wavy1',85));storage.writeDraft(plan('short_curly1',60));
  storage.writeDraft(plan('big_wavy1',110));
  const reloaded=api(memory);
  assert.equal(reloaded.readDraft('big_wavy1').operations[0].height_below_nose_mm,110);
  assert.equal(reloaded.readDraft('short_curly1').operations[0].height_below_nose_mm,60);
  const raw=JSON.parse(memory.getItem(DIY_STORAGE_KEYS.drafts));
  assert.equal(raw.version,1);assert.deepEqual(Object.keys(raw.drafts),assets);
});

test('all storage entry and exit points are deeply detached from the in-memory editor',()=>{
  const memory=new MemoryStorage(),storage=api(memory),original=plan();
  const written=storage.writeDraft(original);original.operations[0].height_below_nose_mm=99;
  written.operations[0].height_below_nose_mm=400;
  const first=storage.readDraft('big_wavy1');first.operations[0].selection.regions[0]='back';
  assert.equal(storage.readDraft('big_wavy1').operations[0].height_below_nose_mm,85);
  assert.deepEqual(storage.readDraft('big_wavy1').operations[0].selection.regions,['all']);
  const saved=storage.saveNamed('我的方案',plan());saved.plan.operations[0].height_below_nose_mm=300;
  const listed=storage.listSaved('big_wavy1');listed[0].name='改名';listed[0].plan.operations[0].height_below_nose_mm=200;
  assert.equal(storage.readNamed(saved.id).operations[0].height_below_nose_mm,85);
  assert.equal(storage.listSaved('big_wavy1')[0].name,'我的方案');
  const read=storage.readNamed(saved.id);read.operations[0].height_below_nose_mm=150;
  assert.equal(storage.readNamed(saved.id).operations[0].height_below_nose_mm,85);
});

test('same-name saves always add a fresh record and never replace earlier plans',()=>{
  const memory=new MemoryStorage(),storage=api(memory);
  const first=storage.saveNamed('  发尾试剪  ',plan('big_wavy1',85));
  const second=storage.saveNamed('发尾试剪',plan('big_wavy1',110));
  const curly=storage.saveNamed('发尾试剪',plan('short_curly1',60));
  assert.notEqual(first.id,second.id);assert.notEqual(curly.id,first.id);
  assert.equal(first.name,'发尾试剪');
  assert.equal(storage.listSaved('big_wavy1').length,2);
  assert.equal(storage.listSaved('short_curly1').length,1);
  assert.equal(storage.readNamed(first.id).operations[0].height_below_nose_mm,85);
  assert.equal(storage.readNamed(second.id).operations[0].height_below_nose_mm,110);
  assert.equal(api(memory).readNamed(curly.id).asset_id,'short_curly1');
  assert.equal(JSON.parse(memory.getItem(DIY_STORAGE_KEYS.saved)).version,1);
});

test('bad raw JSON, versions and record wrappers are rejected without writing over the evidence',()=>{
  for(const key of Object.values(DIY_STORAGE_KEYS)) {
    for(const raw of ['{bad','null','[]',JSON.stringify({version:2,drafts:{},records:[]}),JSON.stringify({version:1,unexpected:[]})]) {
      const memory=new MemoryStorage();memory.setItem(key,raw);const storage=api(memory);
      const read=key===DIY_STORAGE_KEYS.drafts?()=>storage.readDraft('big_wavy1'):()=>storage.listSaved('big_wavy1');
      assert.throws(read);assert.equal(memory.getItem(key),raw);
    }
  }
});

test('uninstalled assets, mismatched asset keys and malicious prototype fields are rejected',()=>{
  const memory=new MemoryStorage(),storage=api(memory);
  assert.throws(()=>storage.writeDraft(plan('missing')),/资产/);
  assert.throws(()=>storage.readDraft('missing'),/资产/);
  assert.throws(()=>storage.listSaved('missing'),/资产/);
  put(memory,DIY_STORAGE_KEYS.drafts,{version:1,drafts:{big_wavy1:plan('short_curly1')}});
  assert.throws(()=>storage.readDraft('big_wavy1'),/不一致/);
  put(memory,DIY_STORAGE_KEYS.drafts,{version:1,drafts:{unknown:plan()}});
  assert.throws(()=>storage.readDraft('big_wavy1'),/资产/);
  memory.setItem(DIY_STORAGE_KEYS.drafts,'{"version":1,"drafts":{"__proto__":{"polluted":true}}}');
  assert.throws(()=>storage.readDraft('big_wavy1'));assert.equal({}.polluted,undefined);
  const malicious=JSON.parse(JSON.stringify(plan()).replace('"slope":0','"slope":0,"__proto__":{"polluted":true}'));
  put(memory,DIY_STORAGE_KEYS.saved,{version:1,records:[record('test',malicious)]});
  assert.throws(()=>storage.readNamed('test'));assert.equal({}.polluted,undefined);
  assert.throws(()=>new DIYStorage(memory,['__proto__']));
});

test('invalid plans and oversized raw or per-plan values are refused',()=>{
  const memory=new MemoryStorage(),storage=api(memory),invalid=plan();invalid.operations=[];
  assert.throws(()=>storage.writeDraft(invalid));assert.equal(memory.values.size,0);
  const huge=plan();huge.operations[0].selection.strand_ids=Array.from({length:20000},(_,i)=>i);
  assert.ok(new TextEncoder().encode(JSON.stringify(huge)).length>MAX_PLAN_BYTES);
  assert.throws(()=>storage.writeDraft(huge),/过大/);
  memory.setItem(DIY_STORAGE_KEYS.saved,' '.repeat(4*1024*1024+1));
  assert.throws(()=>storage.listSaved('big_wavy1'),/过大/);
});

test('record metadata, unique IDs and plan provenance are checked on every read',()=>{
  for(const mutate of [
    r=>{r.id='../secret';},r=>{r.name='';},r=>{r.name=' name ';},r=>{r.saved_at='yesterday';},
    r=>{r.saved_at='2026-02-31T10:00:00.000Z';},r=>{r.extra=true;},r=>{r.plan.asset_id='uninstalled';},
    r=>{r.plan.operations[0].calibration_file='/etc/secret';},
  ]) {
    const memory=new MemoryStorage(),bad=record();mutate(bad);
    put(memory,DIY_STORAGE_KEYS.saved,{version:1,records:[bad]});
    assert.throws(()=>api(memory).listSaved('big_wavy1'));
  }
  const memory=new MemoryStorage();put(memory,DIY_STORAGE_KEYS.saved,{version:1,records:[record(),record()]});
  assert.throws(()=>api(memory).listSaved('big_wavy1'),/重复/);
  assert.throws(()=>api(new MemoryStorage()).readNamed('unknown'),/找不到/);
  assert.throws(()=>api(new MemoryStorage()).readNamed('../bad'),/编号/);
});

test('50 saved records is a global cap; the 51st attempt keeps earlier records intact',()=>{
  const memory=new MemoryStorage(),storage=api(memory);
  for(let i=0;i<50;i++)storage.saveNamed('方案 '+i,plan(i%2?'short_curly1':'big_wavy1'));
  const before=memory.getItem(DIY_STORAGE_KEYS.saved);
  assert.equal(storage.listSaved('big_wavy1').length,25);
  assert.equal(storage.listSaved('short_curly1').length,25);
  assert.throws(()=>storage.saveNamed('第 51 个',plan()),/50/);
  assert.equal(memory.getItem(DIY_STORAGE_KEYS.saved),before);
  const value=JSON.parse(before);value.records.push({...value.records[0],id:'extra'});put(memory,DIY_STORAGE_KEYS.saved,value);
  assert.throws(()=>storage.listSaved('big_wavy1'),/数量/);
});

test('quota failures and blocked browser storage produce readable errors and preserve prior data',()=>{
  const memory=new MemoryStorage(),storage=api(memory);storage.writeDraft(plan());
  const before=memory.getItem(DIY_STORAGE_KEYS.drafts);
  memory.setItem=()=>{const e=new Error('quota exceeded');e.name='QuotaExceededError';throw e;};
  assert.throws(()=>storage.writeDraft(plan('big_wavy1',110)),/空间已满/);
  assert.equal(memory.getItem(DIY_STORAGE_KEYS.drafts),before);
  const blocked={getItem(){throw new Error('blocked');},setItem(){throw new Error('blocked');}};
  assert.throws(()=>api(blocked).readDraft('big_wavy1'),/仍可继续/);
  const blockedWrite={getItem(){return null;},setItem(){throw new Error('SecurityError');}};
  assert.throws(()=>api(blockedWrite).saveNamed('试剪',plan()),/仍可继续/);
  assert.throws(()=>new DIYStorage(null,assets),/不可用/);
});

test('named plan validation happens before a save and never mutates its JSON',()=>{
  const memory=new MemoryStorage(),storage=api(memory);
  for(const name of ['', ' ', 'a'.repeat(81), '多行\n名称', 42]) assert.throws(()=>storage.saveNamed(name,plan()),/名称/);
  assert.equal(memory.values.size,0);
  const p=plan();p.operations[0].selection={regions:['back','left'],root_height_mm:[20,450]};
  const before=JSON.stringify(p),r=storage.saveNamed('多区',p);
  assert.equal(JSON.stringify(p),before);assert.deepEqual(storage.readNamed(r.id),p);
});
