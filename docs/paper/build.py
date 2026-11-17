"""Fill the two charts and the run table into paper.src.html.

    python docs/paper/build.py

Writes restyle-paper.html (the page as published) and index.html (the same page, opening in a browser as it is).
The numbers of the agent runs come from runs.json (collect_runs.py).
"""
import json, html
from pathlib import Path
here = Path(__file__).parent
src = (here / "paper.src.html").read_text(encoding="utf-8")
runs = json.load(open(here / "runs.json"))
esc = lambda s: html.escape(s, quote=True)

# ---- figure 4: ablation bars ---------------------------------------------------------------------------------
rows = [("原发型", .452, "de", "不剪不烫"), ("只剪", .588, "de", "完整方案的剪长，不烫不定型"), ("剪 + 烫", .632, "de", "完整方案的剪长和卷杠，不定型"),
        ("第一版：剪 + 烫，按发尾补长", .758, "de", "没有定型和干剪；发尾高度差 9.4 mm"), ("完整方案：剪 + 烫 + 定型 + 干剪", .846, "s1", "发尾高度差 16.0 mm，宽度差 8.4 mm")]
W, x0, x1, top, rh, th = 760, 262, 712, 34, 38, 20
X = lambda v: x0 + (x1 - x0) * v
H = top + rh * len(rows) + 34
o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="三视图轮廓 IoU：原发型 0.452，只剪 0.588，剪加烫 0.632，第一版 0.758，完整方案 0.846，上限 0.943。">']
base = top + rh * len(rows)
for t in (.25, .5, .75, 1.):
    o.append(f'<line class="gr" x1="{X(t):.1f}" y1="{top}" x2="{X(t):.1f}" y2="{base}"/>')
for t in (0, .25, .5, .75, 1.):
    o.append(f'<text class="mu sm num" x="{X(t):.1f}" y="{base + 18}" text-anchor="middle">{t:g}</text>')
o.append(f'<text class="mu sm" x="{x1}" y="{base + 32}" text-anchor="end">三视图轮廓 IoU</text>')
o.append(f'<line class="ref" x1="{X(.943):.1f}" y1="{top - 8}" x2="{X(.943):.1f}" y2="{base}"/>')
o.append(f'<text class="mu sm num" x="{X(.943) - 6:.1f}" y="{top - 12}" text-anchor="end">上限 0.943</text>')
for k, (name, v, cls, note) in enumerate(rows):
    y = top + rh * k + (rh - th) / 2
    w = X(v) - x0
    tipt = esc(f"IoU {v:.3f}｜{name}｜{note}")
    o.append(f'<rect class="hit" x="0" y="{top + rh * k}" width="{W}" height="{rh}" tabindex="0" data-tip="{tipt}"/>')
    o.append(f'<path class="mark {cls}" d="M{x0},{y} h{w - 4:.1f} a4,4 0 0 1 4,4 v{th - 8} a4,4 0 0 1 -4,4 h{-(w - 4):.1f} z"/>')
    strong = " ti" if cls == "s1" else ""
    o.append(f'<text class="lbl{strong}" x="{x0 - 10}" y="{y + th / 2 + 4}" text-anchor="end">{esc(name)}</text>')
    o.append(f'<text class="num{strong}" x="{X(v) + 7:.1f}" y="{y + th / 2 + 4}">{v:.3f}</text>')
o.append(f'<line class="ax" x1="{x0}" y1="{top}" x2="{x0}" y2="{base}"/>')
o.append("</svg>")
chart_abl = "\n".join(o)

# ---- figure 5: agent runs, one dot per run -----------------------------------------------------------------------
NAMES = {"haiku": "Haiku 5.5", "sonnet": "Sonnet 5.5", "opus": "Opus 5.5"}
W, x0, x1, lo, hi = 800, 150, 742, .66, .96
X = lambda v: x0 + (x1 - x0) * (v - lo) / (hi - lo)
panels = [("所有干剪合计最多剪 30 mm", True, ["haiku", "sonnet", "opus"], .789, "流水线 0.789"),
          ("干剪不限长度", False, ["haiku", "opus"], .846, "流水线 0.846")]
rh, ptop, gap = 56, 46, 30
y = 8
o = []
labels = {("opus", True, True, .81): "0.810", ("opus", False, True, .919): "不剪、不烫 0.919"}
body = []
for title, cap, models, ref, reflabel in panels:
    body.append(f'<text class="ti" x="0" y="{y + 14}">{title}</text>')
    p0 = y + ptop
    p1 = p0 + rh * len(models)
    for t in (.70, .75, .80, .85, .90, .95):
        body.append(f'<line class="gr" x1="{X(t):.1f}" y1="{p0}" x2="{X(t):.1f}" y2="{p1}"/>')
    body.append(f'<line class="ref" x1="{X(ref):.1f}" y1="{p0 - 10}" x2="{X(ref):.1f}" y2="{p1}"/>')
    body.append(f'<text class="mu sm num" x="{X(ref):.1f}" y="{p0 - 15}" text-anchor="middle">{reflabel}</text>')
    body.append(f'<line class="ref" x1="{X(.943):.1f}" y1="{p0 - 10}" x2="{X(.943):.1f}" y2="{p1}"/>')
    body.append(f'<text class="mu sm num" x="{X(.943):.1f}" y="{p0 - 15}" text-anchor="middle">上限 0.943</text>')
    for k, model in enumerate(models):
        cy = p0 + rh * k + rh / 2
        if k:
            body.append(f'<line class="gr" x1="0" y1="{p0 + rh * k}" x2="{x1}" y2="{p0 + rh * k}"/>')
        body.append(f'<text x="0" y="{cy + 4}">{NAMES[model]}</text>')
        for judge, cls, lane in ((False, "s1", -9), (True, "s2", 9)):
            group = sorted((r for r in runs if r["model"] == model and r["cap"] == cap and r["judge"] == judge), key=lambda r: r["iou"])
            placed = []
            for r in group:
                x = X(r["iou"])
                level = 0
                while any(abs(x - px) < 11 and level == pl for px, pl in placed):
                    level += 1
                placed.append((x, level))
                yy = cy + lane + (10 if lane > 0 else -10) * level
                what = f"{r['cuts']} 刀" + ("" if r["permed"] else "，不烫") + f" · 撤销 {r['undo']} 次 · 评估 {r['evaluate']} 次" + (f" · 看图 {r['render']} 次" if judge else "")
                tipt = esc(f"IoU {r['iou']:.3f}｜{NAMES[model]} · {'自己判断' if judge else '有建议'} · {'干剪 ≤ 30 mm' if cap else '干剪不限'}｜{what}｜${r['cost']:.3f}")
                body.append(f'<circle class="hit" cx="{x:.1f}" cy="{yy:.1f}" r="12" tabindex="0" data-tip="{tipt}"/>')
                body.append(f'<circle class="mark {cls} ring" cx="{x:.1f}" cy="{yy:.1f}" r="5.5"/>')
                key = (model, cap, judge, round(r["iou"], 3))
                if key in labels:
                    if cap:
                        body.append(f'<text class="num sm" x="{x + 11:.1f}" y="{yy + 4:.1f}">{labels[key]}</text>')
                    else:
                        body.append(f'<text class="num sm" x="{x - 11:.1f}" y="{yy + 4:.1f}" text-anchor="end">{labels[key]}</text>')
    body.append(f'<line class="ax" x1="{x0 - 10}" y1="{p1}" x2="{x1}" y2="{p1}"/>')
    y = p1 + gap
for t in (.70, .75, .80, .85, .90, .95):
    body.append(f'<text class="mu sm num" x="{X(t):.1f}" y="{y - gap + 17}" text-anchor="middle">{t:.2f}</text>')
body.append(f'<text class="mu sm" x="{x1}" y="{y - gap + 33}" text-anchor="end">全量三视图 IoU</text>')
H = y + 10
chart_agent = (f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="全流程规划的全量 IoU，每个点是一次运行。干剪受限时：Haiku 0.69 到 0.77，'
               f'Sonnet 0.75，Opus 0.79 到 0.81，流水线 0.789。干剪不限时：Haiku 0.85 到 0.87，Opus 0.869 和 0.919，流水线 0.846。上限 0.943。">\n' + "\n".join(body) + "\n</svg>")

# ---- table 4 ----------------------------------------------------------------------------------------------------
def span(values, fmt="{}"):
    a, b = fmt.format(min(values)), fmt.format(max(values))
    return a if a == b else f"{a}–{b}"
t = ['<table>', '<thead><tr><th>干剪</th><th class="l">规划者</th><th class="l">设置</th><th>全量 IoU（各次运行）</th><th>剪发刀数</th><th>撤销</th><th>评估</th><th>看图</th><th>费用（美元）</th></tr></thead>', '<tbody>']
def base(cap_label, name, iou, cuts, first=False):
    row = '<tr class="sep">' if first else '<tr>'
    return (f'{row}<td>{cap_label}</td><td class="l">{name}</td><td class="l">全部采用建议</td><td>{iou}</td><td>{cuts}</td><td></td><td></td><td></td><td></td></tr>')
best = max(r["iou"] for r in runs if r["cap"])
for cap, label in ((True, "≤ 30 mm"), (False, "不限")):
    if cap:
        t.append(base(label, "自动流水线", "0.789", "8"))
        t.append(base("", "求解器重拟合（余量 10 mm）", "0.790", "8"))
    else:
        t.append(base(label, "自动流水线", "0.846", "8", first=True))
    for model in ("haiku", "sonnet", "opus"):
        for judge in (False, True):
            g = [r for r in runs if r["model"] == model and r["cap"] == cap and r["judge"] == judge]
            if not g:
                continue
            ious = " / ".join(f"{r['iou']:.3f}" for r in g)
            strong = ' class="best"' if any(r["iou"] == (best if cap else .919) for r in g) else ""
            looks = span([r["render"] for r in g]) if judge else ""
            cost = span([r["cost"] for r in g], "{:.2f}" if max(r["cost"] for r in g) >= .095 else "{:.3f}")
            t.append(f'<tr class="grp"><td></td><td class="l">{NAMES[model]}</td><td class="l">{"自己判断" if judge else "有建议"}</td><td{strong}>{ious}</td>'
                     f'<td>{span([r["cuts"] for r in g])}</td><td>{span([r["undo"] for r in g])}</td><td>{span([r["evaluate"] for r in g])}</td>'
                     f'<td>{looks}</td><td>{cost}</td></tr>')
t += ['</tbody>', '</table>']
table_agent = "\n".join(t)

out = src.replace("<!--CHART_ABL-->", chart_abl).replace("<!--CHART_AGENT-->", chart_agent).replace("<!--TABLE_AGENT-->", table_agent)
assert "<!--" not in out.split("<main", 1)[1].replace("<!-- agent -->", "").replace("<!-- inputs -->", "").replace("<!-- target descriptors -->", "").replace("<!-- inverse planning -->", "").replace("<!-- plan -->", "").replace("<!-- forward -->", "").replace("<!-- column names -->", "")
(here / "restyle-paper.html").write_text(out, encoding="utf-8")          # the page as published (the host adds the skeleton)
STANDALONE = ('<!doctype html>\n<html lang="zh-CN">\n<meta charset="utf-8">\n'
              '<meta name="viewport" content="width=device-width, initial-scale=1">\n<style>body{margin:0}img{max-width:100%}[hidden]{display:none!important}</style>\n')
(here / "index.html").write_text(STANDALONE + out + "\n</html>\n", encoding="utf-8")   # opens in a browser as it is
print("ok", len(out), "chars")
