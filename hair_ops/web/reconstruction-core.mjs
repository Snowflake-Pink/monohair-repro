export const STAGES=[
 ['upload','上传视频','准备三个观察高度'],['preflight','检查素材','检查视频与重建环境'],
 ['extract','抽取画面','保留清晰、连续的视角'],['mask','分离头部','识别面部、双耳和后脑'],
 ['reconstruct','重建形状','匹配多视角并生成网格'],['export','生成纹理','导出真实扫描与照片纹理'],
 ['scalp','自然衔接','保护五官，补全无发头皮'],['validate','检查模型','核对拓扑和纹理'],
 ['hair','适配发型','将试戴发型贴合新头皮'],['load','准备检查','整理头部预览与检查结果'],['completed','检查与调整','确认当前头部后进入工作台']
];
export const TERMINAL=new Set(['completed','failed','cancelled','interrupted']);
export function mergeEvents(previous,next){const seen=new Map(previous.map(e=>[e.sequence,e]));for(const item of next)if(!seen.has(item.sequence))seen.set(item.sequence,item);return [...seen.values()].sort((a,b)=>a.sequence-b.sequence);}
export function completedAsset(job,assets){
 const review=job.review;
 return job.status==='completed'&&review?.status==='confirmed'&&typeof review.selected_revision_id==='string'&&review.selected_revision_id===review.confirmed_revision_id&&typeof job.asset_id==='string'&&review.asset_id===job.asset_id&&assets.includes(job.asset_id)?job.asset_id:null;
}
export const activeAdjustment=adjustment=>['queued','running','cancelling'].includes(adjustment?.status);
export function reviewCanAccept(review){return !!review?.revisions?.some(item=>item.id===review.selected_revision_id&&item.passed===true)&&!activeAdjustment(review.adjustment);}
export function reviewState(state,action){
 if(action.type==='load')return {review:action.review,original:state?.original||false};
 if(action.type==='compare')return {...state,original:!!action.original};
 if(action.type==='select'){
  if(!state.review.revisions.some(item=>item.id===action.revision_id&&item.passed===true))throw new Error('该版本不可用');
  return {original:false,review:{...state.review,selected_revision_id:action.revision_id,status:action.revision_id===state.review.confirmed_revision_id?state.review.status:'unconfirmed'}};
 }
 return state;
}
export function stageState(job){const index=Math.max(0,STAGES.findIndex(([id])=>id===job.stage));return {index,label:STAGES[index][1],description:STAGES[index][2],percent:typeof job.progress==='number'&&Number.isFinite(job.progress)?Math.round(Math.max(0,Math.min(1,job.progress))*100):null};}

export function reviewPose(pose){
 const valid=value=>Array.isArray(value)&&value.length===3&&value.every(Number.isFinite);
 if(!valid(pose?.position)||!valid(pose?.target)||Math.hypot(...pose.position.map((value,i)=>value-pose.target[i]))<1e-8)return null;
 return {position:[...pose.position],target:[...pose.target]};
}
export function reviewEditorDirection(value){
 const pose=reviewPose(value);if(!pose)return null;
 const [x,y,z]=pose.position.map((coordinate,i)=>coordinate-pose.target[i]),length=Math.hypot(x,y,z);
 return [x/length,-z/length,y/length];
}
export function reviewHairSegments(data,revisionId){
 const invalid=()=>{throw new Error('试戴发型数据无效或与当前版本不符');};
 if(data?.kind!=='fitted_sample'||typeof data.revision_id!=='string'||data.revision_id!==revisionId||!Array.isArray(data.curves)||data.curves.length>1200||!data.curves.length)invalid();
 if(!Number.isSafeInteger(data.sampled_strands)||data.sampled_strands!==data.curves.length||!Number.isSafeInteger(data.total_strands)||data.total_strands<data.sampled_strands)invalid();
 let segments=0;
 for(const curve of data.curves){
  if(!Array.isArray(curve)||curve.length<2||curve.length>32)invalid();
  for(const point of curve)if(!Array.isArray(point)||point.length!==3||!point.every(value=>Number.isFinite(value)&&Math.abs(value)<=100))invalid();
  segments+=curve.length-1;
 }
 const result=new Float32Array(segments*6);let offset=0;
 for(const curve of data.curves)for(let i=1;i<curve.length;i++){result.set(curve[i-1],offset);result.set(curve[i],offset+3);offset+=6;}
 return result;
}

// Read only the bounded, embedded GLB layout produced by our own exporter.
export function parseHeadGLB(buffer){
 if(!(buffer instanceof ArrayBuffer)||buffer.byteLength<28)throw new Error('无效的 GLB 模型');
 const view=new DataView(buffer);if(view.getUint32(0,true)!==0x46546c67||view.getUint32(4,true)!==2||view.getUint32(8,true)!==buffer.byteLength||view.getUint32(16,true)!==0x4e4f534a)throw new Error('无效的 GLB 文件头');
 const size=view.getUint32(12,true),binaryHeader=20+size;
 if(binaryHeader+8>buffer.byteLength||view.getUint32(binaryHeader+4,true)!==0x004e4942)throw new Error('GLB 缺少二进制数据');
 const doc=JSON.parse(new TextDecoder().decode(new Uint8Array(buffer,20,size))),binary=binaryHeader+8,length=view.getUint32(binaryHeader,true);
 if(binary+length>buffer.byteLength||doc.buffers?.length!==1||doc.buffers[0].uri)throw new Error('GLB 数据范围无效');
 function bytes(index){const item=doc.bufferViews?.[index];if(!item||item.buffer!==0||item.byteStride)throw new Error('不支持的 GLB 数据布局');const start=item.byteOffset||0;if(start<0||item.byteLength<0||start+item.byteLength>length)throw new Error('GLB 数据越界');return {start:binary+start,length:item.byteLength};}
 function accessor(index,size,component){const a=doc.accessors?.[index],Type=component===5126?Float32Array:Uint32Array;if(!a||a.componentType!==component||a.type!=={1:'SCALAR',2:'VEC2',3:'VEC3'}[size]||!Number.isSafeInteger(a.count)||a.count<1||a.count>10000000||a.sparse)throw new Error('无效的 GLB 顶点布局');const part=bytes(a.bufferView),offset=a.byteOffset||0,count=a.count*size;if(offset<0||offset+count*4>part.length)throw new Error('GLB 顶点越界');return new Type(buffer.slice(part.start+offset,part.start+offset+count*4));}
 const primitive=doc.meshes?.[0]?.primitives?.[0];if(!primitive||primitive.mode!==4)throw new Error('GLB 不是三角网格');
 const positions=accessor(primitive.attributes.POSITION,3,5126),normals=accessor(primitive.attributes.NORMAL,3,5126),uv=accessor(primitive.attributes.TEXCOORD_0,2,5126),indices=accessor(primitive.indices,1,5125);
 if(normals.length!==positions.length||uv.length/2!==positions.length/3||indices.length%3||!positions.every(Number.isFinite)||!uv.every(Number.isFinite)||!indices.every(i=>i<positions.length/3))throw new Error('GLB 几何无效');
 const image=doc.images?.[0];if(image?.mimeType!=='image/png')throw new Error('GLB 缺少内嵌照片纹理');const part=bytes(image.bufferView);
 return {positions,normals,uv,indices,image:new Uint8Array(buffer.slice(part.start,part.start+part.length))};
}
