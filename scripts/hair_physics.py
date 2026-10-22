"""Physics-enabled MonoHair reconstruction.

  python hair_physics.py cantilever                       calibrate bending compliance against beam theory
  python hair_physics.py build CASE_DIR OUT.npz           strands -> rods (5 mm), roots, parents, bust (Blender frame)
  python hair_physics.py sagfree MODEL.npz OUT.npz        rest shape so the reconstruction is the static equilibrium
"""
import json
import sys
import time

import numpy as np
import warp as wp

sys.path.insert(0, '/data/src/monohair_scripts')
import hairsim as hs                                  # noqa: E402
from haircut_prep import load_hair, load_obj, resample, to_blender   # noqa: E402

FPS, SUB, ITERS = 24, 40, 4          # 4 alternating Gauss-Seidel sweeps per substep (see cantilever probe)
DT = 1.0 / FPS / SUB


def static_solve(sim, seconds=3.0, damping=25.0):
    sim.run(int(seconds / DT), DT, damp=damping)


def cantilever(bend_scale, length_pts, seg=hs.SEG):
    """Horizontal strand clamped at points 0-1; returns (tip deflection, beam-theory deflection)."""
    pos = np.zeros((length_pts, 3)); pos[:, 0] = np.arange(length_pts) * seg; pos[:, 2] = 1.0
    sim = hs.HairSim(pos, [0, length_pts], np.array([True]), bend_scale=bend_scale, iters=ITERS)
    static_solve(sim, 4.0)
    tip = sim.positions()[-1]
    C = sim.C
    L = (length_pts - 2) * seg                         # free length beyond the clamp at point 1
    theory = C['w_line'] * L ** 4 / (8 * C['EI'])
    return 1.0 - tip[2], theory


def cmd_cantilever():
    wp.init()
    rows = []
    lo, hi = 1e-4, 100.0
    for _ in range(30):                                # bisection on log scale for the 4 cm strand
        mid = np.sqrt(lo * hi)
        d, th = cantilever(mid, 10)
        lo, hi = (mid, hi) if d < th else (lo, mid)
    scale = np.sqrt(lo * hi)
    for n in (8, 10, 14, 20):
        d, th = cantilever(scale, n)
        rows.append(((n - 2) * hs.SEG * 100, d * 1000, th * 1000))
        print(f'free length {rows[-1][0]:.1f} cm: sim sag {rows[-1][1]:.2f} mm, small-deflection beam theory {rows[-1][2]:.2f} mm')
    print(f'BEND_SCALE {scale:.4f}')
    json.dump({'bend_scale': scale, 'rows': rows, 'EI': hs.rod_constants()['EI']}, open('/data/datasets/monohair/physics/cantilever.json', 'w'), indent=1)


def cmd_build(case_dir, out):
    """Reconstruction -> rods at 5 mm spacing in the same Blender frame as the haircut demo."""
    from scipy.spatial import cKDTree
    pts, off = load_hair(f'{case_dir}/output/10-16/full/connected_strands.hair')
    keep = np.diff(off) >= 2
    m = keep[np.repeat(np.arange(len(off) - 1), np.diff(off))]
    pts, off = resample(pts[m], np.r_[0, np.cumsum(np.diff(off)[keep])], hs.SEG)
    bv, bf = load_obj(f'{case_dir}/ours/bust_long_tsfm.obj')
    pts, bv = to_blender(pts), to_blender(bv)
    shift = np.array([(pts[:, 0].min() + pts[:, 0].max()) / 2, (pts[:, 1].min() + pts[:, 1].max()) / 2, bv[:, 2].min()])
    pts -= shift; bv -= shift
    S = len(off) - 1
    roots = pts[off[:-1]]
    rooted = cKDTree(bv).query(roots)[0] < 0.015
    # unrooted fragments hang on the nearest point of a rooted strand (not one of its two clamped points)
    sid = np.repeat(np.arange(S), np.diff(off))
    k = np.arange(len(pts)) - off[sid]
    cand = np.nonzero(rooted[sid] & (k >= 2))[0]
    parent = np.full(S, -1, np.int64)
    fl = np.nonzero(~rooted)[0]
    parent[fl] = cand[cKDTree(pts[cand]).query(roots[fl])[1]]
    print(f'{S} strands, {len(pts)} points at {hs.SEG * 1000:.0f} mm; rooted {rooted.mean():.1%}; '
          f'unrooted follow a parent (median gap {np.median(np.linalg.norm(roots[fl] - pts[parent[fl]], axis=1)) * 1000:.1f} mm)')
    np.savez(out, pos=pts.astype(np.float32), off=off, rooted=rooted, parent=parent, bust_v=bv.astype(np.float32),
             bust_f=bf, shift=shift, seg=hs.SEG)


def load_model(path, bend_scale=None, **kw):
    M = np.load(path)
    if bend_scale is None:
        bend_scale = json.load(open('/data/datasets/monohair/physics/cantilever.json'))['bend_scale']
    sim = hs.HairSim(M['pos'], M['off'], M['rooted'], M['parent'], M['bust_v'], M['bust_f'], bend_scale=bend_scale,
                     iters=ITERS, floor_z=0.0, **kw)
    return M, sim


def dev_stats(a, b):
    d = np.linalg.norm(a - b, axis=1) * 1000
    return {'mean_mm': float(d.mean()), 'p50_mm': float(np.percentile(d, 50)), 'p95_mm': float(np.percentile(d, 95)),
            'max_mm': float(d.max())}


def cmd_support(model, out_json):
    """Pick the weakest volume support that keeps the reconstruction standing under gravity."""
    wp.init()
    obs = np.load(model)['pos'].astype(np.float32)
    res = []
    for k in (1e-4, 3e-4, 1e-3, 3e-3):
        M, sim = load_model(model, support_root=k)
        t = time.time()
        static_solve(sim, 2.0)
        st = dev_stats(sim.positions(), obs)
        st['support_root'] = k
        res.append(st)
        print(f'support {k:.0e} N/m: sag from the reconstruction mean {st["mean_mm"]:.2f} mm, median {st["p50_mm"]:.2f}, '
              f'p95 {st["p95_mm"]:.2f}, max {st["max_mm"]:.1f}  ({time.time() - t:.0f}s)', flush=True)
        del sim
    json.dump(res, open(out_json, 'w'), indent=1)
    print('SUPPORT_DONE')


def cmd_tune(model, configs='3e-3:0.05,3e-3:0.10'):
    """For root-only support (zero at the tips): static sag vs the reconstruction, then tip swing for a fast 35 deg turn."""
    wp.init()
    obs = np.load(model)['pos']
    for cfg in configs.split(','):
        root, length = (float(x) for x in cfg.split(':'))
        M, sim = load_model(model, support_root=root, support_len=length, support_tip_frac=0.0)
        off = M['off']; n = np.diff(off); tips = (off[1:] - 1)[n >= 30]
        sim.reset(obs)
        static_solve(sim, 2.5)
        eq = sim.positions()
        st = dev_stats(eq, obs)
        sim.v.zero_()
        lags = []
        for f in range(1, 49):                          # 35 deg turn in 0.5 s, then hold 1.5 s
            for s_ in range(SUB):
                t = (f - 1 + (s_ + 1) / SUB) / FPS
                ang = np.radians(35) * smooth(t / 0.5)
                sim.set_head(rotz(ang), (0, 0, 0))
                sim.substep(DT)
            if f in (6, 12, 18, 24, 36, 48):
                P = sim.positions()[tips]
                rigid = eq[tips] @ rotz(ang).T
                lags.append((f, float(np.median(np.linalg.norm(P - rigid, axis=1)) * 1000),
                             float(np.percentile(np.linalg.norm(P - rigid, axis=1), 90) * 1000)))
        print(f'support root {root:.0e} N/m, decay {length * 100:.0f} cm, none at tips: sag from reconstruction mean '
              f'{st["mean_mm"]:.1f} mm, median {st["p50_mm"]:.1f}, p95 {st["p95_mm"]:.1f} | tip lag after a 35 deg turn '
              + ', '.join(f'f{f}: {a:.0f}/{b:.0f} mm' for f, a, b in lags), flush=True)
        del sim


def cmd_sagfree(model, out, iters='8'):
    """Fixed point on the rest shape: rest <- rest + (observed - equilibrium), contacts included."""
    wp.init()
    M, sim = load_model(model)
    obs = M['pos'].astype(np.float32)
    rest = obs.copy()
    log = []
    for it in range(int(iters) + 1):
        sim.rest.assign(rest)
        sim.reset(obs)
        t = time.time()
        static_solve(sim)
        eq = sim.positions()
        st = dev_stats(eq, obs)
        st['iteration'] = it
        log.append(st)
        print(f'iter {it}: deviation from the reconstruction mean {st["mean_mm"]:.2f} mm, median {st["p50_mm"]:.2f}, '
              f'p95 {st["p95_mm"]:.2f}, max {st["max_mm"]:.1f}  ({time.time() - t:.0f}s)', flush=True)
        if it == int(iters):
            break
        rest += obs - eq
    np.savez(out, rest=rest, eq=eq)
    json.dump(log, open(out.replace('.npz', '.json'), 'w'), indent=1)
    print('SAGFREE_DONE', out)


QLO, QHI = np.array([-0.7, -0.7, -0.05]), np.array([0.7, 0.7, 0.85])     # position quantization box (m)


def smooth(u):
    u = np.clip(u, 0.0, 1.0)
    return u * u * (3 - 2 * u)


def head_yaw(t):
    """Turntable yaw (rad) of the bust: two +-35 deg turns, then after the haircut two faster +-30 deg turns."""
    def burst(t0, amp, period, n):
        u = (t - t0) / (period * n)
        if u <= 0 or u >= 1:
            return 0.0
        env = smooth(u / 0.15) * smooth((1 - u) / 0.15)
        return amp * env * np.sin(2 * np.pi * (t - t0) / period)
    return np.radians(burst(1.0, 35, 1.8, 2) + burst(9.0, 30, 1.3, 2))


def rotz(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def plan_cut(M):
    """Cut line in the head frame (8.5 cm under the nose tip, rising towards the back) and when the blade reaches each strand."""
    pos0, off, rooted = M['pos'], M['off'], M['rooted']
    S = len(off) - 1
    n = np.diff(off)
    sid = np.repeat(np.arange(S), n)
    k = np.arange(len(pos0)) - off[sid]
    bv = M['bust_v']
    head = bv[bv[:, 2] > bv[:, 2].max() - 0.25]
    zc = head[np.argmin(head[:, 1])][2] - 0.085
    seglen = np.r_[0.0, np.linalg.norm(np.diff(pos0, axis=0), axis=1)]
    seglen[off[:-1]] = 0
    arc = np.cumsum(seglen) - np.cumsum(seglen)[off[:-1]][sid]
    below = (pos0[:, 2] < zc + 0.30 * pos0[:, 1]) & ((arc >= 0.02) | ~rooted[sid])
    ci = np.minimum.reduceat(np.where(below, k, n[sid]), off[:-1])
    will_cut = ci < n
    cut_abs = np.where(will_cut, off[:-1] + ci, -1)
    F0, F1, PHI0 = 141, 190, np.radians(-50.0)
    pc = pos0[np.clip(cut_abs, 0, len(pos0) - 1)]
    u = np.mod(np.arctan2(pc[:, 1], pc[:, 0]) - PHI0, 2 * np.pi) / (2 * np.pi)
    uu = np.linspace(0, 1, 2001)
    tcut = np.where(will_cut, F0 + np.interp(u, uu * uu * (3 - 2 * uu), uu) * (F1 - F0), np.inf)
    return zc, cut_abs, tcut, will_cut, F0, F1, PHI0


def save_meta(out_dir, M, zc, cut_abs, tcut, F0, F1, PHI0, F, support, **extra):
    yaw = np.array([0.0] + [head_yaw(f / FPS) for f in range(1, F + 1)])
    np.savez(f'{out_dir}/meta.npz', off=M['off'], cut_abs=cut_abs, tcut=tcut.astype(np.float32), yaw=yaw, zc=zc,
             slope=0.30, F0=F0, F1=F1, PHI0=PHI0, qlo=QLO, qhi=QHI, fps=FPS, frames=F, support=float(support),
             bust_v=M['bust_v'], bust_f=M['bust_f'], **extra)


def cmd_demo_meta(model, out_dir, support='3e-3', frames='300'):
    import os
    os.makedirs(out_dir, exist_ok=True)
    M = np.load(model)
    zc, cut_abs, tcut, will_cut, F0, F1, PHI0 = plan_cut(M)
    save_meta(out_dir, M, zc, cut_abs, tcut, F0, F1, PHI0, int(frames), support)
    print('META_DONE', will_cut.sum())


def cmd_demo(model, out_dir, support='3e-3', frames='300', length='0.05', tipfrac='0'):
    """Head turns, then a haircut whose tails become free strands, then turns again; positions per frame to AFS."""
    import os
    wp.init()
    os.makedirs(out_dir, exist_ok=True)
    M, sim = load_model(model, support_root=float(support))
    pos0, off = M['pos'], M['off']
    S, F = len(off) - 1, int(frames)
    zc, cut_abs, tcut, will_cut, F0, F1, PHI0 = plan_cut(M)
    save_meta(out_dir, M, zc, cut_abs, tcut, F0, F1, PHI0, F, support)

    # support only near the roots (decaying to zero at the tips); let the hair settle under gravity first
    sim.set_support(float(support), support_len=float(length), support_tip_frac=float(tipfrac))
    sim.reset(pos0)
    static_solve(sim, 5.0)                               # long hair needs a long, heavily damped settle
    before = sim.positions()
    static_solve(sim, 1.0, damping=sim.damping)          # then 1 s at the animation's damping: should not move
    eq = sim.positions()
    st_d = dev_stats(eq, before)
    print(f'residual motion during the last settled second: median {st_d["p50_mm"]:.2f} mm, p95 {st_d["p95_mm"]:.2f} mm',
          flush=True)
    st = dev_stats(eq, pos0)
    print(f'settled under gravity: mean {st["mean_mm"]:.1f} mm from the reconstruction, median {st["p50_mm"]:.1f}, '
          f'p95 {st["p95_mm"]:.1f} mm', flush=True)
    cut_state = np.full(S, -1, np.int64)
    yaw = np.zeros(F + 1)
    end_rise = {}
    t0 = time.time()
    for f in range(1, F + 1):
        newly = will_cut & (tcut <= f) & (cut_state < 0)
        if newly.any():
            cut_state[newly] = cut_abs[newly]
            sim.set_cuts(cut_state)
        for s_ in range(SUB):
            t = (f - 1 + (s_ + 1) / SUB) / FPS
            sim.set_head(rotz(head_yaw(t)), (0, 0, 0))
            sim.substep(DT)
        yaw[f] = head_yaw((f - 1 + 1) / FPS)
        P = sim.positions()
        q = np.round((np.clip(P, QLO, QHI) - QLO) / (QHI - QLO) * 65535).astype(np.uint16)
        np.save(f'{out_dir}/pos_{f:04d}.npy', q)
        if f in (140, 214):                              # spring-back: last kept point of cut strands, pre/post cut
            end_rise[f] = P[np.clip(cut_abs[will_cut] - 1, 0, None), 2].copy()
        if f % 25 == 0:
            print(f'frame {f}/{F}  ({(time.time() - t0) / f:.2f} s/frame)', flush=True)
    rise = (end_rise[214] - end_rise[140]) * 1000
    print(f'spring-back of the new hair ends after the cut: mean {rise.mean():.1f} mm, median {np.median(rise):.1f}, '
          f'p90 {np.percentile(rise, 90):.1f} mm', flush=True)
    save_meta(out_dir, M, zc, cut_abs, tcut, F0, F1, PHI0, F, support, rise=rise.astype(np.float32))
    print('DEMO_DONE', out_dir)


if __name__ == '__main__':
    import os
    os.makedirs('/data/datasets/monohair/physics', exist_ok=True)
    {'cantilever': cmd_cantilever, 'build': cmd_build, 'sagfree': cmd_sagfree, 'support': cmd_support,
     'demo': cmd_demo, 'demo_meta': cmd_demo_meta, 'tune': cmd_tune}[sys.argv[1]](*sys.argv[2:])
