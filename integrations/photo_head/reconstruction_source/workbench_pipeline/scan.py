"""Case-isolated, UV-preserving RealityKit export. Alignment is a reviewed hypothesis."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import numpy as np
import trimesh
from PIL import Image

SHARED = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHARED))
from geometry import sample_texture, vertex_normals
from glb_export import write_glb
from rendering import render_mesh, add_label, save_rgb
from viewer import write_viewer


def unit(x):
    n = np.linalg.norm(x)
    if n < 1e-10:
        raise ValueError('Degenerate alignment axis; use --no-align and inspect native orientation')
    return np.asarray(x) / n


def alignment(vertices, poses, sources, enabled=True, yaw=0):
    """Return proper rotation, with rows canonical right/up/front axes."""
    up = np.array([0., 1., 0.]); method = 'native Y up; camera-front projection'
    lookup = {str(x['id']): x for x in sources}
    groups = {k: [] for k in range(3)}
    for p in poses:
        s = lookup.get(str(p['id']), {})
        name = s.get('name', '')
        k = s.get('video_index', int(name[1]) if len(name)>1 and name[0]=='v' and name[1].isdigit() else -1)
        if k in groups:
            groups[k].append((s.get('time_seconds', 0), np.asarray(p['translation'], float)))
    info = {}
    if enabled:
        positions = np.asarray([p['translation'] for p in poses], float)
        if len(positions) >= 8:
            covariance = np.cov(positions.T)
            eigenvalues, axes = np.linalg.eigh(covariance)
            candidate = axes[:, 0]
            # A clearly flatter orbit is needed; otherwise native up is safer.
            info['orbit_eigenvalues'] = eigenvalues.tolist()
            if eigenvalues[0] < .45 * eigenvalues[1]:
                candidate *= 1 if candidate @ up >= 0 else -1
                up = candidate
                method = 'camera-orbit PCA normal; native Y sign'
                if groups[1] and groups[2]:
                    delta = np.mean([p for _, p in groups[1]], axis=0)-np.mean([p for _, p in groups[2]], axis=0)
                    projected = float(delta @ up)
                    info['v1_minus_v2_up_separation'] = projected
                    # v1 is the upper orbit; require meaningful separation.
                    if abs(projected) > .10 * np.sqrt(eigenvalues[-1]):
                        up *= np.sign(projected)
                        method = 'camera-orbit PCA normal; v1 upper versus v2 lower sign'
        entries = sorted(groups[0], key=lambda x:x[0])
        if not entries:
            raise ValueError('No v0 registered cameras for front estimate; use --no-align')
        n = max(1, int(np.ceil(len(entries)*.10)))
        camera = np.mean([p for _,p in entries[:n]+entries[-n:]], axis=0)
        direction = camera - (vertices.min(0)+vertices.max(0))/2
        front = unit(direction-up*(direction@up))
        right = unit(np.cross(up,front)); front = unit(np.cross(right,up))
        rotation = np.vstack([right,up,front])
    else:
        rotation = np.eye(3); method = 'alignment disabled; native axes'
    a = np.radians(yaw)
    rotation = np.array([[np.cos(a),0,np.sin(a)],[0,1,0],[-np.sin(a),0,np.cos(a)]]) @ rotation
    info.update(method=method,yaw_correction_deg=yaw,front_estimate='v0 first/last 10 percent registered cameras; visual confirmation required',rotation=rotation.tolist())
    return rotation, info


def clip_plane(vertices, faces, uv, height):
    """Clip Y>=height without changing surviving vertices or UVs."""
    points, coords, output = list(vertices), list(uv), []
    cache = {}
    def crossing(a,b):
        key=tuple(sorted((int(a),int(b))))
        if key not in cache:
            t=(height-vertices[a,1])/(vertices[b,1]-vertices[a,1])
            p=vertices[a]+t*(vertices[b]-vertices[a]);p[1]=height
            cache[key]=len(points);points.append(p);coords.append(uv[a]+t*(uv[b]-uv[a]))
        return cache[key]
    for face in faces:
        poly=[]
        for a,b in zip(face,np.roll(face,-1)):
            ai,bi=vertices[a,1]>=height,vertices[b,1]>=height
            if ai:poly.append(int(a))
            if ai!=bi:poly.append(crossing(a,b))
        poly=list(dict.fromkeys(poly))
        for j in range(1,len(poly)-1):output.append([poly[0],poly[j],poly[j+1]])
    if not output:raise ValueError('Crop removed entire mesh')
    f=np.asarray(output);used,inv=np.unique(f,return_inverse=True)
    return np.asarray(points)[used],inv.reshape(-1,3),np.asarray(coords)[used]


def cap_planar_neck(vertices, faces, uv, height):
    """Ear-clip simple cut-plane loops; leave every other boundary untouched."""
    _, first, inv = np.unique(np.round(vertices, 9), axis=0, return_index=True, return_inverse=True)
    physical = vertices[first]
    directed = np.concatenate([faces[:,[0,1]], faces[:,[1,2]], faces[:,[2,0]]])
    welded = inv[directed]
    _, inverse, counts = np.unique(np.sort(welded,axis=1),axis=0,return_inverse=True,return_counts=True)
    edge = welded[counts[inverse]==1]
    tolerance = max(float(np.ptp(vertices,axis=0).max())*1e-8, 1e-10)
    edge = edge[np.all(abs(physical[edge,1]-height)<tolerance,axis=1)]
    pending = set(map(tuple, edge.tolist())); loops=[]; skipped=[]
    while pending:
        a,b=next(iter(pending)); pending.remove((a,b)); loop=[a,b]
        for _ in range(len(edge)+1):
            if loop[-1]==loop[0]: break
            following=[pair for pair in pending if pair[0]==loop[-1]]
            if len(following)!=1: break
            pair=following[0];pending.remove(pair);loop.append(pair[1])
        if loop[-1]!=loop[0] or len(set(loop[:-1]))!=len(loop)-1:
            skipped.append('open or branched cut boundary');continue
        loops.append(loop[:-1])
    points=list(vertices);coords=list(uv);added=[]
    def cross(a,b):return a[0]*b[1]-a[1]*b[0]
    for loop in loops:
        # Reverse existing boundary direction so every cap edge opposes skin edge.
        ring=list(reversed(loop)); xy=physical[ring][:,[0,2]]
        n=len(ring); eps=max(np.ptp(xy,axis=0).max()**2*1e-12,1e-16)
        def orient(a,b,c):return cross(b-a,c-a)
        def segment_hit(a,b,c,d):
            aa,bb,cc,dd=orient(a,b,c),orient(a,b,d),orient(c,d,a),orient(c,d,b)
            if aa*bb < -eps**2 and cc*dd < -eps**2:return True
            for value,p,q,r in [(aa,c,a,b),(bb,d,a,b),(cc,a,c,d),(dd,b,c,d)]:
                if abs(value)<=eps and np.all(p>=np.minimum(q,r)-eps) and np.all(p<=np.maximum(q,r)+eps):return True
            return False
        simple=True
        for i in range(n):
            for j in range(i+1,n):
                if j==i+1 or (i==0 and j==n-1):continue
                if segment_hit(xy[i],xy[(i+1)%n],xy[j],xy[(j+1)%n]):simple=False
        area=sum(cross(xy[i],xy[(i+1)%n]) for i in range(n))/2
        if not simple or abs(area)<=eps:
            skipped.append('non-simple or degenerate planar polygon');continue
        sign=np.sign(area); remaining=list(range(n)); triangles=[]
        while len(remaining)>3:
            found=False
            for k,current in enumerate(remaining):
                previous=remaining[k-1]; following=remaining[(k+1)%len(remaining)]
                a,b,c=xy[[previous,current,following]]
                if orient(a,b,c)*sign<=eps:continue
                others=[i for i in remaining if i not in (previous,current,following)]
                if any(min(orient(a,b,xy[i])*sign,orient(b,c,xy[i])*sign,orient(c,a,xy[i])*sign)>=-eps for i in others):continue
                triangles.append([previous,current,following]);remaining.pop(k);found=True;break
            if not found:break
        if len(remaining)!=3:
            skipped.append('ear clipping failed; cut left open');continue
        triangles.append(remaining)
        # A constant original texel shades the artificial cap, without editing source UVs.
        cap_uv=np.median(uv[first[ring]],axis=0)
        nearest=np.argmin(np.linalg.norm(uv[first[ring]]-cap_uv,axis=1));cap_uv=uv[first[ring[nearest]]]
        start=len(points);points.extend(physical[ring]);coords.extend([cap_uv.copy() for _ in ring])
        added.extend((np.asarray(triangles)+start).tolist())
    result_faces=np.vstack([faces,np.asarray(added,dtype=int).reshape(-1,3)]) if added else faces.copy()
    return np.asarray(points),result_faces,np.asarray(coords),dict(cap_triangles=len(added),candidate_loops=len(loops),skipped=skipped,method='simple cut-plane loops only; concave-safe ear clipping; cap UV duplicates source sample')


def topology(v,f):
    # Welding is diagnostic only; the export retains UV seam duplicates.
    _, inv=np.unique(np.round(v,9),axis=0,return_inverse=True)
    ff=inv[f]; vv=np.unique(np.round(v,9),axis=0)
    mesh=trimesh.Trimesh(vv,ff,process=False)
    edges=np.concatenate([ff[:,[0,1]],ff[:,[1,2]],ff[:,[2,0]]])
    _,counts=np.unique(np.sort(edges,axis=1),axis=0,return_counts=True)
    return dict(open_boundary_edges=int((counts==1).sum()),nonmanifold_edges=int((counts>2).sum()),watertight=bool(mesh.is_watertight),winding_consistent=bool(mesh.is_winding_consistent),minimum_triangle_area=float(mesh.area_faces.min()))


def write_obj(path,v,f,uv,normals):
    with path.open('w') as out:
        out.write('# Assumed 0.28m total cropped height; not measured\nmtllib head.mtl\no Case_scan\n')
        for p in v:out.write('v %.10f %.10f %.10f\n'%tuple(p))
        for p in uv:out.write('vt %.10f %.10f\n'%tuple(p))
        for p in normals:out.write('vn %.10f %.10f %.10f\n'%tuple(p))
        out.write('usemtl Photo\n')
        for tri in f+1:out.write('f '+' '.join(f'{i}/{i}/{i}' for i in tri)+'\n')


def observed_neck_plane(image_landmarks, center, span, size):
    points=np.asarray(image_landmarks)
    eye_distance=np.linalg.norm(points[36:42].mean(0)-points[42:48].mean(0))*span/size
    if eye_distance<=0:raise ValueError('Invalid observed eye spacing')
    chin_y=center[1]-(points[8,1]-size/2)*span/size
    return float(chin_y-.65*eye_distance)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan-dir',type=Path,required=True);parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--neck-fraction',type=float,default=0);parser.add_argument('--yaw-deg',type=float,default=0)
    parser.add_argument('--cap-neck',action='store_true');parser.add_argument('--no-align',action='store_true');parser.add_argument('--render-size',type=int,default=420)
    parser.add_argument('--atlas-size',type=int,default=4096,help='Explicit atlas normalization for existing scalp routines; resampling adds no observed detail')
    parser.add_argument('--model-assets',type=Path,help='Use observed face landmarks for automatic neck crop')
    args=parser.parse_args()
    if not 0<=args.neck_fraction<1:parser.error('--neck-fraction must be in [0,1)')
    scan=args.scan_dir.resolve();out=args.out.resolve()
    if out.exists() and any(out.iterdir()):raise ValueError('Output directory must be new or empty; preserve prior exports')
    mesh=trimesh.load(scan/'head.obj',force='mesh',process=False)
    v=np.asarray(mesh.vertices).copy();f=np.asarray(mesh.faces).copy();uv=np.asarray(mesh.visual.uv).copy()
    if uv.shape!=(len(v),2):raise ValueError('Expected single textured mesh with per-vertex UV')
    original_image=mesh.visual.material.image.convert('RGB')
    original_texture_size=list(original_image.size)
    texture=np.asarray(original_image.resize((args.atlas_size,args.atlas_size),Image.Resampling.BICUBIC))
    poses=json.loads((scan/'poses.json').read_text());sources=json.loads((scan/'sample_sources.json').read_text())
    native_bounds=[v.min(0).tolist(),v.max(0).tolist()]
    rotation,align=alignment(v,poses,sources,not args.no_align,args.yaw_deg)
    v=v@rotation.T
    if args.model_assets:
        import cv2
        from reconstruction import FaceReconstructor
        lo,hi=v.min(0),v.max(0);render_center=(lo+hi)/2
        span=max(hi[0]-lo[0],hi[1]-lo[1])*1.18;size=1100
        image=render_mesh(v,f,yaw=0,size=size,bounds=(render_center,span),uv=uv,texture=texture)
        observed=FaceReconstructor(asset_dir=args.model_assets).reconstruct(cv2.cvtColor(image,cv2.COLOR_RGB2BGR))['image_landmarks'][:,:2]
        height=observed_neck_plane(observed,render_center,span,size)
        args.neck_fraction=float((height-v[:,1].min())/np.ptp(v[:,1]))
        if not 0<args.neck_fraction<.94:raise ValueError('Automatic neck plane outside plausible scan bounds')
        align['neck_crop']='current observed chin minus 0.65 eye distances'
        Image.fromarray(image).save(scan/'auto_crop_source.jpg')
    if args.neck_fraction:
        if not args.model_assets:height=v[:,1].min()+args.neck_fraction*np.ptp(v[:,1])
        v,f,uv=clip_plane(v,f,uv,height)
    cap_report=dict(cap_triangles=0, note='No cap requested or no neck crop')
    uncapped=(v.copy(),f.copy(),uv.copy())
    if args.cap_neck and args.neck_fraction:
        v,f,uv,cap_report=cap_planar_neck(v,f,uv,height)
    center=(v.min(0)+v.max(0))/2;center[1]=v[:,1].min()
    factor=.28/np.ptp(v[:,1]);v=(v-center)*factor
    matrix=np.eye(4);matrix[:3,:3]=rotation*factor;matrix[:3,3]=-center*factor
    source_map={str(x['id']):x for x in sources}
    counts=Counter(source_map.get(str(p['id']),{}).get('video','unknown') for p in poses)
    hashes={str(p.relative_to(scan)):hashlib.sha256(p.read_bytes()).hexdigest() for p in scan.iterdir() if p.is_file() and p.suffix.lower() in ['.obj','.mtl','.png','.jpg','.jpeg','.json']}
    manifest=dict(status='preliminary_orientation_and_crop_review_required',source_directory=str(scan),input_sha256=hashes,selected_frames=len(sources),registered_cameras=len(poses),registered_by_video=dict(counts),source_vertices=len(mesh.vertices),source_triangles=len(mesh.faces),vertices=len(v),triangles=len(f),texture_size_wh=list(reversed(texture.shape[:2])),native_bounds=native_bounds,normalized_bounds=[v.min(0).tolist(),v.max(0).tolist()],native_to_export_matrix=matrix.tolist(),alignment=align,crop=dict(neck_fraction=args.neck_fraction,cap_requested=args.cap_neck,**cap_report),scale='Assumed 0.28m total scan height, not measured; uncropped shoulders may distort head scale',geometry='Original photogrammetry triangles and UVs retained except requested plane clipping; optional artificial neck cap appended; no face/template replacement',topology=topology(v,f),render_orientation='+Y up, +Z front; yaw90/270 are canonical side views; top/below pitch rotation about X')
    manifest['texture_normalization']=dict(original_size_wh=original_texture_size,atlas_size_wh=list(reversed(texture.shape[:2])),method='bicubic resampling for existing atlas routines; does not add observed image detail')
    out.mkdir(parents=True,exist_ok=True)
    if cap_report['cap_triangles']:
        u_v,u_f,u_uv=uncapped;u_v=(u_v-center)*factor
        np.savez_compressed(out/'uncapped_source.npz',vertices=u_v,faces=u_f,uv=u_uv)
    normals=vertex_normals(v,f);colors=sample_texture(texture,uv)
    Image.fromarray(texture).save(out/'head_texture.png');write_obj(out/'head.obj',v,f,uv,normals)
    (out/'head.mtl').write_text('newmtl Photo\nKa 0 0 0\nKd 1 1 1\nKs 0 0 0\nd 1\nillum 1\nmap_Kd head_texture.png\n')
    write_glb(out/'head.glb',v,f,uv,texture,extras=manifest,normals=normals)
    write_viewer(out/'viewer.html',[('head',v,f,colors)],model_textures={'head':(texture,uv)},default_model='head',model_normals={'head':normals})
    page=(out/'viewer.html').read_text().replace('面部重建 · 课程展示','新采集头部扫描 · 初步预览').replace('人脸为单目模型估计；完整头部与头皮包含模板先验。','视频摄影测量扫描，正面朝向与颈部裁切尚待检查。').replace('眼距默认按 63 mm 归一化，仅用于展示比例。','总高度暂按 28 cm 归一化，未经实测；未裁肩部会影响比例。')
    (out/'viewer.html').write_text(page)
    panels=[]
    for label,yaw,pitch in [('Front',0,0),('Side90',90,0),('Back',180,0),('Side270',270,0),('Top',0,55),('Below',0,-50)]:
        a=np.radians(pitch);r=np.array([[1,0,0],[0,np.cos(a),-np.sin(a)],[0,np.sin(a),np.cos(a)]])
        points=(v-[0,.14,0])@r.T
        pair=[]
        for clay in [False,True]:
            image=render_mesh(points,f,colors,yaw=yaw,size=args.render_size,clay=clay,uv=uv,texture=texture)
            pair.append(add_label(image,label+(' clay' if clay else ' texture')))
        panels.append(np.concatenate(pair,axis=1))
    save_rgb(out/'contact_sheet.jpg',np.concatenate([np.concatenate(panels[i:i+3],axis=1) for i in [0,3]],axis=0))
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    print(json.dumps(manifest,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
