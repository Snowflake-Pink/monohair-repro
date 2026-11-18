"""Export a dense appearance inspection; full editable curves remain in .hair."""
from pathlib import Path
import sys,json,shutil
import numpy as np
import trimesh
BASE=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(BASE))
from check_hair_contact import read_monohair
OUT=BASE/'outputs/me_long_wavy'

def main():
 counts,p=read_monohair(OUT/'long_wavy_fitted.hair');off=np.r_[0,np.cumsum(counts,dtype=np.int64)]
 ids=np.sort(np.random.default_rng(31).choice(len(counts),min(22000,len(counts)),replace=False))
 q=np.concatenate([p[off[i]:off[i+1]] for i in ids]);ends=np.r_[0,np.cumsum(counts[ids],dtype=np.int64)]
 a=np.arange(len(q)-1,dtype=np.uint32);a=a[~np.isin(a,ends[1:-1]-1)];indices=np.column_stack([a,a+1]).reshape(-1)
 m=trimesh.load(BASE/'outputs/me_anatomical_head/head.obj',process=False)
 arrays={'head_v':np.asarray(m.vertices,dtype='<f4'),'head_f':np.asarray(m.faces,dtype='<u4'),
         'head_uv':np.asarray(m.visual.uv,dtype='<f4'),'hair_v':q.astype('<f4'),'hair_i':indices.astype('<u4')}
 records={}
 with (OUT/'dense_preview.bin').open('wb') as f:
  for name,value in arrays.items():
   padding=(-f.tell())%16;f.write(b'\0'*padding);records[name]={'offset':f.tell(),'count':int(value.size),'dtype':value.dtype.str};f.write(value.tobytes())
 (OUT/'dense_preview.json').write_text(json.dumps({'arrays':records,'displayed_strands':len(ids),'total_strands':len(counts)}))
 shutil.copyfile(BASE/'outputs/me_anatomical_head/head_texture.png',OUT/'head_texture.png')
 vendor=BASE.parent/'monohair-repro/hair_ops/web/vendor'
 for name in ['three.module.js','three.core.js','OrbitControls.js','THREE-LICENSE.txt']:shutil.copyfile(vendor/name,OUT/name)
 (OUT/'viewer.html').write_text(HTML)
 print('dense preview',len(ids),'strands',len(q),'points',flush=True)

HTML='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>本人头部 · 长卷发移植</title><style>
body{margin:0;background:#e7e5df;color:#26282b;font:15px system-ui}header{position:absolute;z-index:2;top:22px;left:28px}h1{font-size:23px;margin:0 0 8px}p{margin:5px 0;color:#5b5b5b}nav{position:absolute;bottom:28px;left:28px;z-index:2;display:flex;gap:8px;flex-wrap:wrap}button,a{background:#fff9;border:1px solid #bfbfbf;border-radius:7px;padding:10px 17px;color:#26282b;text-decoration:none;font:inherit;cursor:pointer}canvas{display:block;width:100vw;height:100vh}#status{position:absolute;right:24px;bottom:30px;pointer-events:none;color:#666;font-size:12px}</style>
<header><h1>本人头部 + 长卷发</h1><p>big_wavy1 假发重建样例移植 · 非本人头发重建</p><p>拖动旋转 · 滚轮缩放 · 裸头壳与发际线含估计</p></header><nav><button id="front">正面</button><button id="side">侧面</button><button id="back">背面</button><button id="top">俯视</button><button id="toggle">显示 / 隐藏头发</button><a href="http://127.0.0.1:8771/workbench.html">进入剪烫染工作台 ↗</a></nav><div id="status">正在载入…</div>
<script type="importmap">{"imports":{"three":"./three.module.js"}}</script><script type="module">
import * as THREE from './three.module.js';import {OrbitControls} from './OrbitControls.js';
const d=await(await fetch('./dense_preview.json')).json(),b=await(await fetch('./dense_preview.bin')).arrayBuffer(),a={};for(const[k,v]of Object.entries(d.arrays))a[k]=new (v.dtype==='<f4'?Float32Array:Uint32Array)(b,v.offset,v.count);
const scene=new THREE.Scene();scene.background=new THREE.Color(0xe7e5df);const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,1.8));document.body.prepend(renderer.domElement);renderer.outputColorSpace=THREE.SRGBColorSpace;
const camera=new THREE.PerspectiveCamera(32,1,.001,10),controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;camera.up.set(0,1,0);
const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.BufferAttribute(a.head_v,3));g.setAttribute('uv',new THREE.BufferAttribute(a.head_uv,2));g.setIndex(new THREE.BufferAttribute(a.head_f,1));g.computeVertexNormals();const texture=await new THREE.TextureLoader().loadAsync('./head_texture.png');texture.colorSpace=THREE.SRGBColorSpace;const head=new THREE.Mesh(g,new THREE.MeshBasicMaterial({map:texture,side:THREE.DoubleSide}));scene.add(head);
const hg=new THREE.BufferGeometry();hg.setAttribute('position',new THREE.BufferAttribute(a.hair_v,3));hg.setIndex(new THREE.BufferAttribute(a.hair_i,1));const hair=new THREE.LineSegments(hg,new THREE.LineBasicMaterial({color:0x34251f}));scene.add(hair);
const box=new THREE.Box3().setFromBufferAttribute(hg.attributes.position);box.union(new THREE.Box3().setFromObject(head));const c=box.getCenter(new THREE.Vector3()),s=box.getSize(new THREE.Vector3());controls.target.copy(c);const radius=Math.max(s.x,s.y,s.z)/2;let direction=new THREE.Vector3(0,0,1);
function fit(){renderer.setSize(innerWidth,innerHeight);camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();const dist=radius/Math.sin(THREE.MathUtils.degToRad(16))*Math.max(1,1/camera.aspect)*1.2;camera.position.copy(c).addScaledVector(direction,dist);controls.update();}fit();addEventListener('resize',fit);
for(const[id,v]of Object.entries({front:[0,0,1],side:[1,0,0],back:[0,0,-1],top:[0,1,.001]}))document.getElementById(id).onclick=()=>{direction.set(...v).normalize();fit();};document.getElementById('toggle').onclick=()=>{hair.visible=!hair.visible;};document.getElementById('status').textContent=`显示 ${d.displayed_strands.toLocaleString()} 根 / 完整 ${d.total_strands.toLocaleString()} 根；造型预览，未求解发丝碰撞`;
renderer.setAnimationLoop(()=>{controls.update();renderer.render(scene,camera);});
</script></html>'''
if __name__=='__main__':main()
