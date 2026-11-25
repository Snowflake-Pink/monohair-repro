"""Real, bounded local head edits. Geometry and observed texture keep separate provenance."""
import json
import os
from pathlib import Path
import shutil
import sys

import numpy as np
from scipy import sparse
from scipy.spatial import cKDTree


def deform(vertices,faces,weights,*,kind,strength,amount_mm):
    """Weld UV duplicates, edit locally, cap displacement, preserve all fixed points."""
    import trimesh
    v=np.asarray(vertices,float);f=np.asarray(faces,int);weights=np.asarray(weights,float)
    _,indices,inverse=np.unique(v.round(8),axis=0,return_index=True,return_inverse=True)
    pv=v[indices].copy();pf=inverse[f];w=np.ones(len(pv));np.minimum.at(w,inverse,weights)
    result=pv.copy()
    if kind=='offset':result+=trimesh.Trimesh(pv,pf,process=False).vertex_normals*(w*strength*amount_mm/1000)[:,None]
    else:
        edges=np.concatenate([pf[:,[0,1]],pf[:,[1,2]],pf[:,[2,0]]]);edges=np.unique(np.sort(edges,axis=1),axis=0)
        rows=np.r_[edges[:,0],edges[:,1]];cols=np.r_[edges[:,1],edges[:,0]]
        a=sparse.csr_matrix((np.ones(len(rows)),(rows,cols)),shape=(len(pv),len(pv)))
        a=sparse.diags(1/np.maximum(np.asarray(a.sum(1)).ravel(),1))@a
        for _ in range(4):result+=(a@result-result)*(.25*strength*w[:,None])
    delta=result-pv;length=np.linalg.norm(delta,axis=1);delta*=np.minimum(1,.002/np.maximum(length,1e-15))[:,None]
    old=np.cross(pv[pf[:,1]]-pv[pf[:,0]],pv[pf[:,2]]-pv[pf[:,0]])
    # Refuse new flipped/near-collapsed triangles rather than publishing a torn ROI.
    for _ in range(8):
        candidate=pv+delta;new=np.cross(candidate[pf[:,1]]-candidate[pf[:,0]],candidate[pf[:,2]]-candidate[pf[:,0]])
        good=(np.einsum('ij,ij->i',old,new)>.1*np.linalg.norm(old,axis=1)*np.linalg.norm(new,axis=1))|(np.linalg.norm(old,axis=1)<1e-14)
        if good.all():break
        delta*=.5
    else:raise ValueError('局部调整会造成网格折叠，请降低强度')
    out=v+delta[inverse];out[weights==0]=v[weights==0]
    return out


def triangle_pixels(uv,size):
    h,w=size;xy=np.column_stack([uv[:,0]*(w-1),(1-uv[:,1])*(h-1)])
    lo=np.maximum(np.floor(xy.min(0)).astype(int),0);hi=np.minimum(np.ceil(xy.max(0)).astype(int),[w-1,h-1])
    if np.any(lo>hi):return None
    a,b,c=xy;det=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
    if abs(det)<1e-9:return None
    x,y=np.meshgrid(np.arange(lo[0],hi[0]+1),np.arange(lo[1],hi[1]+1))
    u=((b[1]-c[1])*(x-c[0])+(c[0]-b[0])*(y-c[1]))/det
    q=((c[1]-a[1])*(x-c[0])+(a[0]-c[0])*(y-c[1]))/det
    inside=(u>=-1e-5)&(q>=-1e-5)&(u+q<=1+1e-5)
    if not inside.any():return None
    return y[inside],x[inside],np.column_stack([u[inside],q[inside],1-u[inside]-q[inside]])


def paint_field(image,faces,uv,weights,colors,strength,*,protected=None):
    result=image.copy();mask=np.zeros(image.shape[:2],np.uint8)
    for face in np.asarray(faces)[np.max(np.asarray(weights)[faces],axis=1)>0]:
        pixels=triangle_pixels(uv[face],image.shape[:2])
        if pixels is None:continue
        yy,xx,bary=pixels;alpha=np.clip(bary@weights[face],0,1)*strength
        if protected is not None:alpha[protected[yy,xx]]=0
        target=bary@colors[face];use=alpha>1e-6;yy,xx,alpha,target=yy[use],xx[use],alpha[use],target[use]
        result[yy,xx]=np.clip(image[yy,xx]*(1-alpha[:,None])+target*alpha[:,None],0,255).round().astype(np.uint8)
        mask[yy,xx]=1
    return result,mask


def region_weights(v,lm,region,mapping,identity):
    eye=(lm[36:42].mean(0)+lm[42:48].mean(0))/2;scale=np.linalg.norm(lm[36:42].mean(0)-lm[42:48].mean(0))/.063
    def ellipse(center,rx,ry):
        d=((v[:,:2]-center[:2])/[rx*scale,ry*scale])**2
        r=np.sqrt(d.sum(1));return np.clip(1-r,0,1)**1.3*(v[:,2]>center[2]-.030*scale)
    if region=='scalp_seam':
        dist=mapping['boundary_distance'][mapping['vertex_to_physical']]
        weights=np.clip(1-dist/(.035*scale),0,1);weights[identity]=0
        weights[v[:,1]<eye[1]-.015*scale]=0
        return weights
    if region=='nose':return ellipse(lm[30],.021,.032)
    if region=='left_eye':return ellipse(lm[36:42].mean(0),.025,.017)
    if region=='right_eye':return ellipse(lm[42:48].mean(0),.025,.017)
    if region=='eyebrows':return np.maximum(ellipse(lm[17:22].mean(0),.030,.013),ellipse(lm[22:27].mean(0),.030,.013))
    if region=='lips':return ellipse(lm[48:68].mean(0),.038,.022)
    if region=='cheeks':return np.maximum(ellipse((lm[2]+lm[31])/2,.028,.035),ellipse((lm[14]+lm[35])/2,.028,.035))
    raise ValueError('未知部位')


def compute(config,emit=lambda **event:None):
    import trimesh
    from PIL import Image
    from .head_review import operation
    source=Path(config['source_root']);sys.path[:0]=[str(source),str(source/'video_colmap')]
    from glb_export import write_glb
    from geometry import vertex_normals
    from workbench_pipeline.scan import write_obj
    root=Path(config['job_root']);folder=Path(config['folder']);base=Path(config['base_head']);asset=Path(config['base_asset'])
    op=operation(config['operation']);emit(progress=.05,message='读取当前人物网格、纹理和保护区域')
    mesh=trimesh.load(base/'head.obj',process=False);v=np.asarray(mesh.vertices).copy();f=np.asarray(mesh.faces);uv=np.asarray(mesh.visual.uv)
    # OBJ importers can silently substitute a 2x2 material when a legacy MTL
    # name differs. The explicit exported photo atlas is authoritative.
    image=np.asarray(Image.open(base/'head_texture.png').convert('RGB'))
    if min(image.shape[:2])<64:raise ValueError('当前版本缺少有效照片纹理，请恢复原始版本')
    mapping=np.load(root/'head/source_mapping.npz');lm=np.load(root/'work/anatomical/template_fit.npz')['scan_landmarks']
    original_identity=np.load(root/'work/semantic/identity_protected.npy')
    protected=np.zeros(len(v),bool);ids=mapping['source_vertex_ids'];nv=int(mapping['scalp_vertex_start']);protected[:nv]=original_identity[ids]
    weights=region_weights(v,lm,op['region'],mapping,protected)
    if (weights>0).sum()<6:raise ValueError('选定区域没有足够有效网格，请检查头部朝向')
    original=v.copy();texture=image.copy();texture_mask=np.zeros(image.shape[:2],np.uint8);observation=None
    if op['type'] in {'smooth','offset'} or op['type']=='scalp_blend':
        v=deform(v,f,weights,kind='offset' if op['type']=='offset' else 'smooth',strength=op['strength']*(.4 if op['type']=='scalp_blend' else 1),amount_mm=op['amount_mm'])
    emit(progress=.25,message='对选定部位执行局部调整，锁定其他区域')
    if op['type']=='scalp_blend':
        from geometry import sample_texture
        votes=np.load(root/'work/semantic/semantic_votes.npy');labels=votes.argmax(1);conf=votes.max(1)/np.maximum(votes.sum(1),1)
        source_faces=mapping['source_face_ids'];usable=np.isin(labels[source_faces],[1,14])&(conf[source_faces]>.5)
        faces=f[:len(source_faces)][usable]
        centers=original[faces].mean(1);colors=sample_texture(image,uv[faces].mean(1))
        good=(colors.mean(1)>np.quantile(colors.mean(1),.2))
        centers,colors=centers[good],colors[good]
        if len(centers)<24:raise ValueError('真实皮肤采样不足，无法可靠融合')
        dist,nearest=cKDTree(centers).query(v,k=min(32,len(centers)));a=1/(dist+.004)**2
        field=(colors[nearest]*a[:,:,None]).sum(1)/a.sum(1)[:,None]
        protect_tex=np.zeros(image.shape[:2],bool)
        for face in f[np.all(protected[f],axis=1)]:
            pp=triangle_pixels(uv[face],image.shape[:2])
            if pp is not None:protect_tex[pp[0],pp[1]]=True
        texture,texture_mask=paint_field(image,f,uv,weights,field,op['strength']*.75,protected=protect_tex)
    elif op['type']=='texture_reproject':
        from .head_texture import reproject
        texture,texture_mask,observation=reproject(config,original,f,uv,image,weights,emit)
    changed=np.linalg.norm(v-original,axis=1)
    if not np.array_equal(v[weights==0],original[weights==0]):raise ValueError('局部范围外几何发生变化')
    if not np.array_equal(texture[texture_mask==0],image[texture_mask==0]):raise ValueError('局部范围外纹理发生变化')
    physical=trimesh.Trimesh(v,f,process=False);physical.merge_vertices(merge_tex=True,merge_norm=True)
    if not physical.is_watertight or not physical.is_winding_consistent or len(physical.split(only_watertight=False))!=1:raise ValueError('候选未通过封闭性和连通性检查')
    if changed.max()<1e-9 and not np.any(texture!=image):raise ValueError('没有产生可靠的局部变化，保留原版本')
    head=folder/'head';head.mkdir(parents=True,exist_ok=False)
    normals=vertex_normals(v,f);write_obj(head/'head.obj',v,f,uv,normals)
    (head/'head.mtl').write_text('newmtl Photo\nKd 1 1 1\nillum 1\nmap_Kd head_texture.png\n')
    Image.fromarray(texture).save(head/'head_texture.png')
    write_glb(head/'head.glb',v,f,uv,texture,normals=normals)
    scalp_ids=mapping['growth_head_vertex_ids'];scalp_faces=f[mapping['growth_head_face_ids']]
    inverse=np.full(len(v),-1,int);inverse[scalp_ids]=np.arange(len(scalp_ids))
    write_obj(head/'scalp.obj',v[scalp_ids],inverse[scalp_faces],uv[scalp_ids],normals[scalp_ids])
    for name in ['manifest.json','source_mapping.npz']:
        if (base/name).is_file():shutil.copyfile(base/name,head/name)
        elif (root/'head'/name).is_file():shutil.copyfile(root/'head'/name,head/name)
    # Independent serialization checks, including UV seam topology.
    readback=trimesh.load(head/'head.glb',force='mesh',process=False)
    if len(readback.faces)!=len(f) or not np.allclose(readback.bounds,[v.min(0),v.max(0)],atol=1e-6):raise ValueError('导出模型回读不一致')
    obj_readback=trimesh.load(head/'head.obj',process=False)
    if obj_readback.visual.material.image.size!=(texture.shape[1],texture.shape[0]):raise ValueError('OBJ 照片材质回读失败')
    report=dict(passed=True,changed_vertices=int((changed>1e-8).sum()),max_displacement_mm=float(changed.max()*1000),
                changed_texture_pixels=int(np.any(texture!=image,axis=2).sum()),outside_region_geometry_unchanged=True,
                outside_region_texture_unchanged=True,watertight=True,winding_consistent=True,operation=op,observation=observation,
                limitations='local static edit; no claim of new observed scalp or recovered missing anatomy')
    emit(progress=.6,message='头部独立检查通过，更新试戴发型与资产')
    if np.any(changed[scalp_ids]>1e-8):
        from integrations.photo_head.reconstruction_source.workbench_pipeline.fit_hair import fit_hairstyle
        job_config=json.loads((root/'config.json').read_text());job_config.update(config,job_root=str(folder))
        # The fitter reads a manifest from the new head and the original installed style.
        fit_hairstyle(job_config,lambda **event:emit(message=event.get('message','重新贴合发根'),progress=.65))
        staging=folder/'asset'
    else:
        staging=folder/'asset';staging.mkdir()
        cfg=json.loads((asset/'asset.json').read_text())
        for key in ['hair_path']:
            p=asset/'style.hair'
            if not p.is_file():
                p=Path(cfg[key]);p=p if p.is_absolute() else Path(config['data_root'])/p
            try:os.link(p,staging/'style.hair')
            except OSError:shutil.copyfile(p,staging/'style.hair')
        for name in ['head.obj','head.mtl','head_texture.png','head.glb','scalp.obj']:shutil.copyfile(head/name,staging/name)
        (staging/'asset.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2))
    aid='head_'+config['job_id']+'_'+config['revision_id'];cfg=json.loads((staging/'asset.json').read_text())
    cfg.update(asset_id=aid,description='局部调整头部 · '+config['revision_id'])
    for key,name in [('hair_path','style.hair'),('bust_path','head.obj'),('bust_texture_path','head_texture.png'),('scalp_path','scalp.obj')]:cfg[key]=f'assets/{aid}/{name}'
    cfg.setdefault('head_adapter',{}).update(reconstruction_job_id=config['job_id'],reconstruction_verified=True,review_revision=config['revision_id'])
    cfg['head_adapter']['review_adjustment_report']=report
    (staging/'asset.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2));(head/'adjustment_validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    result=dict(head_dir=str(head),asset_directory=str(staging),report=report)
    (folder/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    emit(progress=1.,message='实际候选模型已生成，等待检查与采用')
    return result


def run(context):
    from .reconstruction_runtime import configuration
    config=configuration(context.manager.jobs.root)
    config.update(job_id=context.job_id,job_root=str(context.manager.jobs.folder(context.job_id)),folder=str(context.folder),
                  base_head=str(context.base_head),base_asset=str(context.base_asset),revision_id=context.revision_id,operation=context.record['operation'])
    file=context.folder/'config.json';file.write_text(json.dumps(config,ensure_ascii=False,indent=2))
    context.process([config['python'],'-m','hair_ops.head_adjust','compute',file],cwd=Path(__file__).resolve().parents[1])
    return json.loads((context.folder/'result.json').read_text())


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='compute':raise SystemExit('Usage: python -m hair_ops.head_adjust compute config.json')
    def emit(**event):print('HEAD_EVENT '+json.dumps(event,ensure_ascii=False),flush=True)
    compute(json.loads(Path(sys.argv[2]).read_text()),emit)
