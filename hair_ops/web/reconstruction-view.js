import * as THREE from './vendor/three.module.js';
import {OrbitControls} from './vendor/OrbitControls.js';
import {parseHeadGLB,reviewPose,reviewHairSegments} from './reconstruction-core.mjs';

/** Orbiting real frames illustrate multi-view assembly until a real mesh exists. */
export class ReconstructionView{
 constructor(host){
  this.host=host;this.scene=new THREE.Scene();this.scene.background=new THREE.Color(getComputedStyle(host).getPropertyValue('--bg').trim()||'#e2e4e8');
  this.camera=new THREE.PerspectiveCamera(34,1,.001,20);this.camera.position.set(.25,.17,.67);
  this.renderer=new THREE.WebGLRenderer({antialias:true,alpha:false});this.renderer.setPixelRatio(Math.min(devicePixelRatio,1.6));
  host.append(this.renderer.domElement);this.renderer.domElement.setAttribute('aria-label','实际视频画面与三维重建结果，可拖动旋转');
  this.controls=new OrbitControls(this.camera,this.renderer.domElement);this.controls.target.set(0,.13,0);this.controls.enableDamping=true;this.controls.enablePan=false;
  this.scene.add(new THREE.HemisphereLight(0xffffff,0x8c9097,2.5));const light=new THREE.DirectionalLight(0xffffff,3);light.position.set(-1,2,3);this.scene.add(light);
  this.frames=new THREE.Group();this.scene.add(this.frames);this.frameCount=0;this.paused=matchMedia('(prefers-reduced-motion: reduce)').matches;this.active=true;
  const rings=new THREE.Group();for(const radius of [.115,.15,.19]){const geometry=new THREE.BufferGeometry().setFromPoints(Array.from({length:129},(_,i)=>new THREE.Vector3(Math.sin(i/128*Math.PI*2)*radius,0,Math.cos(i/128*Math.PI*2)*radius)));rings.add(new THREE.Line(geometry,new THREE.LineBasicMaterial({color:0x9ba0a8,transparent:true,opacity:.35})));}this.scene.add(rings);this.rings=rings;
  this.resize=new ResizeObserver(()=>{const r=host.getBoundingClientRect();if(!r.width||!r.height)return;this.renderer.setSize(r.width,r.height,false);this.camera.aspect=r.width/r.height;this.camera.updateProjectionMatrix();});this.resize.observe(host);
  this.renderer.setAnimationLoop(now=>{
   if(!this.active||document.hidden)return;
   if(!this.paused){this.frames.rotation.y+=.0018;if(this.model&&this.reveal<1){this.reveal=Math.min(1,this.reveal+.015);this.model.geometry.setDrawRange(0,Math.floor(this.indexCount*this.reveal/3)*3);}this.rings.rotation.y=now*.00008;}
   else if(this.model)this.model.geometry.setDrawRange(0,Infinity);
   this.controls.update();this.renderer.render(this.scene,this.camera);
  });
 }
 addFrame(url){
  if(this.frameCount>=15||this.model)return;const index=this.frameCount++,group=this.frames;
  const texture=new THREE.TextureLoader().load(url);texture.colorSpace=THREE.SRGBColorSpace;
  const mesh=new THREE.Mesh(new THREE.PlaneGeometry(.065,.092),new THREE.MeshBasicMaterial({map:texture,side:THREE.DoubleSide,transparent:true,opacity:.88}));
  const a=index/5*Math.PI*2;mesh.position.set(Math.sin(a)*.15,.08+Math.floor(index/5)*.078,Math.cos(a)*.15);mesh.lookAt(0,.15,0);group.add(mesh);
 }
 async load(url,{clay=false,preserveCamera=false,reveal=true}={}){
  const generation=(this.generation||0)+1;this.generation=generation;this.clearHair();
  const response=await fetch(url);if(!response.ok)throw new Error('真实模型预览暂时未就绪');
  const parsed=parseHeadGLB(await response.arrayBuffer());if(this.generation!==generation)return;
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(parsed.positions,3));geometry.setAttribute('normal',new THREE.BufferAttribute(parsed.normals,3));geometry.setAttribute('uv',new THREE.BufferAttribute(parsed.uv,2));geometry.setIndex(new THREE.BufferAttribute(parsed.indices,1));
  const blob=URL.createObjectURL(new Blob([parsed.image],{type:'image/png'}));let texture;
  try{texture=await new THREE.TextureLoader().loadAsync(blob);}finally{URL.revokeObjectURL(blob);}
  if(this.generation!==generation){geometry.dispose();texture.dispose();return;}
  texture.colorSpace=THREE.SRGBColorSpace;texture.flipY=false;this.disposeGroup(this.frames);this.frames.visible=false;
  if(this.model){this.scene.remove(this.model);this.model.geometry.dispose();this.photo?.dispose();this.clay?.dispose();this.texture?.dispose();}
  this.texture=texture;this.photo=new THREE.MeshBasicMaterial({map:texture,side:THREE.DoubleSide});this.clay=new THREE.MeshStandardMaterial({color:0xe0e1e3,roughness:.85,side:THREE.DoubleSide});
  this.model=new THREE.Mesh(geometry,clay?this.clay:this.photo);this.scene.add(this.model);this.indexCount=parsed.indices.length;this.reveal=reveal?0:1;geometry.setDrawRange(0,reveal?0:Infinity);this.rings.visible=false;
  geometry.computeBoundingBox();const center=geometry.boundingBox.getCenter(new THREE.Vector3()),size=geometry.boundingBox.getSize(new THREE.Vector3());this.modelCenter=center;this.modelSize=size;if(!preserveCamera){this.controls.target.copy(center);this.camera.position.copy(center).add(new THREE.Vector3(.08,.025,Math.max(size.y,size.x)*2.25));}this.controls.update();
 }
 getPose(){return {position:this.camera.position.toArray(),target:this.controls.target.toArray()};}
 setPose(value){const pose=reviewPose(value);if(!pose)return false;this.camera.position.fromArray(pose.position);this.controls.target.fromArray(pose.target);this.controls.update();return true;}
 clearHair(){
  this.hairGeneration=(this.hairGeneration||0)+1;
  if(this.hair){this.scene.remove(this.hair);this.hair.geometry.dispose();this.hair.material.dispose();this.hair=null;}
 }
 async loadHair(url,{revisionId}={}){
  this.clearHair();const generation=this.hairGeneration,modelGeneration=this.generation;
  const response=await fetch(url);if(!response.ok)throw new Error('试戴发型暂时不可用');
  const data=await response.json();if(generation!==this.hairGeneration||modelGeneration!==this.generation)return false;
  const positions=reviewHairSegments(data,revisionId||decodeURIComponent(url.split('/').at(-1)));
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(positions,3));
  this.hair=new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color:0x645447,transparent:true,opacity:.9}));this.scene.add(this.hair);return true;
 }
 setClay(value){if(this.model)this.model.material=value?this.clay:this.photo;}
 setView(direction='front'){
  const center=this.modelCenter||new THREE.Vector3(0,.14,0),distance=Math.max(this.modelSize?.y||.3,this.modelSize?.x||.2)*2.25;
  const offsets={front:[0,0,1],side:[1,0,0],back:[0,0,-1],top:[0,1,.001]};
  this.controls.target.copy(center);this.camera.position.copy(center).add(new THREE.Vector3(...(offsets[direction]||offsets.front)).multiplyScalar(distance));this.controls.update();
 }
 reset(){this.setView('front');}
 disposeGroup(group){group.traverse(node=>{node.geometry?.dispose();if(node.material){node.material.map?.dispose();node.material.dispose();}});}
 dispose(){this.active=false;this.clearHair();this.generation=(this.generation||0)+1;this.renderer.setAnimationLoop(null);this.resize.disconnect();this.controls.dispose();this.disposeGroup(this.scene);this.photo?.dispose();this.clay?.dispose();this.renderer.dispose();}
}
