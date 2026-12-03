"""Where styled hair goes: the target's flow, and the target's volume as the line to cut to.

Cutting decides how long each hair is and a perm how it curls, but neither moves hair from where it falls. A stylist
gets the direction from the perm itself (rods wound the way the hair should go) and from drying it into shape. That
is modelled here with the target reconstruction:

  flow      the target's strands, smoothed so their curls go, give a direction field round the head. A styled strand
            leaves its root along that field and follows it (a streamline), kept outside the head.
  volume    the space the target's hair fills (its points on a 3 mm grid, slightly grown and closed). Where a styled
            strand's path leaves that volume is where it should end: hair beyond it is hair the target does not have.

A streamline follows the target's average flow, not any one target strand: hair is not copied, it is directed.
"""
from __future__ import annotations

import numpy as np
from scipy.ndimage import binary_closing, binary_dilation, binary_fill_holes, gaussian_filter1d
from scipy.spatial import cKDTree

from .geometry import unit

STEP = .002


def _smooth_strand(q, sigma_m=.01, step=.002):
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
    if s[-1] < 4 * step:
        return None
    grid = np.arange(0, s[-1], step)
    r = np.column_stack([np.interp(grid, s, q[:, k]) for k in range(3)])
    return gaussian_filter1d(r, sigma_m / step, axis=0, mode="nearest")


class FlowField:
    """Directions of the target's hair, curls smoothed away, looked up by position (working frame, metres)."""

    def __init__(self, points, offsets, *, smooth_m=.01, spacing=2, sigma=.006, neighbours=12):
        anchors, tangents = [], []
        for a, b in zip(offsets[:-1], offsets[1:]):
            r = _smooth_strand(points[a:b], smooth_m)
            if r is None:
                continue
            t = np.gradient(r, axis=0)
            anchors.append(r[::spacing])
            tangents.append(unit(t[::spacing], [0, 0, -1.]))
        self.points, self.tangents = np.vstack(anchors), np.vstack(tangents)
        self.tree = cKDTree(self.points)
        self.sigma, self.k = sigma, neighbours

    def __call__(self, x):
        """Mean direction near each x and how much hair is near (sum of weights); zero where there is none."""
        distance, index = self.tree.query(x, k=self.k, distance_upper_bound=4 * self.sigma)
        found = np.isfinite(distance)
        index = np.where(found, index, 0)
        weight = np.where(found, np.exp(-.5 * (distance / self.sigma) ** 2), 0.)
        direction = (self.tangents[index] * weight[..., None]).sum(1)
        return direction, weight.sum(1)


class Volume:
    """The space the target's hair fills: occupancy of its points on a grid, grown by `grow` cells and closed."""

    def __init__(self, points, *, cell=.003, grow=2):
        self.low = points.min(0) - (grow + 2) * cell
        self.cell = cell
        shape = np.ceil((points.max(0) + (grow + 2) * cell - self.low) / cell).astype(int) + 1
        grid = np.zeros(shape, bool)
        ijk = ((points - self.low) / cell).astype(int)
        grid[ijk[:, 0], ijk[:, 1], ijk[:, 2]] = True
        grid = binary_closing(binary_dilation(grid, iterations=grow), iterations=2)
        self.grid = binary_fill_holes(grid)

    def inside(self, x):
        ijk = np.floor((x - self.low) / self.cell).astype(int)
        ok = np.all((ijk >= 0) & (ijk < np.array(self.grid.shape)), axis=-1)
        ijk = np.where(ok[..., None], ijk, 0)
        return ok & self.grid[ijk[..., 0], ijk[..., 1], ijk[..., 2]]


def trace(roots, normals, reach, flow, *, head=None, volume=None, step=STEP, inertia=.35, leave_m=.004, min_inside=.015):
    """Streamlines of the flow from every root, `reach` metres long (per root).

    Returns the paths, sampled every `step` (n, K, 3, padded with the last point), and, when `volume` is given, the
    arc length at which each path first leaves the volume for good (after `min_inside`; `reach` if it never does).
    """
    from .compose import sample_grid
    n = len(roots)
    count = int(np.ceil(reach.max() / step)) + 1
    paths = np.empty((n, count, 3), np.float32)
    position = roots + unit(normals, [0, 0, 1.]) * 1e-4
    direction, _ = flow(roots + unit(normals, [0, 0, 1.]) * leave_m)
    heading = unit(unit(direction, normals) + .6 * unit(normals, [0, 0, 1.]), normals)
    paths[:, 0] = roots
    exit_at = np.full(n, np.nan)
    outside_run = np.zeros(n)
    for j in range(1, count):
        s = j * step
        direction, weight = flow(position)
        has = weight > .05
        wanted = np.where(has[:, None], unit(direction, heading), unit(heading + [0, 0, -.25], heading))   # no hair here: fall
        heading = unit(inertia * heading + (1 - inertia) * wanted, heading)
        position = position + heading * step
        if head is not None:
            near = sample_grid(head, position)
            inside = near < .002
            if inside.any():
                push = unit(sample_grid(head, position[inside], "gradient"), [0, 0, 1.])
                position[inside] += push * (.002 - near[inside])[:, None]
                heading[inside] = unit(heading[inside] - push * np.minimum((heading[inside] * push).sum(1), 0)[:, None], heading[inside])
        done = s > reach
        position = np.where(done[:, None], paths[:, j - 1], position)
        paths[:, j] = position
        if volume is not None:
            out = ~volume.inside(position) & (s > min_inside) & ~done & np.isnan(exit_at)
            outside_run = np.where(out, outside_run + step, 0)
            left = outside_run >= 2 * step
            exit_at = np.where(left & np.isnan(exit_at), s - outside_run, exit_at)
    exit_at = np.where(np.isnan(exit_at), reach, exit_at)
    return paths, exit_at


def resample_paths(paths, lengths, count=64, step=STEP):
    """Paths sampled every `step` resampled to `count` points over [0, length] (each length within the path)."""
    s = lengths[:, None] * np.linspace(0, 1, count)[None]
    x = s / step
    i = np.clip(np.floor(x).astype(int), 0, paths.shape[1] - 2)
    f = np.clip(x - i, 0, 1)[..., None]
    rows = np.arange(len(paths))[:, None]
    return paths[rows, i] * (1 - f) + paths[rows, i + 1] * f
