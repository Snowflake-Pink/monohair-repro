"""A smooth estimated scalp patch joined to unchanged photographed skin triangles."""
import json
import sys
from pathlib import Path
import cv2
import numpy as np
import trimesh
from PIL import Image
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix

BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE.parent))
from geometry import sample_texture,vertex_normals
from glb_export import write_glb
from viewer import write_viewer
from rendering import render_mesh,save_rgb,add_label


def write_obj(path,v,f,uv,normals):
    with path.open('w') as out:
        out.write('mtllib head.mtl\no Head_without_hair\n')
        for p in v:out.write('v %.9f %.9f %.9f\n'%tuple(p))
        for t in uv:out.write('vt %.10f %.10f\n'%tuple(t))
        for n in normals:out.write('vn %.8f %.8f %.8f\n'%tuple(n))
        out.write('usemtl Skin\n')
        for tri in f+1:out.write('f '+' '.join(f'{i}/{i}/{i}' for i in tri)+'\n')


def blend_rim(texture,v,f,uv,alpha,target):
    """Colour repair within a narrow skin seam; facial feature charts stay intact."""
    result=texture.copy();h,w=texture.shape[:2]
    xy=uv*np.array([w-1,-(h-1)])+np.array([0,h-1])
    for face in f:
        if alpha[face].max()<.01:continue
        tri=xy[face];lo=np.maximum(np.floor(tri.min(0)).astype(int),0);hi=np.minimum(np.ceil(tri.max(0)).astype(int),[w-1,h-1])
        a,b,c=tri;det=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(det)<1e-8 or (hi<lo).any():continue
        x,y=np.meshgrid(np.arange(lo[0],hi[0]+1),np.arange(lo[1],hi[1]+1))
        aa=((b[1]-c[1])*(x-c[0])+(c[0]-b[0])*(y-c[1]))/det
        bb=((c[1]-a[1])*(x-c[0])+(a[0]-c[0])*(y-c[1]))/det;cc=1-aa-bb
        ok=(aa>=0)&(bb>=0)&(cc>=0)
        weight=aa*alpha[face[0]]+bb*alpha[face[1]]+cc*alpha[face[2]]
        rgb=aa[:,:,None]*target[face[0]]+bb[:,:,None]*target[face[1]]+cc[:,:,None]*target[face[2]]
        patch=result[lo[1]:hi[1]+1,lo[0]:hi[0]+1]
        orig=texture[lo[1]:hi[1]+1,lo[0]:hi[0]+1]
        mixed=orig*(1-weight[:,:,None])+rgb*weight[:,:,None]
        patch[ok]=np.clip(mixed[ok],0,255).astype(np.uint8)
    return result


def main(case=None):
    out=case['seed'] if case else BASE.parent/'outputs/me_video_bald';out.mkdir(exist_ok=True)
    dest=case['semantic'] if case else BASE/'bald_work'
    m=trimesh.load(case['scan'] if case else BASE.parent/'outputs/me_video_scan/head.obj',force='mesh',process=False)
    original_v=np.asarray(m.vertices);original_f=np.asarray(m.faces);original_uv=m.visual.uv
    texture=np.array(m.visual.material.image.convert('RGB'))
    sel=np.load(dest/'selection.npz');keep=sel['keep'];pv=sel['physical_vertices'];pf=sel['physical_faces']
    boundary=np.load(dest/'boundary_0.npy');b=pv[boundary];N=len(b)
    # Estimate a cranium inside the scanned hairstyle, keeping the actual skin seam fixed.
    center=np.array([-.006,.130,-.010]);radii=np.array([.082,.105,.130]);back_radius=.087
    if case:
        template=np.load(case['work']/'template_fit.npz')['vertices']
        frame=case['frame'];scale=frame['scale']
        cranium=template[template[:,1]>frame['eye_y']-.020*scale]
        lo,hi=cranium.min(0),cranium.max(0)
        center=(lo+hi)/2;center[1]=frame['eye_y']-.008*scale
        radii=(hi-lo)/2;radii[1]=hi[1]-center[1];back_radius=float(radii[2])
    rawphi=np.unwrap(np.arctan2((b[:,0]-center[0])/radii[0],(b[:,2]-center[2])/radii[2]))
    if case and rawphi[-1]-rawphi[0]<-5:
        boundary=boundary[::-1].copy();b=b[::-1].copy()
        rawphi=np.unwrap(np.arctan2((b[:,0]-center[0])/radii[0],(b[:,2]-center[2])/radii[2]))
    assert rawphi[-1]-rawphi[0]>5, 'Unexpected boundary ordering'
    lengths=np.linalg.norm(np.roll(b,-1,axis=0)-b,axis=1)
    arc=np.r_[0,np.cumsum(lengths[:-1])]/sum(lengths)
    phi=rawphi[0]+2*np.pi*arc
    theta0=np.arccos(np.clip((b[:,1]-center[1])/radii[1],-.94,.98))
    theta0=gaussian_filter1d(theta0,10,mode='wrap')

    def ellipsoid(t):
        theta=(1-t)*theta0
        rz=np.where(np.cos(phi)>0,radii[2],back_radius)
        return center+np.column_stack([radii[0]*np.sin(theta)*np.sin(phi),
                                     radii[1]*np.cos(theta),rz*np.sin(theta)*np.cos(phi)])
    correction=b-ellipsoid(0)
    skin_normals=vertex_normals(pv,pf[keep])[boundary]
    skin_normals=gaussian_filter1d(skin_normals,3,axis=0,mode='wrap')
    skin_normals/=np.maximum(np.linalg.norm(skin_normals,axis=1,keepdims=True),1e-9)
    derivative=(ellipsoid(.0001)-ellipsoid(0))/.0001
    tangent=derivative-(derivative*skin_normals).sum(1)[:,None]*skin_normals
    derivative_correction=tangent-derivative
    steps=np.r_[0,np.linspace(.025,.975,38)]
    patch=[];patch_uv=[]
    for t in steps:
        weight=np.exp(-(t/.12)**2)
        ring=ellipsoid(t)+correction*weight+t*np.exp(-(t/.12)**2)*derivative_correction
        if t==0:ring=b.copy()
        patch.extend(np.vstack([ring,ring[:1]]))
        patch_uv.extend(np.column_stack([np.linspace(0,1,N+1),np.full(N+1,t)]))
    patch=np.asarray(patch);patch_uv=np.asarray(patch_uv)
    apex=len(patch);patch=np.vstack([patch,center+[0,radii[1],0]]);patch_uv=np.vstack([patch_uv,[.5,1.]])
    patch_faces=[]
    for j in range(len(steps)-1):
        for i in range(N):
            a=j*(N+1)+i;c=(j+1)*(N+1)+i
            patch_faces.extend([[a,a+1,c+1],[a,c+1,c]])
    for i in range(N):
        a=(len(steps)-1)*(N+1)+i;patch_faces.append([a,a+1,apex])
    patch_faces=np.asarray(patch_faces)
    directed=set(map(tuple,np.concatenate([pf[keep][:,[0,1]],pf[keep][:,[1,2]],pf[keep][:,[2,0]]])))
    if (int(boundary[0]),int(boundary[1])) in directed:patch_faces=patch_faces[:,[0,2,1]]
    # Fair only the new scalp; the fixed scan boundary and all skin stay exact.
    _,pi,pinv=np.unique(np.round(patch,9),axis=0,return_index=True,return_inverse=True)
    fair=patch[pi].copy();ff=pinv[patch_faces]
    edges=np.unique(np.sort(np.concatenate([ff[:,[0,1]],ff[:,[1,2]],ff[:,[2,0]]]),axis=1),axis=0)
    edges=np.concatenate([edges,edges[:,::-1]])
    adjacency=coo_matrix((np.ones(len(edges)),(edges[:,0],edges[:,1])),shape=(len(fair),len(fair))).tocsr()
    degree=np.asarray(adjacency.sum(1)).ravel()
    weight=np.clip(patch_uv[pi,1]/.10,0,1)
    weight=weight*weight*(3-2*weight)
    for _ in range(120):
        for strength in [.48,-.49]:
            fair+=strength*weight[:,None]*(adjacency@fair/degree[:,None]-fair)
    patch=fair[pinv]

    # Estimate skin colour from photographed nearby skin, excluding hair and features.
    votes=np.load(dest/'semantic_votes.npy');labels=votes.argmax(1)
    cent=original_v[original_f].mean(1);color=sample_texture(texture,original_uv[original_f].mean(1))
    boundary_tree=cKDTree(b)
    candidates=keep&np.isin(labels,[1,14])&(color[:,0]>155)&(color[:,0]>color[:,2]+5)
    if case:
        confidence=votes.max(1)/np.maximum(votes.sum(1),1)
        candidates=keep&np.isin(labels,[1,14])&(confidence>.5)
    candidates&=boundary_tree.query(cent)[0]>.004
    if candidates.sum()<24:raise ValueError('Insufficient current-subject skin samples at scalp boundary')
    dist,near=cKDTree(cent[candidates]).query(b,k=24)
    weights=1/(dist+.002)**2
    boundary_color=(color[candidates][near]*weights[:,:,None]).sum(1)/weights.sum(1)[:,None]
    smooth_color=gaussian_filter1d(boundary_color,15,axis=0,mode='wrap')
    boundary_color=smooth_color
    forehead=candidates&(cent[:,1]>.070)&(cent[:,1]<.140)&(cent[:,2]>.085)&(abs(cent[:,0]+.01)<.06)
    if case:
        forehead=candidates&(cent[:,1]>frame['eye_y']-.05*scale)&(cent[:,1]<frame['eye_y']+.02*scale)&(cent[:,2]>frame['nose_z']-.04*scale)
    crown=np.percentile(color[forehead],70,axis=0) if forehead.any() else np.median(color[candidates],axis=0)
    if not np.isfinite(crown).all():crown=np.median(color[candidates],axis=0)
    x=np.linspace(0,1,2048)
    def resample(c):
        extended=np.vstack([c,c[:1]])
        return np.column_stack([np.interp(x,np.linspace(0,1,N+1),extended[:,k]) for k in range(3)])
    col=resample(boundary_color);soft=resample(smooth_color)
    t=np.linspace(1,0,4096)[:,None,None]
    blend=(1-t)**1.4
    rim=np.exp(-(t/.045)**2)
    col=col[None,:,:]*rim+soft[None,:,:]*(1-rim)
    skin=col*blend+crown[None,None,:]*(1-blend)
    # Fine neutral variation is synthetic; no invented spots, vessels, stubble or strands.
    rng=np.random.default_rng(20261111)
    skin=np.clip(skin+rng.normal(0,.35,(4096,2048,1)),0,255).astype(np.uint8)
    # Remove the old photographed hair fringe/shadow only in a 4 mm joining band.
    distance=boundary_tree.query(original_v)[0]
    alpha=np.clip(1-distance/.004,0,1)**2
    alpha[(original_v[:,2]>.060)&(original_v[:,1]<.163)]=0
    if case:alpha[case['identity']]=0
    near_boundary=cKDTree(b).query(original_v)[1]
    repaired=blend_rim(texture,original_v,original_f[keep],original_uv,alpha,boundary_color[near_boundary])
    # Texture islands can share border texels. Restore a padded feature mask so
    # seam repair cannot bleed into brows, eyes, ears, nose or lips.
    feature_mask=np.zeros(texture.shape[:2],np.uint8)
    protected_faces=keep&np.isin(labels,list(range(2,14)))&(cent[:,1]<.170)
    if case:protected_faces|=keep&case['identity'][original_f].any(1)
    pixel_uv=np.column_stack([original_uv[:,0]*4095,(1-original_uv[:,1])*4095]).round().astype(np.int32)
    for face in original_f[protected_faces]:cv2.fillConvexPoly(feature_mask,pixel_uv[face],1)
    feature_mask=cv2.dilate(feature_mask,np.ones((5,5),np.uint8))>0
    repaired[feature_mask]=texture[feature_mask]
    atlas=np.concatenate([repaired,skin],axis=1)
    Image.fromarray(atlas).save(out/'head_texture.png')

    used,source_remap=np.unique(original_f[keep],return_inverse=True)
    scan_v=original_v[used];scan_f=source_remap.reshape(-1,3);scan_uv=original_uv[used].copy()
    scan_uv[:,0]*=4095/6143
    new_uv=patch_uv.copy();new_uv[:,0]=(4096+new_uv[:,0]*2047)/6143
    v=np.vstack([scan_v,patch]);f=np.vstack([scan_f,patch_faces+len(scan_v)]);uv=np.vstack([scan_uv,new_uv])
    # Join normals across UV charts without moving any photographed vertex.
    _,first,inverse=np.unique(np.round(v,9),axis=0,return_index=True,return_inverse=True)
    welded_v=v[first];welded_f=inverse[f];normals=vertex_normals(welded_v,welded_f)[inverse]
    mesh=trimesh.Trimesh(welded_v,welded_f,process=False)
    extras=dict(source='me_video_scan/head.obj',scalp='estimated ellipsoid with fixed photographed boundary',
                face_ears_neck='original positions; source photo retained except 4 mm skin-colour seam repair',
                units='inherited assumed meter scale, not measured',hair='removed geometry and texture',
                cranium_center=center.tolist(),cranium_radii=radii.tolist(),back_radius=back_radius)
    write_obj(out/'head.obj',v,f,uv,normals)
    write_obj(out/'scalp.obj',patch,patch_faces,new_uv,normals[len(scan_v):])
    (out/'head.mtl').write_text('newmtl Skin\nKa 0 0 0\nKd 1 1 1\nKs 0 0 0\nd 1\nillum 1\nmap_Kd head_texture.png\n')
    write_glb(out/'head.glb',v,f,uv,atlas,extras=extras,normals=normals)
    write_glb(out/'scalp.glb',patch,patch_faces,new_uv,atlas,extras=dict(extras,purpose='estimated hair growth surface'),normals=normals[len(scan_v):])
    np.savez_compressed(out/'source_mapping.npz',source_vertex_ids=used,source_face_ids=np.flatnonzero(keep),
                        scalp_vertex_start=len(scan_v),scalp_face_start=len(scan_f),boundary_original_physical_ids=boundary)
    colors=sample_texture(atlas,uv)
    write_viewer(out/'viewer.html',[('head',v,f,colors)],model_textures={'head':(atlas,uv)},
                 default_model='head',model_labels={'head':'本人光头模型 · 保留扫描五官'},model_normals={'head':normals})
    page=(out/'viewer.html').read_text().replace('面部重建 · 课程展示','本人光头模型 · 头发待生成')
    page=page.replace('人脸为单目模型估计；完整头部与头皮包含模板先验。','保留视频扫描的脸、双耳与颈部；头发表面已替换为估计头皮。')
    page=page.replace('眼距默认按 63 mm 归一化，仅用于展示比例。纹理来自源照片投影，包含原图光照和眼镜等遮挡物；当前未与真实发丝资产完成对齐。',
                      '头皮形状和肤色为补全估计，非真实裸头皮扫描。坐标和缩放继承原模型；尚未完成发丝资产配准。')
    (out/'viewer.html').write_text(page)
    manifest=dict(extras,vertices=len(v),triangles=len(f),retained_original_triangles=len(scan_f),
                  new_scalp_triangles=len(patch_faces),texture_size=list(atlas.shape[:2]),
                  watertight=bool(mesh.is_watertight),winding_consistent=bool(mesh.is_winding_consistent),
                  physical_components=len(mesh.split(only_watertight=False)),signed_volume=float(mesh.volume))
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2));print(json.dumps(manifest,ensure_ascii=False,indent=2),flush=True)
    # Fast first inspection; proper texture renders follow with --render.
    panels=[];fc=sample_texture(atlas,uv[f].mean(1)).astype(np.uint8)
    for angle in (0,45,90,180,270):
        a=np.radians(angle);r=np.array([[np.cos(a),0,np.sin(a)],[0,1,0],[-np.sin(a),0,np.cos(a)]])
        pts=(v-[0,.125,0])@r.T;s=650;span=.30
        xy=np.column_stack([pts[:,0]*s/span+s/2,-pts[:,1]*s/span+s/2]).astype(np.int32)
        im=np.full((s,s,3),240,np.uint8)
        for j in np.argsort(pts[f,2].mean(1)):cv2.fillConvexPoly(im,xy[f[j]],fc[j].tolist())
        panels.append(im)
    Image.fromarray(np.concatenate(panels,axis=1)).save(out/'quick_views.jpg',quality=94)
    if '--render' in sys.argv:
        panels=[]
        for label,yaw,pitch in [('Front',0,0),('Side L',90,0),('Back',180,0),('Side R',270,0),('Top',0,55),('Nose below',0,-50)]:
            a=np.radians(pitch);r=np.array([[1,0,0],[0,np.cos(a),-np.sin(a)],[0,np.sin(a),np.cos(a)]])
            pts=(v-[0,.125,0])@r.T
            im=render_mesh(pts,f,colors,yaw=yaw,size=600,uv=uv,texture=atlas)
            save_rgb(out/(label.lower().replace(' ','_')+'.png'),im)
            panels.append(add_label(im,label));print('Rendered',label,flush=True)
        save_rgb(out/'overview.jpg',np.concatenate([np.concatenate(panels[:3],axis=1),np.concatenate(panels[3:],axis=1)],axis=0))


if __name__=='__main__':main()
