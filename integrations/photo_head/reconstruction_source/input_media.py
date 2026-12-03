"""Read EXIF-correct photos or select a usable video frame; no multi-view claim."""
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageOps

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.bmp', '.webp', '.tif', '.tiff'}
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.avi', '.mkv', '.m4v', '.webm'}


def yaw_degrees(parameter):
    rotation = parameter[:12].reshape(3, 4)[:, :3]
    return float(np.degrees(np.arctan2(rotation[2, 0], rotation[2, 2])))


def load_source(path, engine, max_frames=24, face_index=0):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f'Input file does not exist: {path}')
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        with Image.open(path) as source:
            image = np.asarray(ImageOps.exif_transpose(source).convert('RGB'))[:, :, ::-1].copy()
        # Bound RAM/inference cost, preserving the exact image used for UV projection.
        ratio = min(1, 2048 / max(image.shape[:2]))
        if ratio < 1:
            image = cv2.resize(image, None, fx=ratio, fy=ratio)
        result = engine.reconstruct(image, face_index=face_index)
        return image, dict(type='image', path=str(path), resize_ratio=ratio,
                          note='Single-view reconstruction with a statistical face prior.'), result
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        raise ValueError('Use JPG/PNG/WEBP/TIFF images, or MP4/MOV/AVI/MKV video. Convert HEIC to JPG first.')
    if max_frames < 1:
        raise ValueError('max_frames must be positive.')
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise ValueError('Cannot open video. Convert it to H.264 MP4.')
    count, fps = int(capture.get(cv2.CAP_PROP_FRAME_COUNT)), capture.get(cv2.CAP_PROP_FPS)
    if count < 1:
        capture.release()
        raise ValueError('Cannot read video frame count. Convert it to H.264 MP4.')
    best = None
    candidates = []
    try:
        for index in np.unique(np.linspace(0, count - 1, min(max_frames, count)).astype(int)):
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(index))
            ok, image = capture.read()
            if not ok:
                candidates.append(dict(frame=int(index), status='decode_failed'))
                continue
            ratio = min(1, 1280 / max(image.shape[:2]))
            if ratio < 1:
                image = cv2.resize(image, None, fx=ratio, fy=ratio)
            try:
                result = engine.reconstruct(image, face_index=face_index)
            except ValueError as error:
                candidates.append(dict(frame=int(index), status='no_usable_face', reason=str(error)))
                continue
            box = result['bbox'][:4].astype(int)
            box[:2] = np.maximum(box[:2], 0)
            box[2:] = np.minimum(box[2:], [image.shape[1], image.shape[0]])
            crop = image[box[1]:box[3], box[0]:box[2]]
            sharpness = float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
            yaw = abs(yaw_degrees(result['parameter']))
            area_fraction = (box[2] - box[0]) * (box[3] - box[1]) / image.shape[0] / image.shape[1]
            score = float(np.log1p(sharpness) - yaw / 15 + np.sqrt(area_fraction))
            candidates.append(dict(frame=int(index), status='ok', sharpness=sharpness,
                                   yaw_degrees=yaw, score=score))
            if best is None or score > best[0]:
                best = (score, image.copy(), result, int(index))
    finally:
        capture.release()
    if best is None:
        raise ValueError('No face detected in sampled video frames. Use a clear frontal photo or video.')
    return best[1], dict(type='video', path=str(path), frame_count=count, fps=float(fps),
                        selected_frame=best[3], selected_time_seconds=best[3] / fps if fps > 0 else None,
                        candidates=candidates, note='Best-frame selection followed by single-view reconstruction; not multi-view fusion.'), best[2]
