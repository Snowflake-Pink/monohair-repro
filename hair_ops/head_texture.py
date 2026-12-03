"""Reproject a verified current-video observation into a local atlas region."""
import json
from pathlib import Path
import sys

import cv2
import numpy as np


def alignment(reference,observed):
    reference=np.asarray(reference,float);observed=np.asarray(observed,float)
    stable=np.r_[np.arange(27,36),np.arange(36,48),np.arange(48,55)]
    matrix,inliers=cv2.estimateAffinePartial2D(reference[stable],observed[stable],method=cv2.RANSAC,ransacReprojThreshold=5,maxIters=3000)
    if matrix is None:raise ValueError('真实画面不能可靠对齐当前面部')
    prediction=np.c_[reference[stable],np.ones(len(stable))]@matrix.T
    eye=np.linalg.norm(observed[36:42].mean(0)-observed[42:48].mean(0))
    error=float(np.median(np.linalg.norm(prediction-observed[stable],axis=1))/max(eye,1))
    if error>.12 or int(inliers.sum())<len(stable)*.6:raise ValueError('真实画面与扫描面部的对齐误差过大')
    return matrix,error


def depth_map(v,f,center,span,size):
    from .head_adjust import triangle_pixels
    xy=np.column_stack([(v[:,0]-center[0])/span+.5,.5-(v[:,1]-center[1])/span])
    tex=np.column_stack([xy[:,0],1-xy[:,1]])
    depth=np.full((size,size),-np.inf)
    for face in f:
        p=triangle_pixels(tex[face],depth.shape)
        if p is None:continue
        yy,xx,bary=p;values=bary@v[face,2];depth[yy,xx]=np.maximum(depth[yy,xx],values)
    return depth


def reproject(config,v,f,uv,image,weights,emit):
    from .head_adjust import triangle_pixels
    source=Path(config['source_root']);sys.path.insert(0,str(source))
    from reconstruction import FaceReconstructor
    root=Path(config['job_root']);frames=root/'selected_frames.json'
    if not frames.is_file():raise ValueError('缺少本次视频画面，无法做真实纹理修复')
    records=json.loads(frames.read_text());engine=FaceReconstructor(config['model_assets'])
    center=(v.min(0)+v.max(0))/2;span=max(np.ptp(v[:,0]),np.ptp(v[:,1]))*1.18;size=1000
    # The current scan already has observed 3D landmarks. Project those directly;
    # a face detector on a synthetic bald render is not a reliable extra gate.
    lm=np.load(root/'work/anatomical/template_fit.npz')['scan_landmarks']
    reference=np.column_stack([(lm[:,0]-center[0])/span*(size-1)+(size-1)/2,
                               -(lm[:,1]-center[1])/span*(size-1)+(size-1)/2])
    # Inspect actual chronological observations across the complete eye-level orbit,
    # then high/low videos if necessary; no other person's cached frame is used.
    candidates=[]
    for video in range(3):
        group=[r for r in records if r['video_index']==video]
        for index in np.linspace(0,len(group)-1,min(len(group),20)).round().astype(int):candidates.append(group[index])
    best=None;region=config['operation']['region']
    for index,record in enumerate(candidates):
        path=(root/'images'/record['name']).resolve()
        if not path.is_relative_to(root/'images') or not path.is_file():continue
        bgr=cv2.imread(str(path));rgb=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB)
        try:
            observed=engine.reconstruct(bgr)['image_landmarks'][:,:2]
            left,right=observed[36:42].mean(0),observed[42:48].mean(0);eye=float(np.linalg.norm(right-left))
            if eye<30:continue
            yaw=abs(float((observed[30,0]-(left[0]+right[0])/2)/eye))
            if yaw>.35:continue
            matrix,error=alignment(reference,observed)
            def opening(ids):
                q=observed[ids];return (np.linalg.norm(q[1]-q[5])+np.linalg.norm(q[2]-q[4]))/max(2*np.linalg.norm(q[0]-q[3]),1)
            opened=opening(np.arange(36,42)) if region=='left_eye' else opening(np.arange(42,48)) if region=='right_eye' else .25
            if region in ['left_eye','right_eye'] and opened<.12:continue
            score=np.log1p(record.get('sharpness',1))*(1-yaw)*(1-error)*min(1,eye/100)*(opened/.25)
            if best is None or score>best[0]:best=(score,record,rgb,matrix,error,opened)
        except (ValueError,IndexError):continue
        if index%6==0:emit(progress=.28+.15*(index+1)/len(candidates),message=f'检查本次视频的清晰可见画面 {index+1}/{len(candidates)}')
    if best is None:raise ValueError('没有找到可可靠对齐的清晰画面；保留原版本，请补拍睁眼正面视频')
    _,record,rgb,matrix,error,opened=best
    diagnostic=dict(frame=record['name'],alignment_error=error,matrix=matrix.tolist())
    (Path(config['folder'])/'texture_observation.json').write_text(json.dumps(diagnostic))
    projected=np.column_stack([(v[:,0]-center[0])/span*(size-1)+(size-1)/2,
                               -(v[:,1]-center[1])/span*(size-1)+(size-1)/2])
    observed_xy=np.c_[projected,np.ones(len(projected))]@matrix.T
    # Visibility comes from the actual current head, so back-facing chart islands
    # cannot accidentally receive photographed eyes or lips.
    depth=depth_map(v,f,center,span,size)
    normal=np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]])
    output=image.copy();mask=np.zeros(image.shape[:2],np.uint8);patches=[]
    for face in f[(weights[f].max(1)>0)&(normal[:,2]>0)]:
        pixels=triangle_pixels(uv[face],image.shape[:2])
        if pixels is None:continue
        yy,xx,bary=pixels;alpha=np.clip(bary@weights[face],0,1)*config['operation']['strength']
        xy=bary@observed_xy[face];screen=bary@projected[face];z=bary@v[face,2]
        sx=np.clip(screen[:,0].round().astype(int),0,size-1);sy=np.clip(screen[:,1].round().astype(int),0,size-1)
        visible=abs(z-depth[sy,sx])<.002
        inside=(xy[:,0]>=1)&(xy[:,0]<rgb.shape[1]-2)&(xy[:,1]>=1)&(xy[:,1]<rgb.shape[0]-2)&visible&(alpha>.001)
        if not inside.any():continue
        yy,xx,xy,alpha=yy[inside],xx[inside],xy[inside],alpha[inside]
        sample=cv2.remap(rgb,xy[:,0].astype(np.float32)[None],xy[:,1].astype(np.float32)[None],cv2.INTER_LINEAR)[0]
        patches.append((yy,xx,alpha,sample))
    if sum(len(p[0]) for p in patches)<120:
        diagnostic.update(covered_pixels=sum(len(p[0]) for p in patches),weighted_vertices=int((weights>0).sum()),front_faces=int(((weights[f].max(1)>0)&(normal[:,2]>0)).sum()))
        (Path(config['folder'])/'texture_observation.json').write_text(json.dumps(diagnostic))
        raise ValueError('真实画面在选定区域的有效覆盖不足')
    original=np.concatenate([image[y,x] for y,x,_,_ in patches]);observed=np.concatenate([sample for _,_,_,sample in patches])
    shift=np.clip(np.median(original,axis=0)-np.median(observed,axis=0),-35,35)
    for yy,xx,alpha,sample in patches:
        sample=np.clip(sample.astype(float)+shift,0,255)
        output[yy,xx]=np.clip(image[yy,xx]*(1-alpha[:,None])+sample*alpha[:,None],0,255).round().astype(np.uint8)
        mask[yy,xx]=1
    provenance=dict(frame=record['name'],video_index=record['video_index'],time_seconds=record['time_seconds'],
                    sha256=record.get('sha256'),landmark_alignment_error=error,eye_opening_estimate=opened,
                    scope='observed image texture only; eyelid geometry is unchanged')
    emit(progress=.55,message='已使用本次视频 '+record['name']+' 的真实画面修复局部纹理')
    return output,mask,provenance
