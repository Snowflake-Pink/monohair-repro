"""Captions, timeline and the before/after wipe drawn over rendered frames."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import scene as sc

ACCENT = (107, 235, 204)
WHITE = (240, 242, 245)
FONT_FILES = (
    "NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf", "NotoSansSC-Regular.otf", "NotoSansSC-Regular.ttf",
    "SourceHanSansSC-Regular.otf", "SourceHanSansCN-Regular.otf", "PingFang.ttc", "msyh.ttc", "wqy-microhei.ttc",
    "DroidSansFallbackFull.ttf", "DroidSansFallback.ttf",
)
LATIN_FILES = ("Inter-Regular.ttf", "NotoSans-Regular.ttf", "DroidSans.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf",
               "arial.ttf", "Helvetica.ttc")
FONT_DIRS = ("/usr/share/fonts", "/usr/local/share/fonts", "~/.fonts", "~/.local/share/fonts", "/System/Library/Fonts", "/Library/Fonts",
             "C:/Windows/Fonts")

# seconds into the outro: the divider comes in, holds through the turn, and leaves
WIPE_IN, WIPE_HOLD, WIPE_OUT, WIPE_GONE = 1.0, 1.8, 5.2, 6.0
SUBJECT_X = .585            # where the head sits across the frame (the renderer shifts it right of the captions)


def _on_disk(names):
    found = {}
    for folder in FONT_DIRS:
        folder = Path(folder).expanduser()
        if folder.is_dir():
            for file in folder.rglob("*"):
                if file.name in names:
                    found.setdefault(file.name, file)
    return next((str(found[name]) for name in names if name in found), None)


def _has(font, char):
    """Whether a font draws this character itself rather than its missing-glyph box."""
    return bytes(font.getmask(char)) != bytes(font.getmask("\U0010fffd")) or char.isspace()


def find_font(path=None):
    """A font file with Chinese glyphs: the given one, $HAIR_FILM_FONT, a known family on disk, or what fontconfig offers."""
    for candidate in (path, os.environ.get("HAIR_FILM_FONT"), _on_disk(FONT_FILES)):
        if candidate:
            return str(candidate)
    if shutil.which("fc-match"):
        result = subprocess.run(["fc-match", "-f", "%{file}", ":lang=zh"], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    raise RuntimeError("no font with Chinese glyphs found; pass --font or set HAIR_FILM_FONT")


def wipe_position(local):
    """Where the before/after divider stands during the outro, as a fraction of the frame width; None when it is away."""
    if not WIPE_IN < local < WIPE_GONE:
        return None
    presence = min(sc._ease((local - WIPE_IN) / (WIPE_HOLD - WIPE_IN)), sc._ease((WIPE_GONE - local) / (WIPE_GONE - WIPE_OUT)))
    return presence * SUBJECT_X


class Overlay:
    def __init__(self, scene, size, font=None):
        self.scene, self.size = scene, size
        self.k = size[1] / 1080
        self.font_file = find_font(font)
        # some Chinese fonts carry no Latin letters or digits: those come from a second face
        complete = all(_has(ImageFont.truetype(self.font_file, 40), char) for char in "A8m")
        self.latin_file = self.font_file if complete else _on_disk(LATIN_FILES) or self.font_file
        self.fonts, self.choice = {}, {}
        x, y = np.meshgrid(np.linspace(-1, 1, size[0]), np.linspace(-1, 1, size[1]))
        self.vignette = (1 - .30 * np.clip((x * x * .8 + y * y) - .35, 0, 1) ** 1.2)[..., None].astype(np.float32)
        self.scrim = (.36 * np.clip(1 - np.linspace(0, 1, size[0]) / .46, 0, 1) ** 1.5)[None, :, None].astype(np.float32)
        below = np.clip((np.arange(size[1]) - (size[1] - 200 * self.k)) / (200 * self.k), 0, 1) ** 1.4      # keeps the timeline legible
        self.scrim = 1 - (1 - self.scrim) * (1 - .55 * below[:, None, None].astype(np.float32))
        edges = [sc.INTRO]
        for step in scene.steps:
            edges.append(edges[-1] + step.duration)
        self.edges = edges

    def font(self, size, latin=False):
        key = (max(8, int(round(size * self.k))), latin)
        if key not in self.fonts:
            self.fonts[key] = ImageFont.truetype(self.latin_file if latin else self.font_file, key[0])
        return self.fonts[key]

    def runs(self, text, size):
        """The text split into stretches drawn with one face: Latin and digits from the Latin face when it has them."""
        pieces = []
        for char in text:
            if char not in self.choice:
                order = (True, False) if ord(char) < 0x3000 else (False, True)
                self.choice[char] = next((latin for latin in order if _has(self.font(40 / self.k, latin), char)), order[0])
            if pieces and pieces[-1][0] == self.choice[char]:
                pieces[-1][1] += char
            else:
                pieces.append([self.choice[char], char])
        return [(self.font(size, latin), chunk) for latin, chunk in pieces]

    def measure(self, text, size, spacing=0):
        """Width of a line in layout units (1/1080 of the frame height)."""
        return (sum(font.getlength(chunk) for font, chunk in self.runs(text, size)) + spacing * self.k * len(text)) / self.k

    def wrap(self, text, size, width):
        """Break a line to a width (layout units). Numbers stay with their unit and Latin words stay whole."""
        lines, line = [], ""
        for token in re.findall(r"[0-9][0-9.,°–-]* ?[A-Za-z°%]*|[A-Za-z]+|.", text):
            if line and self.measure(line + token.rstrip(), size) > width and token not in "，。、；：）":
                lines.append(line.rstrip())
                line = ""
            line += token if line else token.lstrip()
        return lines + [line] if line else lines

    def text(self, draw, xy, text, size, color=WHITE, alpha=1., anchor="la", spacing=0):
        if alpha <= .004 or not text:
            return
        fill = (*color, int(round(255 * min(alpha, 1.))))
        x, y = xy[0] * self.k, xy[1] * self.k + self.font(size).getmetrics()[0]       # both faces sit on one baseline
        if anchor == "ra":
            x -= self.measure(text, size, spacing) * self.k
        for font, chunk in self.runs(text, size):
            for piece in (chunk if spacing else [chunk]):                              # letter-spaced labels go character by character
                draw.text((x, y), piece, font=font, fill=fill, anchor="ls")
                x += font.getlength(piece) + spacing * self.k

    def _step_panel(self, draw, step, local):
        show = min(sc._ease(local / .5), sc._ease((step.duration - local) / .45))
        x, y = 112 - 22 * (1 - sc._ease(local / .5)), 250
        total = len(self.scene.steps)
        self.text(draw, (x, y), f"步骤 {step.index + 1} / {total}", 26, ACCENT, show, spacing=2)
        self.text(draw, (x, y + 46), step.name, 78, WHITE, show)
        draw.rectangle([x * self.k, (y + 158) * self.k, (x + 64) * self.k, (y + 161) * self.k], fill=(*ACCENT, int(255 * show)))
        row = y + 196
        for label, body in (("分区", step.section), ("做法", step.how)):
            self.text(draw, (x, row + 5), label, 22, ACCENT, show * .9, spacing=2)
            for line in self.wrap(body, 30, 470):
                self.text(draw, (x + 84, row), line, 30, WHITE, show * .88)
                row += 44
            row += 18
        done = sc._ease((local - step.cut_begin - step.sweep * .85) / .6) * show
        if done > 0:
            self.text(draw, (x, row + 14), f"{step.share_cut:.0%}", 58, ACCENT, done)
            width = self.measure(f"{step.share_cut:.0%}", 58)
            self.text(draw, (x + width + 16, row + 22), "的发丝被剪短", 24, WHITE, done * .8)
            self.text(draw, (x + width + 16, row + 54), f"平均剪去 {step.mean_removed_mm:.0f} mm", 24, WHITE, done * .8)

    def _intro_panel(self, draw, local):
        scene = self.scene
        show = min(sc._ease(local / .6), sc._ease((sc.INTRO - local) / .45))
        x, y = 112, 250
        self.text(draw, (x, y), "剪发方案", 26, ACCENT, show, spacing=2)
        self.text(draw, (x, y + 46), "逐步剪发过程", 78, WHITE, show)
        draw.rectangle([x * self.k, (y + 158) * self.k, (x + 64) * self.k, (y + 161) * self.k], fill=(*ACCENT, int(255 * show)))
        self.text(draw, (x, y + 190), f"{scene.asset_id} · {scene.total_strands:,} 根发丝 · 共 {len(scene.steps)} 步", 28, WHITE, show * .8)
        for i, step in enumerate(scene.steps[:8]):
            appear = show * sc._ease((local - .7 - .3 * i) / .5)
            self.text(draw, (x, y + 262 + 52 * i), f"{i + 1:02d}", 26, ACCENT, appear)
            self.text(draw, (x + 56, y + 258 + 52 * i), step.name, 32, WHITE, appear * .92)
            width = self.measure(step.name, 32)
            section = step.section if len(step.section) <= 14 else step.section[:13] + "…"
            self.text(draw, (x + 56 + width + 18, y + 264 + 52 * i), section, 24, WHITE, appear * .55)

    def _outro_panel(self, draw, local):
        scene = self.scene
        show = sc._ease(local / .6)
        x, y = 112, 250
        self.text(draw, (x, y), "完成", 26, ACCENT, show, spacing=2)
        self.text(draw, (x, y + 46), "剪前 / 剪后", 78, WHITE, show)
        draw.rectangle([x * self.k, (y + 158) * self.k, (x + 64) * self.k, (y + 161) * self.k], fill=(*ACCENT, int(255 * show)))
        if scene.steps:
            shorter = scene.steps[-1].keep_after < scene.sample.length - 1e-6
            removed = (scene.sample.length - scene.steps[-1].keep_after)[shorter]
            self.text(draw, (x, y + 190), f"共 {len(scene.steps)} 步 · {shorter.mean():.0%} 的发丝被剪短", 28, WHITE, show * .8)
            self.text(draw, (x, y + 234), f"这些发丝平均剪去 {removed.mean() * 1000:.0f} mm", 28, WHITE, show * .8)

    def _timeline(self, draw, t):
        scene, k = self.scene, self.k
        left, right, y = 112, self.size[0] / k - 112, 1080 - 92
        total = scene.duration
        at = lambda value: left + (right - left) * value / total
        draw.rectangle([left * k, y * k, right * k, (y + 2) * k], fill=(255, 255, 255, 38))
        draw.rectangle([left * k, (y - 1) * k, at(min(t, total)) * k, (y + 3) * k], fill=(*ACCENT, 235))
        marks = [(0., "原始发型")] + [(self.edges[i], f"{i + 1:02d} {step.name}") for i, step in enumerate(scene.steps)] + [(self.edges[-1], "完成")]
        for i, (start, label) in enumerate(marks):
            end = marks[i + 1][0] if i + 1 < len(marks) else total
            now = start <= t < end
            draw.rectangle([at(start) * k - 1, (y - 6) * k, at(start) * k + 1, (y + 8) * k], fill=(255, 255, 255, 150 if now else 70))
            self.text(draw, (at(start), y + 20), label, 20, WHITE, .95 if now else .42)
        shown = f"画面显示 {scene.sample.count:,} 根"
        if scene.sample.count < scene.total_strands:
            shown += f"（全部 {scene.total_strands:,} 根）"
        self.text(draw, (right, 84), shown, 20, WHITE, .42, anchor="ra")
        self.text(draw, (left, 84), "HAIR OPERATIONS", 20, ACCENT, .8, spacing=4)

    def apply(self, image, t, before=None):
        """Finish a rendered frame: optional before/after wipe, vignette, captions. `before` is the uncut hair from the same camera."""
        scene = self.scene
        kind, step, local = sc.moment(scene, t)
        frame = image.astype(np.float32)
        layer = Image.new("RGBA", self.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        divider = wipe_position(local) if kind == "outro" else None
        if divider is not None and before is not None:
            column = int(round(divider * self.size[0]))
            frame[:, :column] = before[:, :column]
            x, top, bottom = column, 150 * self.k, (1080 - 170) * self.k
            draw.rectangle([x - 1, top, x + 1, bottom], fill=(*ACCENT, 230))
            near = sc._ease((divider / SUBJECT_X - .55) / .45)
            self.text(draw, (x / self.k - 20, 150), "剪前", 30, WHITE, near, anchor="ra")
            self.text(draw, (x / self.k + 20, 150), "剪后", 30, ACCENT, near)
        frame *= self.vignette
        frame *= 1 - self.scrim
        if kind == "intro":
            self._intro_panel(draw, local)
        elif kind == "outro":
            self._outro_panel(draw, local)
        else:
            self._step_panel(draw, step, local)
        self._timeline(draw, t)
        layer = np.asarray(layer, dtype=np.float32)
        alpha = layer[..., 3:] / 255
        frame = frame * (1 - alpha) + layer[..., :3] * alpha
        return np.clip(frame + .5, 0, 255).astype(np.uint8)
