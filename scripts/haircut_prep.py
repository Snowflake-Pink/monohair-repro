"""Precompute a simulated-haircut animation from a MonoHair strand file.

Everything time-dependent is solved here so the Blender script can render any frame independently:
  - where each strand crosses the cut line, and the frame at which the sweeping blade reaches it
  - the cut-off tail of each strand as a rigid "clipping" that falls, drifts, tumbles and lands
    on the bust (heightfield of its upper surface) or the floor; floor landings then collapse flat
Coordinates are converted to Blender's Z-up frame (x, y, z)_hair -> (x, -z, y), centred on the hair,
with the floor (z = 0) at the bottom of the bust. Face points to -Y.

usage: python haircut_prep.py STRANDS.hair BUST.obj OUT.npz
"""
import struct
import sys

import numpy as np
from scipy.spatial import cKDTree

FPS, F = 24, 300                    # 12.5 s
F_SWEEP0, F_SWEEP1 = 41, 232        # blade goes once round the head between these frames
PHI0 = np.radians(-50.0)            # blade start azimuth (front is -90 deg)
STEP = 0.0025                       # strands are resampled to 2.5 mm point spacing
STUB = 0.02                         # rooted strands keep at least 2 cm
ROOTED = 0.015                      # root within 1.5 cm of the bust counts as attached to the scalp
G = 2.0                             # m/s^2, slowed down so the fall reads on screen
THETA_MAX = 0.5                     # rad, cap on how far a falling piece tumbles
CUT_BELOW_NOSE, CUT_SLOPE = 0.085, 0.30   # cut line height under the nose tip; rises towards the back


def load_hair(path):
    with open(path, 'rb') as f:
        n, npts = struct.unpack('II', f.read(8))
        seg = np.frombuffer(f.read(2 * n), '<u2').astype(np.int64)
        pts = np.frombuffer(f.read(12 * npts), '<f4').reshape(-1, 3).astype(np.float64)
    return pts, np.concatenate([[0], np.cumsum(seg)])


def load_obj(path):
    v, f = [], []
    for line in open(path):
        if line.startswith('v '):
            v.append([float(x) for x in line.split()[1:4]])
        elif line.startswith('f '):
            idx = [int(t.split('/')[0]) - 1 for t in line.split()[1:]]
            f.extend([idx[0], idx[i], idx[i + 1]] for i in range(1, len(idx) - 1))
    return np.array(v), np.array(f, np.int64)


def resample(pts, off, step):
    """Uniform arc-length resampling of every strand (keeps root and tip)."""
    out, cnt = [], []
    for i in range(len(off) - 1):
        q = pts[off[i]:off[i + 1]]
        d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
        m = int(max(2, np.ceil(d[-1] / step) + 1))
        t = np.linspace(0, d[-1], m)
        out.append(np.stack([np.interp(t, d, q[:, c]) for c in range(3)], 1)); cnt.append(m)
    return np.concatenate(out), np.r_[0, np.cumsum(cnt)]


def to_blender(p):
    return np.stack([p[:, 0], -p[:, 2], p[:, 1]], 1)


def smoothstep_inv_table():
    u = np.linspace(0, 1, 2001)
    return u * u * (3 - 2 * u), u          # (eased progress, linear time)


def main(hair_path, bust_path, out_path):
    pts, off = load_hair(hair_path)
    P_in = len(pts)
    keep = np.diff(off) >= 2                                  # drop single-point strands
    m = keep[np.repeat(np.arange(len(off) - 1), np.diff(off))]
    pts, off = resample(pts[m], np.r_[0, np.cumsum(np.diff(off)[keep])], STEP)
    print(f'resampled to {STEP * 1000:.1f} mm spacing: {P_in} -> {len(pts)} points')
    bv, bf = load_obj(bust_path)
    pts, bv = to_blender(pts), to_blender(bv)
    shift = np.array([(pts[:, 0].min() + pts[:, 0].max()) / 2, (pts[:, 1].min() + pts[:, 1].max()) / 2, bv[:, 2].min()])
    pts -= shift; bv -= shift
    S, P = len(off) - 1, len(pts)
    sid = np.repeat(np.arange(S), np.diff(off))
    k = np.arange(P) - off[sid]
    n = np.diff(off)
    floor = 0.0                                         # bust bottom; a few hair tips dip up to ~3 cm below it until cut
    print(f'floor z {floor:.3f}')
    print(f'strands {S}, points {P}; hair z {pts[:, 2].min():.3f}..{pts[:, 2].max():.3f}, bust z {bv[:, 2].min():.3f}..{bv[:, 2].max():.3f}')

    # cut line from the face: nose tip = front-most bust vertex in the head region
    head = bv[bv[:, 2] > bv[:, 2].max() - 0.25]
    nose = head[np.argmin(head[:, 1])]
    zc = nose[2] - CUT_BELOW_NOSE
    print(f'nose tip z {nose[2]:.3f} -> cut line z {zc:.3f} at y=0, slope {CUT_SLOPE}')
    zcut = lambda p: zc + CUT_SLOPE * p[..., 1]

    seglen = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    seglen[off[1:-1] - 1] = 0
    arc = np.concatenate([[0], np.cumsum(seglen)])
    arc = arc - arc[off[sid]]
    root_d = cKDTree(bv).query(pts[off[:-1]])[0]
    rooted = root_d < ROOTED
    below = pts[:, 2] < zcut(pts)
    below &= (arc >= STUB) | ~rooted[sid]
    first = np.where(below, k, n[sid])
    ci = np.minimum.reduceat(first, off[:-1])              # first removed point index per strand (n = never)
    cut = ci < n
    # exact crossing point between ci-1 and ci when the line is crossed there, else at point ci
    Pc = np.zeros((S, 3))
    a = np.clip(off[:-1] + ci - 1, 0, P - 1); b = np.clip(off[:-1] + ci, 0, P - 1)
    pa, pb = pts[a], pts[b]
    fa, fb = pa[:, 2] - zcut(pa), pb[:, 2] - zcut(pb)
    t = np.where((ci > 0) & (fa > 0) & (fb < 0), fa / np.where(fa - fb == 0, 1, fa - fb), 1.0)
    Pc = pa + t[:, None] * (pb - pa)
    Pc[ci == 0] = pts[off[:-1]][ci == 0]
    print(f'cut strands {cut.sum()} ({cut.mean():.1%}), fully removed (floating, below line) {(cut & (ci == 0)).sum()}, rooted {rooted.mean():.1%}')

    # blade timing: eased sweep of 360 deg starting at PHI0
    phi = np.arctan2(Pc[:, 1], Pc[:, 0])
    u = np.mod(phi - PHI0, 2 * np.pi) / (2 * np.pi)
    eased, lin = smoothstep_inv_table()
    tcut = np.where(cut, F_SWEEP0 + np.interp(u, eased, lin) * (F_SWEEP1 - F_SWEEP0), np.inf)
    # blade radius per azimuth: outermost crossing point + margin
    bins = 72
    bi = (np.mod(phi - PHI0, 2 * np.pi) / (2 * np.pi) * bins).astype(int) % bins
    r = np.hypot(Pc[:, 0], Pc[:, 1])
    rmax = np.full(bins, np.nan)
    for j in range(bins):
        sel = cut & (bi == j)
        if sel.any():
            rmax[j] = np.percentile(r[sel], 97)
    good = ~np.isnan(rmax)
    xs = np.arange(bins)
    rmax = np.interp(xs, np.concatenate([xs[good] - bins, xs[good], xs[good] + bins]), np.tile(rmax[good], 3))
    rmax = np.convolve(np.tile(rmax, 3), np.ones(9) / 9, 'same')[bins:2 * bins] + 0.015

    # clippings: tail [Pc, p_ci .. p_end] of every cut strand (whole strand when ci == 0)
    cs = np.nonzero(cut)[0]
    K = len(cs)
    cnt = n[cs] - ci[cs] + (ci[cs] > 0)
    coff = np.concatenate([[0], np.cumsum(cnt)])
    Q = int(coff[-1])
    piece = np.repeat(np.arange(K), cnt)
    j = np.arange(Q) - coff[piece]
    has_pc = (ci[cs] > 0)[piece]
    src = off[cs][piece] + ci[cs][piece] + j - has_pc.astype(int)
    cpos = pts[np.clip(src, 0, P - 1)]
    first_pt = has_pc & (j == 0)
    cpos[first_pt] = Pc[cs][piece[first_pt]]
    cen = np.add.reduceat(cpos, coff[:-1]) / cnt[:, None]
    print(f'clippings {K} pieces, {Q} points')

    # motion: outward drift + gravity + tumble about a horizontal axis
    rng = np.random.default_rng(7)
    radial = cen[:, :2] / np.maximum(np.linalg.norm(cen[:, :2], axis=1, keepdims=True), 1e-6)
    vel = np.zeros((K, 3))
    vel[:, :2] = radial * rng.uniform(0.03, 0.10, (K, 1)) + rng.normal(0, 0.02, (K, 2))
    ang = rng.uniform(0, 2 * np.pi, K)
    axis = np.stack([np.cos(ang), np.sin(ang), np.zeros(K)], 1)
    omega = rng.uniform(0.8, 3.5, K) * rng.choice([-1, 1], K)
    plen = np.add.reduceat(np.r_[np.linalg.norm(np.diff(cpos, axis=0), axis=1), 0] * (j < cnt[piece] - 1), coff[:-1])
    omega *= np.clip(0.06 / np.maximum(plen, 1e-4), 0.15, 1.0)        # long pieces tumble slowly

    # landing on the bust's upper surface (5 mm heightfield) or the floor
    cell = 0.005
    lo = bv[:, :2].min(0) - 0.05
    ij = np.floor((bv[:, :2] - lo) / cell).astype(int)
    shape = ij.max(0) + 3
    hf = np.full(shape, floor)
    np.maximum.at(hf, (ij[:, 0], ij[:, 1]), bv[:, 2])
    from scipy.ndimage import maximum_filter
    hf = maximum_filter(hf, size=3)

    def ground(xy):
        g = np.floor((xy - lo) / cell).astype(int)
        inside = (g[:, 0] >= 0) & (g[:, 1] >= 0) & (g[:, 0] < shape[0]) & (g[:, 1] < shape[1])
        out = np.full(len(xy), floor)
        out[inside] = hf[g[inside, 0], g[inside, 1]]
        return out

    sub = np.nonzero((j % 4 == 0) | (j == cnt[piece] - 1))[0]          # collision samples
    sp, spi = cpos[sub], piece[sub]
    # Only short pieces lying entirely above the bust may come to rest on it; anything hanging beside the body
    # (some point starts below the surface under it) or taller than 6 cm slides off and falls to the floor.
    under = sp[:, 2] < ground(sp[:, :2]) - 0.005
    hangs = np.zeros(K, bool); np.logical_or.at(hangs, spi, under)
    zext = np.maximum.reduceat(cpos[:, 2], coff[:-1]) - np.minimum.reduceat(cpos[:, 2], coff[:-1])
    floor_only = hangs | (zext > 0.06)
    under = under | floor_only[spi]
    over_body = ground(cen[:, :2]) > floor + 0.01
    vel[:, :2] += (radial * 0.22) * (floor_only & over_body)[:, None]      # pushed off the shoulders
    print(f'pieces allowed to rest on the bust: {(~floor_only).mean():.1%}')

    def transform(p, pi, dt):
        th = np.clip(omega[pi] * dt, -THETA_MAX, THETA_MAX)[:, None]
        kx = axis[pi]
        v = p - cen[pi]
        v = v * np.cos(th) + np.cross(kx, v) * np.sin(th) + kx * np.sum(kx * v, 1, keepdims=True) * (1 - np.cos(th))
        out = cen[pi] + v + vel[pi] * dt[:, None]
        out[:, 2] -= 0.5 * G * dt ** 2
        return out

    land_dt = np.full(K, np.inf)
    lift = np.zeros(K)
    contact = np.full(K, floor)
    t_k = tcut[cs]
    for f in range(1, F + 1):
        act = (t_k <= f) & np.isinf(land_dt)
        if not act.any():
            continue
        dtp = np.full(K, 0.0); dtp[act] = (f - t_k[act]) / FPS
        msk = act[spi]
        q = transform(sp[msk], spi[msk], dtp[spi[msk]])
        gz = np.where(under[msk], floor, ground(q[:, :2])) + 0.0015
        pen = np.zeros(K)
        dz = gz - q[:, 2]
        np.maximum.at(pen, spi[msk], dz)
        hit = act & (pen > 0)
        land_dt[hit] = dtp[hit]
        lift[hit] = pen[hit]
        deepest = hit[spi[msk]] & (dz >= pen[spi[msk]] - 1e-12)          # the sample that touched first
        contact[spi[msk][deepest]] = gz[deepest] - 0.0015
    land_floor = np.isfinite(land_dt) & (contact <= floor + 0.003)
    print(f'landed by the last frame: {np.isfinite(land_dt).mean():.1%}; on the floor {land_floor.mean():.1%}, on the bust {(np.isfinite(land_dt) & ~land_floor).mean():.1%}')
    # pieces that reach the floor then collapse onto it and spread along this direction (bust landings stay put)
    spread = radial + rng.normal(0, 0.6, (K, 2))
    spread /= np.maximum(np.linalg.norm(spread, axis=1, keepdims=True), 1e-6)

    # per-point taper radius: 45 um at the root -> 20 um at the tip (along each strand)
    tnorm = arc / np.maximum(arc[off[1:] - 1][sid], 1e-6)
    rad = (45e-6 - 25e-6 * tnorm).astype(np.float32)
    crad = rad[np.clip(src, 0, P - 1)]
    crad[first_pt] = rad[np.clip(off[cs] + ci[cs] - 1, 0, P - 1)][piece[first_pt]]

    np.savez(out_path, pos=pts.astype(np.float32), off=off, rad=rad, ci=ci, Pc=Pc.astype(np.float32),
             tcut=tcut.astype(np.float32), cut_strands=cs, cpos=cpos.astype(np.float32), coff=coff, crad=crad,
             cen=cen.astype(np.float32), vel=vel.astype(np.float32), axis=axis.astype(np.float32),
             omega=omega.astype(np.float32), land_dt=land_dt.astype(np.float32), lift=lift.astype(np.float32),
             rmax=rmax.astype(np.float32), meta=np.array([FPS, F, F_SWEEP0, F_SWEEP1, PHI0, zc, CUT_SLOPE, G, floor, THETA_MAX], np.float64),
             bust_v=bv.astype(np.float32), bust_f=bf,
             spread=spread.astype(np.float32), land_floor=land_floor)
    print('PREP_DONE', out_path)


if __name__ == '__main__':
    main(*sys.argv[1:4])
