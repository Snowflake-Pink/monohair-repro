"""Current-image head parsing; no subject-specific cached masks or coordinates."""
from pathlib import Path
import sys

import cv2
import numpy as np
import torch

HEAD_LABELS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 17, 18]
MEAN = np.array([.485, .456, .406], np.float32)
STD = np.array([.229, .224, .225], np.float32)


class Parser:
    def __init__(self, config, *, saliency=True):
        sys.path.insert(0, config['parser_source'])
        from resnet import Resnet18
        Resnet18.init_weight = lambda self: None
        from model import BiSeNet
        torch.set_num_threads(4)
        self.device = 'mps' if torch.backends.mps.is_available() else 'cpu'
        self.net = BiSeNet(n_classes=19).eval().requires_grad_(False)
        self.net.load_state_dict(torch.load(config['parser_checkpoint'], map_location='cpu', weights_only=True), strict=True)
        self.net.to(self.device)
        self.salient = None
        if saliency:
            import onnxruntime as ort
            options = ort.SessionOptions(); options.intra_op_num_threads = 4
            self.salient = ort.InferenceSession(config['saliency_model'], sess_options=options, providers=['CPUExecutionProvider'])

    def predict(self, rgb):
        image = (cv2.resize(rgb, (512, 512)).astype(np.float32)/255 - MEAN)/STD
        with torch.inference_mode():
            output = self.net(torch.from_numpy(image.transpose(2, 0, 1).copy())[None].to(self.device))[0]
        labels = output.argmax(1)[0].cpu().numpy().astype(np.uint8)
        return cv2.resize(labels, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_NEAREST)

    def mask(self, rgb):
        height, width = rgb.shape[:2]
        labels = self.predict(rgb)
        image = (cv2.resize(rgb, (320, 320)).astype(np.float32)/255-MEAN)/STD
        prediction = self.salient.run(None, {self.salient.get_inputs()[0].name: image.transpose(2, 0, 1)[None]})[0][0, 0]
        prediction = (prediction-prediction.min())/max(float(np.ptp(prediction)), 1e-6)
        person = cv2.resize(prediction, (width, height)) > .35
        coarse = (np.isin(labels, HEAD_LABELS)&person).astype(np.uint8)
        n, cc, stats, centers = cv2.connectedComponentsWithStats(coarse)
        if n < 2:
            raise ValueError('未识别到完整头部')
        hair = (labels == 17)&person
        hair_count = np.bincount(cc.ravel(), weights=hair.ravel().astype(float), minlength=n)[1:]
        score = (hair_count+stats[1:, 4]*.02)/(1+3*(centers[1:, 0]/width-.5)**2)
        selected = 1+int(score.argmax()); x, y, bw, bh, _ = stats[selected]
        pad = round(max(bw, bh)*.15)
        x0, x1, y0, y1 = max(0, x-pad), min(width, x+bw+pad), max(0, y-pad), min(height, y+bh+pad)
        crop_labels = self.predict(rgb[y0:y1, x0:x1])
        fine = np.zeros_like(coarse)
        fine[y0:y1, x0:x1] = np.isin(crop_labels, HEAD_LABELS)&person[y0:y1, x0:x1]
        n, cc, stats, centers = cv2.connectedComponentsWithStats(fine)
        if n < 2:
            fine = (coarse == 1).astype(np.uint8)
        else:
            fine = (cc == 1+int(stats[1:, 4].argmax())).astype(np.uint8)
        fine = cv2.morphologyEx(fine, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        contours, _ = cv2.findContours(fine, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(fine, contours, -1, 1, thickness=cv2.FILLED)
        if fine.sum() < .01*width*height or fine.sum() > .88*width*height:
            raise ValueError('头部掩膜面积异常')
        alpha = cv2.dilate(fine, np.ones((5, 5), np.uint8))*255
        yy, xx = np.where(fine)
        return alpha, dict(head_bbox=[int(xx.min()), int(yy.min()), int(xx.max()), int(yy.max())], head_pixels=int(fine.sum()))


def segment_frames(config, records, emit):
    root = Path(config['job_root']); folder = root/'object_masks'; folder.mkdir(exist_ok=True)
    previews = root/'previews'; parser = Parser(config)
    kept, rejected = [], []
    for index, record in enumerate(records):
        rgb = cv2.cvtColor(cv2.imread(str(root/'images'/record['name'])), cv2.COLOR_BGR2RGB)
        try:
            mask, details = parser.mask(rgb)
            cv2.imwrite(str(folder/(record['name']+'.png')), mask)
            record = {**record, **details}; kept.append(record)
            if index % 3 == 0:
                image = rgb.copy(); image[mask < 128] = [228, 231, 230]
                scale = min(1, 360/image.shape[0])
                image = cv2.resize(image, (round(image.shape[1]*scale), round(image.shape[0]*scale)))
                name = 'mask-'+record['name']; cv2.imwrite(str(previews/name), cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
                emit(stage='mask', kind='mask', key=name[:-4], path=str(previews/name), video_index=record['video_index'],
                     time_seconds=record['time_seconds'], progress=(index+1)/len(records), message='保留脸、双耳与后脑，排除背景')
        except ValueError as error:
            rejected.append(dict(name=record['name'], reason=str(error)))
        emit(stage='mask', progress=(index+1)/len(records), counts={'masked': len(kept), 'rejected': len(rejected), 'selected': len(records)},
             message=f'头部掩膜 {index+1}/{len(records)}')
    if len(kept) < 45 or any(sum(r['video_index'] == i for r in kept) < 10 for i in range(3)):
        raise ValueError('三段视频可用头部画面不足，请检查拍摄是否包含完整绕头视角')
    return kept, rejected
