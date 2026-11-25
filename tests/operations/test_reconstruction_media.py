"""Real video decoding, time provenance and reconstruction-frame evidence."""
import cv2
import numpy as np
import pytest

from integrations.photo_head.reconstruction_source.workbench_pipeline import media


def movie(path):
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 12, (96, 128))
    rng = np.random.default_rng(42)
    for i in range(24):
        frame = rng.integers(0, 255, (128, 96, 3), dtype=np.uint8)
        cv2.circle(frame, (20+i*2, 60), 12, (240, 60, 20), -1)
        out.write(frame)
    out.release()


def test_extracts_actual_frames_with_monotonic_timestamps_and_thumbnail_evidence(tmp_path):
    video = tmp_path/'input.mp4'; movie(video)
    meta = media.probe_video(video)
    assert meta['duration'] == pytest.approx(2, abs=.1)
    events = []
    records = media.extract_video(video, tmp_path/'out', video_index=0, interval=.3, emit=lambda **e: events.append(e))
    assert len(records) >= 5
    assert all(b['time_seconds'] > a['time_seconds'] for a, b in zip(records, records[1:]))
    assert all((tmp_path/'out/images'/r['name']).is_file() for r in records)
    assert all(len(r['sha256']) == 64 for r in records)
    assert any(e.get('kind') == 'frame' for e in events)
    assert all(r['video_index'] == 0 for r in records)


def test_invalid_media_and_missing_visual_coverage_are_not_accepted(tmp_path):
    path = tmp_path/'bad.mov'; path.write_bytes(b'not a video')
    with pytest.raises(ValueError, match='视频'):
        media.probe_video(path)
    with pytest.raises(ValueError, match='三段'):
        media.select_frames([{'video_index': 0}], target=180)
