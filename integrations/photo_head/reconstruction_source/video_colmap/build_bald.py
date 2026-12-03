"""Replace only the scan's semantic hair region with an estimated smooth scalp."""
import json
import sys
from pathlib import Path
import cv2
import numpy as np
import trimesh
from PIL import Image
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE.parent))
from geometry import sample_texture,vertex_normals
from head_stitch import boundary_loops


def prepare(case=None):
    dest=case['semantic'] if case else BASE/'bald_work'
    m=trimesh.load(case['scan'] if case else BASE.parent/'outputs/me_video_scan/head.obj',force='mesh',process=False)
    v=np.array(m.vertices);f=np.array(m.faces);uv=m.visual.uv
    texture=np.array(m.visual.material.image.convert('RGB'))
    unique,first,inv=np.unique(np.round(v,9),axis=0,return_index=True,return_inverse=True)
    pv=v[first];pf=inv[f]
    e=np.unique(np.sort(np.concatenate([pf[:,[0,1]],pf[:,[1,2]],pf[:,[2,0]]]),axis=1),axis=0)
    e=np.concatenate([e,e[:,::-1]])
    adj=coo_matrix((np.ones(len(e)),(e[:,0],e[:,1])),shape=(len(pv),len(pv))).tocsr()
    degree=np.asarray(adj.sum(1)).ravel()
    votes=np.load(dest/'semantic_votes.npy')
    vv=np.zeros((len(pv),19))
    for k in range(3):np.add.at(vv,pf[:,k],votes)
    for _ in range(4):vv=.6*vv+.4*(adj@vv)/degree[:,None]
    probability=vv[:,17]/np.maximum(vv.sum(1),1)
    # Legacy defaults remain available for replaying the original experiment.
    hair=(probability>.40)|(pv[:,1]>.180)
    rgb=sample_texture(texture,uv)
    pcolor=rgb[first]
    hair|=(pv[:,1]>.157)&(pcolor.max(1)<157)
    radial=((pv[:,0]+.006)/.088)**2+((pv[:,2]+.015)/.125)**2
    hair|=(pv[:,1]>.142)&(radial>1.14)&(pv[:,2]>.045)
    # Retain the photographed brows, eyes, nose, lips and lower face explicitly.
    protected=((pv[:,1]<.145)&(pv[:,2]>.065)&(abs(pv[:,0])<.071))|(pv[:,1]<.030)
    ear_ratio=vv[:,7:9].sum(1)/np.maximum(vv.sum(1),1)
    protected|=(ear_ratio>.35)&(pv[:,1]<.143)
    label=votes.argmax(1);confidence=votes.max(1)/np.maximum(votes.sum(1),1)
    centers=pv[pf].mean(1)
    feature_faces=np.isin(label,[2,3,7,8])&(confidence>.5)&(centers[:,1]<.167)
    feature_vertices=np.zeros(len(pv),bool);feature_vertices[np.unique(pf[feature_faces])]=True
    # A full incident ring prevents cutting a photographed feature's border triangles.
    feature_vertices|=(adj@feature_vertices.astype(float))>0
    protected|=feature_vertices
    if case:
        frame=case['frame'];scale=frame['scale']
        hair=(probability>.40)|(pv[:,1]>frame['eye_y']+.070*scale)
        protected=np.zeros(len(pv),bool)
        np.logical_or.at(protected,inv,case['identity'])
        protected|=(adj@protected.astype(float))>0
        protected|=pv[:,1]<pv[:,1].min()+.012*scale
    hair[protected]=False
    # Close tiny classifier holes, then keep the head hair region rooted at crown.
    for _ in range(2):hair=(hair|((adj@hair.astype(float))/degree>.65))&~protected
    for _ in range(2):hair=(hair&((adj@hair.astype(float))/degree>.35))&~protected
    keep=~hair[pf].any(1)
    # Preserve the connected photographed skin, not small islands inside former hair.
    kf=pf[keep];edges=np.concatenate([kf[:,[0,1]],kf[:,[1,2]],kf[:,[2,0]]])
    g=coo_matrix((np.ones(len(edges)),(edges[:,0],edges[:,1])),shape=(len(pv),len(pv)))
    _,lab=connected_components(g,directed=False)
    used=np.unique(kf);main=np.bincount(lab[used]).argmax()
    keep&=(lab[pf[:,0]]==main)
    face_adj=trimesh.graph.face_adjacency(pf)
    def single_removed_region(mask):
        pairs=face_adj[(~mask[face_adj]).all(1)]
        g=coo_matrix((np.ones(len(pairs)),(pairs[:,0],pairs[:,1])),shape=(len(f),len(f)))
        _,labels=connected_components(g,directed=False)
        main=np.bincount(labels[~mask]).argmax()
        return labels!=main
    keep=single_removed_region(keep)
    # Resolve only discrete mask pinches; the source itself is manifold.
    for iteration in range(30):
        kf=pf[keep];ed=np.concatenate([kf[:,[0,1]],kf[:,[1,2]],kf[:,[2,0]]])
        ue,ec=np.unique(np.sort(ed,axis=1),axis=0,return_counts=True)
        bd=ue[ec==1];bc=np.bincount(bd.ravel(),minlength=len(pv))
        bad=np.flatnonzero((bc!=0)&(bc!=2))
        if not len(bad):break
        print('Boundary pinch cleanup',iteration,len(bad),flush=True)
        keep&=~np.isin(pf,bad).any(1)
        keep=single_removed_region(keep)
    loops=boundary_loops(pf[keep])
    loops=sorted(loops,key=len,reverse=True)
    print('Retained',sum(keep),'hair removed',sum(~keep),'loops',[len(x) for x in loops],flush=True)
    np.savez_compressed(dest/'selection.npz',keep=keep,physical_vertices=pv,physical_faces=pf,
                        original_to_physical=inv,probability=probability,protected=protected)
    for i,l in enumerate(loops):
        np.save(dest/f'boundary_{i}.npy',l)
        print('loop',i,'bounds',pv[l].min(0),pv[l].max(0),flush=True)
    colors=sample_texture(texture,uv[f].mean(1)).astype(np.uint8)
    colors[~keep]=[232,132,132]
    panels=[]
    for angle in (0,90,180,270):
        a=np.radians(angle);r=np.array([[np.cos(a),0,np.sin(a)],[0,1,0],[-np.sin(a),0,np.cos(a)]])
        pts=(v-[0,.14,0])@r.T;s=650;span=.35
        xy=np.column_stack((pts[:,0]*s/span+s/2,-pts[:,1]*s/span+s/2)).astype(np.int32)
        im=np.full((s,s,3),240,np.uint8)
        for j in np.argsort(pts[f,2].mean(1)):cv2.fillConvexPoly(im,xy[f[j]],colors[j].tolist())
        panels.append(im)
    Image.fromarray(np.concatenate(panels,axis=1)).save(dest/'selected_region.jpg',quality=94)


if __name__=='__main__':prepare()
