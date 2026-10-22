"""Minimal physics for reconstructed hair: every strand is an elastic rod solved with XPBD on the GPU (NVIDIA Warp).

Model (deliberately simple):
  - inextensible segments (stiff distance constraints)
  - bending + torsion via shape matching of overlapping 4-point windows against a per-strand rest shape;
    the rest shape holds the strand's intrinsic curl, the compliance is calibrated so that a straight
    strand sags as Euler-Bernoulli beam theory predicts for the given Young's modulus
  - gravity, air damping, collision with the bust mesh and the floor
  - roots (first two points) follow the head rigidly; strands without a root follow a parent point
  - "volume support": each point is pulled softly toward its reconstructed position in the head frame,
    strong at the root and fading along the strand. It stands in for the support a strand gets from its
    neighbours (hair-hair contact and friction), which this model does not simulate. Cut-off tails lose it.
No hair-hair collision and no separate twist dynamics.
"""
import numpy as np
import warp as wp

# human hair defaults (SI units)
RADIUS = 35e-6          # m  (70 um diameter)
DENSITY = 1300.0        # kg/m^3
YOUNG = 3.0e9           # Pa
SEG = 0.005             # m, simulation point spacing


def rod_constants(radius=RADIUS, density=DENSITY, young=YOUNG, seg=SEG):
    area = np.pi * radius ** 2
    EI = young * np.pi * radius ** 4 / 4
    return dict(mass=density * area * seg, EI=EI, w_line=density * area * 9.81)


@wp.func
def polar_rot(A: wp.mat33):
    U = wp.mat33()
    S = wp.vec3()
    V = wp.mat33()
    wp.svd3(A, U, S, V)
    R = U * wp.transpose(V)
    if wp.determinant(R) < 0.0:
        U = wp.mat33(U[0, 0], U[0, 1], -U[0, 2], U[1, 0], U[1, 1], -U[1, 2], U[2, 0], U[2, 1], -U[2, 2])
        R = U * wp.transpose(V)
    return R


@wp.kernel
def k_predict(x: wp.array(dtype=wp.vec3), v: wp.array(dtype=wp.vec3), p: wp.array(dtype=wp.vec3),
              w: wp.array(dtype=float), g: wp.vec3, dt: float, damp: float, fext: wp.array(dtype=wp.vec3),
              sid: wp.array(dtype=int), cut_at: wp.array(dtype=int), R: wp.mat33):
    i = wp.tid()
    if w[i] > 0.0:
        acc = g
        c = cut_at[sid[i]]
        if not (c >= 0 and i >= c):                # compensation force rotates with the head; clippings lose it
            acc = acc + (R * fext[i]) * w[i]
        vi = v[i] * damp + acc * dt
        v[i] = vi
        p[i] = x[i] + vi * dt
    else:
        p[i] = x[i]


@wp.kernel
def k_anchor_root(p: wp.array(dtype=wp.vec3), idx: wp.array(dtype=int), rest: wp.array(dtype=wp.vec3),
                  R: wp.mat33, T: wp.vec3):
    k = wp.tid()
    p[idx[k]] = R * rest[k] + T


@wp.kernel
def k_anchor_follow(p: wp.array(dtype=wp.vec3), idx: wp.array(dtype=int), parent: wp.array(dtype=int),
                    offset: wp.array(dtype=wp.vec3), R: wp.mat33):
    k = wp.tid()
    p[idx[k]] = p[parent[k]] + R * offset[k]


@wp.func
def stretch(p: wp.array(dtype=wp.vec3), w: wp.array(dtype=float), i: int, j: int, l0: float):
    d = p[j] - p[i]
    L = wp.length(d)
    ws = w[i] + w[j]
    if L > 1e-9 and ws > 0.0:
        n = d / L
        c = (L - l0) / ws
        p[i] = p[i] + n * (w[i] * c)
        p[j] = p[j] - n * (w[j] * c)


@wp.func
def shape_match(p: wp.array(dtype=wp.vec3), r: wp.array(dtype=wp.vec3), w: wp.array(dtype=float), j: int,
                atil: float):
    cp = (p[j] + p[j + 1] + p[j + 2] + p[j + 3]) * 0.25
    cr = (r[j] + r[j + 1] + r[j + 2] + r[j + 3]) * 0.25
    A = wp.mat33()
    for k in range(4):
        A = A + wp.outer(p[j + k] - cp, r[j + k] - cr)
    R = polar_rot(A)
    for k in range(4):
        wi = w[j + k]
        if wi > 0.0:
            goal = R * (r[j + k] - cr) + cp
            p[j + k] = p[j + k] + (goal - p[j + k]) * (wi / (wi + atil))


@wp.kernel
def k_solve(p: wp.array(dtype=wp.vec3), r: wp.array(dtype=wp.vec3), w: wp.array(dtype=float),
            l0: wp.array(dtype=float), off: wp.array(dtype=int), cut_at: wp.array(dtype=int),
            atil: float, reverse: int):
    """One Gauss-Seidel sweep over a strand. Constraints crossing an active cut (index cut_at) are skipped."""
    s = wp.tid()
    a = off[s]
    b = off[s + 1]
    c = cut_at[s]
    n = b - a
    for kk in range(1, n):
        k = a + kk
        if reverse == 1:
            k = b - kk
        if k != c:
            stretch(p, w, k - 1, k, l0[k])
        j = k - 3                                  # window j..j+3 ends at k (forward) / starts at k-3
        if j >= a and not (c > j and c <= j + 3):
            shape_match(p, r, w, j, atil)


@wp.kernel
def k_support(p: wp.array(dtype=wp.vec3), w: wp.array(dtype=float), home: wp.array(dtype=wp.vec3),
              alpha: wp.array(dtype=float), sid: wp.array(dtype=int), cut_at: wp.array(dtype=int),
              R: wp.mat33, T: wp.vec3, inv_dt2: float):
    i = wp.tid()
    wi = w[i]
    if wi == 0.0:
        return
    c = cut_at[sid[i]]
    if c >= 0 and i >= c:                          # free clipping: no support
        return
    tgt = R * home[i] + T
    p[i] = p[i] + (tgt - p[i]) * (wi / (wi + alpha[i] * inv_dt2))


@wp.kernel
def k_collide(p: wp.array(dtype=wp.vec3), x: wp.array(dtype=wp.vec3), w: wp.array(dtype=float), mesh: wp.uint64,
              R: wp.mat33, T: wp.vec3, thick: float, floor_z: float, max_push: float, friction: float):
    """Bust (open mesh, so inside/outside by generalized winding number) and floor. Pushes are capped per substep so a
    deep penetration resolves over several substeps instead of launching the point; tangential motion in contact is
    damped by `friction`."""
    i = wp.tid()
    if w[i] == 0.0:
        return
    pi = p[i]
    q = wp.transpose(R) * (pi - T)
    qp = wp.mesh_query_point_sign_winding_number(mesh, q, 0.05, 2.0, 0.5)
    hit = False
    nrm = wp.vec3(0.0, 0.0, 1.0)
    if qp.result:
        cpt = wp.mesh_eval_position(mesh, qp.face, qp.u, qp.v)
        dist = wp.length(q - cpt) * qp.sign
        if dist < thick:
            nloc = wp.mesh_eval_face_normal(mesh, qp.face)
            push = wp.min(thick - dist, max_push)
            pi = pi + (R * nloc) * push
            nrm = R * nloc
            hit = True
    if pi[2] < floor_z:
        pi = wp.vec3(pi[0], pi[1], floor_z)
        nrm = wp.vec3(0.0, 0.0, 1.0)
        hit = True
    if hit:
        d = pi - x[i]
        dn = wp.dot(d, nrm) * nrm
        pi = x[i] + dn + (d - dn) * (1.0 - friction)
    p[i] = pi


@wp.kernel
def k_update(x: wp.array(dtype=wp.vec3), v: wp.array(dtype=wp.vec3), p: wp.array(dtype=wp.vec3), dt: float,
             vmax: float):
    i = wp.tid()
    vi = (p[i] - x[i]) / dt
    sp = wp.length(vi)
    if sp > vmax:                                  # safety net against any remaining instability
        vi = vi * (vmax / sp)
    v[i] = vi
    x[i] = p[i]


class HairSim:
    """pos: (P,3) points, off: (S+1,) strand offsets, rooted: (S,) bool.
    Unrooted strands follow `parent` (absolute point index) through their first point."""

    def __init__(self, pos, off, rooted, parent=None, bust_v=None, bust_f=None, bend_scale=1.0,
                 radius=RADIUS, density=DENSITY, young=YOUNG, seg=SEG, damping=2.0, thick=0.0008, floor_z=-1e9, iters=1,
                 support_root=0.0, support_len=0.06, support_tip_frac=0.05, max_push=0.002, friction=0.5, vmax=2.5):
        self.P, self.S = len(pos), len(off) - 1
        C = rod_constants(radius, density, young, seg)
        self.C, self.damping, self.thick, self.floor_z, self.iters = C, damping, thick, floor_z, iters
        self.max_push, self.friction, self.vmax = max_push, friction, vmax
        self.alpha = bend_scale * seg ** 3 / C['EI']          # shape-matching compliance (calibrated scale)
        off = np.asarray(off, np.int64)
        w = np.full(self.P, 1.0 / C['mass'], np.float32)
        root_idx = np.concatenate([off[:-1][rooted], off[:-1][rooted] + 1])
        w[root_idx] = 0.0
        fl = ~rooted
        follow_idx = off[:-1][fl]
        w[follow_idx] = 0.0
        seglen = np.r_[0.0, np.linalg.norm(np.diff(pos, axis=0), axis=1)].astype(np.float32)
        seglen[off[:-1]] = 0.0
        sid = np.repeat(np.arange(self.S), np.diff(off))
        arc = np.cumsum(seglen) - np.cumsum(seglen)[off[:-1]][sid]
        k_sup = support_root * (np.exp(-arc / support_len) + support_tip_frac)
        alpha_sup = np.where(k_sup > 0, 1.0 / np.maximum(k_sup, 1e-30), 1e30).astype(np.float32)
        self.use_support = support_root > 0
        dev = 'cuda:0'
        self.x = wp.array(pos.astype(np.float32), dtype=wp.vec3, device=dev)
        self.p = wp.zeros_like(self.x)
        self.v = wp.zeros_like(self.x)
        self.rest = wp.array(pos.astype(np.float32), dtype=wp.vec3, device=dev)
        self.w = wp.array(w, dtype=float, device=dev)
        self.l0 = wp.array(seglen, dtype=float, device=dev)
        self.off = wp.array(off.astype(np.int32), dtype=int, device=dev)
        self.cut_at = wp.array(np.full(self.S, -1, np.int32), dtype=int, device=dev)
        self.home = wp.array(pos.astype(np.float32), dtype=wp.vec3, device=dev)
        self.alpha_sup = wp.array(alpha_sup, dtype=float, device=dev)
        self.fext = wp.zeros(self.P, dtype=wp.vec3, device=dev)
        self.arc, self.k_sup = arc, k_sup
        self.sid = wp.array(sid.astype(np.int32), dtype=int, device=dev)
        self.root_idx = wp.array(root_idx.astype(np.int32), dtype=int, device=dev)
        self.root_rest = wp.array(pos[root_idx].astype(np.float32), dtype=wp.vec3, device=dev)
        self.n_follow = len(follow_idx)
        if self.n_follow:
            par = np.asarray(parent)[fl]
            self.follow_idx = wp.array(follow_idx.astype(np.int32), dtype=int, device=dev)
            self.follow_par = wp.array(par.astype(np.int32), dtype=int, device=dev)
            self.follow_off = wp.array((pos[follow_idx] - pos[par]).astype(np.float32), dtype=wp.vec3, device=dev)
        self.mesh = None
        if bust_v is not None:
            self.mesh = wp.Mesh(points=wp.array(bust_v.astype(np.float32), dtype=wp.vec3, device=dev),
                                indices=wp.array(np.asarray(bust_f, np.int32).ravel(), dtype=int, device=dev))
        self.R, self.T = wp.mat33(*np.eye(3).ravel().tolist()), wp.vec3(0.0, 0.0, 0.0)
        self.sweep = 0

    def set_head(self, R, T):
        self.R, self.T = wp.mat33(*np.asarray(R, np.float64).ravel().tolist()), wp.vec3(*[float(t) for t in T])

    def set_support(self, support_root, support_len=0.06, support_tip_frac=0.05, home=None):
        """Re-tune the volume-support springs (and optionally their rest positions, head frame)."""
        k = support_root * (np.exp(-self.arc / support_len) + support_tip_frac)
        self.k_sup = k
        self.alpha_sup.assign(np.where(k > 0, 1.0 / np.maximum(k, 1e-30), 1e30).astype(np.float32))
        self.use_support = support_root > 0
        if home is not None:
            self.home.assign(np.asarray(home, np.float32))

    def set_compensation(self, f):
        """Constant per-point force (N, head frame) that makes the current shape a static equilibrium."""
        self.fext.assign(np.asarray(f, np.float32))

    def set_cuts(self, cut_at):
        self.cut_at.assign(np.asarray(cut_at, np.int32))

    def substep(self, dt, damp=None):
        damp = np.exp(-(self.damping if damp is None else damp) * dt)
        wp.launch(k_predict, self.P, [self.x, self.v, self.p, self.w, wp.vec3(0.0, 0.0, -9.81), dt, float(damp),
                                      self.fext, self.sid, self.cut_at, self.R])
        wp.launch(k_anchor_root, len(self.root_idx), [self.p, self.root_idx, self.root_rest, self.R, self.T])
        if self.n_follow:
            wp.launch(k_anchor_follow, self.n_follow, [self.p, self.follow_idx, self.follow_par, self.follow_off, self.R])
        for _ in range(self.iters):                      # alternate sweep direction so loads travel both ways
            wp.launch(k_solve, self.S, [self.p, self.rest, self.w, self.l0, self.off, self.cut_at,
                                        float(self.alpha / dt ** 2), self.sweep])
            self.sweep ^= 1
        if self.use_support:
            wp.launch(k_support, self.P, [self.p, self.w, self.home, self.alpha_sup, self.sid, self.cut_at,
                                          self.R, self.T, float(1.0 / dt ** 2)])
        if self.mesh is not None:
            wp.launch(k_collide, self.P, [self.p, self.x, self.w, self.mesh.id, self.R, self.T, self.thick, self.floor_z,
                                          self.max_push, self.friction])
        wp.launch(k_update, self.P, [self.x, self.v, self.p, dt, self.vmax])

    def run(self, n, dt, damp=None):
        for _ in range(n):
            self.substep(dt, damp)

    def reset(self, pos):
        self.x.assign(pos.astype(np.float32))
        self.v.zero_()

    def positions(self):
        return self.x.numpy()
