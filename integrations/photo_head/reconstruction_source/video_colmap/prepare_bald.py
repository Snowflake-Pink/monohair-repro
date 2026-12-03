"""Render-based semantic hair selection on the actual textured head scan."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import torch
import trimesh
from PIL import Image

BASE=Path(__file__).resolve().parent
ROOT=BASE.parents[1]
sys.path.insert(0,str(BASE.parent))
from geometry import sample_texture


def main():
    dest=BASE/'bald_work';dest.mkdir(exist_ok=True)
    mesh=trimesh.load(BASE.parent/'outputs/me_video_scan/head.obj',force='mesh',process=False)
    v=np.array(mesh.vertices);f=np.array(mesh.faces);uv=mesh.visual.uv
    texture=np.array(mesh.visual.material.image.convert('RGB'))
    color=sample_texture(texture,uv[f].mean(1)).astype(np.uint8)
    sys.path.insert(0,str(ROOT/'MonoHair/submodules/face-parsing.PyTorch'))
    from resnet import Resnet18
    Resnet18.init_weight=lambda self:None
    from model import BiSeNet
    torch.set_num_threads(4)
    net=BiSeNet(n_classes=19).eval().requires_grad_(False)
    checkpoint=Path.home()/'Library/Caches/face-colmap-venv/face_parsing_79999.pth'
    net.load_state_dict(torch.load(checkpoint,map_location='cpu',weights_only=True),strict=True)
    net.to('mps')
    votes=np.zeros((len(f),19),np.float64);panels=[]
    views=[(a,0) for a in range(0,360,45)]+[(0,65),(180,65)]
    for yaw,pitch in views:
        a,b=np.radians([yaw,pitch])
        ry=np.array([[np.cos(a),0,np.sin(a)],[0,1,0],[-np.sin(a),0,np.cos(a)]])
        rx=np.array([[1,0,0],[0,np.cos(b),-np.sin(b)],[0,np.sin(b),np.cos(b)]])
        pts=(v-np.array([0,.14,0]))@(rx@ry).T
        s=700;span=.35
        xy=np.column_stack((pts[:,0]/span*s+s/2,-pts[:,1]/span*s+s/2)).astype(np.int32)
        image=np.full((s,s,3),240,np.uint8);ids=np.full((s,s),-1,np.int32)
        for j in np.argsort(pts[f,2].mean(1)):
            cv2.fillConvexPoly(image,xy[f[j]],color[j].tolist())
            cv2.fillConvexPoly(ids,xy[f[j]],int(j))
        inp=cv2.resize(image,(512,512)).astype(np.float32)/255
        inp=(inp-np.array([.485,.456,.406]))/np.array([.229,.224,.225])
        with torch.inference_mode():
            labels=net(torch.from_numpy(inp.transpose(2,0,1).astype(np.float32).copy())[None].to('mps'))[0].argmax(1)[0].cpu().numpy().astype(np.uint8)
        labels=cv2.resize(labels,(s,s),interpolation=cv2.INTER_NEAREST)
        visible=ids>=0
        np.add.at(votes,(ids[visible],labels[visible]),1)
        overlay=image.copy();hair=labels==17
        overlay[hair]=(.3*overlay[hair]+.7*np.array([255,80,80])).astype(np.uint8)
        cv2.putText(overlay,f'yaw {yaw} pitch {pitch}',(12,25),0,.65,(20,20,20),2)
        panel=np.concatenate([image,overlay],axis=1)
        Image.fromarray(panel).save(dest/f'selection_{yaw}_{pitch}.jpg',quality=92)
        panels.append(cv2.resize(panel,(700,350)))
        np.savez_compressed(dest/f'view_{yaw}_{pitch}.npz',face_ids=ids,labels=labels)
        if yaw==0 and pitch==0:
            for h in np.arange(0,.29,.02):
                py=round(-(h-.14)/span*s+s/2)
                cv2.line(image,(0,py),(s,py),(255,100,100),1)
                cv2.putText(image,f'{h:.2f}',(10,py-3),0,.5,(255,0,0),1)
            Image.fromarray(image).save(dest/'coordinates.jpg')
        print(yaw,pitch,'hair pixels',int(hair.sum()),flush=True)
    np.save(dest/'semantic_votes.npy',votes)
    sheet=np.concatenate([np.concatenate(panels[i:i+2],axis=1) for i in range(0,len(panels),2)],axis=0)
    Image.fromarray(sheet).save(dest/'selections.jpg',quality=92)


if __name__=='__main__':main()
