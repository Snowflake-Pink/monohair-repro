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


def _draws_chinese(path):
    try:
        return _has(ImageFont.truetype(str(path), 40), "剪")
    except OSError:
        return False


def find_font(path=None):
    """A font file with Chinese glyphs: the given one, $HAIR_FILM_FONT, a known family on disk, or what fontconfig offers.

    Machines differ (a compute node may lack the fonts of the login node), so every candidate must draw Chinese.
    """
    for candidate in (path, os.environ.get("HAIR_FILM_FONT")):
        if candidate:
            if not _draws_chinese(candidate):
                raise RuntimeError(f"{candidate} has no Chinese glyphs")
            return str(candidate)
    for folder in FONT_DIRS:
        folder = Path(folder).expanduser()
        if folder.is_dir():
            for name in FONT_FILES:
                for file in folder.rglob(name):
                    if _draws_chinese(file):
                        return str(file)
    if shutil.which("fc-match"):
        result = subprocess.run(["fc-match", "-f", "%{file}", ":lang=zh"], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip() and _draws_chinese(result.stdout.strip()):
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
        self.edges = [*scene.step_start, scene.duration - sc.OUTRO]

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

    def _heading(self, draw, x, y, eyebrow, title, show):
        self.text(draw, (x, y), eyebrow, 26, ACCENT, show, spacing=2)
        self.text(draw, (x, y + 46), title, 72, WHITE, show)
        draw.rectangle([x * self.k, (y + 150) * self.k, (x + 64) * self.k, (y + 153) * self.k], fill=(*ACCENT, int(255 * show)))
        return y + 186

    def _paragraph(self, draw, x, y, text, size, width, alpha, color=WHITE, leading=1.5):
        for line in self.wrap(text, size, width):
            self.text(draw, (x, y), line, size, color, alpha)
            y += size * leading
        return y

    def _step_panel(self, draw, step, local):
        show = min(sc._ease(local / .5), sc._ease((step.duration - local) / .45))
        x = 112 - 22 * (1 - sc._ease(local / .5))
        phase = f" · {step.phase}" if step.phase else ""
        row = self._heading(draw, x, 200, f"步骤 {step.index + 1} / {len(self.scene.steps)}{phase}", step.title, show)
        row = self._paragraph(draw, x, row, step.purpose, 28, 520, show * .82) + 22
        for label, body in step.technique:
            self.text(draw, (x, row + 4), label, 22, ACCENT, show * .9, spacing=2)
            row = self._paragraph(draw, x + 84, row, body, 27, 436, show * .9, leading=1.45) + 12
        if step.kind == "perm":
            self._perm_status(draw, step, local, x, row, show)
            return
        current = step.current_pass(local)
        if current is not None and local >= sc.STEP_INTRO - .2:
            row += 14
            label = f"第 {current.index + 1} / {len(step.passes)} 片"
            if current.index == 0 and step.kind == "fall" and len(step.passes) > 1:
                label += "（定长度的基准）"
            fade = show * sc._ease((local - sc.STEP_INTRO + .2) / .4)
            self.text(draw, (x, row), label, 28, WHITE, fade)
            if not current.detail:
                width = self.measure(label, 28)
                fast = f"×{1 / sc.FAST:.0f} 加速"
                box = [(x + width + 18) * self.k, (row + 2) * self.k, (x + width + 30 + self.measure(fast, 20)) * self.k, (row + 34) * self.k]
                draw.rounded_rectangle(box, radius=6 * self.k, outline=(*ACCENT, int(200 * fade)), width=max(1, int(2 * self.k)))
                self.text(draw, (x + width + 24, row + 7), fast, 20, ACCENT, fade)
            row += 52
        done = sc._ease((local - (step.duration - sc.SETTLE) + .2) / .6) * show
        if done > 0:
            share = f"{step.share_cut:.1%}" if step.share_cut < .1 else f"{step.share_cut:.0%}"
            self.text(draw, (x, row + 8), share, 56, ACCENT, done)
            width = self.measure(share, 56)
            self.text(draw, (x + width + 16, row + 16), "的发丝被剪短", 24, WHITE, done * .8)
            self.text(draw, (x + width + 16, row + 48), f"平均剪去 {step.mean_removed_mm:.0f} mm", 24, WHITE, done * .8)

    def _perm_status(self, draw, step, local, x, row, show):
        """What the perm is doing now: which rod goes in, the lotion's clock, the rinse, the rods coming out."""
        perm = step.perm
        row += 14
        if perm.get("styling"):
            if local < sc.STEP_INTRO - .2:
                return
            self.text(draw, (x, row), "顺着目标发流吹干定型，从脸前绕头一周", 28, WHITE, show)
            done = sc._ease((local - (step.duration - sc.SETTLE) + .2) / .6) * show
            if done > 0:
                share = f"{step.share_cut:.0%}"
                self.text(draw, (x, row + 56), share, 56, ACCENT, done)
                self.text(draw, (x + self.measure(share, 56) + 16, row + 72), "的发丝改成了目标的走向", 24, WHITE, done * .8)
            return
        if local < perm["wound"]:
            current = step.current_pass(local)
            if current is None or local < sc.STEP_INTRO - .2:
                return
            rod = perm["rods"][current.index]
            fade = show * sc._ease((local - sc.STEP_INTRO + .2) / .4)
            colour = tuple(int(255 * c) for c in rod["colour"])
            draw.rounded_rectangle([x * self.k, (row + 4) * self.k, (x + 26) * self.k, (row + 30) * self.k], radius=5 * self.k,
                                   fill=(*colour, int(240 * fade)))
            label = f"上卷杠 第 {current.index + 1} / {len(step.passes)} 根 · {rod['diameter_mm']:.0f} mm"
            self.text(draw, (x + 40, row), label, 28, WHITE, fade)
            if not current.detail:
                width = 40 + self.measure(label, 28)
                fast = f"×{1 / sc.FAST:.0f} 加速"
                box = [(x + width + 18) * self.k, (row + 2) * self.k, (x + width + 30 + self.measure(fast, 20)) * self.k, (row + 34) * self.k]
                draw.rounded_rectangle(box, radius=6 * self.k, outline=(*ACCENT, int(200 * fade)), width=max(1, int(2 * self.k)))
                self.text(draw, (x + width + 24, row + 7), fast, 20, ACCENT, fade)
            return
        process, rinse = perm["process"], perm["rinse"]
        if local < process[1]:
            elapsed = sc._ease((local - process[0]) / (process[1] - process[0])) * perm["time_s"]
            clock = f"{int(elapsed // 60):02d}:{int(elapsed % 60):02d}"
            self.text(draw, (x, row), "药水作用中", 28, WHITE, show)
            self.text(draw, (x, row + 44), clock, 56, ACCENT, show)
            self.text(draw, (x + self.measure(clock, 56) + 16, row + 66), f"/ {perm['time_s'] / 60:.0f} 分钟（加速）", 24, WHITE, show * .7)
            return
        if local < rinse[1]:
            self.text(draw, (x, row), "冲水 · 上中和剂 · 再冲水", 28, WHITE, show)
            return
        done = sc._ease((local - (step.duration - sc.SETTLE) + .2) / .6) * show
        self.text(draw, (x, row), "拆卷杠，顺着目标发流吹干定型" if perm.get("styled") else "拆卷杠：后上的先拆，每一片落成卷", 28, WHITE, show)
        row += 48
        if done > 0:
            share = f"{step.share_cut:.0%}"
            self.text(draw, (x, row + 8), share, 56, ACCENT, done)
            width = self.measure(share, 56)
            radii = [op["rod_diameter_mm"] for op in step.operation["operations"]]
            self.text(draw, (x + width + 16, row + 16), "的发丝烫出了卷", 24, WHITE, done * .8)
            self.text(draw, (x + width + 16, row + 48), f"卷杠 {min(radii):.0f}–{max(radii):.0f} mm", 24, WHITE, done * .8)

    def _intro_panel(self, draw, local):
        scene = self.scene
        show = min(sc._ease(local / .6), sc._ease((sc.INTRO - local) / .45))
        row = self._heading(draw, 112, 200, "剪发方案", scene.title, show)
        phases = len({step.phase for step in scene.steps if step.phase})
        summary = f"{scene.asset_id} · {scene.total_strands:,} 根发丝 · {len(scene.steps)} 步" + (f" · {phases} 个阶段" if phases else "")
        self.text(draw, (112, row), summary, 26, WHITE, show * .78)
        row += 64
        previous = None
        for i, step in enumerate(scene.steps[:9]):
            appear = show * sc._ease((local - .6 - .25 * i) / .5)
            if step.phase and step.phase != previous:
                self.text(draw, (112, row), step.phase, 20, ACCENT, appear, spacing=3)
                row += 34
                previous = step.phase
            self.text(draw, (112, row), f"{i + 1:02d}", 24, ACCENT, appear * .8)
            self.text(draw, (160, row - 3), step.title, 30, WHITE, appear * .92)
            row += 48

    def _sections_panel(self, draw, local):
        scene = self.scene
        show = min(sc._ease(local / .5), sc._ease((sc.SECTIONS - local) / .45))
        row = self._heading(draw, 112, 200, "准备", "分区", show)
        row = self._paragraph(draw, 112, row, f"先把头发分成 {len(scene.zones)} 个区，每一步只处理其中一部分，其余的夹起或留在原处。", 28, 520, show * .82) + 26
        for zone in scene.zones:
            if not zone.mask.any():
                continue
            colour = tuple(int(255 * c) for c in zone.color)
            draw.rounded_rectangle([112 * self.k, (row + 6) * self.k, 140 * self.k, (row + 34) * self.k], radius=5 * self.k,
                                   fill=(*colour, int(235 * show)))
            self.text(draw, (156, row + 2), zone.name, 30, WHITE, show * .92)
            self.text(draw, (156 + self.measure(zone.name, 30) + 16, row + 9), f"{zone.mask.mean():.0%} 的发丝", 22, WHITE, show * .5)
            row += 50

    def _outro_panel(self, draw, local):
        scene = self.scene
        show = sc._ease(local / .6)
        permed = getattr(scene, "permed", None) is not None
        styled_only = any(getattr(step, "perm", {}).get("styling") for step in scene.steps)
        row = self._heading(draw, 112, 200, "完成", "剪前 / 剪后（定型）" if styled_only else "剪烫前 / 剪烫后" if permed else "剪前 / 剪后", show)
        if scene.steps:
            shorter = scene.final_keep < scene.sample.length - 1e-6
            removed = (scene.sample.length - scene.final_keep)[shorter]
            self.text(draw, (112, row), f"共 {len(scene.steps)} 步 · {shorter.mean():.0%} 的发丝被剪短", 28, WHITE, show * .8)
            self.text(draw, (112, row + 44), f"这些发丝平均剪去 {removed.mean() * 1000:.0f} mm", 28, WHITE, show * .8)
            if styled_only:
                self.text(draw, (112, row + 88), f"{scene.permed.mean():.0%} 的发丝顺着目标发流吹干定型", 28, WHITE, show * .8)
            elif getattr(scene, "permed", None) is not None:
                self.text(draw, (112, row + 88), f"{scene.permed.mean():.0%} 的发丝烫出了卷", 28, WHITE, show * .8)

    def _anchors(self, draw, anchors):
        placed = []
        for kind, (x, y), text, alpha in anchors:
            x, y = x / self.k, y / self.k
            if kind == "zone":                       # zone names step aside rather than overlap
                width = self.measure(text, 26)
                left, top = x - width / 2, y - 16
                while any(left < r and left + width > l and top < b and top + 34 > t for l, t, r, b in placed):
                    top += 36
                placed.append((left - 8, top, left + width + 8, top + 34))
                self.text(draw, (left, top), text, 26, WHITE, alpha * .95)
            elif kind == "angle":
                self.text(draw, (x + 6, y - 18), text, 34, ACCENT, alpha)
            else:
                self.text(draw, (x + 6, y - 12), text, 24, WHITE, alpha * .8)

    def _timeline(self, draw, t):
        scene, k = self.scene, self.k
        left, right, y = 112, self.size[0] / k - 112, 1080 - 92
        total = scene.duration
        at = lambda value: left + (right - left) * value / total
        draw.rectangle([left * k, y * k, right * k, (y + 2) * k], fill=(255, 255, 255, 38))
        draw.rectangle([left * k, (y - 1) * k, at(min(t, total)) * k, (y + 3) * k], fill=(*ACCENT, 235))
        marks = [(0., "原始"), (sc.INTRO, "分区")] + [(self.edges[i], f"{i + 1:02d} {step.title}") for i, step in enumerate(scene.steps)]
        marks.append((self.edges[-1], "完成"))
        current = max([i for i, (start, _) in enumerate(marks) if start <= t] or [0])
        right_of = -1e9
        for i, (start, label) in enumerate(marks):           # steps other than the current one show only their number when crowded
            now = i == current
            following = marks[i + 1][0] if i + 1 < len(marks) else total
            room = at(following) - at(start) - 10
            text = label if now or self.measure(label, 20) <= room else label.split(" ")[0]
            if not now and at(start) < right_of:
                text = ""
            draw.rectangle([at(start) * k - 1, (y - 6) * k, at(start) * k + 1, (y + 8) * k], fill=(255, 255, 255, 150 if now else 70))
            self.text(draw, (at(start), y + 20), text, 20, WHITE, .95 if now else .42)
            right_of = at(start) + self.measure(text, 20) + 8 if text else right_of
        shown = f"画面显示 {scene.sample.count:,} 根"
        if scene.sample.count < scene.total_strands:
            shown += f"（全部 {scene.total_strands:,} 根）"
        self.text(draw, (right, 84), shown, 20, WHITE, .42, anchor="ra")
        self.text(draw, (left, 84), "HAIR OPERATIONS", 20, ACCENT, .8, spacing=4)

    def apply(self, image, t, before=None, anchors=()):
        """Finish a rendered frame: optional before/after wipe, vignette, captions and labels pinned to the scene.

        `before` is the uncut hair from the same camera; `anchors` come from the renderer as (kind, pixel, text, alpha).
        """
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
            permed = getattr(scene, "permed", None) is not None
            self.text(draw, (x / self.k - 20, 150), "之前" if permed else "剪前", 30, WHITE, near, anchor="ra")
            self.text(draw, (x / self.k + 20, 150), "之后" if permed else "剪后", 30, ACCENT, near)
        frame *= self.vignette
        frame *= 1 - self.scrim
        if kind == "intro":
            self._intro_panel(draw, local)
        elif kind == "sections":
            self._sections_panel(draw, local)
        elif kind == "outro":
            self._outro_panel(draw, local)
        else:
            self._step_panel(draw, step, local)
        self._anchors(draw, anchors)
        self._timeline(draw, t)
        layer = np.asarray(layer, dtype=np.float32)
        alpha = layer[..., 3:] / 255
        frame = frame * (1 - alpha) + layer[..., :3] * alpha
        return np.clip(frame + .5, 0, 255).astype(np.uint8)
