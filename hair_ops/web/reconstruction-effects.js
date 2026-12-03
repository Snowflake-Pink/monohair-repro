import * as THREE from './vendor/three.module.js';
const INK=0x454d57,SILVER=0x9da6b1;
function line(points,color=INK,opacity=.2){return new THREE.Line(new THREE.BufferGeometry().setFromPoints(points),new THREE.LineBasicMaterial({color,transparent:true,opacity,depthWrite:false}));}
function circle(radius,y=0,count=160){return Array.from({length:count+1},(_,i)=>new THREE.Vector3(Math.sin(i/count*Math.PI*2)*radius,y,Math.cos(i/count*Math.PI*2)*radius));}
function dispose(node){node.traverse(n=>{n.geometry?.dispose();if(Array.isArray(n.material))n.material.forEach(m=>m.dispose());else n.material?.dispose();});}
/** Abstract acquisition apparatus; a face-shaped cloud exists only after a real mesh. */
export class ReconstructionEffects{
 constructor(scene){
  this.scene=scene;this.observationPosition=new THREE.Vector3();this.root=new THREE.Group();this.root.name='reconstruction-apparatus';scene.add(this.root);this.center=new THREE.Vector3(0,.13,0);this.extent=.28;this.parameters={intensity:1,mesh:0};
  const grid=new THREE.GridHelper(.64,32,0xa6afb9,0xc3c9d1);grid.material.transparent=true;grid.material.opacity=.28;grid.position.y=-.037;this.root.add(grid);
  this.orbits=new THREE.Group();this.root.add(this.orbits);
  for(let i=0;i<4;i++){const ring=line(circle(.18+i*.022),i%2?SILVER:INK,.19);ring.position.y=.13;ring.rotation.set(i===1?.68:i===2?1.15:0,0,i===3?.5:0);this.orbits.add(ring);}
  this.base=new THREE.Group();this.root.add(this.base);this.base.position.y=-.035;
  this.base.add(line(circle(.19),INK,.34),line(circle(.204),SILVER,.3),line(circle(.255),SILVER,.2));
  const ticks=[];for(let i=0;i<96;i++){const a=i/96*Math.PI*2,r=i%8===0?.236:.247;ticks.push(new THREE.Vector3(Math.sin(a)*r,0,Math.cos(a)*r),new THREE.Vector3(Math.sin(a)*.255,0,Math.cos(a)*.255));}
  this.base.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(ticks),new THREE.LineBasicMaterial({color:INK,transparent:true,opacity:.3})));
  this.scan=new THREE.Group();this.scan.add(line(circle(.195),INK,.38),line(circle(.199),SILVER,.24));
  const plane=new THREE.Mesh(new THREE.CircleGeometry(.194,72),new THREE.MeshBasicMaterial({color:0xffffff,transparent:true,opacity:.09,side:THREE.DoubleSide,depthWrite:false}));plane.rotation.x=-Math.PI/2;this.scan.add(plane);this.root.add(this.scan);
  const p=[],seeds=[];for(let i=0;i<1300;i++){const v=(i*.61803398875)%1,a=i*2.39996322973,r=.055+((i*37%997)/997)*.23;p.push(Math.sin(a)*r,(v-.5)*.46+.13,Math.cos(a)*r);seeds.push((i*73%991)/991);}
  this.particleMaterial=new THREE.ShaderMaterial({transparent:true,depthWrite:false,uniforms:{uTime:{value:0},uOpacity:{value:.5},uMode:{value:0},uColor:{value:new THREE.Color(INK)}},
   vertexShader:`attribute float seed;uniform float uTime;uniform float uMode;varying float vAlpha;void main(){vec3 p=position;float a=uTime*.18*(.35+seed);float c=cos(a),s=sin(a);p.xz=mat2(c,-s,s,c)*p.xz;float stream=fract(seed+uTime*.08);p.y=mix(p.y,-.025+stream*.35,uMode*.7);vAlpha=.25+.65*sin(stream*3.14159);vec4 mv=modelViewMatrix*vec4(p,1.);gl_Position=projectionMatrix*mv;gl_PointSize=clamp((1.+seed)*1.35/max(.5,-mv.z),1.,4.);}`,
   fragmentShader:`uniform float uOpacity;uniform vec3 uColor;varying float vAlpha;void main(){float r=length(gl_PointCoord-.5);if(r>.5)discard;gl_FragColor=vec4(uColor,(1.-smoothstep(.08,.5,r))*uOpacity*vAlpha);#include <tonemapping_fragment>\n#include <colorspace_fragment>}`.replace(';#include',';\n#include')});
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(p,3));geometry.setAttribute('seed',new THREE.Float32BufferAttribute(seeds,1));this.particles=new THREE.Points(geometry,this.particleMaterial);this.root.add(this.particles);
  const rayGeometry=new THREE.BufferGeometry();rayGeometry.setAttribute('position',new THREE.BufferAttribute(new Float32Array(36*18),3).setUsage(THREE.DynamicDrawUsage));rayGeometry.setDrawRange(0,0);
  this.rays=new THREE.LineSegments(rayGeometry,new THREE.LineBasicMaterial({color:0x6f7b89,transparent:true,opacity:.12,depthWrite:false}));this.rays.frustumCulled=false;this.root.add(this.rays);
 }
 setObservations(observations){
  const attribute=this.rays.geometry.attributes.position;let offset=0;for(const mesh of observations.slice(-36)){const p=mesh.getWorldPosition(this.observationPosition);for(let k=0;k<3;k++){attribute.setXYZ(offset/3,p.x,p.y,p.z);attribute.setXYZ(offset/3+1,(k-1)*.018,.11+k*.025,0);offset+=6;}}
  attribute.needsUpdate=true;this.rays.geometry.setDrawRange(0,offset/3);
 }
 setModel(geometry,center,size){
  this.clearModel();this.center.copy(center);this.extent=Math.max(size.y,.15);
  this.modelGroup=new THREE.Group();this.scene.add(this.modelGroup);
  this.wire=new THREE.LineSegments(new THREE.WireframeGeometry(geometry),new THREE.LineBasicMaterial({color:0x465260,transparent:true,opacity:0,depthWrite:false}));this.modelGroup.add(this.wire);
  const source=geometry.attributes.position.array,stride=Math.max(1,Math.ceil(source.length/3/10000)),points=[];
  for(let i=0;i<source.length;i+=stride*3)points.push(source[i],source[i+1],source[i+2]);
  this.pointMaterial=new THREE.ShaderMaterial({transparent:true,depthWrite:false,uniforms:{uReveal:{value:0},uMin:{value:center.y-size.y/2},uHeight:{value:size.y||1},uOpacity:{value:0},uColor:{value:new THREE.Color(0x3e4c5d)}},
   vertexShader:`varying float vHeight;uniform float uMin,uHeight;void main(){vHeight=(position.y-uMin)/uHeight;vec4 mv=modelViewMatrix*vec4(position,1.);gl_Position=projectionMatrix*mv;gl_PointSize=2.2/max(.5,-mv.z);}`,
   fragmentShader:`varying float vHeight;uniform float uReveal,uOpacity;uniform vec3 uColor;void main(){if(vHeight>uReveal||length(gl_PointCoord-.5)>.48)discard;gl_FragColor=vec4(uColor,uOpacity);\n#include <tonemapping_fragment>\n#include <colorspace_fragment>}`});
  const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(points,3));this.modelGroup.add(new THREE.Points(g,this.pointMaterial));
 }
 update(time,{stage='extract',reveal=1,inspecting=false}={}){
  this.root.visible=!inspecting;const isMesh=!!this.modelGroup;
  this.orbits.rotation.y=time*.09;this.base.rotation.y=-time*.022;
  this.scan.position.y=this.center.y+Math.sin(time*.9)*this.extent*.53;
  this.scan.scale.setScalar(isMesh?.82:1);this.scan.position.x=this.center.x;this.scan.position.z=this.center.z;
  this.particleMaterial.uniforms.uTime.value=time;this.particleMaterial.uniforms.uMode.value=['mask','reconstruct'].includes(stage)?1:0;
  this.particleMaterial.uniforms.uOpacity.value=(isMesh?.12:.4)*this.parameters.intensity;
  this.rays.visible=!isMesh||reveal<.9;this.rays.material.opacity=.12*(isMesh?Math.max(0,1-reveal):1);this.orbits.visible=!isMesh;
  this.scan.visible=!inspecting&&!['completed','upload'].includes(stage);
  if(isMesh){const fade=inspecting?0:Math.max(0,1-reveal);this.wire.material.opacity=fade*.48;this.pointMaterial.uniforms.uOpacity.value=fade*.85;this.pointMaterial.uniforms.uReveal.value=Math.min(1,reveal+.25);}
 }
 clearModel(){if(this.modelGroup){this.scene.remove(this.modelGroup);dispose(this.modelGroup);this.modelGroup=null;}}
 dispose(){this.clearModel();this.scene.remove(this.root);dispose(this.root);}
}
