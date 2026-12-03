"""Local video frames and head masks. Original video files are never modified."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import cv2
import numpy as np
from PIL import Image, ImageDraw

BASE=Path(__file__).resolve().parent
ROOT=BASE.parents[1]


def extract():
    dest=BASE/'images';dest.mkdir(exist_ok=True)
    metadata=json.loads((BASE/'video_metadata.json').read_text())
    records=[]
    for video_index,meta in enumerate(metadata):
        cap=cv2.VideoCapture(meta['source'])
        fps=cap.get(cv2.CAP_PROP_FPS);duration=float(meta['duration'])
        # Three candidates per time bin; select on head-region sharpness.
        target={int(round(t*fps)):(bin_id,t) for bin_id,start in enumerate(np.arange(.5,duration-.5,.6))
                for t in [start,start+.12,start+.24] if t<duration-.4}
        best={};i=0
        while True:
            ok,frame=cap.read()
            if not ok: break
            if i in target:
                bin_id,t=target[i];h,w=frame.shape[:2]
                gray=cv2.cvtColor(frame[int(h*.12):int(h*.74),int(w*.15):int(w*.85)],cv2.COLOR_BGR2GRAY)
                gray=cv2.resize(gray,(400,500))
                score=float(cv2.Laplacian(gray,cv2.CV_32F).var())
                if bin_id not in best or score>best[bin_id][0]:best[bin_id]=(score,t,i,frame.copy())
            i+=1
        cap.release()
        for bin_id,(score,t,frame_index,frame) in sorted(best.items()):
            name=f'v{video_index}_{bin_id:04d}.jpg';path=dest/name
            cv2.imwrite(str(path),frame,[cv2.IMWRITE_JPEG_QUALITY,97])
            records.append(dict(name=name,video=Path(meta['source']).name,time_seconds=t,
                source_frame=frame_index,sharpness=score,width=frame.shape[1],height=frame.shape[0],
                sha256=hashlib.file_digest(path.open('rb'),'sha256').hexdigest()))
        print(meta['source'],len(best),'selected',flush=True)
    (BASE/'frames.json').write_text(json.dumps(records,indent=2))


def segment(limit=None,resume=False):
    import torch
    import onnxruntime as ort
    torch.set_num_threads(4)
    sys.path.insert(0,str(ROOT/'MonoHair/submodules/face-parsing.PyTorch'))
    from resnet import Resnet18
    # A full, strictly checked parsing checkpoint follows, so a separate
    # ImageNet initialization/download would only duplicate these weights.
    Resnet18.init_weight=lambda self:None
    from model import BiSeNet
    device='mps' if torch.backends.mps.is_available() else 'cpu'
    net=BiSeNet(n_classes=19).eval().requires_grad_(False)
    checkpoint=Path.home()/'Library/Caches/face-colmap-venv/face_parsing_79999.pth'
    state=torch.load(checkpoint,map_location='cpu',weights_only=True)
    print(net.load_state_dict(state,strict=True),flush=True);net.to(device)
    opts=ort.SessionOptions();opts.intra_op_num_threads=4
    salient=ort.InferenceSession(str(Path.home()/'.u2net/u2net.onnx'),sess_options=opts,providers=['CPUExecutionProvider'])
    records=json.loads((BASE/'frames.json').read_text())
    if limit:records=records[::max(1,len(records)//limit)][:limit]
    for d in ['masks','object_masks','masked','mask_previews']:(BASE/d).mkdir(exist_ok=True)
    mean=np.array([.485,.456,.406],np.float32);std=np.array([.229,.224,.225],np.float32)

    def predict(rgb):
        inp=cv2.resize(rgb,(512,512)).astype(np.float32)/255
        inp=(inp-mean)/std
        with torch.inference_mode():
            result=net(torch.from_numpy(inp.transpose(2,0,1).copy())[None].to(device))[0]
        labels=result.argmax(1)[0].cpu().numpy().astype(np.uint8)
        return cv2.resize(labels,(rgb.shape[1],rgb.shape[0]),interpolation=cv2.INTER_NEAREST)

    head_labels=[1,2,3,4,5,6,7,8,9,10,11,12,13,14,17,18]
    kept=[]
    first_cache=BASE/'object_masks'/('v0_0000.jpg.png')
    cache_start=first_cache.stat().st_mtime if first_cache.exists() else time.time()
    for i,rec in enumerate(records):
        maskpath=BASE/'masks'/(rec['name']+'.png')
        objectpath=BASE/'object_masks'/(rec['name']+'.png')
        if resume and maskpath.exists() and objectpath.exists() and objectpath.stat().st_mtime>=cache_start:
            cached=cv2.imread(str(objectpath),cv2.IMREAD_GRAYSCALE)
            yy,xx=np.where(cached>128)
            if len(xx):
                rec.update(head_bbox=[int(xx.min()),int(yy.min()),int(xx.max()),int(yy.max())],head_pixels=int(len(xx)))
                kept.append(rec);continue
        rgb=np.array(Image.open(BASE/'images'/rec['name']).convert('RGB'))
        h,w=rgb.shape[:2];labels=predict(rgb)
        small=cv2.resize(rgb,(320,320)).astype(np.float32)/255
        sinp=((small-mean)/std).transpose(2,0,1)[None].astype(np.float32)
        pred=salient.run(None,{salient.get_inputs()[0].name:sinp})[0][0,0]
        pred=(pred-pred.min())/max(float(np.ptp(pred)),1e-6)
        person=cv2.resize(pred,(w,h))>.35
        skin=(rgb[:,:,0].astype(float)-rgb[:,:,1]>4)&(rgb[:,:,0].astype(float)-rgb[:,:,2]>10)
        hair=(labels==17)&(rgb.max(2)<170)
        mask=(np.isin(labels,head_labels)&(person|(labels==17))&((labels!=14)|skin)).astype(np.uint8)
        n,cc,stats,centers=cv2.connectedComponentsWithStats(mask)
        if n<2:raise RuntimeError('No head parsing: '+rec['name'])
        # The principal head is the large component closest to image center.
        ids=np.arange(1,n)
        hair_count=np.bincount(cc.ravel(),weights=hair.ravel().astype(float),minlength=n)[1:]
        scores=(hair_count+stats[1:,4]*.01)/(1+3*((centers[1:,0]/w-.5)**2))
        idx=ids[scores.argmax()];x,y,bw,bh,_=stats[idx]
        coarse=(cc==idx).astype(np.uint8)
        pad=int(max(bw,bh)*.15)
        x0=max(0,x-pad);x1=min(w,x+bw+pad);y0=max(0,y-pad);y1=min(h,y+bh+pad)
        # Reparse a close crop for facial boundaries and ears; then restore the
        # original pixel coordinates so masks do not change camera intrinsics.
        crop_labels=predict(rgb[y0:y1,x0:x1])
        fine=(np.isin(crop_labels,head_labels)&(person[y0:y1,x0:x1]|(crop_labels==17))&
              ((crop_labels!=14)|skin[y0:y1,x0:x1])).astype(np.uint8)
        full=np.zeros((h,w),np.uint8);full[y0:y1,x0:x1]=fine
        n,cc,stats,_=cv2.connectedComponentsWithStats(full)
        if n<2:
            full=coarse
            rec['segmentation_fallback']='coarse semantic mask; fine crop was empty'
        else:
            hair_count=np.bincount(cc.ravel(),weights=hair.ravel().astype(float),minlength=n)[1:]
            full=(cc==(1+np.argmax(hair_count+stats[1:,4]*.01))).astype(np.uint8)
        full=cv2.morphologyEx(full,cv2.MORPH_CLOSE,np.ones((9,9),np.uint8))
        # Fill small facial holes (neutral eye whites or shirt-colored pixels
        # inside the contour) without joining detached background fragments.
        contours,_=cv2.findContours(full,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(full,contours,-1,1,thickness=cv2.FILLED)
        # Preserve the nose/ears. Exclude mask edges only in the SIFT mask.
        alpha=cv2.dilate(full,np.ones((5,5),np.uint8))*255
        mask=cv2.erode(full,np.ones((7,7),np.uint8))*255
        cv2.imwrite(str(maskpath),mask)
        cv2.imwrite(str(BASE/'object_masks'/(rec['name']+'.png')),alpha)
        Image.fromarray(np.dstack([rgb,alpha])).save(BASE/'masked'/Path(rec['name']).with_suffix('.png'))
        if i%10==0 or limit:
            preview=rgb.copy();preview[alpha<128]=240
            im=Image.fromarray(preview);im.thumbnail((270,480))
            im.save(BASE/'mask_previews'/rec['name'],quality=92)
        yy,xx=np.where(full>0)
        rec.update(head_bbox=[int(xx.min()),int(yy.min()),int(xx.max()),int(yy.max())],head_pixels=int(full.sum()))
        kept.append(rec)
        if i%10==0:print('Segmented',i+1,'/',len(records),rec['name'],rec['head_bbox'],flush=True)
    (BASE/('mask_sample.json' if limit else 'masked_frames.json')).write_text(json.dumps(kept,indent=2))
    previews=sorted((BASE/'mask_previews').glob('*.jpg'))
    panels=[]
    for p in previews:
        im=Image.open(p);cell=Image.new('RGB',(270,510),'white');cell.paste(im,(0,25))
        ImageDraw.Draw(cell).text((5,5),p.name,fill='black');panels.append(cell)
    cols=8;sheet=Image.new('RGB',(cols*270,((len(panels)+cols-1)//cols)*510),'white')
    for i,p in enumerate(panels):sheet.paste(p,((i%cols)*270,(i//cols)*510))
    sheet.save(BASE/'mask_contact.jpg',quality=92)


def filter_reviewed():
    """Apply the saved visual-review exclusions for this exact video set."""
    all_path=BASE/'masked_frames_all.json'
    if not all_path.exists():
        all_path.write_bytes((BASE/'masked_frames.json').read_bytes())
    records=json.loads(all_path.read_text())
    rejected={r['name'] for r in json.loads((BASE/'rejected_frames.json').read_text())}
    accepted=[r for r in records if r['name'] not in rejected]
    (BASE/'masked_frames.json').write_text(json.dumps(accepted,indent=2))
    print(f'Visual review: {len(accepted)}/{len(records)} frames retained')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['extract','segment','filter']);p.add_argument('--limit',type=int)
    p.add_argument('--resume',action='store_true')
    args=p.parse_args()
    if args.stage=='extract':extract()
    elif args.stage=='filter':filter_reviewed()
    else:segment(args.limit,args.resume)
