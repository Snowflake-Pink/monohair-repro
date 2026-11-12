import * as THREE from './vendor/three.module.js';
import {OrbitControls} from './vendor/OrbitControls.js';
import {DIYInspector} from './diy-inspector.js';
import {hairSourceNotice} from './head-surface.js';

const host=document.querySelector('#home-portrait'),status=document.querySelector('#portrait-status');
const abort=new AbortController();
async function json(url,options={}){const response=await fetch(url,{...options,signal:abort.signal});if(!response.ok)throw new Error('模型暂时不可用');return response.json();}
const pause=()=>new Promise(resolve=>setTimeout(resolve,500));
let renderer,controls,observer;
async function start(){
  try{
    const catalog=await json('/api/catalog');
    const asset=catalog.assets.includes('big_wavy1')?'big_wavy1':catalog.assets[0];
    if(!asset)throw new Error('请先安装头发资产');
    const {job_id}=await json('/api/source-preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_id:asset})});
    let job;
    const deadline=Date.now()+120000;
    do{if(Date.now()>deadline)throw new Error('模型加载较慢，请进入工作台重试');job=await json('/api/jobs/'+encodeURIComponent(job_id));if(job.status==='failed')throw new Error('模型加载失败，请进入工作台检查资产');if(job.status!=='completed')await pause();}while(job.status!=='completed');
    const base='/runs/'+encodeURIComponent(job.preview_run_id)+'/',descriptor=await json(base+'preview.json');
    const response=await fetch(base+'preview.bin',{signal:abort.signal});if(!response.ok)throw new Error('模型数据读取失败');
    const buffer=await response.arrayBuffer(),arrays={},types={'<f4':Float32Array,'<u4':Uint32Array,'|i1':Int8Array,'|u1':Uint8Array};
    for(const [name,item]of Object.entries(descriptor.arrays)){const Type=types[item.dtype],count=item.shape.reduce((a,b)=>a*b,1);if(!Type||item.byte_length!==count*Type.BYTES_PER_ELEMENT||item.byte_offset<0||item.byte_offset%Type.BYTES_PER_ELEMENT||item.byte_offset+item.byte_length>buffer.byteLength)throw new Error('模型数据不完整');arrays[name]=new Type(buffer,item.byte_offset,count);}
    const scene=new THREE.Scene(),camera=new THREE.PerspectiveCamera(32,1,.001,100);camera.up.set(0,0,1);
    renderer=new THREE.WebGLRenderer({alpha:true,antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,1.75));host.prepend(renderer.domElement);renderer.domElement.setAttribute('aria-label','可拖动旋转的原始三维头发模型');
    scene.add(new THREE.HemisphereLight(0xe2ecff,0x28252b,2));const key=new THREE.DirectionalLight(0xf5e5db,3);key.position.set(-1,-2,3);scene.add(key);
    const inspector=new DIYInspector(scene);inspector.setSource(descriptor,arrays);if(!inspector.bust.material.map){inspector.bust.material.color.setHex(0x89929b);inspector.bust.material.metalness=.22;}
    controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;controls.enableZoom=false;controls.enablePan=false;controls.autoRotate=!matchMedia('(prefers-reduced-motion: reduce)').matches;controls.autoRotateSpeed=.45;controls.target.copy(inspector.center);
    const size=inspector.bounds.getSize(new THREE.Vector3()),radius=Math.max(size.x,size.y,size.z)/2;
    const fit=()=>{const {width,height}=host.getBoundingClientRect();if(!width||!height)return;renderer.setSize(width,height,false);camera.aspect=width/height;camera.updateProjectionMatrix();const distance=radius/Math.sin(THREE.MathUtils.degToRad(camera.fov/2))*Math.max(1,1/camera.aspect)*1.12;const direction=camera.position.clone().sub(controls.target);if(direction.lengthSq()<1e-6)direction.set(.1,-1,.12);camera.position.copy(controls.target).addScaledVector(direction.normalize(),distance);};
    camera.position.copy(controls.target).add(new THREE.Vector3(.1,-1,.12));observer=new ResizeObserver(fit);observer.observe(host);fit();
    controls.addEventListener('start',()=>{controls.autoRotate=false;});
    let visible=true;const visibility=new IntersectionObserver(entries=>{visible=entries[0].isIntersecting;});visibility.observe(host);
    renderer.setAnimationLoop(()=>{if(document.hidden||!visible)return;controls.update();renderer.render(scene,camera);});
    status.textContent='拖动模型，自由观察'+hairSourceNotice(descriptor);status.classList.add('model-ready');
    window.addEventListener('pagehide',()=>{renderer.setAnimationLoop(null);observer.disconnect();visibility.disconnect();controls.dispose();scene.traverse(node=>{node.geometry?.dispose();node.material?.dispose();});renderer.dispose();},{once:true});
  }catch(error){if(error.name!=='AbortError')status.textContent=error.message+'。你仍可进入工作台。';}
}
window.addEventListener('pagehide',()=>abort.abort(),{once:true});
start();
