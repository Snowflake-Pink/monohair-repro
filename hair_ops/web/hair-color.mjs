import {selectedSamples} from './diy-inspect.mjs';

export const BASE_HAIR_COLOR = '#b59a7b';
export const DYE_SWATCHES = Object.freeze([
  ['自然黑','#252222'], ['冷棕','#775544'], ['栗棕','#9a5535'], ['焦糖金','#d6a25f'],
  ['雾灰','#a5a8b7'], ['玫瑰粉','#e477a9'], ['莓果红','#b73257'],
  ['雾紫','#a78bfa'], ['海盐蓝','#55b8db'], ['薄荷绿','#54c5a5'],
]);
export function hexToLinear(hex) {
  if(typeof hex!=='string'||!/^#[0-9a-fA-F]{6}$/.test(hex))throw new Error('发色请输入 #RRGGBB 格式。');
  return [1,3,5].map(i=>{const x=parseInt(hex.slice(i,i+2),16)/255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4;});
}
const base=hexToLinear(BASE_HAIR_COLOR);
export function stageColors(stage,arrays,count) {
  if(stage.colors&&arrays[stage.colors])return arrays[stage.colors];
  const colors=new Float32Array(count*3);for(let i=0;i<count;i++)colors.set(base,i*3);return colors;
}
export function applyDyeSamples(colors,indices,hex,strength=1) {
  if(!Number.isFinite(strength)||strength<0||strength>1)throw new Error('染色强度应为 0～1。');
  const result=new Float32Array(colors),target=hexToLinear(hex);
  for(const i of indices)for(let k=0;k<3;k++)result[i*3+k]=result[i*3+k]*(1-strength)+target[k]*strength;
  return result;
}
export function referenceColors(descriptor,arrays,operations) {
  let colors=stageColors(descriptor.stages[0],arrays,arrays.strand_ids.length);
  for(const op of operations)if(op.type==='dye')colors=applyDyeSamples(colors,selectedSamples(descriptor,arrays,op.selection),op.color,op.strength??1);
  return colors;
}
export function pointColors(colors,offsets,output=new Float32Array(offsets.at(-1)*3)) {
  for(let i=0;i<offsets.length-1;i++)for(let j=offsets[i];j<offsets[i+1];j++)for(let k=0;k<3;k++)output[j*3+k]=colors[i*3+k];
  return output;
}
