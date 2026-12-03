"""Self-contained WebGL viewer; opens offline, no CDN or installation."""
import base64
import json
import io
from pathlib import Path
import numpy as np
from PIL import Image
from geometry import vertex_normals


def write_viewer(path, models, face_texture=None, face_uv=None, model_textures=None,
                 default_model='face', model_labels=None, model_normals=None):
    def encode(array, dtype):
        return base64.b64encode(np.ascontiguousarray(array, dtype=dtype).tobytes()).decode()
    data = {}
    model_textures = dict(model_textures or {})
    if face_texture is not None and face_uv is not None:
        model_textures['face'] = (face_texture, face_uv)
    for name, vertices, faces, colors in models:
        center = (vertices.min(0) + vertices.max(0)) / 2
        span = float(np.ptp(vertices, axis=0).max()) * 1.25
        normals = np.asarray((model_normals or {}).get(name, vertex_normals(vertices, faces)))
        if np.median(normals[vertices[:, 2] > np.quantile(vertices[:, 2], .7), 2]) < 0:
            normals = -normals
        data[name] = dict(v=encode(vertices - center, '<f4'), n=encode(normals, '<f4'),
                          c=encode(np.asarray(colors) / 255, '<f4'), f=encode(faces, '<u4'), span=span)
        if name in model_textures:
            texture, texture_uv = model_textures[name]
            if np.shape(texture_uv) != (len(vertices), 2):
                raise ValueError('Face UVs must match the face vertices.')
            png = io.BytesIO()
            Image.fromarray(np.asarray(texture, dtype=np.uint8)).save(png, format='PNG')
            data[name].update(uv=encode(texture_uv, '<f4'),
                              texture='data:image/png;base64,' + base64.b64encode(png.getvalue()).decode())
    html = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>面部重建 · 课程展示</title><style>
*{box-sizing:border-box}body{margin:0;background:#eef1f5;color:#172437;font:15px system-ui,sans-serif}header{padding:24px 32px 16px;background:#fff;border-bottom:1px solid #dce2e9}h1{font-size:24px;margin:0 0 8px}p{margin:8px 0;color:#5d6b7d;line-height:1.6}.bar{padding:14px 32px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}select,button{font:inherit;padding:9px 14px;border:1px solid #c7d0dd;border-radius:9px;background:white;color:#172437;cursor:pointer}canvas{display:block;width:100%;height:calc(100vh - 240px);min-height:380px;touch-action:none}.note{padding:12px 32px;font-size:13px}#error{color:#b31d28}</style>
<header><h1>面部重建 · 课程展示</h1><p>拖动旋转，滚轮缩放。人脸为单目模型估计；完整头部与头皮包含模板先验。</p></header>
<div class="bar"><label>模型 <select id="model">__OPTIONS__</select></label><button id="material">切换白模 / 颜色</button><button id="reset">恢复正面</button><button id="below">鼻底视角</button><button id="spin">自动旋转</button><span id="stats"></span></div>
<canvas id="view"></canvas><p class="note">眼距默认按 63 mm 归一化，仅用于展示比例。纹理来自源照片投影，包含原图光照和眼镜等遮挡物；当前未与真实发丝资产完成对齐。<span id="error"></span></p>
<script>const DATA=__DATA__;
const DEFAULT_MODEL=__DEFAULT__;
const canvas=document.querySelector('#view'), gl=canvas.getContext('webgl2',{antialias:true});
if(!gl){document.querySelector('#error').textContent='此浏览器不支持 WebGL2，请使用 Chrome / Safari。';throw new Error('WebGL2 unavailable')}
const vs=`#version 300 es
in vec3 pos;in vec3 normal;in vec3 color;in vec2 texcoord;uniform float yaw;uniform float pitch;uniform vec2 scale;out vec3 col;out vec3 n;out vec2 uv;
void main(){float a=cos(yaw),b=sin(yaw),c=cos(pitch),d=sin(pitch);mat3 ry=mat3(a,0,-b,0,1,0,b,0,a);mat3 rx=mat3(1,0,0,0,c,d,0,-d,c);vec3 p=rx*ry*pos;n=rx*ry*normal;col=color;uv=texcoord;gl_Position=vec4(p.x*scale.x,p.y*scale.y,-p.z*scale.y*.3,1);}`;
const fs=`#version 300 es
precision highp float;in vec3 col;in vec3 n;in vec2 uv;uniform bool clay;uniform bool useTexture;uniform sampler2D photo;out vec4 outColor;
void main(){float s=.42+.58*max(dot(normalize(n),normalize(vec3(-.35,.5,1))),0.);vec3 base=useTexture?texture(photo,uv).rgb:col;vec3 c=clay?vec3(.73,.77,.83)*s:base*(.78+.22*s);outColor=vec4(c,1);}`;
function shader(type,src){const s=gl.createShader(type);gl.shaderSource(s,src);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s));return s}
const p=gl.createProgram();gl.attachShader(p,shader(gl.VERTEX_SHADER,vs));gl.attachShader(p,shader(gl.FRAGMENT_SHADER,fs));gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(p));gl.useProgram(p);gl.enable(gl.DEPTH_TEST);gl.clearColor(.93,.95,.97,1);
const U={};for(const k of ['yaw','pitch','scale','clay','useTexture','photo'])U[k]=gl.getUniformLocation(p,k);
gl.uniform1i(U.photo,0);const textures={};
for(const [name,data] of Object.entries(DATA)){if(!data.texture)continue;const record={texture:gl.createTexture(),ready:false};textures[name]=record;const img=new Image();img.onload=()=>{gl.bindTexture(gl.TEXTURE_2D,record.texture);gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL,true);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGB,gl.RGB,gl.UNSIGNED_BYTE,img);for(const key of [gl.TEXTURE_MIN_FILTER,gl.TEXTURE_MAG_FILTER])gl.texParameteri(gl.TEXTURE_2D,key,gl.LINEAR);for(const key of [gl.TEXTURE_WRAP_S,gl.TEXTURE_WRAP_T])gl.texParameteri(gl.TEXTURE_2D,key,gl.CLAMP_TO_EDGE);record.ready=true};img.onerror=()=>document.querySelector('#error').textContent='纹理加载失败';img.src=data.texture}
function decode(s,T){return new T(Uint8Array.from(atob(s),c=>c.charCodeAt(0)).buffer)}
let yaw=0,pitch=0,zoom=1,clay=false,spin=false,current,currentName,count=0,drag=false,last=[];const buffers=[];
function attr(name,array,size=3){const b=gl.createBuffer();buffers.push(b);gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,array,gl.STATIC_DRAW);const a=gl.getAttribLocation(p,name);gl.enableVertexAttribArray(a);gl.vertexAttribPointer(a,size,gl.FLOAT,false,0,0)}
function model(name){for(const b of buffers)gl.deleteBuffer(b);buffers.length=0;currentName=name;current=DATA[name];const v=decode(current.v,Float32Array);attr('pos',v);attr('normal',decode(current.n,Float32Array));attr('color',decode(current.c,Float32Array));attr('texcoord',current.uv?decode(current.uv,Float32Array):new Float32Array(v.length/3*2),2);const f=decode(current.f,Uint32Array),b=gl.createBuffer();buffers.push(b);gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,b);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,f,gl.STATIC_DRAW);count=f.length;document.querySelector('#stats').textContent=`${v.length/3} 个顶点 · ${f.length/3} 个三角面`;yaw=pitch=0;zoom=1;clay=!current.texture&&name!=='face'}
document.querySelector('#model').onchange=e=>model(e.target.value);document.querySelector('#material').onclick=()=>clay=!clay;document.querySelector('#reset').onclick=()=>{yaw=pitch=0;zoom=1};document.querySelector('#spin').onclick=()=>spin=!spin;
document.querySelector('#below').onclick=()=>{pitch=-55*Math.PI/180;zoom=1.4;spin=false};
canvas.onpointerdown=e=>{drag=true;last=[e.clientX,e.clientY];canvas.setPointerCapture(e.pointerId)};canvas.onpointerup=()=>drag=false;canvas.onpointercancel=()=>drag=false;canvas.onpointermove=e=>{if(drag){yaw+=(e.clientX-last[0])*.008;pitch=Math.max(-1.4,Math.min(1.4,pitch+(e.clientY-last[1])*.008));last=[e.clientX,e.clientY]}};canvas.onwheel=e=>{e.preventDefault();zoom=Math.max(.4,Math.min(4,zoom*Math.exp(-e.deltaY*.001)))};
let previous=performance.now();function draw(now){const ratio=Math.min(devicePixelRatio,2),w=Math.round(canvas.clientWidth*ratio),h=Math.round(canvas.clientHeight*ratio);if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h}gl.viewport(0,0,w,h);if(spin)yaw+=(now-previous)*.0003;previous=now;gl.uniform1f(U.yaw,yaw);gl.uniform1f(U.pitch,pitch);gl.uniform1i(U.clay,clay);const tex=textures[currentName];gl.uniform1i(U.useTexture,!!tex?.ready);gl.bindTexture(gl.TEXTURE_2D,tex?.ready?tex.texture:null);gl.uniform2f(U.scale,2/current.span*zoom*h/w,2/current.span*zoom);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);gl.drawElements(gl.TRIANGLES,count,gl.UNSIGNED_INT,0);requestAnimationFrame(draw)}document.querySelector('#model').value=DEFAULT_MODEL;model(DEFAULT_MODEL);requestAnimationFrame(draw);window.__faceViewer={gl,model};
</script></html>'''
    import html as html_escape
    labels = {'face': '稠密人脸', 'head': '完整头部（模板补全）', 'scalp': '头皮（模板）'}
    labels.update(model_labels or {})
    if default_model not in data:
        raise ValueError('Default model is missing.')
    options = ''.join(f'<option value="{html_escape.escape(name)}">{html_escape.escape(labels.get(name, name))}</option>' for name in data)
    Path(path).write_text(html.replace('__DATA__', json.dumps(data, separators=(',', ':')))
                         .replace('__DEFAULT__', json.dumps(default_model)).replace('__OPTIONS__', options))
