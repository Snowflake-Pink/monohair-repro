/** Optional, browser-local DIY persistence; geometry execution never depends on it. */
import {validateDIYPlan, MAX_DIY_PLAN_BYTES} from './diy-core.mjs';

export const DIY_STORAGE_KEYS = Object.freeze({
  drafts:'hair-ops.diy.drafts.v1', saved:'hair-ops.diy.saved.v1',
});
export const MAX_SAVED_PLANS = 50;
export const MAX_PLAN_BYTES = MAX_DIY_PLAN_BYTES;
const MAX_RAW_CHARS = 4 * 1024 * 1024;
const MAX_NAME_LENGTH = 80;
const RESERVED = new Set(['__proto__','prototype','constructor']);
const ID_PATTERN = /^[A-Za-z0-9_-]{1,100}$/;
const copy = value => JSON.parse(JSON.stringify(value));
const own = (value,key) => Object.prototype.hasOwnProperty.call(value,key);
const object = value => value!==null && typeof value==='object' && !Array.isArray(value);
const error = text => {throw new Error(text);};
let sequence=0;

function exactFields(value,keys,label) {
  if(!object(value) || Object.keys(value).length!==keys.length || keys.some(key=>!own(value,key))) error(`${label}格式不正确。`);
  if(Object.keys(value).some(key=>!keys.includes(key))) error(`${label}含不支持的字段。`);
}
function validName(value) {
  if(typeof value!=='string' || !value.trim() || value.trim().length>MAX_NAME_LENGTH || /[\u0000-\u001f\u007f]/.test(value)) error('方案名称需要 1～80 个字符，且不能包含换行或控制字符。');
  return value.trim();
}
function validDate(value) {
  if(typeof value!=='string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(value)) return false;
  const date=new Date(value);return Number.isFinite(date.valueOf()) && date.toISOString()===value;
}
function fallbackId() {
  return `diy_${Date.now().toString(36)}_${(++sequence).toString(36)}_${Math.random().toString(36).slice(2,12)}`;
}
function nextId(existing) {
  try {
    const random=globalThis.crypto?.randomUUID?.();
    if(typeof random==='string' && ID_PATTERN.test(`diy_${random}`) && !existing.has(`diy_${random}`)) return `diy_${random}`;
  } catch { /* Local randomness may be unavailable in a restricted browser. */ }
  let id=fallbackId();while(existing.has(id)) id=fallbackId();return id;
}

export class DIYStorage {
  constructor(storage,allowedAssetIds) {
    if(!storage || typeof storage.getItem!=='function' || typeof storage.setItem!=='function') error('浏览器本地保存不可用，仍可继续编辑和试剪。');
    const ids=allowedAssetIds===undefined?[]:Array.from(allowedAssetIds);
    if(ids.length>128 || ids.some(id=>typeof id!=='string' || !/^[A-Za-z0-9_-]{1,100}$/.test(id) || RESERVED.has(id)) || new Set(ids).size!==ids.length) error('本机资产列表不合法，无法启用本地方案保存。');
    this._storage=storage;this._assetIds=Object.freeze([...ids]);
  }
  _asset(assetId) {
    if(typeof assetId!=='string' || !this._assetIds.includes(assetId)) error('这个头发资产当前不可用，无法读取或保存对应方案。');
  }
  _plan(plan) {
    const checked=validateDIYPlan(plan,this._assetIds);
    if(new TextEncoder().encode(JSON.stringify(checked)).byteLength>MAX_PLAN_BYTES) error('方案内容过大，请减少操作、画笔选点或发丝 ID 数量后再保存。');
    return checked;
  }
  _read(key,label) {
    let raw;
    try {raw=this._storage.getItem(key);} catch {error(`无法读取${label}：浏览器本地存储不可用。仍可继续编辑和试剪。`);}
    if(raw===null || raw===undefined) return null;
    if(typeof raw!=='string' || raw.length>MAX_RAW_CHARS) error(`${label}内容过大或格式损坏，未载入本地数据。`);
    let parsed;
    try {parsed=JSON.parse(raw);} catch {error(`${label}不是完整 JSON，未载入损坏的本地数据。`);}
    if(parsed===null) error(`${label}记录为空值，未载入损坏的本地数据。`);
    return parsed;
  }
  _write(key,value) {
    const raw=JSON.stringify(value);
    if(raw.length>MAX_RAW_CHARS) error('本地方案内容过多，请先导出方案文件留存。');
    try {this._storage.setItem(key,raw);} catch(cause) {
      const details=String(cause?.name || '')+' '+String(cause?.message || '');
      if(/quota|exceed|storage.*full/i.test(details)) error('本机方案存储空间已满，保存失败；请先导出方案文件。仍可继续编辑和试剪。');
      error('浏览器不允许保存本地方案，保存失败；仍可继续编辑、导出和试剪。');
    }
  }
  _drafts() {
    const value=this._read(DIY_STORAGE_KEYS.drafts,'本机草稿');
    if(value===null) return Object.create(null);
    exactFields(value,['version','drafts'],'草稿记录');
    if(value.version!==1 || !object(value.drafts)) error('草稿版本或格式不受支持，未载入。');
    if(Object.keys(value.drafts).length>this._assetIds.length) error('草稿包含本机没有安装的资产，未载入。');
    const drafts=Object.create(null);
    for(const [assetId,plan] of Object.entries(value.drafts)) {
      this._asset(assetId);const checked=this._plan(plan);
      if(checked.asset_id!==assetId) error('草稿的资产编号与存储位置不一致，未载入。');
      drafts[assetId]=checked;
    }
    return drafts;
  }
  _saved() {
    const value=this._read(DIY_STORAGE_KEYS.saved,'已保存方案');
    if(value===null) return [];
    exactFields(value,['version','records'],'方案库记录');
    if(value.version!==1 || !Array.isArray(value.records) || value.records.length>MAX_SAVED_PLANS) error('本机方案库版本、数量或格式不受支持，未载入。');
    const ids=new Set();
    return value.records.map(record=>{
      exactFields(record,['id','name','saved_at','plan'],'命名方案');
      if(typeof record.id!=='string' || !ID_PATTERN.test(record.id) || RESERVED.has(record.id) || ids.has(record.id)) error('本机方案编号不合法或重复，未载入。');
      ids.add(record.id);
      const name=validName(record.name);
      if(name!==record.name || !validDate(record.saved_at)) error('本机方案的名称或保存时间不合法，未载入。');
      return {id:record.id,name,saved_at:record.saved_at,plan:this._plan(record.plan)};
    });
  }
  readDraft(assetId) {
    this._asset(assetId);const drafts=this._drafts();
    return own(drafts,assetId)?copy(drafts[assetId]):null;
  }
  writeDraft(plan) {
    const checked=this._plan(plan),drafts=this._drafts();drafts[checked.asset_id]=checked;
    this._write(DIY_STORAGE_KEYS.drafts,{version:1,drafts});return copy(checked);
  }
  listSaved(assetId) {
    this._asset(assetId);
    return copy(this._saved().filter(record=>record.plan.asset_id===assetId).reverse());
  }
  saveNamed(name,plan) {
    const normalized=validName(name),checked=this._plan(plan),records=this._saved();
    if(records.length>=MAX_SAVED_PLANS) error('本机最多保存 50 份命名方案；当前方案仍可导出为 JSON 文件。');
    const record={id:nextId(new Set(records.map(item=>item.id))),name:normalized,saved_at:new Date().toISOString(),plan:checked};
    records.push(record);this._write(DIY_STORAGE_KEYS.saved,{version:1,records});return copy(record);
  }
  readNamed(id) {
    if(typeof id!=='string' || !ID_PATTERN.test(id) || RESERVED.has(id)) error('要载入的方案编号不合法。');
    const record=this._saved().find(item=>item.id===id);
    if(!record) error('找不到这份已保存方案，可能已在其他页面更改。');
    return copy(record.plan);
  }
}
