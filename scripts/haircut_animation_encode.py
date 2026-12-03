#!/usr/bin/env python
"""Validate and package a real PNG render sequence without network or model calls.

Prefer a normal local FFmpeg build. Some installed applications ship an FFmpeg
that can remux H.264 but cannot read PNG sequences: in that case, the installed
Blender encodes the images, then FFmpeg adds MP4 faststart. FFprobe independently
checks the resulting codec, dimensions, duration and decoded frame count. PIL
creates the small GIF and contact sheet; none of these steps edits hair geometry.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import time
import uuid

from PIL import Image, ImageDraw, ImageFont


REPO_ROOT = Path(__file__).resolve().parents[1]
VIDEO_NAME = "haircut_animation.mp4"
GIF_NAME = "haircut_animation.gif"
GIF_LIMIT = 20 * 1024 * 1024


def _path(value):
    p = Path(value).expanduser()
    return p.resolve() if p.is_absolute() else (REPO_ROOT / p).resolve()


def _hash(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def _run(command, timeout=120):
    result = subprocess.run([str(x) for x in command], capture_output=True,
                            text=True, encoding="utf-8", errors="replace",
                            timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(f"{Path(command[0]).name} exited {result.returncode}: "
                           + (result.stderr or result.stdout)[-6000:])
    return result.stdout, result.stderr


def _executables(name):
    paths = []
    override = os.environ.get(name.upper() + "_BINARY")
    if override:
        paths.append(Path(override))
    located = shutil.which(name)
    if located:
        paths.append(Path(located))
    # Known local application installs; do not search the user's files.
    local_roots = {Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")),
                   Path.home() / "AppData/Local"}
    if name in ("ffmpeg", "ffprobe"):
        for local in sorted(local_roots):
            for app in ("Trae CN", "TRAE SOLO CN"):
                paths.append(local / "Programs" / app / "resources/app/bin" / (name + ".exe"))
        paths.append(Path(sys.executable).parent / "Scripts" / (name + ".exe"))
        paths.append(Path(sys.executable).parent / "Lib/site-packages/panda3d_tools" / (name + ".exe"))
    elif name == "blender":
        base = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Blender Foundation"
        if base.is_dir():
            paths.extend(sorted(base.glob("Blender */blender.exe"), reverse=True))
    seen = set()
    for item in paths:
        item = item.resolve()
        if str(item).lower() not in seen and item.is_file():
            seen.add(str(item).lower())
            yield item


def _discover():
    diagnostics = []
    ffmpeg = probe = full_encoder = None
    for name in ("ffmpeg", "ffprobe"):
        for candidate in _executables(name):
            try:
                version, _ = _run([candidate, "-version"], 20)
                if not version.startswith(name + " version"):
                    raise RuntimeError("unexpected version response")
                if name == "ffprobe":
                    probe = candidate
                    break
                if ffmpeg is None:
                    ffmpeg = candidate
                demuxers, _ = _run([candidate, "-hide_banner", "-demuxers"], 20)
                encoders, _ = _run([candidate, "-hide_banner", "-encoders"], 20)
                decoders, _ = _run([candidate, "-hide_banner", "-decoders"], 20)
                if (re.search(r"\bimage2\s", demuxers)
                        and re.search(r"\blibx264\s", encoders)
                        and re.search(r"\bpng\s", decoders)):
                    full_encoder = candidate
                    break
                diagnostics.append(f"{candidate}: remux-only build; PNG sequence input unavailable")
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                diagnostics.append(f"{candidate}: {exc}")
    if ffmpeg is None or probe is None:
        raise RuntimeError("A runnable local ffmpeg and ffprobe are required. " + "\n".join(diagnostics))
    blender = None
    if full_encoder is None:
        blender = next(_executables("blender"), None)
        if blender is None:
            raise RuntimeError("The local FFmpeg lacks PNG input and Blender was not found")
    return ffmpeg, probe, full_encoder, blender, diagnostics


def validate_frames(frames_dir, expected_frames):
    """Check exact numbering, fully decode every image, and enforce one size."""
    if isinstance(expected_frames, bool) or not isinstance(expected_frames, int) or expected_frames < 1:
        raise ValueError("expected_frames must be a positive integer")
    source = _path(frames_dir)
    if not source.is_dir():
        raise FileNotFoundError(source)
    expected = [source / f"frame_{i:04d}.png" for i in range(1, expected_frames + 1)]
    actual = {p.name for p in source.glob("frame_*.png")}
    wanted = {p.name for p in expected}
    if actual != wanted:
        raise ValueError(f"Incomplete or unexpected sequence: missing={sorted(wanted - actual)[:12]}, "
                         f"extra={sorted(actual - wanted)[:12]}")
    size = None
    sequence_hash = hashlib.sha256()
    for path in expected:
        with Image.open(path) as im:
            im.load()
            if im.format != "PNG":
                raise ValueError(f"Not a PNG image: {path.name}")
            if size is None:
                size = im.size
            elif im.size != size:
                raise ValueError(f"Frame size mismatch: {path.name} is {im.size}, expected {size}")
        sequence_hash.update(path.name.encode("utf-8"))
        sequence_hash.update(bytes.fromhex(_hash(path)))
    if min(size) < 2 or size[0] % 2 or size[1] % 2:
        raise ValueError("H.264 yuv420p requires positive even source width and height")
    return expected, size, sequence_hash.hexdigest()


_BLENDER_ENCODER = r'''
import bpy, json, sys
from pathlib import Path
args=json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text(encoding='utf-8'))
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene
scene.render.resolution_x=args['width']
scene.render.resolution_y=args['height']
scene.render.resolution_percentage=100
scene.render.fps=args['fps']
scene.frame_start=1
scene.frame_end=args['count']
if hasattr(scene.render.image_settings,'media_type'):
    scene.render.image_settings.media_type='VIDEO'
scene.render.image_settings.file_format='FFMPEG'
scene.render.ffmpeg.format='MPEG4'
scene.render.ffmpeg.codec='H264'
scene.render.ffmpeg.constant_rate_factor='HIGH'
scene.render.ffmpeg.ffmpeg_preset='GOOD'
scene.render.ffmpeg.audio_codec='NONE'
scene.render.ffmpeg.gopsize=args['fps']*2
scene.render.filepath=args['output']
scene.render.use_file_extension=True
scene.render.use_sequencer=True
scene.view_settings.view_transform='Standard'
scene.view_settings.look='None'
scene.view_settings.exposure=0
scene.view_settings.gamma=1
editor=scene.sequence_editor_create()
strip=editor.strips.new_image('Rendered haircut frames',args['first'],channel=1,frame_start=1)
for index in range(2,args['count']+1):
    strip.elements.append('frame_%04d.png'%index)
strip.frame_final_duration=args['count']
bpy.ops.render.render(animation=True)
'''


def _encode_mp4(frames, size, fps, scratch, ffmpeg, full_encoder, blender):
    output = scratch / VIDEO_NAME
    pattern = frames[0].parent / "frame_%04d.png"
    logs = []
    if full_encoder is not None:
        command = [full_encoder, "-hide_banner", "-nostdin", "-n", "-framerate", fps,
                   "-start_number", 1, "-i", pattern, "-frames:v", len(frames),
                   "-an", "-c:v", "libx264", "-preset", "medium", "-crf", 19,
                   "-pix_fmt", "yuv420p", "-movflags", "+faststart", output]
        stdout, stderr = _run(command, 3600)
        logs.append(stdout + stderr)
        backend = "ffmpeg_libx264"
    else:
        helper = scratch / "blender_encode.py"
        helper.write_text(_BLENDER_ENCODER, encoding="utf-8")
        config = scratch / "blender_encode.json"
        raw_mp4 = scratch / "blender_h264.mp4"
        config.write_text(json.dumps(dict(width=size[0], height=size[1], fps=fps,
                          count=len(frames), first=str(frames[0]), output=str(raw_mp4))), encoding="utf-8")
        stdout, stderr = _run([blender, "--background", "--factory-startup", "--python", helper,
                               "--", config], 3600)
        logs.append(stdout + stderr)
        if not raw_mp4.is_file():
            raise RuntimeError("Blender did not produce the requested MP4; " + logs[-1][-5000:])
        stdout, stderr = _run([ffmpeg, "-hide_banner", "-nostdin", "-n", "-i", raw_mp4,
                               "-map", "0:v:0", "-c:v", "copy", "-an", "-movflags",
                               "+faststart", output], 600)
        logs.append(stdout + stderr)
        backend = "blender_ffmpeg_h264_then_ffmpeg_faststart_remux"
    (scratch / "encode.log").write_text("\n".join(logs), encoding="utf-8")
    return output, backend


def _has_faststart(path):
    positions = {}
    length = path.stat().st_size
    with path.open("rb") as handle:
        pos = 0
        while pos + 8 <= length:
            handle.seek(pos)
            atom_size, kind = struct.unpack(">I4s", handle.read(8))
            if atom_size == 1:
                atom_size = struct.unpack(">Q", handle.read(8))[0]
            elif atom_size == 0:
                atom_size = length - pos
            if atom_size < 8 or pos + atom_size > length:
                break
            positions.setdefault(kind, pos)
            pos += atom_size
    return b"moov" in positions and b"mdat" in positions and positions[b"moov"] < positions[b"mdat"]


def verify_video(path, probe, size, fps, expected_frames):
    response, _ = _run([probe, "-v", "error", "-select_streams", "v:0", "-count_frames",
                       "-show_entries", "stream=codec_name,pix_fmt,width,height,avg_frame_rate,nb_frames,nb_read_frames:format=duration",
                       "-of", "json", path], 600)
    metadata = json.loads(response)
    if len(metadata.get("streams", [])) != 1:
        raise RuntimeError("MP4 must contain one selected video stream")
    stream = metadata["streams"][0]
    count = int(stream.get("nb_read_frames", stream.get("nb_frames", -1)))
    duration = float(metadata["format"]["duration"])
    numerator, denominator = stream["avg_frame_rate"].split("/")
    rate = int(numerator) / int(denominator)
    checks = dict(codec_h264=stream.get("codec_name") == "h264",
                  pixel_format_yuv420p=stream.get("pix_fmt") == "yuv420p",
                  dimensions=(stream.get("width"), stream.get("height")) == tuple(size),
                  decoded_frame_count=count == expected_frames,
                  frame_rate=abs(rate - fps) < 1e-6,
                  duration=abs(duration - expected_frames / fps) <= max(.05, 1 / fps),
                  faststart=_has_faststart(path))
    if not all(checks.values()):
        raise RuntimeError("MP4 verification failed: " + json.dumps(checks))
    return dict(checks=checks, decoded_frames=count, duration_seconds=duration,
                width=size[0], height=size[1], fps=rate, codec="h264", pixel_format="yuv420p")


def _contact_sheet(frames, fps, path):
    indices = sorted(set(round(i * (len(frames) - 1) / 5) for i in range(6)))
    width = 480
    with Image.open(frames[0]) as source:
        height = round(source.height * width / source.width)
    gap, caption = 12, 34
    rows = math.ceil(len(indices) / 3)
    sheet = Image.new("RGB", (3 * width + 4 * gap, rows * (height + caption) + (rows + 1) * gap), "#eee9df")
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 21)
    except OSError:
        font = ImageFont.load_default()
    for cell, index in enumerate(indices):
        x, y = gap + cell % 3 * (width + gap), gap + cell // 3 * (height + caption + gap)
        with Image.open(frames[index]) as source:
            sheet.paste(source.convert("RGB").resize((width, height), Image.Resampling.LANCZOS), (x, y))
        draw.text((x + 4, y + height + 6), f"{index / fps:.2f} s  /  frame {index + 1}", fill="#35332d", font=font)
    sheet.save(path)
    return dict(frame_numbers=[x + 1 for x in indices], width=sheet.width, height=sheet.height)


def _gif(frames, fps, path):
    duration = len(frames) / fps
    for width, target_fps in ((480, 12), (400, 10), (320, 8)):
        with Image.open(frames[0]) as first:
            width = min(width, first.width)
        count = min(len(frames), max(1, math.ceil(duration * target_fps)))
        # Include both endpoints while preserving the original total duration.
        indices = [round(i * (len(frames) - 1) / max(1, count - 1)) for i in range(count)]
        images = []
        for index in indices:
            with Image.open(frames[index]) as source:
                height = max(1, round(source.height * width / source.width))
                images.append(source.convert("RGB").resize((width, height), Image.Resampling.LANCZOS))
        # A shared palette prevents color shifts as scissors and hair move.
        samples = images[::max(1, len(images) // 8)]
        palette_image = Image.new("RGB", (width * len(samples), height))
        for col, sample in enumerate(samples):
            palette_image.paste(sample, (col * width, 0))
        palette = palette_image.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
        quantized = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im in images]
        total_centiseconds = max(count, round(duration * 100))
        durations = [10 * (round((i + 1) * total_centiseconds / count)
                           - round(i * total_centiseconds / count)) for i in range(count)]
        quantized[0].save(path, save_all=True, append_images=quantized[1:], loop=0,
                          duration=durations, disposal=2, optimize=False)
        if path.stat().st_size <= GIF_LIMIT:
            with Image.open(path) as result:
                actual_duration = 0
                for i in range(result.n_frames):
                    result.seek(i)
                    actual_duration += result.info.get("duration", 0)
                if abs(actual_duration / 1000 - duration) > max(.03, 1 / fps):
                    raise RuntimeError("GIF duration differs from the rendered sequence")
                return dict(width=width, height=height, sampled_fps=count / duration,
                            decoded_frames=result.n_frames, duration_seconds=actual_duration / 1000,
                            loop=0, size_limit_bytes=GIF_LIMIT)
        path.unlink()  # Only this script's private, newly generated GIF.
    raise RuntimeError("GIF exceeds 20 MB even at 320 px / 8 fps")


def encode_sequence(frames_dir, out_dir, fps=24, expected_frames=288):
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 120:
        raise ValueError("fps must be an integer between 1 and 120")
    started = time.monotonic()
    frames, size, source_hash = validate_frames(frames_dir, expected_frames)
    output = _path(out_dir)
    names = (VIDEO_NAME, GIF_NAME, "contact_sheet.png", "manifest.json", "encode.log")
    for name in names:
        if (output / name).exists():
            raise FileExistsError(f"Refusing to overwrite existing output: {output / name}")
    ffmpeg, probe, full, blender, diagnostics = _discover()
    output.mkdir(parents=True, exist_ok=True)
    scratch = output / ("_encoding_" + uuid.uuid4().hex[:10])
    scratch.mkdir(exist_ok=False)
    # Keep diagnostic files on failure; publish deliverables only after verification.
    mp4, backend = _encode_mp4(frames, size, fps, scratch, ffmpeg, full, blender)
    checked = verify_video(mp4, probe, size, fps, expected_frames)
    sheet_info = _contact_sheet(frames, fps, scratch / "contact_sheet.png")
    gif_info = _gif(frames, fps, scratch / GIF_NAME)
    manifest = dict(schema_version="1.0", status="completed", model_calls=0,
                    frames_dir=str(frames[0].parent), expected_frames=expected_frames,
                    frame_pattern="frame_%04d.png", start_number=1, fps=fps,
                    source_sequence_sha256=source_hash, encoding_backend=backend,
                    ffmpeg=str(full or ffmpeg), ffprobe=str(probe),
                    blender=str(blender) if blender else None,
                    executable_diagnostics=diagnostics, video=checked, gif=gif_info,
                    contact_sheet=sheet_info, elapsed_seconds=round(time.monotonic() - started, 3),
                    outputs={})
    for name in names:
        if name == "manifest.json":
            continue
        generated = scratch / name
        destination = output / name
        # Path.rename does not replace an existing target on Windows. The earlier
        # check also protects other platforms from accidental normal overwrites.
        if destination.exists():
            raise FileExistsError(destination)
        generated.rename(destination)
        manifest["outputs"][name] = dict(path=str(destination), bytes=destination.stat().st_size,
                                         sha256=_hash(destination))
    with (output / "manifest.json").open("x", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    manifest["manifest_path"] = str(output / "manifest.json")
    # Leave tiny helper/config and any intermediate MP4 for provenance. The
    # published MP4 is the independently validated faststart version.
    return manifest


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--expected-frames", type=int, default=288)
    args = parser.parse_args(argv)
    result = encode_sequence(args.frames_dir, args.out, args.fps, args.expected_frames)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
