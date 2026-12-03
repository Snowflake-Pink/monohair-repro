import * as THREE from './vendor/three.module.js';
import {OrbitControls} from './vendor/OrbitControls.js';
import {parseHeadGLB,reviewPose,reviewHairSegments} from './reconstruction-core.mjs';
import {advanceClock,sphericalObservation} from './reconstruction-motion-core.mjs';
import {ReconstructionEffects} from './reconstruction-effects.js';
import {gsap} from './reconstruction-motion.js';

/** Real observations and model; decorative motion never represents solver geometry. */
export class ReconstructionView{
 constructor(host,{presentation=false}={}){
  this.host=host;this.presentation=presentation;this.active=true;this.paused=false;this.stage='upload';this.clock={time:0,last:null};this.tweens=[];this.observations=[];this.frameCount=0;this.generation=0;
  this.media=matchMedia('(prefers-reduced-motion: reduce)');this.reduced=this.media.matches;
  this.motionChange=()=>{this.reduced=this.media.matches;if(this.reduced){this.finishTweens();if(this.revealUniform)this.revealUniform.value=1;}};this.media.addEventListener('change',this.motionChange);
  this.scene=new THREE.Scene();this.scene.background=new THREE.Color(getComputedStyle(host).getPropertyValue('--bg').trim()||'#e2e4e8');
  this.camera=new THREE.PerspectiveCamera(34,1,.001,20);this.camera.position.set(.34,.26,.86);
  this.renderer=new THREE.WebGLRenderer({antialias:true,alpha:false,powerPreference:'low-power'});this.renderer.setPixelRatio(Math.min(devicePixelRatio,1.6));
  host.append(this.renderer.domElement);this.renderer.domElement.setAttribute('aria-label','实际视频画面与三维重建结果，可拖动旋转');
  this.controls=new OrbitControls(this.camera,this.renderer.domElement);this.controls.target.set(0,.13,0);this.controls.enableDamping=true;this.controls.enablePan=false;
  this.controls.addEventListener('start',()=>{this.interacting=true;});this.controls.addEventListener('end',()=>{this.interacting=false;});
  this.scene.add(new THREE.HemisphereLight(0xffffff,0x8c9097,2.5));const light=new THREE.DirectionalLight(0xffffff,3);light.position.set(-1,2,3);this.scene.add(light);
  this.frames=new THREE.Group();this.scene.add(this.frames);if(presentation)this.effects=new ReconstructionEffects(this.scene);
  this.resize=new ResizeObserver(()=>{const r=host.getBoundingClientRect();if(!r.width||!r.height)return;this.renderer.setSize(r.width,r.height,false);this.camera.aspect=r.width/r.height;this.camera.updateProjectionMatrix();if(this.presentation&&!this.model){const distance=Math.max(1,1.25/this.camera.aspect);this.camera.position.copy(this.controls.target).add(new THREE.Vector3(.34,.13,.86).multiplyScalar(distance));this.controls.update();}});this.resize.observe(host);
  this.renderer.setAnimationLoop(now=>{
   this.clock=advanceClock(this.clock,now,{active:this.active,hidden:document.hidden,paused:this.paused||this.stopped,reduced:this.reduced});
   if(!this.active||document.hidden)return;
   this.tickTweens();const time=this.clock.time;if(this.frameExitAt!==undefined&&time>=this.frameExitAt)this.clearFrames();
   if(this.presentation&&!this.model&&!this.interacting){this.frames.rotation.y=time*.13;}
   this.effects?.update(time,{stage:this.stage,reveal:this.revealUniform?.value??0,inspecting:!this.presentation});
   if(this.effects)this.effects.setObservations(this.observations);
   this.controls.update();this.renderer.render(this.scene,this.camera);
  });
 }
 animate(target,vars,duration=.9){
  if(this.reduced||this.paused){Object.assign(target,vars);return;}
  const timeline=gsap.timeline({paused:true,defaults:{ease:'power3.out'}}).to(target,{...vars,duration});
  this.tweens.push({timeline,start:this.clock.time});
 }
 tickTweens(){this.tweens=this.tweens.filter(item=>{item.timeline.time(Math.max(0,this.clock.time-item.start),false);if(item.timeline.progress()>=1){item.timeline.kill();return false;}return true;});}
 finishTweens(){for(const item of this.tweens){item.timeline.progress(1);item.timeline.kill();}this.tweens=[];}
 setStage(stage,{stopped=false}={}){this.stage=stage;this.stopped=stopped;}
 setPaused(value){this.paused=!!value;}
 addFrame(url,event={}){
  if(this.model||this.observations.length>=36||this.disposed)return;
  const index=this.frameCount++,video=[0,1,2].includes(event.video_index)?event.video_index:Math.floor(index/12)%3;
  const local=event.ringIndex??this.observations.filter(m=>m.userData.video===video).length,pose=sphericalObservation(video,local);
  const target=new THREE.Vector3(...pose.position);
  const geometry=new THREE.PlaneGeometry(.047,.067),material=new THREE.MeshBasicMaterial({color:0xffffff,side:THREE.FrontSide,transparent:true,depthWrite:false,opacity:0});
  const mesh=new THREE.Mesh(geometry,material);mesh.userData={video,url,ringIndex:local};mesh.position.set(-.32,.1+video*.06,.15);mesh.rotation.set(-pose.latitude,pose.angle,0,'YXZ');
  const border=new THREE.Mesh(new THREE.PlaneGeometry(.051,.071),new THREE.MeshBasicMaterial({color:0xfdfdfe,side:THREE.DoubleSide,transparent:true,depthWrite:false,opacity:0}));border.position.z=-.0005;mesh.add(border);
  const backMaterial=material.clone(),back=new THREE.Mesh(new THREE.PlaneGeometry(.047,.067),backMaterial);back.position.z=-.001;back.rotation.y=Math.PI;mesh.add(back);this.animate(backMaterial,{opacity:.95},.6);this.animate(border.material,{opacity:.98},.6);
  this.frames.add(mesh);this.observations.push(mesh);this.animate(mesh.position,{x:target.x,y:target.y,z:target.z},.95);this.animate(material,{opacity:.95},.6);
  const generation=this.generation;
  new THREE.TextureLoader().load(url,texture=>{
   if(this.disposed||generation!==this.generation||mesh.userData.removed){texture.dispose();return;}
   texture.colorSpace=THREE.SRGBColorSpace;material.map=texture;backMaterial.map=texture;material.needsUpdate=true;backMaterial.needsUpdate=true;
   const aspect=texture.image.width/texture.image.height;mesh.scale.x=Math.min(1.65,aspect/(.047/.067));
  },undefined,()=>{material.opacity=.2;});
 }
 syncFrames(samples,jobId){
  if(this.model)return;
  const urls=new Set(samples.map(event=>'/reconstruction/'+jobId+'/'+event.artifact));
  this.observations=this.observations.filter(mesh=>{if(urls.has(mesh.userData.url))return true;mesh.userData.removed=true;this.frames.remove(mesh);this.disposeGroup(mesh);return false;});
  const existing=new Map(this.observations.map(m=>[m.userData.url,m])),indices=[0,0,0];
  for(const event of samples){const ringIndex=indices[event.video_index]++,url='/reconstruction/'+jobId+'/'+event.artifact,mesh=existing.get(url);if(!mesh)this.addFrame(url,{...event,ringIndex});else if(mesh.userData.ringIndex!==ringIndex){const pose=sphericalObservation(event.video_index,ringIndex);this.animate(mesh.position,{x:pose.position[0],y:pose.position[1],z:pose.position[2]},.6);mesh.rotation.set(-pose.latitude,pose.angle,0,'YXZ');mesh.userData.ringIndex=ringIndex;}}
 }
 async load(url,{clay=false,preserveCamera=false,reveal=true}={}){
  const generation=++this.generation;this.clearHair();
  const response=await fetch(url);if(!response.ok)throw new Error('真实模型预览暂时未就绪');
  const parsed=parseHeadGLB(await response.arrayBuffer());if(this.generation!==generation||this.disposed)return;
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(parsed.positions,3));geometry.setAttribute('normal',new THREE.BufferAttribute(parsed.normals,3));geometry.setAttribute('uv',new THREE.BufferAttribute(parsed.uv,2));geometry.setIndex(new THREE.BufferAttribute(parsed.indices,1));
  const blob=URL.createObjectURL(new Blob([parsed.image],{type:'image/png'}));let texture;
  try{texture=await new THREE.TextureLoader().loadAsync(blob);}catch(error){geometry.dispose();throw error;}finally{URL.revokeObjectURL(blob);}
  if(this.generation!==generation||this.disposed){geometry.dispose();texture.dispose();return;}
  this.finishTweens();this.clearModel();texture.colorSpace=THREE.SRGBColorSpace;texture.flipY=false;
  geometry.computeBoundingBox();const center=geometry.boundingBox.getCenter(new THREE.Vector3()),size=geometry.boundingBox.getSize(new THREE.Vector3());
  this.modelCenter=center;this.modelSize=size;this.texture=texture;this.revealUniform={value:reveal&&!this.reduced?-.12:1.05};
  this.photo=new THREE.MeshBasicMaterial({map:texture,side:THREE.DoubleSide});this.clay=new THREE.MeshStandardMaterial({color:0xe0e1e3,roughness:.85,side:THREE.DoubleSide});
  for(const material of [this.photo,this.clay]){
   material.onBeforeCompile=shader=>{
    shader.uniforms.uReveal=this.revealUniform;shader.uniforms.uMinY={value:center.y-size.y/2};shader.uniforms.uHeight={value:size.y||1};
    shader.vertexShader='varying float vScanHeight;uniform float uMinY,uHeight;\n'+shader.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nvScanHeight=(position.y-uMinY)/uHeight;');
    shader.fragmentShader='varying float vScanHeight;uniform float uReveal;\n'+shader.fragmentShader.replace('#include <clipping_planes_fragment>','#include <clipping_planes_fragment>\nif(vScanHeight>uReveal)discard;');
   };material.customProgramCacheKey=()=> 'spatial-head-reveal-v1';
  }
  this.model=new THREE.Mesh(geometry,clay?this.clay:this.photo);this.scene.add(this.model);
  if(this.effects){this.effects.setModel(geometry,center,size);this.effects.setObservations([]);}
  if(!preserveCamera){this.controls.target.copy(center);this.camera.position.copy(center).add(new THREE.Vector3(.06,.025,Math.max(size.y,size.x)*2.45));}
  this.controls.update();if(reveal&&!this.reduced)this.animate(this.revealUniform,{value:1.05},1.8);
  if(this.observations.length&&reveal&&!this.reduced&&!this.paused){this.frameExitAt=this.clock.time+1.8;this.animate(this.frames.scale,{x:1.1,y:1.1,z:1.1},1.6);this.frames.traverse(node=>{if(node.material)this.animate(node.material,{opacity:0},1.6);});}else this.clearFrames();
 }
 clearFrames(){this.disposeGroup(this.frames);this.frames.clear();this.observations=[];this.frames.rotation.set(0,0,0);this.frames.scale.setScalar(1);this.frameCount=0;this.frameExitAt=undefined;}
 clearModel(){if(this.model){this.scene.remove(this.model);this.model.geometry.dispose();this.photo?.dispose();this.clay?.dispose();this.texture?.dispose();this.model=null;}this.effects?.clearModel();}
 getPose(){return {position:this.camera.position.toArray(),target:this.controls.target.toArray()};}
 setPose(value){const pose=reviewPose(value);if(!pose)return false;this.camera.position.fromArray(pose.position);this.controls.target.fromArray(pose.target);this.controls.update();return true;}
 clearHair(){this.hairGeneration=(this.hairGeneration||0)+1;if(this.hair){this.scene.remove(this.hair);this.hair.geometry.dispose();this.hair.material.dispose();this.hair=null;}}
 async loadHair(url,{revisionId}={}){
  this.clearHair();const generation=this.hairGeneration,modelGeneration=this.generation;
  const response=await fetch(url);if(!response.ok)throw new Error('试戴发型暂时不可用');
  const data=await response.json();if(generation!==this.hairGeneration||modelGeneration!==this.generation||this.disposed)return false;
  const positions=reviewHairSegments(data,revisionId||decodeURIComponent(url.split('/').at(-1)));
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(positions,3));
  this.hair=new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color:0x645447,transparent:true,opacity:.9}));this.scene.add(this.hair);return true;
 }
 setClay(value){if(this.model)this.model.material=value?this.clay:this.photo;}
 setView(direction='front'){
  const center=this.modelCenter||new THREE.Vector3(0,.14,0),distance=Math.max(this.modelSize?.y||.3,this.modelSize?.x||.2)*2.45;
  const offsets={front:[0,0,1],side:[1,0,0],back:[0,0,-1],top:[0,1,.001]};
  this.controls.target.copy(center);this.camera.position.copy(center).add(new THREE.Vector3(...(offsets[direction]||offsets.front)).multiplyScalar(distance));this.controls.update();
 }
 reset(){this.setView('front');}
 disposeGroup(group){group.traverse(node=>{node.geometry?.dispose();if(node.material){node.material.map?.dispose();node.material.dispose();}});}
 dispose(){this.disposed=true;this.active=false;this.generation++;this.finishTweens();this.clearHair();this.clearFrames();this.clearModel();this.effects?.dispose();this.media.removeEventListener('change',this.motionChange);this.renderer.setAnimationLoop(null);this.resize.disconnect();this.controls.dispose();this.renderer.dispose();}
}
