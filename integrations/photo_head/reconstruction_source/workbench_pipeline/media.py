"""Timestamp-based extraction; every thumbnail points to a decoded input frame."""
import hashlib
import json
from pathlib import Path
import subprocess

import cv2
import numpy as np


def probe_video(path):
    try:
        result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_streams',
                                 '-show_format', '-of', 'json', str(path)], capture_output=True, text=True, timeout=30, check=True)
        data = json.loads(result.stdout); stream = data['streams'][0]
        duration = float(stream.get('duration', data['format'].get('duration', 0)))
        width, height = int(stream['width']), int(stream['height'])
        if not np.isfinite(duration) or not .5 <= duration <= 180 or min(width, height) < 64 or max(width, height) > 8192:
            raise ValueError('视频需为 0.5–180 秒，分辨率 64–8192 像素')
        rotation = next((s.get('rotation', 0) for s in stream.get('side_data_list', []) if 'rotation' in s), 0)
        return dict(duration=duration, width=width, height=height, rotation=rotation, codec=stream['codec_name'])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as error:
        raise ValueError(f'无法读取视频 {Path(path).name}：{error}') from error


def extract_video(path, folder, *, video_index, interval=.2, emit=lambda **event: None):
    folder = Path(folder); images = folder/'images'; previews = folder/'previews'
    images.mkdir(parents=True, exist_ok=True); previews.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(path)); records = []
    if not cap.isOpened():
        raise ValueError('无法解码视频')
    cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
    frame_index, target, last = 0, 0., -1.
    try:
        while True:
            ok, image = cap.read()
            if not ok:
                break
            timestamp = cap.get(cv2.CAP_PROP_POS_MSEC)/1000
            if timestamp+1e-6 < last:
                raise ValueError('视频时间戳倒退，需重新导出视频')
            last = timestamp
            if timestamp+1e-6 >= target:
                name = f'v{video_index}_{len(records):04d}.jpg'
                height, width = image.shape[:2]
                gray = cv2.cvtColor(image[int(height*.12):int(height*.82), int(width*.18):int(width*.82)], cv2.COLOR_BGR2GRAY)
                gray = cv2.resize(gray, (240, 320))
                score = float(cv2.Laplacian(gray, cv2.CV_32F).var())
                brightness = float(np.mean(gray))
                if not cv2.imwrite(str(images/name), image, [cv2.IMWRITE_JPEG_QUALITY, 97]):
                    raise OSError('无法写入视频帧')
                digest = hashlib.sha256((images/name).read_bytes()).hexdigest()
                record = dict(name=name, video=Path(path).name, video_index=video_index, time_seconds=float(timestamp),
                              source_frame=frame_index, width=width, height=height, sharpness=score, brightness=brightness, sha256=digest)
                records.append(record)
                small = cv2.resize(image, (round(width*min(1, 360/height)), min(height, 360)))
                cv2.imwrite(str(previews/name), small, [cv2.IMWRITE_JPEG_QUALITY, 85])
                emit(stage='extract', kind='frame', path=str(previews/name), key='frame-'+name[:-4],
                     video_index=video_index, time_seconds=float(timestamp), sharpness=score,
                     extracted=len(records), message=f'正在从第 {video_index+1} 段视频抽取实际画面')
                target = len(records)*interval
            frame_index += 1
            # Limits include corrupt videos with timestamps that never advance.
            if frame_index > 50000:
                raise ValueError('视频帧数超过本地处理限制')
    finally:
        cap.release()
    if len(records) < 2:
        raise ValueError('视频有效画面不足')
    return records


def select_frames(records, target=180):
    if {r.get('video_index') for r in records} != {0, 1, 2}:
        raise ValueError('需要三段视频的有效画面')
    selected = []
    for index in range(3):
        group = [r for r in records if r['video_index'] == index]
        bins = np.array_split(np.arange(len(group)), min(len(group), target//3))
        for ids in bins:
            candidates = [group[int(i)] for i in ids]
            usable = [r for r in candidates if 12 < r.get('brightness', 128) < 248]
            selected.append(max(usable or candidates, key=lambda r: r.get('sharpness', 0)))
    selected.sort(key=lambda r: (r['video_index'], r['time_seconds']))
    if len(selected) < 30:
        raise ValueError('可用画面不足 30 张，请上传三段完整绕头视频')
    return selected
