"""Rasterised hair, hands and tools for the film.

Strands are drawn as one-pixel lines into a supersampled target, shaded with
a Kajiya-Kay style model (diffuse and two highlights that follow the strand
direction) and shadowed by a deep opacity map, which counts how much hair
lies between a point and the key light. Every strand's motion is computed in
the vertex shader from per-strand textures written once per step: the comb
front travelling out along the strand, the hold, the cut, the release, the
clip that keeps waiting subsections out of the way. A frame uploads no hair
geometry; the comb, the hand and the scissors are small meshes placed per
frame.
"""
from __future__ import annotations

import numpy as np

from ..geometry import unit
from . import perm as perm_film
from . import scene as sc

TEX_W = 1024
LAYERS = (.004, .014, .04, .11)        # deep-opacity layer depths behind the first lit hair, metres
HAIR_COLOR = (.088, .044, .022)
TINT_COLOR = (.36, .165, .045)
GUIDE_COLOR = (.42, .92, .80)
SKIN = (.33, .25, .21)
SCISSORS = 1.2                         # drawn a little larger than life so they read at film size
MOVING, HELD, CLIPPED, PERM, PERMED = 4, 8, 16, 32, 64   # strand flags (1: in the step's section, 2: cut in this step)
UNWIND = .7

STRAND = """
uniform sampler2D s_root, s_a, s_b, s_c, s_d, s_e, s_curve, s_zone, s_p, s_q, s_w, s_post;
uniform float u_time;
uniform vec2 u_clip;
uniform vec3 u_head_c, u_head_r;
in vec3 in_pos; in vec2 in_sid; in vec3 in_tan;
struct Strand {
    int id; vec3 root; float seed; vec3 dir; float t_lift; float kb; float ka; int flags; float len;
    float t_cut; float t_rel; float comb; float cmax; vec3 squeeze; float sf; vec3 bun; float t_drop;
};
Strand fetch_strand() {
    Strand S;
    S.id = int(in_sid.y + .5);
    ivec2 uv = ivec2(S.id % %(W)d, S.id / %(W)d);
    vec4 r = texelFetch(s_root, uv, 0), a = texelFetch(s_a, uv, 0), b = texelFetch(s_b, uv, 0), c = texelFetch(s_c, uv, 0);
    S.root = r.xyz; S.seed = r.w; S.dir = a.xyz; S.t_lift = a.w;
    S.kb = b.x; S.ka = b.y; S.flags = int(b.z + .5); S.len = b.w;
    S.t_cut = c.x; S.t_rel = c.y; S.comb = max(c.z, 1e-3); S.cmax = c.w;
    S.squeeze = vec3(0.); S.sf = 0.; S.bun = vec3(0.); S.t_drop = 1e6;
    if ((S.flags & 4) != 0) {
        vec4 d = texelFetch(s_d, uv, 0), e = texelFetch(s_e, uv, 0);
        S.squeeze = d.xyz; S.sf = d.w; S.bun = e.xyz; S.t_drop = e.w;
    }
    return S;
}
vec3 curve_at(int id, float s, float len) {           // the strand's natural shape at arc length s
    float x = clamp(s / max(len, 1e-5), 0., 1.) * 63.;
    int k = min(int(x), 62);
    ivec2 a = ivec2((id % 16) * 64 + k, id / 16);
    return mix(texelFetch(s_curve, a, 0).xyz, texelFetch(s_curve, a + ivec2(1, 0), 0).xyz, x - float(k));
}
vec3 post_at(int id, float s, float len) {            // the settled curl after the perm, over the kept length
    float x = clamp(s / max(len, 1e-5), 0., 1.) * 63.;
    int k = min(int(x), 62);
    ivec2 a = ivec2((id % 16) * 64 + k, id / 16);
    return mix(texelFetch(s_post, a, 0).xyz, texelFetch(s_post, a + ivec2(1, 0), 0).xyz, x - float(k));
}
float ease(float x) { x = clamp(x, 0., 1.); return x * x * (3. - 2. * x); }
float settle(float x) { x = clamp(x, 0., 1.); float y = x - 1.; return 1. + 2. * y * y * y + y * y; }   // overshoots a little
vec3 push_out(vec3 p, float margin) {                 // keep moving hair outside the skull
    vec3 q = (p - u_head_c) / u_head_r;
    float r = length(q), limit = 1. + margin;
    if (r < limit && p.z > u_head_c.z - .55 * u_head_r.z) p = u_head_c + q * (limit / max(r, 1e-4)) * u_head_r;
    return p;
}
vec3 held_at(Strand S, vec3 t0, float s) {            // combed out along dir, leaving the scalp along its natural tangent
    const float b = .016;
    return S.root + S.dir * s + (t0 - S.dir) * b * (1. - exp(-s / b));
}
vec3 bun_at(Strand S, float s) {                      // clipped up: along the scalp to the clip, then wound round it
    vec3 w = normalize(S.bun - u_head_c);
    float d = length(S.bun - S.root) * 1.25 + .01;
    if (s <= d) {
        float f = s / d;
        return push_out(mix(S.root, S.bun, f), .02 + .05 * sin(3.14159 * f));
    }
    vec3 u = normalize(cross(w, vec3(.31, .52, .79))), v = cross(w, u);
    float t = s - d, angle = t / .012 + S.seed * 6.2832, radius = .009 + .007 * fract(S.seed * 17.3);
    return S.bun + (cos(angle) * u + sin(angle) * v) * radius + w * min(t * .06, .02);
}
vec3 pose(Strand S, float s, vec3 nat, float u) {
    if ((S.flags & 4) == 0) return nat;
    bool held = (S.flags & 8) != 0;
    float x = (u - S.t_lift) / S.comb;
    float c = x <= 0. ? 0. : S.cmax * ease(x);       // how far along the strand the comb has come
    vec3 lifted = nat;
    if (c > 0.) {
        if (held) {
            vec3 t0 = normalize(curve_at(S.id, S.len / 63., S.len) - curve_at(S.id, 0., S.len) + vec3(1e-7));
            lifted = s <= c ? held_at(S, t0, s) : held_at(S, t0, c) + nat - curve_at(S.id, c, S.len);
        } else {
            lifted = nat + S.squeeze * smoothstep(S.sf - .07, S.sf - .005, min(s, c));
        }
    }
    float r = (u - S.t_rel - .6 * s) / .5;
    float back = r <= 0. ? 0. : settle(r);
    vec3 p = mix(lifted, nat, back);
    if (held && c > 0.) p = mix(p, push_out(p, .015), clamp(1. - back, 0., 1.));
    float tau = r * .5 - .5;
    if (tau > 0.) {                                     // a small swing as the strand settles
        vec3 across = normalize(cross(vec3(0., 0., 1.), S.root - u_head_c) + vec3(1e-5));
        p += across * (held ? .007 : .003) * (s / max(S.len, .05)) * exp(-3.5 * tau) * sin(9. * tau + S.seed * 6.2832);
    }
    if ((S.flags & 16) != 0) {
        float into = ease((u - u_clip.x - .3 * S.seed) / (u_clip.y - u_clip.x));
        float out_ = (u - S.t_drop - .5 * s) / .5;
        float k = into * (1. - (out_ <= 0. ? 0. : settle(out_)));
        if (abs(k) > 1e-4) p = push_out(mix(p, bun_at(S, s), k), .012 * clamp(abs(k) * 3., 0., 1.));
    }
    return p;
}
vec3 perm_pose(Strand S, float s, vec3 nat) {         // combed out, wound on its rod, then dropped into its curl
    ivec2 uv = ivec2(S.id % %(W)d, S.id / %(W)d);
    vec4 P = texelFetch(s_p, uv, 0), Q = texelFetch(s_q, uv, 0), W = texelFetch(s_w, uv, 0);
    vec3 side = P.xyz, axis = Q.xyz;
    float rho = max(P.w, 1e-3);
    vec3 p = pose(S, s, nat, u_time);
    float w = ease((u_time - Q.w) / max(W.z, 1e-3));
    if (w > 0.) {
        float d = mix(W.x, W.y, w);                   // the rod rolls from the ends down to the protected root length
        if (s > d) {
            float phi = (s - d) / rho;
            float lay = 1. + .16 * floor(phi / 6.2832);  // later turns lie on the earlier ones
            vec3 centre = S.root + S.dir * d + side * rho;
            p = centre + rho * lay * (-side * cos(phi) + S.dir * sin(phi)) + axis * (S.seed - .5) * .004;
        }
    }
    float k = (u_time - W.w - .25 * s / max(S.ka, .01)) / %(UNWIND)s;
    if (k > 0.) p = mix(p, post_at(S.id, s, S.ka), settle(k));
    return p;
}
""".replace("%(W)d", str(TEX_W)).replace("%(UNWIND)s", repr(UNWIND))

HAIR_VS = "#version 330\n" + STRAND + """
uniform mat4 u_mvp;
out vec3 v_pos; out vec3 v_tan; out vec4 v_info; out vec4 v_zone; out float v_active;
void main() {
    Strand S = fetch_strand();
    float s = in_sid.x;
    v_active = (S.flags & 4) != 0 ? smoothstep(S.t_lift - .45, S.t_lift, u_time) * (1. - smoothstep(S.t_rel + .2, S.t_rel + .8, u_time)) : 0.;
    bool cut = (S.flags & 2) != 0 && u_time >= S.t_cut;
    bool permed = (S.flags & 64) != 0, perming = (S.flags & 32) != 0;
    float keep = cut ? S.ka : S.kb;
    float at = min(s, keep);
    float post_len = permed ? texelFetch(s_p, ivec2(S.id % %(W)d, S.id / %(W)d), 0).w : 1.;
    vec3 nat = permed ? post_at(S.id, at, post_len) : s > keep ? curve_at(S.id, keep, S.len) : in_pos;
    vec3 p = perming ? perm_pose(S, at, nat) : pose(S, at, nat, u_time);
    vec3 T = in_tan;
    if ((S.flags & (4 | 64)) != 0) {
        float before = max(at - .004, 0.);
        vec3 nb = permed ? post_at(S.id, before, post_len) : curve_at(S.id, before, S.len);
        vec3 d = p - (perming ? perm_pose(S, before, nb) : pose(S, before, nb, u_time));
        if (dot(d, d) > 1e-12) T = normalize(d);
    }
    v_pos = p; v_tan = T;
    v_info = vec4(S.seed, (S.flags & 1) != 0 ? 1. : 0., s / max(S.len, 1e-4), 1.);
    if ((S.flags & 2) != 0 && !cut && s > S.ka) v_active = 2.;          // what this step will cut off, marked
    v_zone = texelFetch(s_zone, ivec2(S.id % %(W)d, S.id / %(W)d), 0);
    gl_Position = u_mvp * vec4(p, 1.);
}
""".replace("%(W)d", str(TEX_W))

TAIL_VS = "#version 330\n" + STRAND + """
uniform mat4 u_mvp; uniform float u_fall, u_floor;
out vec3 v_pos; out vec3 v_tan; out vec4 v_info; out vec4 v_zone; out float v_active;
vec3 rotate(vec3 v, vec3 k, float a) { return v * cos(a) + cross(k, v) * sin(a) + k * dot(k, v) * (1. - cos(a)); }
void main() {
    Strand S = fetch_strand();
    float tau = u_time - S.t_cut;
    v_zone = vec4(0.); v_active = 1.;
    if ((S.flags & 2) == 0 || tau < 0. || tau > u_fall) {
        gl_Position = vec4(2., 2., 2., 1.); v_info = vec4(0.); v_pos = vec3(0.); v_tan = vec3(0., 0., 1.); return;
    }
    float s = clamp(in_sid.x, S.ka, S.kb);
    bool permed = (S.flags & 64) != 0;
    float post_len = permed ? texelFetch(s_p, ivec2(S.id % %(W)d, S.id / %(W)d), 0).w : 1.;
    vec3 nat = permed ? post_at(S.id, s, post_len) : (in_sid.x >= S.ka && in_sid.x <= S.kb) ? in_pos : curve_at(S.id, s, S.len);
    vec3 p = pose(S, s, nat, S.t_cut);                 // the cut piece as it was when the scissors closed
    float mid = .5 * (S.ka + S.kb);
    vec3 m = pose(S, mid, permed ? post_at(S.id, mid, post_len) : curve_at(S.id, mid, S.len), S.t_cut);
    float land = sqrt(max(m.z - u_floor, 0.) / 1.4);
    float t = min(tau, land);
    vec3 axis = normalize(vec3(sin(S.seed * 91.7), cos(S.seed * 53.3), sin(S.seed * 27.1) + .2));
    float spin = (1.5 + 4. * fract(S.seed * 13.7)) * (fract(S.seed * 7.1) > .5 ? 1. : -1.);
    vec3 r = rotate(p - m, axis, spin * t);
    vec3 away = (S.flags & 8) != 0 ? S.dir : normalize(vec3(m.xy - u_head_c.xy, 0.) + vec3(1e-5, 0., 0.));
    vec3 c = m + away * .07 * t;
    c.z -= 1.4 * t * t;                                 // slowed gravity so the fall reads
    p = c + r;
    if (tau > land) p.z = u_floor + .002 + .004 * S.seed + (p.z - c.z) * .12;
    p.z = max(p.z, u_floor + .0015);
    v_pos = p; v_tan = normalize(r + vec3(1e-6));
    v_info = vec4(S.seed, 1., s / max(S.len, 1e-4), 1. - smoothstep(.6 * u_fall, u_fall, tau));
    gl_Position = u_mvp * vec4(p, 1.);
}
""".replace("%(W)d", str(TEX_W))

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
float mesh_light(vec3 p) {              // soft shadow of the bust, the hand and the tools
    vec3 c = (u_light * vec4(p, 1.)).xyz * .5 + .5;
    float lit = 0.;
    for (int i = 0; i < 4; i++) lit += c.z - .0035 <= texture(s_mesh, c.xy + TAPS[i] * u_texel * 1.5).r ? 1. : 0.;
    return mix(.42, 1., lit * .25);
}
vec3 encode(vec3 c) { return pow(c / (1. + .30 * c), vec3(1. / 2.2)); }
"""

HAIR_FS = "#version 330\n" + LIGHTING + """
uniform vec3 u_base, u_tint; uniform float u_tint_gain, u_dim, u_zone_gain, u_wet, u_excess;
in vec3 v_pos; in vec3 v_tan; in vec4 v_info; in vec4 v_zone; in float v_active;
out vec4 f_color;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
    if (v_info.w < 1. && hash(gl_FragCoord.xy + v_info.x) > v_info.w) discard;       // falling tails fade by dithering
    vec3 T = normalize(v_tan), V = normalize(u_eye - v_pos), N = normalize(v_pos - u_head);
    vec3 base = u_base * (.72 + .62 * v_info.x) * mix(.85, 1.25, clamp(v_info.z, 0., 1.));
    base = v_info.y > .5 ? mix(base, u_tint * (.6 + .5 * v_info.x), .8 * u_tint_gain) : base * u_dim;
    base = mix(base, v_zone.rgb * (.55 + .45 * v_info.x), u_zone_gain * v_zone.w);
    float excess = step(1.5, v_active) * step(.001, u_excess);
    base *= 1. + .55 * min(v_active, 1.) * (1. - excess);   // the subsection in hand reads a little lighter
    base = mix(base, vec3(.62, .07, .05), .85 * u_excess * excess);      // hair this trim removes
    base *= 1. - .42 * u_wet * v_info.y;            // lotion on: wet hair reads darker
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

PHOTO_VS = """#version 330
uniform mat4 u_mvp;
in vec3 in_pos; in vec3 in_normal; in vec2 in_uv;
out vec3 v_pos; out vec3 v_normal; out vec2 v_uv;
void main() { v_pos = in_pos; v_normal = in_normal; v_uv = in_uv; gl_Position = u_mvp * vec4(in_pos, 1.); }
"""

MESH_FS = "#version 330\n" + LIGHTING + """
uniform vec3 u_color; uniform float u_metal, u_skin;
in vec3 v_pos; in vec3 v_normal;
out vec4 f_color;
void main() {
    vec3 N = normalize(v_normal), V = normalize(u_eye - v_pos);
    if (dot(N, V) < 0.) N = -N;
    float shade = hair_light(v_pos) * mesh_light(v_pos + N * .006);
    float spec = pow(max(dot(N, normalize(u_key + V)), 0.), mix(28., 90., u_metal));
    float sky = .5 + .5 * N.z, fres = pow(1. - max(dot(N, V), 0.), 3.);
    float wrap = mix(max(dot(N, u_key), 0.), clamp((dot(N, u_key) + .35) / 1.35, 0., 1.), u_skin);   // skin scatters light round the edge
    vec3 c = u_color * (mix(.30, .16, u_metal) * mix(.55, 1., sky) + mix(1.9, .9, u_metal) * shade * wrap + .30 * max(dot(N, u_fill), 0.))
           + shade * spec * mix(.05, .9, u_metal) + mix(.03, .30, u_metal) * fres * mix(.25, 1., sky) + u_metal * .22 * sky * u_color
           + u_skin * vec3(.10, .03, .02) * fres;
    f_color = vec4(encode(c), 1.);
}
"""

PHOTO_FS = "#version 330\n" + LIGHTING + """
uniform sampler2D s_photo;
in vec3 v_pos; in vec3 v_normal; in vec2 v_uv;
out vec4 f_color;
void main() {               // the photo already carries its own lighting: add only gentle shape and the hair's shadow
    vec3 N = normalize(v_normal), V = normalize(u_eye - v_pos);
    if (dot(N, V) < 0.) N = -N;
    vec3 albedo = pow(texture(s_photo, v_uv).rgb, vec3(2.2));
    float shade = hair_light(v_pos) * mesh_light(v_pos + N * .006);
    float wrap = clamp((dot(N, u_key) + .4) / 1.4, 0., 1.);
    vec3 c = albedo * (.42 + .5 * shade * wrap + .12 * max(dot(N, u_fill), 0.)) + vec3(.05, .02, .015) * pow(1. - max(dot(N, V), 0.), 3.) * shade;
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
    side = unit(np.cross(forward, up), [1., 0, 0])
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


# ---- meshes --------------------------------------------------------------------------------------------------

def _vertex_normals(vertices, faces):
    normals = np.zeros_like(vertices)
    face = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]])
    for k in range(3):
        np.add.at(normals, faces[:, k], face)
    return unit(normals, [0, 0, 1.])


def _smooth(vertices, faces):
    """Triangle soup with averaged vertex normals, as rows of position and normal."""
    return np.hstack((vertices, _vertex_normals(vertices, faces)))[faces.reshape(-1)].astype("f4")


def _flat_mesh(triangles):
    """Vertex and normal arrays for faceted triangles (each row of `triangles` is three points)."""
    triangles = np.asarray(triangles, float)
    normal = unit(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), [0, 0, 1.])
    return np.hstack((triangles.reshape(-1, 3), np.repeat(normal, 3, axis=0))).astype("f4")


def _lathe(profile, around=16):
    """Surface of revolution about +X from (x, radius) rows; the ends close at radius 0."""
    profile = np.asarray(profile, float)
    angle = np.linspace(0, 2 * np.pi, around, endpoint=False)
    vertices = np.array([[x, r * np.cos(a), r * np.sin(a)] for x, r in profile for a in angle])
    faces = []
    for i in range(len(profile) - 1):
        for j in range(around):
            a, b = i * around + j, i * around + (j + 1) % around
            faces += [[a, a + around, b], [b, a + around, b + around]]
    return vertices, np.array(faces)


def _place(vertices, start, end):
    """Rotate +X onto the segment start-end and move it there."""
    axis = unit(np.asarray(end, float) - start)
    other = np.array([0, 0, 1.]) if abs(axis[2]) < .9 else np.array([0, 1., 0])
    side = unit(np.cross(other, axis))
    up = np.cross(axis, side)
    return vertices @ np.vstack((axis, side, up)) + start


def _capsule(start, end, r0, r1, around=14, cap=5):
    length = np.linalg.norm(np.asarray(end, float) - start)
    theta = np.linspace(0, np.pi / 2, cap)
    profile = [(-r0 * np.cos(t), r0 * np.sin(t)) for t in theta] + [(length + r1 * np.sin(t), r1 * np.cos(t)) for t in theta]
    vertices, faces = _lathe(profile, around)
    return _place(vertices, np.asarray(start, float), end), faces


def _ellipsoid(center, radii, around=20, rings=12):
    theta = np.linspace(0, np.pi, rings)
    vertices, faces = _lathe([(-np.cos(t), np.sin(t)) for t in theta], around)
    return vertices * radii + center, faces


def _merge(parts):
    vertices, faces, offset = [], [], 0
    for v, f in parts:
        vertices.append(v)
        faces.append(f + offset)
        offset += len(v)
    return np.vstack(vertices), np.vstack(faces)


def rod_mesh():
    """A perm rod along +X, unit length and unit radius: slightly waisted, with a rim at each end."""
    profile = [(-.5, 0.), (-.5, 1.18), (-.47, 1.18), (-.45, 1.), (0., .9), (.45, 1.), (.47, 1.18), (.5, 1.18), (.5, 0.)]
    return _smooth(*_lathe(profile, 18))


def hand_mesh():
    """A relaxed hand holding a subsection between index and middle finger.

    Local frame: fingers along +X from the knuckles at the origin, the hair passes between index (+Y) and
    middle finger (-Y) in the plane Y = 0, the palm faces +Z (the tips side), where ring and little finger curl.
    """
    r, gap = .0085, .0016
    y = lambda k: -(r + gap) - 2 * r * k - .0012 * k
    parts = [
        _capsule([0, r + gap, 0], [.040, r + gap, 0], r, r * .95), _capsule([.040, r + gap, 0], [.071, r + gap, 0], r * .95, r * .84),
        _capsule([0, y(0), 0], [.044, y(0), 0], r, r * .95), _capsule([.044, y(0), 0], [.078, y(0), 0], r * .95, r * .84),
        _capsule([0, y(1), .002], [.034, y(1), .012], r * .95, r * .9), _capsule([.034, y(1), .012], [.042, y(1), .038], r * .9, r * .8),
        _capsule([-.006, y(2), .004], [.022, y(2), .015], r * .82, r * .78), _capsule([.022, y(2), .015], [.026, y(2), .034], r * .78, r * .7),
        _capsule([-.066, .024, .006], [-.034, .040, .013], .0105, .0095), _capsule([-.034, .040, .013], [-.008, .041, .017], .0095, .0085),
        _ellipsoid(np.array([-.042, -.017, .004]), np.array([.048, .045, .016])),
        _capsule([-.078, -.017, .003], [-.118, -.019, .001], .022, .021, around=18),            # wrist
    ]
    return _smooth(*_merge(parts))


def _box(center, half):
    c, h = np.asarray(center, float), np.asarray(half, float)
    corners = c + h * np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)])
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return [[corners[a], corners[b], corners[d]] for a, b, d, _ in quads] + [[corners[a], corners[d], corners[e]] for a, _, d, e in
                                                                               [(q[0], q[1], q[2], q[3]) for q in quads]]


def comb_mesh():
    """A cutting comb. Local frame: spine along X, teeth along Y crossing the plane Y = 0, thickness along Z."""
    triangles = _box([0, -.017, 0], [.072, .006, .0022])
    for x in np.linspace(-.066, .066, 30):
        triangles += _box([x, -.001, 0], [.0009, .012, .0014])
    return _flat_mesh(triangles)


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


def frame(x, y, z, origin, scale=1.):
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = np.asarray(x) * scale, np.asarray(y) * scale, np.asarray(z) * scale, origin
    return m


def offscreen_context():
    """A headless OpenGL context: on Linux the first EGL device that opens, elsewhere (or if none does) the platform's
    own standalone context (CGL on macOS, WGL on Windows).

    On GPU nodes the first devices are often cards this process may not use, and software rendering comes last.
    To stay off the GPUs altogether, point __EGL_VENDOR_LIBRARY_FILENAMES at Mesa's vendor file
    (usually /usr/share/glvnd/egl_vendor.d/50_mesa.json).
    """
    import sys
    import moderngl
    errors = []
    for index in range(32 if sys.platform.startswith("linux") else 0):
        try:
            return moderngl.create_context(standalone=True, backend="egl", device_index=index)
        except Exception as error:
            errors.append(f"EGL device {index}: {error}")
    try:
        return moderngl.create_context(standalone=True, require=330)
    except Exception as error:
        errors.append(f"default context: {error}")
    raise RuntimeError("no usable OpenGL context (" + "; ".join(errors[:3] + errors[-1:]) + ")")


# ---- props over a pass ---------------------------------------------------------------------------------------

def _nominal(p, u):
    return (u - p.at(0.)) / p.scale


def props(p, u, kind, eye=None):
    """Model matrices of comb, hand and scissors halves for a pass at step-local time u (absent ones are None).

    The hand reaches in from whichever end of the finger line is farther from the camera, so it does not cover the hair.
    """
    tau = _nominal(p, u)
    out = {"comb": None, "hand": None, "scissors": None}
    A, N, D, F, hw = p.axis, p.normal, p.hair, p.finger, p.half_width
    if eye is not None and np.dot(-A, np.asarray(eye) - F) > 0:
        A, N = -A, -N
    if kind != "point":
        if sc.COMB[0] - .12 < tau < sc.FINGERS[1] + .25:
            enter, leave = sc._ease((tau - sc.COMB[0] + .12) / .2), sc._ease((tau - sc.FINGERS[1]) / .25)
            progress = sc._ease((tau - sc.COMB[0]) / (sc.COMB[1] - sc.COMB[0])) * (len(p.comb_path) - 1)
            i = min(int(progress), len(p.comb_path) - 2)
            at = p.comb_path[i] * (1 - (progress - i)) + p.comb_path[i + 1] * (progress - i)
            at = at + N * (.06 * (1 - enter) + .09 * leave)
            out["comb"] = frame(A, N, D, at)
        if sc.FINGERS[0] < tau < sc.RELEASE + .4:
            enter, leave = sc._ease((tau - sc.FINGERS[0]) / (sc.FINGERS[1] - sc.FINGERS[0])), sc._ease((tau - sc.RELEASE) / .4)
            scale = float(np.clip((2 * hw + .024) / .075, .8, 1.05))
            knuckles = F - A * (hw + .014) - A * (.11 * (1 - enter) + .14 * leave) + D * (.025 * (1 - enter) + .03 * leave)
            out["hand"] = frame(A, N, D, knuckles, scale)
    if sc.CUT[0] - .3 < tau < sc.CUT[1] + .25:
        enter, leave = sc._ease((tau - sc.CUT[0] + .3) / .3), sc._ease((tau - sc.CUT[1]) / .25)
        travel = sc._ease((tau - sc.CUT[0]) / (sc.CUT[1] - sc.CUT[0]))
        cutting = sc.CUT[0] <= tau <= sc.CUT[1]
        opening = np.radians(5 + (24 * (.5 + .5 * np.sin(2 * np.pi * 3.2 * tau)) if cutting else 16))
        if kind == "point":                          # tips pointing up into the ends
            forward, side, axis = -D, N, A
            pivot = F + D * (.075 * SCISSORS) + A * (-hw + 2 * hw * travel)
        else:
            forward, side, axis = A, N, D
            pivot = F + D * (p.cut_offset + .003) + A * (-hw - .055 * SCISSORS + 2 * hw * travel)
        pivot = pivot + D * (.08 * (1 - enter) + .1 * leave)
        base = frame(forward, side, axis, pivot, SCISSORS)
        halves = []
        for sign in (1., -1.):
            c, s = np.cos(sign * opening / 2), np.sin(sign * opening / 2)
            turn = np.eye(4)
            turn[:2, :2] = [[c, -s], [s, c]]
            lift = np.eye(4)
            lift[2, 3] = sign * .0012
            halves.append(base @ lift @ turn @ np.diag([1., sign, 1., 1.]))
        out["scissors"] = halves
    return out


# ---- per-strand state: the textures the strand shaders read (shared with the browser player's track) ---------

def post_length(scene):
    """The length each settled curl is sampled over."""
    length = getattr(scene, "post_length", None)
    return scene.final_keep if length is None else length


def static_state(scene, keep, permed=False):
    """No step in progress: every strand simply ends at `keep`, in its settled curl if `permed`. Rows of four floats
    per strand, by texture name."""
    n = scene.sample.count
    never = np.full(n, sc.NEVER)
    flags = np.zeros(n)
    out = {}
    if permed and getattr(scene, "permed", None) is not None:
        flags = scene.permed * float(PERMED)
        out["p"] = np.c_[np.zeros((n, 3)), post_length(scene)]
    out["a"] = np.c_[np.zeros((n, 3)), never]
    out["b"] = np.c_[keep, keep, flags, scene.sample.length]
    out["c"] = np.c_[never, never, np.ones(n), np.zeros(n)]
    return out


def step_state(scene, step):
    """A step's schedule and poses for every strand: rows of four floats per strand, by texture name."""
    st, sample = step.strand, scene.sample
    perm = step.kind == "perm"
    flags = (step.selected * 1. + step.changed * 2. + st["moving"] * MOVING + (st["moving"] & (step.kind in ("held", "perm"))) * HELD
             + st["clipped"] * CLIPPED + st["moving"] * perm * PERM)
    out = {}
    if perm:
        out.update(p=st["rod"], q=st["axis"], w=st["wind"])
    if getattr(step, "trim", False):                 # trimming settled curls
        flags = flags + scene.permed * float(PERMED)
        out["p"] = np.c_[np.zeros((len(flags), 3)), post_length(scene)]
    out["a"] = np.c_[st["direction"], st["t_lift"]]
    out["b"] = np.c_[step.keep_before, step.keep_after, flags, sample.length]
    out["c"] = np.c_[st["t_cut"], st["t_release"], st["comb_time"], st["c_max"]]
    out["d"] = np.c_[st["squeeze"], st["finger_arc"]]
    out["e"] = np.c_[st["bun"], st["t_drop"]]
    return out


class Renderer:
    def __init__(self, scene, width=1920, height=1080, supersample=2, shadow_size=2048):
        import moderngl
        self.gl, self.scene = moderngl, scene
        self.size, self.ss = (width, height), supersample
        self.ctx = ctx = offscreen_context()
        self.info = f"{ctx.info['GL_RENDERER']} / {ctx.info['GL_VERSION']}"
        sample = scene.sample
        self.rows = -(-sample.count // TEX_W)
        self.anchors = []
        self.camera = None                  # optional t -> (azimuth, elevation, target, framed radius), replacing the scene's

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
        self.tail_ibo = None

        def program(vs, fs):
            return ctx.program(vertex_shader=vs, fragment_shader=fs)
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
        self.photo = None
        if scene.bust_uv is not None:                       # a photographed head: draw it with its own texture
            from PIL import Image
            self.p_photo = program(PHOTO_VS, PHOTO_FS)
            data = np.hstack((bust, scene.bust_uv.reshape(-1, 2))).astype("f4")
            self.v_photo = ctx.vertex_array(self.p_photo, [(ctx.buffer(data.tobytes()), "3f 3f 2f", "in_pos", "in_normal", "in_uv")])
            atlas = Image.open(scene.bust_texture).convert("RGB").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            self.photo = ctx.texture(atlas.size, 3, atlas.tobytes())
            self.photo.build_mipmaps()
            self.photo.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        angles = np.linspace(0, 2 * np.pi, 65)
        rim = np.column_stack((scene.center[0] + 1.1 * np.cos(angles), scene.center[1] + 1.1 * np.sin(angles), np.full(65, scene.floor_z)))
        middle = np.array([scene.center[0], scene.center[1], scene.floor_z])
        self.v_floor, = mesh_vao(_flat_mesh([[middle, rim[i], rim[i + 1]] for i in range(64)]), self.p_floor)
        blade, ring = _scissor_half()
        self.v_blade, self.v_blade_depth = mesh_vao(blade, self.p_mesh, self.p_mesh_depth)
        self.v_ring, self.v_ring_depth = mesh_vao(ring, self.p_mesh, self.p_mesh_depth)
        self.v_hand, self.v_hand_depth = mesh_vao(hand_mesh(), self.p_mesh, self.p_mesh_depth)
        self.v_comb, self.v_comb_depth = mesh_vao(comb_mesh(), self.p_mesh, self.p_mesh_depth)
        self.v_rod, self.v_rod_depth = mesh_vao(rod_mesh(), self.p_mesh, self.p_mesh_depth)
        self.flat_vbo = ctx.buffer(reserve=4096 * 12, dynamic=True)
        self.v_flat = ctx.vertex_array(self.p_flat, [(self.flat_vbo, "3f", "in_pos")])
        self.v_glow = ctx.vertex_array(self.p_glow, [(self.flat_vbo, "3f", "in_pos")])
        self.v_back = ctx.vertex_array(self.p_back, [(ctx.buffer(np.array([-1, -1, 3, -1, -1, 3], "f4").tobytes()), "2f", "in_xy")])

        # per-strand textures: static ones now, the step's schedule when a step begins
        def texture(size):
            t = ctx.texture(size, 4, dtype="f4")
            t.filter = (moderngl.NEAREST, moderngl.NEAREST)
            return t
        self.tex = {name: texture((TEX_W, self.rows)) for name in ("root", "a", "b", "c", "d", "e", "zone", "p", "q", "w")}
        for name, values in (("curve", scene.curves), ("post", getattr(scene, "post_curves", None))):
            self.tex[name] = texture((16 * sc.CURVE, -(-sample.count // 16)))
            curves = np.zeros((self.tex[name].height * 16, sc.CURVE, 4), "f4")
            curves[:sample.count, :, :3] = scene.curves if values is None else values
            self.tex[name].write(curves.tobytes())
        self._write("root", np.c_[sample.roots, np.random.default_rng(11).random(sample.count)])
        zone = np.zeros((sample.count, 4))
        for z in scene.zones:
            zone[z.mask, :3] = (np.asarray(z.color) ** 2.2) * .14
            zone[z.mask, 3] = 1.
        self._write("zone", zone)
        self.loaded = None

        # targets
        w, h = width * supersample, height * supersample
        self.color = ctx.texture((w, h), 4)
        self.fbo = ctx.framebuffer([self.color], ctx.depth_renderbuffer((w, h)))
        self.shadow_size = shadow_size
        self.first, self.mesh_depth = ctx.depth_texture((shadow_size,) * 2), ctx.depth_texture((shadow_size,) * 2)
        self.opacity = ctx.texture((shadow_size,) * 2, 4, dtype="f2")
        for t in (self.first, self.mesh_depth):
            t.compare_func = ""
            t.repeat_x = t.repeat_y = False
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

    def load_static(self, keep, key, permed=False):
        """No step in progress: every strand simply ends at `keep`, in its settled curl if `permed`."""
        if self.loaded == key:
            return
        for name, values in static_state(self.scene, keep, permed).items():
            self._write(name, values)
        self.v_tail = None
        self.loaded = key

    def load_step(self, step):
        if self.loaded == ("step", step.index):
            return
        for name, values in step_state(self.scene, step).items():
            self._write(name, values)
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

    def _draw_flat(self, points, mode, mvp, color, width=1.):
        data = np.ascontiguousarray(points, dtype="f4")
        self.flat_vbo.write(data.tobytes())
        self._set(self.p_flat, u_mvp=mvp, u_color=tuple(color))
        self.ctx.line_width = width
        self.v_flat.render(mode, vertices=len(data))

    def _glow(self, point, mvp, alpha, size):
        self.flat_vbo.write(np.asarray(point, "f4").tobytes())
        self._set(self.p_glow, u_mvp=mvp, u_color=(*GUIDE_COLOR, alpha), u_size=size * self.ss)
        self.v_glow.render(self.gl.POINTS, vertices=1)

    def _project(self, point, mvp):
        clip = mvp @ np.r_[point, 1.]
        if clip[3] <= 0:
            return None
        ndc = clip[:3] / clip[3]
        return (ndc[0] * .5 + .5) * self.size[0], (.5 - ndc[1] * .5) * self.size[1]

    def _guides(self, step, local, mvp):
        gl = self.gl
        strength = min(sc._ease((local - .5) / .7), sc._ease((step.duration - .6 - local) / .6))
        guide = step.guide
        if guide and strength > 0:
            if guide["type"] == "line":
                self._draw_flat(guide["points"], gl.LINE_LOOP if guide["closed"] else gl.LINE_STRIP, mvp, (*GUIDE_COLOR, .55 * strength), 2. * self.ss)
            elif guide["type"] == "point":
                self._glow(guide["at"], mvp, .95 * strength, 30.)
        for p in step.passes:
            tau = _nominal(p, local)
            if sc.FINGERS[1] - .15 < tau < sc.CUT[1] + .2 and p.cuts:
                fade = min(sc._ease((tau - sc.FINGERS[1] + .15) / .2), sc._ease((sc.CUT[1] + .2 - tau) / .2))
                base = p.finger + p.hair * p.cut_offset
                self._draw_flat([base - p.axis * p.half_width, base + p.axis * p.half_width], gl.LINES, mvp, (*GUIDE_COLOR, .95 * fade), 2.5 * self.ss)
            if p.detail and step.kind == "held" and sc.COMB[1] - .1 < tau < sc.RELEASE:
                fade = min(sc._ease((tau - sc.COMB[1] + .1) / .3), sc._ease((sc.RELEASE - tau) / .3))
                root, fall, lift = p.root, p.fall, p.lift
                arc = [root + .045 * unit(np.cos(a) * fall + np.sin(a) * unit(lift - fall * np.dot(lift, fall), lift))
                       for a in np.linspace(0, np.radians(p.elevation), 24)]
                self._draw_flat([root, root + fall * .07], gl.LINES, mvp, (1., 1., 1., .55 * fade), 1.5 * self.ss)
                self._draw_flat([root, root + lift * .09], gl.LINES, mvp, (*GUIDE_COLOR, .9 * fade), 2. * self.ss)
                self._draw_flat(arc, gl.LINE_STRIP, mvp, (*GUIDE_COLOR, .9 * fade), 2. * self.ss)
                label = self._project(arc[len(arc) // 2] + unit(arc[len(arc) // 2] - root) * .02, mvp)
                zero = self._project(root + fall * .08, mvp)
                if label:
                    self.anchors.append(("angle", label, f"{p.elevation:.0f}°", fade))
                if zero:
                    self.anchors.append(("zero", zero, "0°", fade * .8))

    def view(self, t):
        """Eye, view and projection matrices at time t."""
        azimuth, elevation, target, framed = (self.camera or (lambda t: sc.camera(self.scene, t)))(t)
        a, e = np.radians(azimuth), np.radians(elevation)
        fov = 25.
        reach = framed / np.sin(np.radians(fov / 2)) * 1.2
        outward = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
        eye = np.asarray(target) + reach * outward
        view = look_at(eye, target)
        return eye, outward, view, perspective(fov, self.size[0] / self.size[1], reach * .08, reach * 4, shift_x=.17) @ view

    def render(self, t, *, keep=None, key=None, permed=False):
        """One frame as an (H, W, 3) uint8 image. `keep` forces a still state (used for the before/after wipe)."""
        with self.ctx:                      # several renderers may share a process: draw in this one's context
            return self._render(t, keep=keep, key=key, permed=permed)

    def _render(self, t, *, keep=None, key=None, permed=False):
        gl, ctx, scene = self.gl, self.ctx, self.scene
        kind, step, local = sc.moment(scene, t)
        self.anchors = []
        if keep is not None:
            step, local = None, 0.
            self.load_static(keep, key, permed)
        elif step is None:
            if kind in ("intro", "sections") or not scene.steps:
                self.load_static(scene.sample.length, "original")
            else:
                self.load_static(scene.final_keep, "final", permed=True)
        else:
            self.load_step(step)
        # camera and lights; the key light travels with the camera so every side of the head is lit the same way
        eye, outward, view, mvp = self.view(t)
        tails = step is not None and self.v_tail is not None
        meshes = []                                                  # (vao, depth vao, model, colour, metal, skin)
        if step is not None and step.kind == "perm":
            for rod in step.perm["rods"]:
                centre = perm_film.rod_position(rod, local)
                if centre is None:
                    continue
                length = 2 * rod["half_width"] + .016
                model = np.eye(4)
                model[:3, 0], model[:3, 1], model[:3, 2] = rod["axis"] * length, rod["side"] * rod["radius"], unit(np.cross(rod["axis"], rod["side"])) * rod["radius"]
                model[:3, 3] = centre
                meshes.append((self.v_rod, self.v_rod_depth, model, rod["colour"], 0., 0.))
            for p in step.passes:
                if not (p.at(0) - .2 < local < p.at(perm_film.WIND[0]) + .3):
                    continue
                parts = props(p, local, "held", eye)
                if parts["comb"] is not None:
                    meshes.append((self.v_comb, self.v_comb_depth, parts["comb"], (.025, .025, .028), .15, 0.))
                if parts["hand"] is not None and _nominal(p, local) < perm_film.WIND[0] + .1:
                    meshes.append((self.v_hand, self.v_hand_depth, parts["hand"], SKIN, 0., 1.))
        elif step is not None:
            for p in step.passes:
                if not (p.at(0) - .2 < local < p.end):
                    continue
                parts = props(p, local, step.kind, eye)
                if parts["comb"] is not None:
                    meshes.append((self.v_comb, self.v_comb_depth, parts["comb"], (.025, .025, .028), .15, 0.))
                if parts["hand"] is not None:
                    meshes.append((self.v_hand, self.v_hand_depth, parts["hand"], SKIN, 0., 1.))
                for half in parts["scissors"] or ():
                    meshes.append((self.v_blade, self.v_blade_depth, half, (.36, .38, .41), 1., 0.))
                    meshes.append((self.v_ring, self.v_ring_depth, half, (.07, .07, .08), .35, 0.))

        right, up = view[0, :3], view[1, :3]
        key_dir = unit(outward * .62 - right * .55 + up * .62)
        fill_dir = unit(outward * .5 + right * .8 + up * .1)
        rim_dir = unit(-outward * .8 + up * .55 + right * .2)
        half = scene.radius * 2.6
        light = orthographic(half, .5, 2.5 + half) @ look_at(scene.center + key_dir * (1.5 + half * .5), scene.center, up=up)
        span = 2. + half
        clip = (sc.CLIP[0], sc.CLIP[1])
        common = dict(u_time=float(local), u_clip=clip, u_fall=sc.FALL, u_head=scene.head, u_head_c=scene.head_center, u_head_r=scene.head_radii,
                      u_floor=float(scene.floor_z), u_eye=eye, u_key=key_dir, u_fill=fill_dir, u_rim=rim_dir,
                      u_light=light, u_range=span, u_layers=LAYERS, u_density=1., u_texel=1. / self.shadow_size,
                      u_alpha=.05 * (self.shadow_size / 2048) * 173000 / max(scene.sample.count, 1),
                      s_root=0, s_a=1, s_b=2, s_c=3, s_d=4, s_e=5, s_curve=6, s_zone=7, s_first=8, s_opacity=9, s_mesh=10,
                      s_p=12, s_q=13, s_w=14, s_post=15)
        for unit_index, name in enumerate(("root", "a", "b", "c", "d", "e", "curve", "zone")):
            self.tex[name].use(unit_index)
        for unit_index, name in ((12, "p"), (13, "q"), (14, "w"), (15, "post")):
            self.tex[name].use(unit_index)
        self.first.use(8); self.opacity.use(9); self.mesh_depth.use(10)
        for program in (*self.strand_programs, self.p_mesh, self.p_floor) + ((self.p_photo,) if self.photo else ()):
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
        # 2. bust, hand and tools seen from the key light
        self.fbo_mesh.use()
        self.fbo_mesh.clear(depth=1.)
        self._set(self.p_mesh_depth, u_mvp=light, u_model=identity)
        self.v_bust_depth.render(gl.TRIANGLES)
        for _, depth, model, *_ in meshes:
            self._set(self.p_mesh_depth, u_model=model)
            depth.render(gl.TRIANGLES)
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
        self._set(self.p_mesh, u_mvp=mvp, u_model=identity, u_color=(.27, .265, .26), u_metal=0., u_skin=0.)
        if self.photo:
            self.photo.use(11)
            self._set(self.p_photo, u_mvp=mvp, s_photo=11)
            self.v_photo.render(gl.TRIANGLES)
        else:
            self.v_bust.render(gl.TRIANGLES)
        for vao, _, model, colour, metal, skin in meshes:
            self._set(self.p_mesh, u_model=model, u_color=colour, u_metal=metal, u_skin=skin)
            vao.render(gl.TRIANGLES)
        tint, dim, zone_gain, wet, excess = 0., 1., 0., 0., 0.
        if step is not None and getattr(step, "trim", False):
            excess = sc._ease((local - sc.STEP_INTRO + .4) / .5)
        if step is not None and step.kind == "perm" and not step.perm.get("styling"):
            wet = sc._ease((local - step.perm["process"][0]) / .8) * (1 - sc._ease((local - step.perm["removal"] - 1.) / 1.5))
        if kind == "sections" and keep is None:
            zone_gain = .8 * min(sc._ease((local - .3) / .8), sc._ease((sc.SECTIONS - .2 - local) / .8))
        if step is not None:
            enter, leave = sc._ease(local / 1.2), sc._ease((step.duration - local) / .9)
            flash = 0. if step.selected.mean() > .9 else 1.           # nothing to point out when the section is the whole head
            tint = flash * min(enter, leave) * (1 - sc._ease((local - sc.STEP_INTRO) / .8)) * .9
            dim = 1. - .3 * flash * min(enter, leave)
        for program in (self.p_hair, self.p_tail):
            self._set(program, u_mvp=mvp, u_base=HAIR_COLOR, u_tint=TINT_COLOR, u_tint_gain=float(tint), u_dim=float(dim),
                      u_zone_gain=float(zone_gain), u_wet=float(wet), u_excess=float(excess))
        ctx.line_width = float(np.clip(.24 / (self.camera or (lambda t: sc.camera(scene, t)))(t)[3], 1., 2.2))   # closer in, thicker strands
        self.v_hair.render(gl.LINES)
        if tails:
            self.v_tail.render(gl.LINES)
        ctx.line_width = 1.
        if step is not None and step.kind != "perm":
            ctx.enable(gl.BLEND)
            self.fbo.depth_mask = False
            self._guides(step, local, mvp)
            self.fbo.depth_mask = True
            ctx.disable(gl.BLEND)
        if kind == "sections" and keep is None:
            for z in scene.zones:
                if z.mask.any():
                    roots = scene.sample.roots[z.mask]
                    where = self._project(roots.mean(0) + unit(roots.mean(0) - scene.head_center) * .06, mvp)
                    if where:
                        self.anchors.append(("zone", where, z.name, zone_gain))

        from PIL import Image
        full = Image.frombuffer("RGB", (self.size[0] * self.ss, self.size[1] * self.ss), self.fbo.read(components=3, alignment=1), "raw", "RGB", 0, -1)
        return np.asarray(full.reduce(self.ss) if self.ss > 1 else full)          # box filter over each supersampled block
