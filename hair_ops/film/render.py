"""Rasterised hair for the film.

Strands are drawn as one-pixel lines into a supersampled target, shaded with
a Kajiya-Kay style model (diffuse and two highlights that follow the strand
direction) and shadowed by a deep opacity map, which counts how much hair
lies between a point and the key light. All motion happens in the vertex
shader from a few per-strand textures, so a frame uploads no geometry.
"""
from __future__ import annotations

import numpy as np

from ..geometry import unit
from . import scene as sc

TEX_W = 1024
LAYERS = (.004, .014, .04, .11)        # deep-opacity layer depths behind the first lit hair, metres
HAIR_COLOR = (.088, .044, .022)
TINT_COLOR = (.36, .165, .045)
GUIDE_COLOR = (.42, .92, .80)
SCISSORS = 1.35                        # drawn larger than life so they read at film size

STRAND = """
uniform sampler2D s_root, s_dir, s_keep, s_cut0, s_cut1;
uniform float u_time;
uniform vec4 u_pose;
in vec3 in_pos; in vec2 in_sid; in vec3 in_tan;
struct Strand { vec4 root; vec4 dir; vec4 keep; vec3 cut0; vec3 cut1; bool selected; bool changed; bool lifted; };
Strand fetch_strand() {
    int id = int(in_sid.y + .5);
    ivec2 uv = ivec2(id % %(W)d, id / %(W)d);
    Strand s;
    s.root = texelFetch(s_root, uv, 0); s.dir = texelFetch(s_dir, uv, 0); s.keep = texelFetch(s_keep, uv, 0);
    s.cut0 = texelFetch(s_cut0, uv, 0).xyz; s.cut1 = texelFetch(s_cut1, uv, 0).xyz;
    float flags = s.keep.z;
    s.lifted = flags >= 3.5; if (s.lifted) flags -= 4.;
    s.changed = flags >= 1.5; if (s.changed) flags -= 2.;
    s.selected = flags >= .5;
    return s;
}
"""

HAIR_VS = "#version 330\n" + STRAND + """
uniform mat4 u_mvp;
out vec3 v_pos; out vec3 v_tan; out vec4 v_info;
void main() {
    Strand s = fetch_strand();
    float tc = s.dir.w;
    bool cut = s.changed && u_time >= tc;
    float keep = cut ? s.keep.y : s.keep.x;
    float held = s.lifted ? smoothstep(tc + u_pose.x, tc + u_pose.y, u_time) * (1. - smoothstep(tc + u_pose.z, tc + u_pose.w, u_time)) : 0.;
    vec3 natural = in_sid.x > keep ? (cut ? s.cut1 : s.cut0) : in_pos;
    vec3 p = mix(natural, s.root.xyz + s.dir.xyz * min(in_sid.x, keep), held);
    v_pos = p; v_tan = mix(in_tan, s.dir.xyz, held);
    v_info = vec4(s.root.w, s.selected ? 1. : 0., in_sid.x / max(s.keep.w, 1e-4), 1.);
    gl_Position = u_mvp * vec4(p, 1.);
}
"""

TAIL_VS = "#version 330\n" + STRAND + """
uniform mat4 u_mvp; uniform float u_fall; uniform vec3 u_head; uniform float u_floor;
out vec3 v_pos; out vec3 v_tan; out vec4 v_info;
void main() {
    Strand s = fetch_strand();
    float tau = u_time - s.dir.w;
    if (tau < 0. || tau > u_fall) { gl_Position = vec4(2., 2., 2., 1.); v_info = vec4(0.); v_pos = vec3(0.); v_tan = vec3(0., 0., 1.); return; }
    vec3 natural = in_sid.x <= s.keep.y ? s.cut1 : (in_sid.x >= s.keep.x ? s.cut0 : in_pos);
    vec3 p = s.lifted ? s.root.xyz + s.dir.xyz * clamp(in_sid.x, s.keep.y, s.keep.x) : natural;
    vec3 away = normalize(vec3(p.xy - u_head.xy, 0.) + vec3(1e-5, 0., 0.));
    p += away * (.04 + .14 * s.root.w) * tau;
    p.z = max(p.z - 1.3 * tau * tau, u_floor + .003 + .006 * s.root.w);     // slowed gravity so the fall reads
    v_pos = p; v_tan = s.lifted ? s.dir.xyz : in_tan;
    v_info = vec4(s.root.w, 1., in_sid.x / max(s.keep.w, 1e-4), 1. - smoothstep(.55 * u_fall, u_fall, tau));
    gl_Position = u_mvp * vec4(p, 1.);
}
"""

LIGHTING = """
uniform vec3 u_eye, u_key, u_fill, u_rim, u_head;
uniform sampler2D s_first, s_opacity, s_mesh;
uniform mat4 u_light; uniform float u_range, u_density, u_texel; uniform vec4 u_layers;
const vec2 TAPS[4] = vec2[](vec2(-.6, -.6), vec2(.6, -.6), vec2(-.6, .6), vec2(.6, .6));
float hair_light(vec3 p) {              // transmittance through the hair in front of p, seen from the key light
    vec3 c = (u_light * vec4(p, 1.)).xyz * .5 + .5;
    float total = 0.;
    for (int i = 0; i < 4; i++) {
        vec2 uv = c.xy + TAPS[i] * u_texel;
        float d = max(0., c.z - texture(s_first, uv).r) * u_range;
        vec4 a = texture(s_opacity, uv);
        total += d < u_layers.x ? a.x * d / u_layers.x
               : d < u_layers.y ? mix(a.x, a.y, (d - u_layers.x) / (u_layers.y - u_layers.x))
               : d < u_layers.z ? mix(a.y, a.z, (d - u_layers.y) / (u_layers.z - u_layers.y))
               : d < u_layers.w ? mix(a.z, a.w, (d - u_layers.z) / (u_layers.w - u_layers.z)) : a.w;
    }
    return exp(-u_density * total * .25);
}
float mesh_light(vec3 p) {              // soft shadow of the bust and the scissors
    vec3 c = (u_light * vec4(p, 1.)).xyz * .5 + .5;
    float lit = 0.;
    for (int i = 0; i < 4; i++) lit += c.z - .0035 <= texture(s_mesh, c.xy + TAPS[i] * u_texel * 1.5).r ? 1. : 0.;
    return mix(.42, 1., lit * .25);
}
vec3 encode(vec3 c) { return pow(c / (1. + .30 * c), vec3(1. / 2.2)); }
"""

HAIR_FS = "#version 330\n" + LIGHTING + """
uniform vec3 u_base, u_tint; uniform float u_tint_gain, u_dim;
in vec3 v_pos; in vec3 v_tan; in vec4 v_info;
out vec4 f_color;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
    if (v_info.w < 1. && hash(gl_FragCoord.xy + v_info.x) > v_info.w) discard;       // falling tails fade by dithering
    vec3 T = normalize(v_tan), V = normalize(u_eye - v_pos), N = normalize(v_pos - u_head);
    vec3 base = u_base * (.72 + .62 * v_info.x) * mix(.85, 1.25, clamp(v_info.z, 0., 1.));
    base = v_info.y > .5 ? mix(base, u_tint * (.6 + .5 * v_info.x), .8 * u_tint_gain) : base * u_dim;
    float shade = hair_light(v_pos) * mesh_light(v_pos);
    float tl = dot(T, u_key), tf = dot(T, u_fill), tr = dot(T, u_rim);
    float facing = clamp(dot(N, u_key) * .5 + .5, 0., 1.);
    vec3 H = normalize(u_key + V);
    float h1 = dot(normalize(T - N * (.03 + .12 * v_info.x)), H), h2 = dot(normalize(T + N * (.08 + .12 * v_info.x)), H);
    float spec1 = pow(sqrt(max(0., 1. - h1 * h1)), 120.), spec2 = pow(sqrt(max(0., 1. - h2 * h2)), 20.);
    float rim = pow(sqrt(max(0., 1. - tr * tr)), 4.) * pow(1. - max(dot(N, V), 0.), 3.);
    vec3 c = base * (.20 * mix(.3, 1., shade) + 2.7 * shade * sqrt(max(0., 1. - tl * tl)) * mix(.25, 1., facing) + .34 * sqrt(max(0., 1. - tf * tf)))
           + shade * mix(.3, 1., facing) * (vec3(.20) * spec1 + base * 5.5 * spec2) + vec3(.75, .85, 1.) * .07 * rim * mix(.4, 1., shade);
    f_color = vec4(encode(c), 1.);
}
"""

DEPTH_FS = "#version 330\nin vec3 v_pos; in vec3 v_tan; in vec4 v_info;\nvoid main() { if (v_info.w < .5) discard; }\n"

OPACITY_FS = """#version 330
uniform sampler2D s_first; uniform float u_range, u_alpha; uniform vec4 u_layers;
in vec3 v_pos; in vec3 v_tan; in vec4 v_info;
out vec4 f_color;
void main() {
    float d = (gl_FragCoord.z - texelFetch(s_first, ivec2(gl_FragCoord.xy), 0).r) * u_range;
    f_color = vec4(lessThan(vec4(d), u_layers)) * u_alpha * v_info.w;
}
"""

MESH_VS = """#version 330
uniform mat4 u_mvp, u_model;
in vec3 in_pos; in vec3 in_normal;
out vec3 v_pos; out vec3 v_normal;
void main() { vec4 p = u_model * vec4(in_pos, 1.); v_pos = p.xyz; v_normal = mat3(u_model) * in_normal; gl_Position = u_mvp * p; }
"""

MESH_FS = "#version 330\n" + LIGHTING + """
uniform vec3 u_color; uniform float u_metal;
in vec3 v_pos; in vec3 v_normal;
out vec4 f_color;
void main() {
    vec3 N = normalize(v_normal), V = normalize(u_eye - v_pos);
    if (dot(N, V) < 0.) N = -N;
    float shade = hair_light(v_pos) * mesh_light(v_pos + N * .006);
    float spec = pow(max(dot(N, normalize(u_key + V)), 0.), mix(28., 90., u_metal));
    float sky = .5 + .5 * N.z, fres = pow(1. - max(dot(N, V), 0.), 3.);
    vec3 c = u_color * (mix(.30, .16, u_metal) * mix(.55, 1., sky) + mix(1.9, .9, u_metal) * shade * max(dot(N, u_key), 0.) + .30 * max(dot(N, u_fill), 0.))
           + shade * spec * mix(.05, .9, u_metal) + mix(.03, .30, u_metal) * fres * mix(.25, 1., sky) + u_metal * .22 * sky * u_color;
    f_color = vec4(encode(c), 1.);
}
"""

FLOOR_FS = "#version 330\n" + LIGHTING + """
in vec3 v_pos; in vec3 v_normal;
out vec4 f_color;
void main() {
    float r = length(v_pos.xy - u_head.xy);
    float shade = hair_light(v_pos) * mesh_light(v_pos + vec3(0., 0., .004));
    vec3 c = vec3(.050, .054, .062) * (.35 + 1.9 * shade * max(u_key.z, 0.)) * mix(1., .5, smoothstep(.15, .9, r));
    f_color = vec4(encode(c), 1. - smoothstep(.55, 1.05, r));
}
"""

FLAT_VS = "#version 330\nuniform mat4 u_mvp; in vec3 in_pos; void main() { gl_Position = u_mvp * vec4(in_pos, 1.); gl_PointSize = 1.; }\n"
FLAT_FS = "#version 330\nuniform vec4 u_color; out vec4 f_color; void main() { f_color = u_color; }\n"

GLOW_VS = "#version 330\nuniform mat4 u_mvp; uniform float u_size; in vec3 in_pos; void main() { gl_Position = u_mvp * vec4(in_pos, 1.); gl_PointSize = u_size; }\n"
GLOW_FS = """#version 330
uniform vec4 u_color; out vec4 f_color;
void main() { float r = length(gl_PointCoord - .5) * 2.; f_color = vec4(u_color.rgb, u_color.a * (exp(-7. * r * r) + .55 * smoothstep(.34, .26, r))); }
"""

BACK_VS = "#version 330\nin vec2 in_xy; out vec2 v_xy; void main() { v_xy = in_xy; gl_Position = vec4(in_xy, .9999, 1.); }\n"
BACK_FS = """#version 330
in vec2 v_xy; out vec4 f_color;
void main() {
    vec3 c = mix(vec3(.030, .034, .042), vec3(.010, .012, .016), smoothstep(-.9, .9, v_xy.y));
    c += vec3(.030, .034, .040) * exp(-2.6 * dot(v_xy - vec2(.2, .05), v_xy - vec2(.2, .05)));
    f_color = vec4(pow(c, vec3(1. / 2.2)) , 1.);
}
"""


def look_at(eye, target, up=(0, 0, 1.)):
    forward = unit(np.asarray(target, float) - eye)
    side = unit(np.cross(forward, up))
    upward = np.cross(side, forward)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = side, upward, -forward
    m[:3, 3] = -m[:3, :3] @ eye
    return m


def perspective(fov_deg, aspect, near, far, shift_x=0.):
    f = 1 / np.tan(np.radians(fov_deg) / 2)
    m = np.zeros((4, 4))
    m[0, 0], m[1, 1] = f / aspect, f
    m[2, 2], m[2, 3] = (far + near) / (near - far), 2 * far * near / (near - far)
    m[3, 2] = -1
    m[0] += shift_x * m[3]                 # slide the subject sideways on screen, leaving room for captions
    return m


def orthographic(half, near, far):
    m = np.eye(4)
    m[0, 0] = m[1, 1] = 1 / half
    m[2, 2], m[2, 3] = -2 / (far - near), -(far + near) / (far - near)
    return m


def _vertex_normals(vertices, faces):
    normals = np.zeros_like(vertices)
    face = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]])
    for k in range(3):
        np.add.at(normals, faces[:, k], face)
    return unit(normals, [0, 0, 1.])


def _flat_mesh(triangles):
    """Vertex and normal arrays for faceted triangles (each row of `triangles` is three points)."""
    triangles = np.asarray(triangles, float)
    normal = unit(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), [0, 0, 1.])
    return np.hstack((triangles.reshape(-1, 3), np.repeat(normal, 3, axis=0))).astype("f4")


def _scissor_half():
    """One half of a pair of scissors: blade along +X from the pivot at the origin, finger ring behind it."""
    def prism(outline, thickness):
        lo, hi = np.c_[outline, np.full(len(outline), -thickness / 2)], np.c_[outline, np.full(len(outline), thickness / 2)]
        tris = []
        for i in range(1, len(outline) - 1):
            tris += [[hi[0], hi[i], hi[i + 1]], [lo[0], lo[i + 1], lo[i]]]
        for i in range(len(outline)):
            j = (i + 1) % len(outline)
            tris += [[lo[i], lo[j], hi[j]], [lo[i], hi[j], hi[i]]]
        return tris
    blade = prism(np.array([[-.012, -.0045], [.0, -.0062], [.088, -.0008], [.090, .0006], [.0, .0052], [-.012, .0045]]), .0016)
    shank = prism(np.array([[-.012, -.0035], [-.012, .0035], [-.046, .0125], [-.048, .0085]]), .0022)
    ring, centre = [], np.array([-.062, .0175])
    angles = np.linspace(0, 2 * np.pi, 21)
    for a, b in zip(angles[:-1], angles[1:]):
        quad = [centre + r * np.array([np.cos(t), np.sin(t)]) for r, t in ((.0165, a), (.0165, b), (.0115, b), (.0115, a))]
        ring += prism(np.array(quad), .0034)
    return _flat_mesh(blade + shank), _flat_mesh(ring)


def offscreen_context():
    """A headless OpenGL context on the first EGL device that opens.

    On GPU nodes the first devices are often cards this process may not use, and software rendering comes last.
    To stay off the GPUs altogether, point __EGL_VENDOR_LIBRARY_FILENAMES at Mesa's vendor file
    (usually /usr/share/glvnd/egl_vendor.d/50_mesa.json).
    """
    import moderngl
    errors = []
    for index in range(32):
        try:
            return moderngl.create_context(standalone=True, backend="egl", device_index=index)
        except Exception as error:
            errors.append(f"device {index}: {error}")
    raise RuntimeError("no usable EGL device (" + "; ".join(errors[:3]) + ")")


class Renderer:
    def __init__(self, scene, width=1920, height=1080, supersample=2, shadow_size=2048):
        import moderngl
        self.gl, self.scene = moderngl, scene
        self.size, self.ss = (width, height), supersample
        self.ctx = ctx = offscreen_context()
        self.info = f"{ctx.info['GL_RENDERER']} / {ctx.info['GL_VERSION']}"
        sample = scene.sample
        self.rows = -(-sample.count // TEX_W)

        # strands: position, (arc length, strand index), tangent
        owner = sample.strand_of_point()
        tangent = np.zeros_like(sample.points)
        tangent[1:-1] = sample.points[2:] - sample.points[:-2]
        first, last = sample.offsets[:-1], sample.offsets[1:] - 1
        tangent[first], tangent[last] = sample.points[first + 1] - sample.points[first], sample.points[last] - sample.points[last - 1]
        vertices = np.hstack((sample.points, sample.arc[:, None], owner[:, None], unit(tangent, [0, 0, -1.]))).astype("f4")
        segment = np.ones(len(vertices), dtype=bool)
        segment[last] = False
        start = np.flatnonzero(segment).astype("u4")
        self.segment_owner = owner[start]
        self.lines = np.column_stack((start, start + 1))
        self.hair_vbo = ctx.buffer(vertices.tobytes())
        self.hair_ibo = ctx.buffer(self.lines.tobytes())
        self.tail_ibo, self.tail_count = None, 0

        def program(vs, fs):
            return ctx.program(vertex_shader=vs.replace("%(W)d", str(TEX_W)), fragment_shader=fs)
        self.p_hair, self.p_tail = program(HAIR_VS, HAIR_FS), program(TAIL_VS, HAIR_FS)
        self.p_hair_depth, self.p_tail_depth = program(HAIR_VS, DEPTH_FS), program(TAIL_VS, DEPTH_FS)
        self.p_hair_opacity, self.p_tail_opacity = program(HAIR_VS, OPACITY_FS), program(TAIL_VS, OPACITY_FS)
        self.p_mesh, self.p_floor = program(MESH_VS, MESH_FS), program(MESH_VS, FLOOR_FS)
        self.p_mesh_depth = program(MESH_VS, "#version 330\nin vec3 v_pos; in vec3 v_normal;\nvoid main() {}\n")
        self.p_flat, self.p_glow, self.p_back = program(FLAT_VS, FLAT_FS), program(GLOW_VS, GLOW_FS), program(BACK_VS, BACK_FS)
        self.strand_programs = (self.p_hair, self.p_tail, self.p_hair_depth, self.p_tail_depth, self.p_hair_opacity, self.p_tail_opacity)

        def strand_vao(prog, ibo):
            return ctx.vertex_array(prog, [(self.hair_vbo, "3f 2f 3f", "in_pos", "in_sid", "in_tan")], index_buffer=ibo, skip_errors=True)
        self.strand_vao = strand_vao
        self.v_hair, self.v_hair_depth, self.v_hair_opacity = (strand_vao(p, self.hair_ibo) for p in (self.p_hair, self.p_hair_depth, self.p_hair_opacity))
        self.v_tail = self.v_tail_depth = self.v_tail_opacity = None

        def mesh_vao(data, *programs):
            vbo = ctx.buffer(np.ascontiguousarray(data, dtype="f4").tobytes())
            return [ctx.vertex_array(p, [(vbo, "3f 3f", "in_pos", "in_normal")], skip_errors=True) for p in programs]
        bust = np.hstack((scene.bust_v, _vertex_normals(scene.bust_v, scene.bust_f)))[scene.bust_f.reshape(-1)]
        self.v_bust, self.v_bust_depth = mesh_vao(bust, self.p_mesh, self.p_mesh_depth)
        angles = np.linspace(0, 2 * np.pi, 65)
        rim = np.column_stack((scene.center[0] + 1.1 * np.cos(angles), scene.center[1] + 1.1 * np.sin(angles), np.full(65, scene.floor_z)))
        middle = np.array([scene.center[0], scene.center[1], scene.floor_z])
        floor = _flat_mesh([[middle, rim[i], rim[i + 1]] for i in range(64)])
        self.v_floor, = mesh_vao(floor, self.p_floor)
        blade, ring = _scissor_half()
        self.v_blade, self.v_blade_depth = mesh_vao(blade, self.p_mesh, self.p_mesh_depth)
        self.v_ring, self.v_ring_depth = mesh_vao(ring, self.p_mesh, self.p_mesh_depth)
        self.flat_vbo = ctx.buffer(reserve=4096 * 12, dynamic=True)
        self.v_flat = ctx.vertex_array(self.p_flat, [(self.flat_vbo, "3f", "in_pos")])
        self.v_glow = ctx.vertex_array(self.p_glow, [(self.flat_vbo, "3f", "in_pos")])
        self.v_back = ctx.vertex_array(self.p_back, [(ctx.buffer(np.array([-1, -1, 3, -1, -1, 3], "f4").tobytes()), "2f", "in_xy")])

        # per-strand textures, rewritten when the step changes
        seed = np.random.default_rng(11).random(sample.count)
        self.tex = {name: ctx.texture((TEX_W, self.rows), 4, dtype="f4") for name in ("root", "dir", "keep", "cut0", "cut1")}
        for texture in self.tex.values():
            texture.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self._write("root", np.c_[sample.roots, seed])
        self.loaded = None

        # targets
        w, h = width * supersample, height * supersample
        self.color = ctx.texture((w, h), 4)
        self.fbo = ctx.framebuffer([self.color], ctx.depth_renderbuffer((w, h)))
        self.shadow_size = shadow_size
        self.first, self.mesh_depth = ctx.depth_texture((shadow_size,) * 2), ctx.depth_texture((shadow_size,) * 2)
        self.opacity = ctx.texture((shadow_size,) * 2, 4, dtype="f2")
        for texture in (self.first, self.mesh_depth):
            texture.compare_func = ""
            texture.repeat_x = texture.repeat_y = False
        self.first.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self.opacity.repeat_x = self.opacity.repeat_y = False
        self.fbo_first, self.fbo_mesh = ctx.framebuffer(depth_attachment=self.first), ctx.framebuffer(depth_attachment=self.mesh_depth)
        self.fbo_opacity = ctx.framebuffer([self.opacity])
        ctx.enable(moderngl.PROGRAM_POINT_SIZE)

    # ---- per-strand state ----------------------------------------------------------------------------------
    def _write(self, name, values):
        data = np.zeros((self.rows * TEX_W, 4), dtype="f4")
        data[:len(values), :values.shape[1]] = values
        self.tex[name].write(data.tobytes())

    def load_static(self, keep, key):
        """No step in progress: every strand simply ends at `keep`."""
        if self.loaded == key:
            return
        sample = self.scene.sample
        end = sample.point_at(keep)
        self._write("dir", np.c_[np.zeros((sample.count, 3)), np.full(sample.count, sc.NEVER)])
        self._write("keep", np.c_[keep, keep, np.zeros(sample.count), sample.length])
        self._write("cut0", end)
        self._write("cut1", end)
        self.v_tail = None
        self.loaded = key

    def load_step(self, step):
        if self.loaded == ("step", step.index):
            return
        sample = self.scene.sample
        self._write("dir", np.c_[step.direction, step.cut_time])
        self._write("keep", np.c_[step.keep_before, step.keep_after, step.selected + 2. * step.changed + 4. * step.lifted, sample.length])
        self._write("cut0", step.cut_before)
        self._write("cut1", step.cut_after)
        tails = self.lines[step.changed[self.segment_owner]]
        if self.tail_ibo is not None:
            self.tail_ibo.release()
        self.tail_ibo = self.ctx.buffer(tails.tobytes()) if len(tails) else None
        self.v_tail, self.v_tail_depth, self.v_tail_opacity = (
            (self.strand_vao(p, self.tail_ibo) for p in (self.p_tail, self.p_tail_depth, self.p_tail_opacity)) if len(tails) else (None,) * 3)
        self.loaded = ("step", step.index)

    # ---- drawing -------------------------------------------------------------------------------------------
    @staticmethod
    def _set(program, **values):
        for name, value in values.items():
            if name in program:
                if isinstance(value, np.ndarray) and value.ndim == 2:
                    program[name].write(value.T.astype("f4").tobytes())
                elif isinstance(value, np.ndarray):
                    program[name].value = tuple(float(v) for v in value)
                else:
                    program[name].value = value

    def _scissors(self, step, local):
        """Model matrices of the two halves while the scissors are in the picture, else None."""
        appear, leave = step.cut_begin - .45, step.cut_begin + step.sweep + .35
        if not appear < local < leave:
            return None
        u = step.sweep_fraction(local) * (len(step.path) - 1)
        i = min(int(u), len(step.path) - 2)
        w = u - i
        position = step.path[i] * (1 - w) + step.path[i + 1] * w
        axis = unit(step.path_axis[i] * (1 - w) + step.path_axis[i + 1] * w)
        travel = step.path[min(i + 2, len(step.path) - 1)] - step.path[max(i - 1, 0)]
        outward = unit(np.r_[position[:2] - self.scene.head[:2], 0.])
        # blades lie along the cut line, across the strands, and are tipped a little towards the viewer's side
        forward = unit(travel - axis * np.dot(travel, axis), np.cross(axis, outward))
        side = np.cross(axis, forward)
        presence = min(sc._ease((local - appear) / .45), sc._ease((leave - local) / .35))
        position = position - forward * .05 * SCISSORS + outward * (.012 + .22 * (1 - presence))
        cutting = step.cut_begin <= local <= step.cut_begin + step.sweep
        opening = np.radians(4 + (26 * (.5 + .5 * np.sin(2 * np.pi * 3.1 * local)) if cutting else 14))
        frame = np.eye(4)
        frame[:3, 0], frame[:3, 1], frame[:3, 2], frame[:3, 3] = forward * SCISSORS, side * SCISSORS, axis * SCISSORS, position
        halves = []
        for sign in (1., -1.):
            c, s = np.cos(sign * opening / 2), np.sin(sign * opening / 2)
            turn = np.eye(4)
            turn[:2, :2] = [[c, -s], [s, c]]
            flip = np.diag([1., sign, 1., 1.])
            lift = np.eye(4)
            lift[2, 3] = sign * .0012
            halves.append(frame @ lift @ turn @ flip)
        return halves

    def _draw_flat(self, points, mode, mvp, color, width=1.):
        data = np.ascontiguousarray(points, dtype="f4")
        self.flat_vbo.write(data.tobytes())
        self._set(self.p_flat, u_mvp=mvp, u_color=tuple(color))
        self.ctx.line_width = width
        self.v_flat.render(mode, vertices=len(data))

    def _draw_guide(self, step, local, mvp):
        gl, guide = self.gl, step.guide
        strength = min(sc._ease((local - sc.FOCUS * .45) / .6), sc._ease((step.cut_begin + step.sweep + .7 - local) / .6))
        if guide is None or strength <= 0:
            return
        colour = lambda alpha: (*GUIDE_COLOR, alpha * strength)
        if guide["type"] == "fan":
            rim = guide["rim"]
            self._draw_flat(np.vstack((guide["apex"], rim, rim[:1] if guide["closed"] else rim[-1:])), gl.TRIANGLE_FAN, mvp, colour(.085))
            self._draw_flat(rim, gl.LINE_LOOP if guide["closed"] else gl.LINE_STRIP, mvp, colour(.95), 2. * self.ss)
        elif guide["type"] == "patch":
            corners = guide["corners"]
            self._draw_flat(corners[[0, 1, 2, 0, 2, 3]], gl.TRIANGLES, mvp, colour(.13))
            self._draw_flat(corners, gl.LINE_LOOP, mvp, colour(.95), 2. * self.ss)
        else:
            self.flat_vbo.write(np.asarray(guide["at"], "f4").tobytes())
            self._set(self.p_glow, u_mvp=mvp, u_color=colour(.95), u_size=34. * self.ss)
            self.v_glow.render(gl.POINTS, vertices=1)

    def render(self, t, *, keep=None, key=None):
        """One frame as an (H, W, 3) uint8 image. `keep` forces a still state (used for the before/after wipe)."""
        gl, ctx, scene = self.gl, self.ctx, self.scene
        kind, step, local = sc.moment(scene, t)
        if keep is not None:
            step, local = None, 0.
            self.load_static(keep, key)
        elif step is None:
            if kind == "intro" or not scene.steps:
                self.load_static(scene.sample.length, "original")
            else:
                self.load_static(scene.steps[-1].keep_after, "final")
        else:
            self.load_step(step)
        tails = step is not None and self.v_tail is not None and step.cut_begin <= local <= step.cut_begin + step.sweep + sc.FALL + .1
        scissors = self._scissors(step, local) if step is not None else None

        # camera and lights; the key light travels with the camera so every side of the head is lit the same way
        azimuth, elevation, target, framed = sc.camera(scene, t)
        a, e = np.radians(azimuth), np.radians(elevation)
        fov = 25.
        reach = framed / np.sin(np.radians(fov / 2)) * 1.2
        outward = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
        eye = target + reach * outward
        view = look_at(eye, target)
        mvp = perspective(fov, self.size[0] / self.size[1], reach * .1, reach * 4, shift_x=.17) @ view
        right, up = view[0, :3], view[1, :3]
        key_dir = unit(outward * .62 - right * .55 + up * .62)
        fill_dir = unit(outward * .5 + right * .8 + up * .1)
        rim_dir = unit(-outward * .8 + up * .55 + right * .2)
        half = scene.radius * 2.3
        light = orthographic(half, .5, 2.5 + half) @ look_at(scene.center + key_dir * (1.5 + half * .5), scene.center, up=up)
        span = 2. + half
        common = dict(u_time=float(local), u_pose=(sc.LIFT_START, sc.LIFT_DONE, sc.RELEASE_START, sc.RELEASE_DONE), u_fall=sc.FALL,
                      u_head=scene.head, u_floor=float(scene.floor_z), u_eye=eye, u_key=key_dir, u_fill=fill_dir, u_rim=rim_dir,
                      u_light=light, u_range=span, u_layers=LAYERS, u_density=1., u_texel=1. / self.shadow_size,
                      u_alpha=.05 * (self.shadow_size / 2048) * 173000 / max(scene.sample.count, 1),
                      s_root=0, s_dir=1, s_keep=2, s_cut0=3, s_cut1=4, s_first=5, s_opacity=6, s_mesh=7)
        for unit_index, name in enumerate(("root", "dir", "keep", "cut0", "cut1")):
            self.tex[name].use(unit_index)
        self.first.use(5); self.opacity.use(6); self.mesh_depth.use(7)
        for program in (*self.strand_programs, self.p_mesh, self.p_floor):
            self._set(program, **common)
        identity = np.eye(4)

        # 1. first hair surface seen from the key light
        ctx.enable(gl.DEPTH_TEST)
        ctx.disable(gl.BLEND)
        ctx.line_width = 1.
        self.fbo_first.use()
        self.fbo_first.clear(depth=1.)
        self._set(self.p_hair_depth, u_mvp=light)
        self.v_hair_depth.render(gl.LINES)
        if tails:
            self._set(self.p_tail_depth, u_mvp=light)
            self.v_tail_depth.render(gl.LINES)
        # 2. bust and scissors seen from the key light
        self.fbo_mesh.use()
        self.fbo_mesh.clear(depth=1.)
        self._set(self.p_mesh_depth, u_mvp=light, u_model=identity)
        self.v_bust_depth.render(gl.TRIANGLES)
        for model in scissors or ():
            self._set(self.p_mesh_depth, u_model=model)
            self.v_blade_depth.render(gl.TRIANGLES)
            self.v_ring_depth.render(gl.TRIANGLES)
        # 3. how much hair lies within each layer behind that first surface
        self.fbo_opacity.use()
        self.fbo_opacity.clear(0., 0., 0., 0.)
        ctx.disable(gl.DEPTH_TEST)
        ctx.enable(gl.BLEND)
        ctx.blend_func = gl.ONE, gl.ONE
        self._set(self.p_hair_opacity, u_mvp=light)
        self.v_hair_opacity.render(gl.LINES)
        if tails:
            self._set(self.p_tail_opacity, u_mvp=light)
            self.v_tail_opacity.render(gl.LINES)

        # 4. the picture
        self.fbo.use()
        self.fbo.clear(0., 0., 0., 1., depth=1.)
        ctx.disable(gl.BLEND)
        ctx.disable(gl.DEPTH_TEST)
        self.v_back.render(gl.TRIANGLES)
        ctx.enable(gl.DEPTH_TEST)
        ctx.enable(gl.BLEND)
        ctx.blend_func = gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA
        self._set(self.p_floor, u_mvp=mvp, u_model=identity)
        self.v_floor.render(gl.TRIANGLES)
        ctx.disable(gl.BLEND)
        self._set(self.p_mesh, u_mvp=mvp, u_model=identity, u_color=(.27, .265, .26), u_metal=0.)
        self.v_bust.render(gl.TRIANGLES)
        for model in scissors or ():
            self._set(self.p_mesh, u_model=model, u_color=(.36, .38, .41), u_metal=1.)
            self.v_blade.render(gl.TRIANGLES)
            self._set(self.p_mesh, u_color=(.07, .07, .08), u_metal=.35)
            self.v_ring.render(gl.TRIANGLES)
        if step is None:
            tint, dim = 0., 1.
        else:
            enter, leave = sc._ease(local / (sc.FOCUS * .7)), sc._ease((step.duration - local) / .9)
            flash = 0. if step.selected.mean() > .9 else 1.           # nothing to point out when the section is the whole head
            tint = flash * min(enter, leave) * (.35 + .65 * (1 - sc._ease((local - sc.FOCUS) / .8)))
            dim = 1. - .4 * min(enter, leave)
        for program in (self.p_hair, self.p_tail):
            self._set(program, u_mvp=mvp, u_base=HAIR_COLOR, u_tint=TINT_COLOR, u_tint_gain=float(tint), u_dim=float(dim))
        self.v_hair.render(gl.LINES)
        if tails:
            self.v_tail.render(gl.LINES)
        if step is not None:
            ctx.enable(gl.BLEND)
            self.fbo.depth_mask = False
            self._draw_guide(step, local, mvp)
            self.fbo.depth_mask = True
            ctx.disable(gl.BLEND)

        from PIL import Image
        full = Image.frombuffer("RGB", (self.size[0] * self.ss, self.size[1] * self.ss), self.fbo.read(components=3, alignment=1), "raw", "RGB", 0, -1)
        return np.asarray(full.reduce(self.ss) if self.ss > 1 else full)          # box filter over each supersampled block
