"""A plan written out the way a stylist would read it."""
from __future__ import annotations

import numpy as np

from ..geometry import unit
from .families import family_of
from .sections import describe

GENERIC = {"thin": "局部打薄", "perm": "卷杠烫发", "dye": "染发", "cut_length": "按长度图修剪"}


def _plane_text(guide):
    normal, point = unit(guide["normal"]), np.asarray(guide["point_mm"], float)
    if abs(normal[2]) > .999:
        return f"水平面，高度 {point @ normal / normal[2]:.0f} mm"
    side = np.degrees(np.arctan2(normal[0], normal[2]))
    back = np.degrees(np.arctan2(normal[1], normal[2]))
    return (f"经过点 ({point[0]:.0f}, {point[1]:.0f}, {point[2]:.0f}) mm 的斜面，"
            f"法向左右倾 {side:+.0f}°、前后倾 {back:+.0f}°")


def step_text(operation):
    """(technique name, how to do it) for one operation."""
    family = family_of(operation)
    if family is None:
        return GENERIC.get(operation["type"], operation["type"]), "按方案参数执行。"
    if family.name == "uniform":
        return family.label, f"从发根沿发丝量，每根保留 {operation['length_mm']:.0f} mm。"
    if family.name == "level":
        slope = operation.get("slope", 0)
        tilt = "水平" if abs(slope) < .005 else f"向后每 10 cm {'升高' if slope > 0 else '降低'} {abs(slope) * 10:.1f} cm"
        return family.label, f"头发自然下垂，沿鼻尖下方 {operation['height_below_nose_mm']:.0f} mm 的剪线剪齐，剪线{tilt}。"
    if family.name == "plane":
        return family.label, f"头发自然下垂，沿{_plane_text(operation['guide'])}剪齐。"
    if family.name == "stationary":
        x, y, z = operation["guide"]["point_mm"]
        return family.label, f"把发片都梳向固定点 ({x:.0f}, {y:.0f}, {z:.0f}) mm 再剪；离这个点越远的头发留得越长。"
    elevation, over = operation.get("elevation_deg", 90), operation.get("overdirection_deg", 0)
    comb = f"提拉 {elevation:.0f}°" + (f"、侧向偏移 {over:+.0f}°" if abs(over) >= .5 and abs(elevation - 90) > .5 else "")
    return family.label, f"把发片{comb}（0° 为自然下垂，90° 为垂直头皮），剪到引导面：{_plane_text(operation['guide'])}。"


def operation_sheet(plan, steps=None, metrics=None, *, title="剪发操作单"):
    """Markdown operation sheet. `steps` and `metrics` come from a Proposal or an evaluation."""
    lines = [f"# {title}：{plan['asset_id']}", ""]
    if metrics:
        lines += [f"共 {len(plan['operations'])} 步。在抽样的 {metrics['strands']} 根发丝上，与目标长度平均相差 "
                  f"{metrics['mean_abs_mm']:.1f} mm；剪得过短的占 {metrics['too_short_fraction']:.1%}，"
                  f"仍然偏长的占 {metrics['too_long_fraction']:.1%}（容差 {metrics['tol_mm']:.0f} mm）。", ""]
    records = {s["id"]: s for s in steps or []}
    for index, operation in enumerate(plan["operations"], 1):
        name, how = step_text(operation)
        lines += [f"## 第 {index} 步 · {name}", "", f"- 分区：{describe(operation.get('selection', {}))}", f"- 做法：{how}"]
        record = records.get(operation["id"])
        if record:
            lines.append(f"- 预计：剪短抽样中的 {record['changed_strands']} 根，平均剪去 {record['mean_removed_mm']:.0f} mm")
        lines += [f"- 步骤编号：`{operation['id']}`", ""]
    lines += ["---", "", "坐标系：+X 为右，+Y 为后，+Z 为上，原点在头模底部中心，单位 mm。剪发各步只会剪短，最终长度与先后顺序无关；"
              "这里按“先外轮廓、再层次、最后等长”的习惯排序。"]
    return "\n".join(lines) + "\n"
