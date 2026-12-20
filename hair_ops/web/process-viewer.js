import * as THREE from './vendor/three.module.js';
import {buildProcess,operationAt,sampleOperation,clamp,smooth,unit} from './process-core.mjs';
import {strandDisplayOrder,strandLineIndices,strandsForDensity} from './strand-render-core.mjs';
import {DenseProcessHair} from './dense-process-hair.js';

const v=a=>new THREE.Vector3(...a);
const skin=(color,metalness=0,roughness=.5)=>new THREE.MeshStandardMaterial({color,metalness,roughness});
function free(object){object.removeFromParent();object.traverse(n=>{n.geometry?.dispose();if(Array.isArray(n.material))n.material.forEach(m=>m.dispose());else n.material?.dispose();});}
function layer(object,number){object.traverse(n=>n.layers.set(number));return object;}

function scissors() {
  const root=new THREE.Group(),steel=skin(0xd5e7eb,.85,.23),gold=skin(0xe7ae64,.55,.27),blades=[];
  for(const side of [-1,1]) {
    const arm=new THREE.Group(),shape=new THREE.Shape();shape.moveTo(-.004,-.003);shape.lineTo(.081,-.002);shape.lineTo(.093,0);shape.lineTo(.077,.005);shape.lineTo(-.004,.004);shape.closePath();
    const blade=new THREE.Mesh(new THREE.ExtrudeGeometry(shape,{depth:.0015,bevelEnabled:true,bevelSize:.00035,bevelThickness:.0003,bevelSegments:1,steps:1}),steel);blade.position.z=side*.001;arm.add(blade);
    const shank=new THREE.Mesh(new THREE.BoxGeometry(.04,.005,.003),steel);shank.position.set(-.018,side*.004,0);shank.rotation.z=-side*.16;arm.add(shank);
    const ring=new THREE.Mesh(new THREE.TorusGeometry(.012,.0026,10,32),gold);ring.position.set(-.049,side*.010,0);ring.scale.y=1.16;arm.add(ring);root.add(arm);blades.push(arm);
  }
  const pivot=new THREE.Mesh(new THREE.CylinderGeometry(.004,.004,.005,20),gold);pivot.rotation.x=Math.PI/2;root.add(pivot);root.userData.blades=blades;
  return layer(root,1);
}
function curlingIron() {
  const root=new THREE.Group(),body=new THREE.Group(),metal=skin(0xc4a884,.8,.26),dark=skin(0x20353c,.35,.35),accent=skin(0x80d6bd,.5,.3);
  const barrel=new THREE.Mesh(new THREE.CylinderGeometry(1,1,1,40),metal);body.add(barrel);
  const handle=new THREE.Mesh(new THREE.CylinderGeometry(.010,.013,.072,24),dark);body.add(handle);
  const collar=new THREE.Mesh(new THREE.TorusGeometry(1,.10,8,32),accent);collar.rotation.x=Math.PI/2;body.add(collar);
  const clampMesh=new THREE.Mesh(new THREE.BoxGeometry(.003,1,.008),dark);body.add(clampMesh);
  const button=new THREE.Mesh(new THREE.SphereGeometry(.004,12,8),accent);body.add(button);
  root.add(body);root.userData={barrel,handle,collar,clampMesh,button,body};return layer(root,1);
}
function dyeBrush() {
  const root=new THREE.Group(),body=skin(0x263c45,.25,.4),accent=skin(0xbba1df,.35,.35),pigment=skin(0x55b8db,.05,.5);
  const handle=new THREE.Mesh(new THREE.BoxGeometry(.008,.065,.006),body);handle.position.y=-.046;root.add(handle);
  const grip=new THREE.Mesh(new THREE.BoxGeometry(.009,.022,.007),accent);grip.position.y=-.048;root.add(grip);
  const head=new THREE.Mesh(new THREE.BoxGeometry(.032,.014,.005),body);head.position.y=-.007;root.add(head);
  for(let i=0;i<11;i++){
    const bristle=new THREE.Mesh(new THREE.BoxGeometry(.0023,.017,.003),pigment);
    bristle.position.set((i-5)*.0027,.008,-.001);root.add(bristle);
  }
  root.userData={pigment};return layer(root,1);
}
function lineGeometry(positions,indices) {
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(positions,3).setUsage(THREE.DynamicDrawUsage));if(indices)geometry.setIndex(indices);return geometry;
}

export class ProcessPlayer {
  constructor(scene,onUpdate) {
    this.root=new THREE.Group();this.root.name='Operation choreography';scene.add(this.root);this.root.visible=false;
    this.scene=scene;this.onUpdate=onUpdate;this.playing=false;this.time=0;this.speed=1;this.enabled=false;
    this.density=100;
    this.showTail=track=>this.display.rank[track.sampleIndex]<this.visibleCount;
    this.scissors=scissors();this.iron=curlingIron();this.brush=dyeBrush();this.root.add(this.scissors,this.iron,this.brush);
    this.detailCamera=new THREE.OrthographicCamera(-.1,.1,.08,-.08,.001,3);this.detailCamera.layers.set(1);this.detailCamera.up.set(0,0,1);
  }
  setData(descriptor,arrays,plan,manifest) {
    this.denseHair?.clear();
    this.display=strandDisplayOrder(arrays.strand_ids);
    this.totalStrands=descriptor.total_strands;
    const dense=arrays.strand_ids.length>12000;
    this.denseHair=dense?new DenseProcessHair(this.root,descriptor,arrays,this.display.order):null;
    const toolSamples=dense?this.display.order.subarray(0,2000):null;
    this.process=buildProcess(descriptor,arrays,plan,manifest,toolSamples);this.time=0;this.playing=false;this.operation=null;this.dirty=true;
    this.update();return this.process;
  }
  setDensity(percent) {
    this.density=percent;
    if(!this.display||!this.hair)return;
    this.visibleCount=Math.min(this.display.order.length,strandsForDensity(this.totalStrands,percent));
    if(this.denseHair)this.denseHair.setVisibleCount(this.visibleCount);
    else this.hair.geometry.setDrawRange(0,this.hairEnds[this.visibleCount]);
    this.dirty=true;
  }
  setEnabled(enabled) {
    this.enabled=enabled;this.root.visible=enabled;this.dirty=true;
    if(!enabled){
      this.playing=false;
      this.denseHair?.clear();
      if(this.denseHair)this.operation=null;
      return;
    }
    this.update();
  }
  play(){if(!this.process)return;if(this.time>=this.process.duration)this.time=0;this.playing=true;this.dirty=true;}
  pause(){this.playing=false;this.dirty=true;this.update();}
  seek(seconds){if(!this.process)return;this.time=clamp(seconds,0,this.process.duration);this.dirty=true;this.update();}
  tick(dt){if(this.enabled&&this.playing){this.time=Math.min(this.process.duration,this.time+Math.min(dt,.06)*this.speed);if(this.time>=this.process.duration)this.playing=false;this.dirty=true;}if(this.enabled&&this.dirty)this.update();}
  rebuild(operation) {
    for(const object of [this.hair,this.tails,this.focus,this.guide])if(object)free(object);
    this.operation=operation;
    const positions=new Float32Array(operation.vertexCount*3);
    const hairGeometry=lineGeometry(positions);
    hairGeometry.setAttribute('color',new THREE.BufferAttribute(new Float32Array(positions.length),3).setUsage(THREE.DynamicDrawUsage));
    if(this.denseHair)this.denseHair.setOperation(operation,this.process.center);
    else {
      const offsets=Uint32Array.from([...operation.tracks.map(track=>track.offset),operation.vertexCount]);
      const {indices,ends}=strandLineIndices(offsets,this.display.order);
      this.hairEnds=ends;
      hairGeometry.setIndex(new THREE.BufferAttribute(indices,1));
    }
    this.hair=new THREE.LineSegments(hairGeometry,new THREE.LineBasicMaterial({color:0xffffff,vertexColors:true,transparent:true,opacity:.95}));this.hair.frustumCulled=false;this.root.add(this.hair);
    this.hair.visible=!this.denseHair;
    this.setDensity(this.density);
    this.tailPositions=new Float32Array(Math.max(1,operation.tracks.filter(t=>t.changed).length)*40*2*3);
    const tailGeometry=lineGeometry(this.tailPositions);tailGeometry.setAttribute('color',new THREE.BufferAttribute(new Float32Array(this.tailPositions.length),3).setUsage(THREE.DynamicDrawUsage));
    this.tails=new THREE.LineSegments(tailGeometry,new THREE.LineBasicMaterial({color:0xffffff,vertexColors:true,transparent:true,opacity:.87}));this.tails.frustumCulled=false;this.root.add(this.tails);
    const focusPositions=new Float32Array(5*180*6*3),focusIndices=[];
    for(let strand=0;strand<5;strand++)for(let j=0;j<179;j++)for(let r=0;r<6;r++) {
      const a=(strand*180+j)*6+r,b=(strand*180+j)*6+(r+1)%6,c=a+6,d=b+6;focusIndices.push(a,b,c,b,d,c);
    }
    const focusGeometry=lineGeometry(focusPositions,focusIndices);focusGeometry.computeVertexNormals();
    focusGeometry.setAttribute('color',new THREE.BufferAttribute(new Float32Array(focusPositions.length),3));
    this.focus=new THREE.Mesh(focusGeometry,new THREE.MeshBasicMaterial({color:0xffffff,vertexColors:true}));this.focus.frustumCulled=false;layer(this.focus,1);this.root.add(this.focus);
    if(!operation.isPerm&&!operation.isDye&&operation.groups.length) {
      const cutPoints=operation.groups.map(g=>v(g.representative.cutPoint));
      const geometry=new THREE.BufferGeometry().setFromPoints(cutPoints),material=new THREE.LineDashedMaterial({color:0x87d9cc,dashSize:.006,gapSize:.004,transparent:true,opacity:.7});
      this.guide=new THREE.Line(geometry,material);this.guide.computeLineDistances();this.root.add(this.guide);
    }
  }
  update() {
    if(!this.process||!this.enabled)return;
    const current=operationAt(this.process,this.time),operation=current.operation;
    if(operation!==this.operation)this.rebuild(operation);
    this.denseHair?.update(operation,current.local);
    const positions=this.hair.geometry.attributes.position.array;
    const result=sampleOperation(operation,current.local,positions,this.tailPositions,this.hair.geometry.attributes.color.array,this.tails.geometry.attributes.color.array,this.showTail);
    this.hair.geometry.attributes.color.needsUpdate=true;this.tails.geometry.attributes.color.needsUpdate=true;
    this.hair.geometry.attributes.position.needsUpdate=true;this.tails.geometry.attributes.position.needsUpdate=true;this.tails.geometry.setDrawRange(0,result.tailCount);
    const {phase,active}=result;
    const showTool=!!active&&!current.complete&&current.local<operation.intro+operation.groups.length*operation.interval;
    const showFocus=showTool&&this.visibleCount>0;
    this.scissors.visible=showTool&&!operation.isPerm&&!operation.isDye;this.iron.visible=showTool&&operation.isPerm;this.brush.visible=showTool&&operation.isDye;this.focus.visible=showFocus;
    if(this.guide)this.guide.visible=!current.complete;
    this.focusPoint=null;
    if(active&&showTool) {
      if(showFocus)this.updateFocus(operation,phase.group,active,positions);
      if(operation.isDye)this.positionBrush(active,phase.u);else if(operation.isPerm)this.positionIron(active,phase.u);else this.positionScissors(active,phase.u);
    }
    this.dirty=false;this.onUpdate?.({...current,phase,active,time:this.time,duration:this.process.duration,playing:this.playing,showTool,showFocus});
  }
  updateFocus(operation,groupIndex,active,positions) {
    const group=operation.groups[groupIndex]||[],focus=group.slice().sort((a,b)=>{
      const ac=operation.isPerm?a.rod.anchor:a.cutPoint,bc=operation.isPerm?b.rod.anchor:b.cutPoint,p=operation.isPerm?active.rod.anchor:active.cutPoint;
      return ac.reduce((s,x,k)=>s+(x-p[k])**2,0)-bc.reduce((s,x,k)=>s+(x-p[k])**2,0);
    }).slice(0,5);
    const output=this.focus.geometry.attributes.position.array,colors=this.focus.geometry.attributes.color.array;
    // Fixed topology and preallocated buffers avoid allocating meshes per frame.
    for(let strand=0;strand<5;strand++) {
      const track=focus[strand]||active;
      for(let j=0;j<180;j++) {
        const index=Math.min(j,track.n-1),next=Math.min(index+1,track.n-1),prev=Math.max(0,index-1),base=(track.offset+index)*3;
        const tangent=unit([0,1,2].map(k=>positions[(track.offset+next)*3+k]-positions[(track.offset+prev)*3+k]));
        const n=unit(Math.abs(tangent[2])<.9?[-tangent[1],tangent[0],0]:[1,0,0]),b=[tangent[1]*n[2]-tangent[2]*n[1],tangent[2]*n[0]-tangent[0]*n[2],tangent[0]*n[1]-tangent[1]*n[0]];
        for(let r=0;r<6;r++)for(let k=0;k<3;k++){const at=((strand*180+j)*6+r)*3+k;output[at]=positions[base+k]+.00042*(Math.cos(r*Math.PI/3)*n[k]+Math.sin(r*Math.PI/3)*b[k]);colors[at]=this.hair.geometry.attributes.color.array[base+k];}
      }
    }
    this.focus.geometry.attributes.position.needsUpdate=true;
    this.focus.geometry.attributes.color.needsUpdate=true;
  }
  positionScissors(track,u) {
    const p=v(track.cutPoint),radial=v([p.x-this.process.center[0],p.y-this.process.center[1],0]).normalize();
    if(radial.lengthSq()<.1)radial.set(0,-1,0);
    const forward=new THREE.Vector3(-radial.y,radial.x,0),across=new THREE.Vector3(0,0,-1),normal=new THREE.Vector3().crossVectors(forward,across).normalize();
    this.scissors.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(forward,across,normal));
    const previous=this.operation.groups[Math.max(0,track.group-1)].representative.cutPoint;
    this.scissors.position.copy(v(previous).lerp(p,smooth(u/.24))).addScaledVector(forward,-.045).addScaledVector(radial,.045*(1-smooth(u/.22)));
    const opening=.035+.35*(.5+.5*Math.cos(2*Math.PI*u));this.scissors.userData.blades.forEach((blade,i)=>blade.rotation.z=opening*(i?1:-1));
    this.focusPoint=p;
    this.detailCamera.position.copy(p).addScaledVector(normal,.32).add(new THREE.Vector3(0,0,.015));
    const look=p.clone().addScaledVector(forward,-.024);this.detailCamera.lookAt(look);
    this.setDetailScale(.20);
  }
  positionIron(track,u) {
    const rod=track.rod,{barrel,handle,collar,clampMesh,button,body}=this.iron.userData;
    const length=Math.max(.075,Math.min(.15,Math.abs(new THREE.Vector3(...rod.tangent).dot(v(rod.axis))*(rod.hi-rod.lo))+.04));
    barrel.scale.set(rod.radius,length,rod.radius);handle.position.y=-length/2-.036;
    collar.scale.setScalar(rod.radius*1.08);collar.position.y=-length/2;
    clampMesh.scale.y=length*.84;clampMesh.position.set(rod.radius+.002,0,0);button.position.set(.011,-length/2-.02,0);
    this.iron.quaternion.setFromUnitVectors(new THREE.Vector3(0,1,0),v(rod.axis));
    body.rotation.y=-smooth((u-.12)/.36)*Math.PI*2*Math.max(.5,rod.turns)*(this.operation.handedness??1);
    const withdrawal=(1-smooth(u/.12))+smooth((u-.74)/.25);
    this.iron.position.copy(v(rod.center)).addScaledVector(v(rod.normal),-.10*withdrawal);
    this.focusPoint=v(rod.anchor);
    const direction=v(rod.normal).multiplyScalar(-1).addScaledVector(v(rod.axis),.65).add(new THREE.Vector3(0,0,.25)).normalize();
    this.detailCamera.position.copy(v(rod.center)).addScaledVector(direction,.32);this.detailCamera.lookAt(v(rod.center).addScaledVector(v(rod.axis),-.016));
    this.setDetailScale(Math.max(.125,rod.radius*5.2));
  }
  positionBrush(track,u) {
    const progress=clamp(clamp((u-.08)/.75)*1.18-.09,0,1),at=progress*(track.n-1),index=Math.min(track.n-2,Math.floor(at)),t=at-index;
    const positions=this.hair.geometry.attributes.position.array,base=(track.offset+index)*3;
    const a=v(Array.from(positions.subarray(base,base+3))),b=v(Array.from(positions.subarray(base+3,base+6))),p=a.clone().lerp(b,t);
    const tangent=b.clone().sub(a).normalize();if(tangent.lengthSq()<.01)tangent.set(0,0,-1);
    const outward=v(track.normal).addScaledVector(tangent,-v(track.normal).dot(tangent));
    if(outward.lengthSq()<.001)outward.set(p.x-this.process.center[0],p.y-this.process.center[1],.03).addScaledVector(tangent,-outward.dot(tangent));
    if(outward.lengthSq()<.001)outward.crossVectors(tangent,Math.abs(tangent.z)<.9?new THREE.Vector3(0,0,1):new THREE.Vector3(1,0,0));
    outward.normalize();const across=new THREE.Vector3().crossVectors(tangent,outward).normalize();outward.crossVectors(across,tangent).normalize();
    this.brush.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(across,tangent,outward));
    const approach=(1-smooth(u/.12))+smooth((u-.85)/.15);
    this.brush.position.copy(p).addScaledVector(tangent,-.016).addScaledVector(outward,.004+approach*.045);
    this.brush.userData.pigment.color.set(this.operation.color);
    this.focusPoint=p;
    this.detailCamera.position.copy(p).addScaledVector(outward,.24).addScaledVector(across,.045);this.detailCamera.lookAt(p);
    this.setDetailScale(.14);
  }
  setDetailScale(width){this.detailCamera.left=-width/2;this.detailCamera.right=width/2;this.detailCamera.top=width*.39;this.detailCamera.bottom=-width*.39;this.detailCamera.updateProjectionMatrix();}
  renderDetail(renderer,width,height,size) {
    if(!this.enabled||!this.focusPoint||!this.visibleCount)return;
    const insetWidth=size.width,insetHeight=size.height,x=width-insetWidth-18,y=46;
    renderer.setViewport(x,y,insetWidth,insetHeight);renderer.setScissor(x,y,insetWidth,insetHeight);renderer.setClearColor(0x142126,1);renderer.clear();renderer.render(this.scene,this.detailCamera);renderer.setClearColor(0x000000,0);
  }
}
