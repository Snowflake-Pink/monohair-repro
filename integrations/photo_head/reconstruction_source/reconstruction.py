"""CPU inference based on the official 3DDFA_V2/FaceBoxes networks.

Preprocessing and projection follow upstream TDDFA.py and utils/functions.py.
Only SHA-verified upstream checkpoints and BFM files are deserialized.
"""
import hashlib
import json
import pickle
from pathlib import Path

import cv2
import numpy as np
import torch

from third_party.models.mobilenet_v1 import mobilenet
from third_party.FaceBoxes.models.faceboxes import FaceBoxesNet
from third_party.FaceBoxes.utils.prior_box import PriorBox
from geometry import mirror_unseen_uv


def verify_assets(root):
    manifest = json.loads((root.parent / 'assets_manifest.json').read_text())
    for item in manifest['files']:
        if not item['destination'].startswith('assets/'):
            continue
        path = root.parent / item['destination']
        if not path.is_file():
            raise FileNotFoundError(f'Missing {path.name}. Run setup.py first.')
        data = path.read_bytes()
        digest = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if digest != item['sha']:
            raise ValueError(f'Asset checksum mismatch: {path.name}. Run setup.py to restore it.')


def crop_square(image, roi, size=120):
    sx, sy, ex, ey = np.round(roi).astype(int)
    if ex <= sx or ey <= sy or max(ex - sx, ey - sy) > 8 * max(image.shape[:2]):
        raise ValueError('Invalid face crop.')
    output = np.zeros((ey - sy, ex - sx, 3), np.uint8)
    left, top = max(0, sx), max(0, sy)
    right, bottom = min(image.shape[1], ex), min(image.shape[0], ey)
    if right > left and bottom > top:
        output[top - sy:bottom - sy, left - sx:right - sx] = image[top:bottom, left:right]
    return cv2.resize(output, (size, size), interpolation=cv2.INTER_LINEAR)


def project_vertices(shape, parameter, roi):
    pose = parameter[:12].reshape(3, 4)
    points = (pose[:, :3] @ shape.T + pose[:, 3:4]).T
    points[:, 0] -= 1
    points[:, 2] -= 1
    points[:, 1] = 120 - points[:, 1]
    sx, sy, ex, ey = roi
    points[:, 0] = points[:, 0] * (ex - sx) / 120 + sx
    points[:, 1] = points[:, 1] * (ey - sy) / 120 + sy
    points[:, 2] *= (ex - sx + ey - sy) / 240
    points[:, 2] -= points[:, 2].min()
    return points


class FaceReconstructor:
    def __init__(self, asset_dir=None, eye_distance_mm=63.):
        self.asset_dir = Path(asset_dir or Path(__file__).parent / 'assets')
        if not np.isfinite(eye_distance_mm) or not 40 <= eye_distance_mm <= 85:
            raise ValueError('eye_distance_mm must be between 40 and 85.')
        verify_assets(self.asset_dir)
        torch.set_num_threads(min(4, torch.get_num_threads()))
        self.eye_distance = eye_distance_mm / 1000
        self.net = mobilenet(widen_factor=1., num_classes=62)
        checkpoint = torch.load(self.asset_dir / 'mb1_120x120.pth', map_location='cpu', weights_only=True)
        # Upstream checkpoint also contains a training-only 136D landmark head.
        state = {k.removeprefix('module.').replace('fc_param.', 'fc.'): v
                 for k, v in checkpoint['state_dict'].items()
                 if not k.removeprefix('module.').startswith('fc_lm.')}
        self.net.load_state_dict(state, strict=True)
        self.net.eval()
        self.detector = FaceBoxesNet(phase='test', size=None, num_classes=2)
        state = torch.load(self.asset_dir / 'FaceBoxesProd.pth', map_location='cpu', weights_only=True)
        if 'state_dict' in state:
            state = state['state_dict']
        self.detector.load_state_dict({k.removeprefix('module.'): v for k, v in state.items()}, strict=True)
        self.detector.eval()
        # Files originate from the pinned official repository and pass SHA verification above.
        with (self.asset_dir / 'bfm_noneck_v3.pkl').open('rb') as stream:
            self.bfm = pickle.load(stream, encoding='latin1')
        with (self.asset_dir / 'param_mean_std_62d_120x120.pkl').open('rb') as stream:
            norms = pickle.load(stream, encoding='latin1')
        self.mean, self.std = norms['mean'].ravel(), norms['std'].ravel()
        with (self.asset_dir / 'tri.pkl').open('rb') as stream:
            # The upstream screen-space triangles are inward in our canonical
            # Y-up, Z-front frame. Reverse once for Blender/PLY/backface culling.
            self.faces = pickle.load(stream, encoding='latin1').T.astype(int)[:, [0, 2, 1]]
        self.keypoint_ids = self.bfm['keypoints'].reshape(-1, 3)[:, 0] // 3

    @torch.inference_mode()
    def detect(self, image):
        if image is None or image.ndim != 3 or min(image.shape[:2]) < 32:
            raise ValueError('Expected a readable color image at least 32 pixels wide/high.')
        h, w = image.shape[:2]
        scale = min(1., 720 / h, 1080 / w)
        small = cv2.resize(image, (int(w * scale), int(h * scale))) if scale < 1 else image
        height, width = small.shape[:2]
        value = (small.astype(np.float32) - (104, 117, 123)).astype(np.float32)
        loc, conf = self.detector(torch.from_numpy(value.transpose(2, 0, 1).copy()).unsqueeze(0))
        priors = PriorBox(image_size=(height, width)).forward()
        delta = loc[0]
        centers = priors[:, :2] + delta[:, :2] * .1 * priors[:, 2:]
        sizes = priors[:, 2:] * torch.exp(delta[:, 2:] * .2)
        boxes = torch.cat([centers - sizes / 2, centers + sizes / 2], 1).numpy()
        boxes *= np.array([width, height, width, height]) / scale
        scores = conf[0, :, 1].numpy()
        order = np.flatnonzero(scores > .6)
        order = order[np.argsort(scores[order])[::-1]][:5000]
        keep = []
        while len(order):
            index = order[0]
            keep.append(index)
            if len(order) == 1:
                break
            rest = order[1:]
            tl = np.maximum(boxes[index, :2], boxes[rest, :2])
            br = np.minimum(boxes[index, 2:], boxes[rest, 2:])
            intersection = np.maximum(br - tl + 1, 0).prod(1)
            area = np.maximum(boxes[:, 2:] - boxes[:, :2] + 1, 0).prod(1)
            iou = intersection / np.maximum(area[index] + area[rest] - intersection, 1e-10)
            order = rest[iou <= .3]
        return np.column_stack([boxes[keep], scores[keep]]) if keep else np.empty((0, 5))

    @torch.inference_mode()
    def predict(self, image, roi):
        crop = crop_square(image, roi)
        tensor = torch.from_numpy(crop.transpose(2, 0, 1).copy()).float()
        prediction = self.net(((tensor - 127.5) / 128).unsqueeze(0))[0].numpy()
        return prediction * self.std + self.mean

    def reconstruct(self, image, face_index=0):
        boxes = self.detect(image)
        if len(boxes) == 0:
            raise ValueError('No face detected. Use a clear frontal photo without heavy occlusion.')
        # Reproducible ordering: largest face first, then image X.
        boxes = sorted(boxes, key=lambda b: (-(b[2] - b[0]) * (b[3] - b[1]), b[0]))
        if not 0 <= face_index < len(boxes):
            raise ValueError(f'face_index must be in 0..{len(boxes) - 1}.')
        box = boxes[face_index]
        old_size = (box[2] - box[0] + box[3] - box[1]) / 2
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + old_size * .14
        side = int(old_size * 1.58)
        roi = [cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2]
        for iteration in range(2):
            parameter = self.predict(image, roi)
            flat = self.bfm['u'].ravel() + self.bfm['w_shp'] @ parameter[12:52] + self.bfm['w_exp'] @ parameter[52:62]
            shape = flat.reshape(-1, 3)
            projected = project_vertices(shape, parameter, roi)
            landmarks = projected[self.keypoint_ids]
            if iteration == 0:
                lo, hi = landmarks[:, :2].min(0), landmarks[:, :2].max(0)
                cx, cy = (lo + hi) / 2
                side = np.max(hi - lo) * np.sqrt(2)
                roi = [cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2]
        left, right = shape[self.keypoint_ids[36:42]].mean(0), shape[self.keypoint_ids[42:48]].mean(0)
        origin = (left + right) / 2
        scale = self.eye_distance / np.linalg.norm(right - left)
        vertices = (shape - origin) * scale
        neutral = (self.bfm['u'].ravel() + self.bfm['w_shp'] @ parameter[12:52]).reshape(-1, 3)
        neutral = (neutral - origin) * scale
        height, width = image.shape[:2]
        uv = np.column_stack([projected[:, 0] / (width - 1), 1 - projected[:, 1] / (height - 1)])
        clipped_fraction = float(np.mean(np.any((uv < 0) | (uv > 1), axis=1)))
        uv, texture_inferred = mirror_unseen_uv(vertices, self.faces, np.clip(uv, 0, 1),
                                                parameter[:12].reshape(3, 4)[:, :3])
        return dict(vertices=vertices, neutral_vertices=neutral, faces=self.faces.copy(),
                    uv=uv, landmarks=vertices[self.keypoint_ids],
                    image_landmarks=landmarks, projected=projected, parameter=parameter,
                    keypoint_ids=self.keypoint_ids, bbox=np.asarray(box), roi=np.asarray(roi),
                    face_count=len(boxes), clipped_uv_fraction=clipped_fraction,
                    texture_inferred=texture_inferred,
                    bfm_units_to_meters=scale, bfm_origin=origin)
