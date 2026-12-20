// The 3D step player: a track (python -m hair_ops.film.track) drawn with WebGL2. It runs the film renderer's shaders
// (hair_ops/film/render.py): every strand's motion is computed in the vertex shader from per-strand textures, lit with
// a Kajiya-Kay style model and shadowed by a deep opacity map; comb, hand, scissors and rods are small meshes placed
// per frame. Points are spread over the remaining length and the line resolution scales with the visible strand count.
import {CURVES_PER_ROW, FLAGS, TEX_W, Track, cameraAt, curveTexture, guides, identity, lights, moment, project, shading, stage, staticState,
        strandTexture, viewOf} from './track-core.mjs';

import {strandDisplayOrder, strandsForDensity} from './strand-render-core.mjs';

const POINTS = 64, TAIL_POINTS = 12;
const UNITS = {s_root: 0, s_a: 1, s_b: 2, s_c: 3, s_d: 4, s_e: 5, s_curve: 6, s_zone: 7, s_first: 8, s_opacity: 9, s_mesh: 10, s_photo: 11,
               s_p: 12, s_q: 13, s_w: 14, s_post: 15};
const HEAD = '#version 300 es\nprecision highp float; precision highp int; precision highp sampler2D;\n';

const STRAND = `
uniform sampler2D s_root, s_a, s_b, s_c, s_d, s_e, s_curve, s_zone, s_p, s_q, s_w, s_post;
uniform float u_time, u_unwind;
uniform vec2 u_clip;
uniform vec3 u_head_c, u_head_r;
layout(location = 0) in uint strandId;
layout(location = 1) in float pointIndex;
uniform float u_segments;
struct Strand {
    int id; vec3 root; float seed; vec3 dir; float t_lift; float kb; float ka; int flags; float len;
    float t_cut; float t_rel; float comb; float cmax; vec3 squeeze; float sf; vec3 bun; float t_drop;
};
ivec2 strand_uv(int id) { return ivec2(id % ${TEX_W}, id / ${TEX_W}); }
Strand fetch_strand() {
    Strand S;
    S.id = int(strandId);
    ivec2 uv = strand_uv(S.id);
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
    ivec2 a = ivec2((id % ${CURVES_PER_ROW}) * 64 + k, id / ${CURVES_PER_ROW});
    return mix(texelFetch(s_curve, a, 0).xyz, texelFetch(s_curve, a + ivec2(1, 0), 0).xyz, x - float(k));
}
vec3 post_at(int id, float s, float len) {            // the settled shape after styling or a perm, over the kept length
    float x = clamp(s / max(len, 1e-5), 0., 1.) * 63.;
    int k = min(int(x), 62);
    ivec2 a = ivec2((id % ${CURVES_PER_ROW}) * 64 + k, id / ${CURVES_PER_ROW});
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
    ivec2 uv = strand_uv(S.id);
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
    float k = (u_time - W.w - .25 * s / max(S.ka, .01)) / u_unwind;
    if (k > 0.) p = mix(p, post_at(S.id, s, S.ka), settle(k));
    return p;
}
vec3 shape(Strand S, float s, bool permed, bool perming, float post_len) {
    vec3 nat = permed ? post_at(S.id, s, post_len) : curve_at(S.id, s, S.len);
    return perming ? perm_pose(S, s, nat) : pose(S, s, nat, u_time);
}
`;

const HAIR_VS = HEAD + STRAND + `
uniform mat4 u_mvp;
out vec3 v_pos; out vec3 v_tan; out vec4 v_info; out vec4 v_zone; out float v_active;
void main() {
    Strand S = fetch_strand();
    v_active = (S.flags & 4) != 0 ? smoothstep(S.t_lift - .45, S.t_lift, u_time) * (1. - smoothstep(S.t_rel + .2, S.t_rel + .8, u_time)) : 0.;
    bool cut = (S.flags & 2) != 0 && u_time >= S.t_cut;
    bool permed = (S.flags & 64) != 0, perming = (S.flags & 32) != 0;
    float keep = cut ? S.ka : S.kb;
    float s = (pointIndex / u_segments) * keep;                        // the points of a strand spread over the length it has now
    float post_len = permed ? texelFetch(s_p, strand_uv(S.id), 0).w : 1.;
    vec3 p = shape(S, s, permed, perming, post_len);
    float h = min(.004, .5 * keep), near = s < h ? s + h : s - h;
    vec3 d = (p - shape(S, near, permed, perming, post_len)) * (s < h ? -1. : 1.);
    v_pos = p; v_tan = dot(d, d) > 1e-12 ? normalize(d) : vec3(0., 0., -1.);
    v_info = vec4(S.seed, (S.flags & 1) != 0 ? 1. : 0., s / max(S.len, 1e-4), 1.);
    if ((S.flags & 2) != 0 && !cut && s > S.ka) v_active = 2.;          // what this step will cut off, marked
    v_zone = texelFetch(s_zone, strand_uv(S.id), 0);
    gl_Position = u_mvp * vec4(p, 1.);
}
`;

const TAIL_VS = HEAD + STRAND + `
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
    float s = mix(S.ka, S.kb, pointIndex / u_segments);                // the points of a tail spread over the piece cut off
    bool permed = (S.flags & 64) != 0;
    float post_len = permed ? texelFetch(s_p, strand_uv(S.id), 0).w : 1.;
    vec3 nat = permed ? post_at(S.id, s, post_len) : curve_at(S.id, s, S.len);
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
`;

const LIGHTING = `
uniform vec3 u_eye, u_key, u_fill, u_rim, u_head;
uniform sampler2D s_first, s_opacity, s_mesh;
uniform mat4 u_light; uniform float u_range, u_density, u_texel, u_shadows; uniform vec4 u_layers;
const vec2 TAPS[4] = vec2[](vec2(-.6, -.6), vec2(.6, -.6), vec2(-.6, .6), vec2(.6, .6));
float hair_light(vec3 p) {              // transmittance through the hair in front of p, seen from the key light
    if (u_shadows < .5) return .62;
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
    if (u_shadows < .5) return 1.;
    vec3 c = (u_light * vec4(p, 1.)).xyz * .5 + .5;
    float lit = 0.;
    for (int i = 0; i < 4; i++) lit += c.z - .0035 <= texture(s_mesh, c.xy + TAPS[i] * u_texel * 1.5).r ? 1. : 0.;
    return mix(.42, 1., lit * .25);
}
vec3 encode(vec3 c) { return pow(c / (1. + .30 * c), vec3(1. / 2.2)); }
`;

const HAIR_FS = HEAD + LIGHTING + `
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
`;

const DEPTH_FS = HEAD + 'in vec3 v_pos; in vec3 v_tan; in vec4 v_info;\nvoid main() { if (v_info.w < .5) discard; }\n';
const OPACITY_FS = HEAD + `
uniform sampler2D s_first; uniform float u_range, u_alpha; uniform vec4 u_layers;
in vec3 v_pos; in vec3 v_tan; in vec4 v_info;
out vec4 f_color;
void main() {
    float d = (gl_FragCoord.z - texelFetch(s_first, ivec2(gl_FragCoord.xy), 0).r) * u_range;
    f_color = vec4(lessThan(vec4(d), u_layers)) * u_alpha * v_info.w;
}
`;
const MESH_VS = HEAD + `
uniform mat4 u_mvp, u_model;
layout(location = 0) in vec3 in_pos; layout(location = 1) in vec3 in_normal; layout(location = 2) in vec2 in_uv;
out vec3 v_pos; out vec3 v_normal; out vec2 v_uv;
void main() { vec4 p = u_model * vec4(in_pos, 1.); v_pos = p.xyz; v_normal = mat3(u_model) * in_normal; v_uv = in_uv; gl_Position = u_mvp * p; }
`;
const MESH_FS = HEAD + LIGHTING + `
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
`;
const PHOTO_FS = HEAD + LIGHTING + `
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
`;
const FLOOR_FS = HEAD + LIGHTING + `
in vec3 v_pos; in vec3 v_normal;
out vec4 f_color;
void main() {
    float r = length(v_pos.xy - u_head.xy);
    float shade = hair_light(v_pos) * mesh_light(v_pos + vec3(0., 0., .004));
    vec3 c = vec3(.050, .054, .062) * (.35 + 1.9 * shade * max(u_key.z, 0.)) * mix(1., .5, smoothstep(.15, .9, r));
    f_color = vec4(encode(c), 1. - smoothstep(.55, 1.05, r));
}
`;
const MESH_DEPTH_FS = HEAD + 'void main() {}\n';
const FLAT_VS = HEAD + `uniform mat4 u_mvp; uniform vec2 u_offset; uniform float u_size; layout(location = 0) in vec3 in_pos;
void main() { gl_Position = u_mvp * vec4(in_pos, 1.); gl_Position.xy += u_offset * gl_Position.w; gl_PointSize = u_size; }\n`;
const FLAT_FS = HEAD + 'uniform vec4 u_color; out vec4 f_color; void main() { f_color = u_color; }\n';
const GLOW_FS = HEAD + `uniform vec4 u_color; out vec4 f_color;
void main() { float r = length(gl_PointCoord - .5) * 2.; f_color = vec4(u_color.rgb, u_color.a * (exp(-7. * r * r) + .55 * smoothstep(.34, .26, r))); }\n`;
const BACK_VS = HEAD + 'layout(location = 0) in vec2 in_xy; out vec2 v_xy; void main() { v_xy = in_xy; gl_Position = vec4(in_xy, .9999, 1.); }\n';
const BACK_FS = HEAD + `in vec2 v_xy; out vec4 f_color;
void main() {
    vec3 c = mix(vec3(.030, .034, .042), vec3(.010, .012, .016), smoothstep(-.9, .9, v_xy.y));
    c += vec3(.030, .034, .040) * exp(-2.6 * dot(v_xy - vec2(.2, .05), v_xy - vec2(.2, .05)));
    f_color = vec4(pow(c, vec3(1. / 2.2)), 1.);
}\n`;

class Program {
  constructor(gl, vs, fs, name) {
    const compile = (type, source) => {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source); gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(`${name}: ${gl.getShaderInfoLog(shader)}`);
      return shader;
    };
    this.gl = gl; this.id = gl.createProgram();
    gl.attachShader(this.id, compile(gl.VERTEX_SHADER, vs)); gl.attachShader(this.id, compile(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(this.id);
    if (!gl.getProgramParameter(this.id, gl.LINK_STATUS)) throw new Error(`${name}: ${gl.getProgramInfoLog(this.id)}`);
    this.uniforms = new Map();
    for (let i = 0, n = gl.getProgramParameter(this.id, gl.ACTIVE_UNIFORMS); i < n; i++) {
      const info = gl.getActiveUniform(this.id, i), key = info.name.replace(/\[0\]$/, '');
      this.uniforms.set(key, {at: gl.getUniformLocation(this.id, info.name), type: info.type});
    }
    gl.useProgram(this.id);
    for (const [key, unit] of Object.entries(UNITS)) if (this.uniforms.has(key)) gl.uniform1i(this.uniforms.get(key).at, unit);
  }
  set(values) {                                  // only the uniforms this program has
    const gl = this.gl;
    gl.useProgram(this.id);
    for (const [key, value] of Object.entries(values)) {
      const u = this.uniforms.get(key);
      if (!u) continue;
      if (u.type === gl.FLOAT_MAT4) gl.uniformMatrix4fv(u.at, false, Float32Array.from(value));
      else if (u.type === gl.FLOAT) gl.uniform1f(u.at, value);
      else if (u.type === gl.FLOAT_VEC2) gl.uniform2fv(u.at, value);
      else if (u.type === gl.FLOAT_VEC3) gl.uniform3fv(u.at, value);
      else if (u.type === gl.FLOAT_VEC4) gl.uniform4fv(u.at, value);
    }
    return this;
  }
}

// One head of hair: its per-strand textures and the line lists that draw it.
class HairSet {
  constructor(gl, count) {
    this.gl = gl; this.count = count; this.rows = Math.max(1, Math.ceil(count / TEX_W)); this.tex = {}; this.loaded = null;
    this.order = strandDisplayOrder(Uint32Array.from({length: count}, (_, index) => index)).order;
    this.pointBuffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.pointBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, Float32Array.from({length: POINTS}, (_, index) => index), gl.STATIC_DRAW);
    const strip = (data, usage) => {
      const vao = gl.createVertexArray(), vbo = gl.createBuffer();
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bufferData(gl.ARRAY_BUFFER, data, usage);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribIPointer(0, 1, gl.UNSIGNED_INT, 0, 0);
      gl.vertexAttribDivisor(0, 1);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.pointBuffer);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 0, 0);
      gl.bindVertexArray(null);
      return {vao, vbo};
    };
    this.hair = strip(this.order, gl.STATIC_DRAW);
    this.tail = strip(new Uint32Array(0), gl.DYNAMIC_DRAW);
    this.tail.ranks = [];
  }
  texture(name, data, width, rows) {
    const gl = this.gl;
    if (!this.tex[name]) {
      this.tex[name] = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, this.tex[name]);
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    }
    gl.bindTexture(gl.TEXTURE_2D, this.tex[name]);
    gl.texImage2D(gl.TEXTURE_2D, 0, name === 'curve' || name === 'post' ? gl.RGBA16F : gl.RGBA32F,
                  width, rows, 0, gl.RGBA, gl.FLOAT, data);
  }
  state(values) {                                // rows of four floats per strand, by texture name
    for (const [name, rowsOfFour] of Object.entries(values)) {
      const {data, rows} = strandTexture(rowsOfFour, this.count);
      this.texture(name, data, TEX_W, rows);
    }
  }
  tails(mask) {                                  // the strands whose cut ends fall in this step
    const gl = this.gl, ids = [], ranks = [];
    this.order.forEach((id, rank) => {
      if (mask[id]) {
        ids.push(id);
        ranks.push(rank);
      }
    });
    this.tail.ranks = ranks;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.tail.vbo);
    gl.bufferData(gl.ARRAY_BUFFER, Uint32Array.from(ids), gl.DYNAMIC_DRAW);
  }
  tailCount(visibleCount) {
    const ranks = this.tail.ranks;
    let lo = 0, hi = ranks.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (ranks[mid] < visibleCount) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }
  bind() {
    const gl = this.gl;
    for (const [name, texture] of Object.entries(this.tex)) { gl.activeTexture(gl.TEXTURE0 + UNITS['s_' + name]); gl.bindTexture(gl.TEXTURE_2D, texture); }
    if (!this.tex.post) {
      gl.activeTexture(gl.TEXTURE0 + UNITS.s_post);
      gl.bindTexture(gl.TEXTURE_2D, this.tex.curve);
    }
  }
  dispose() {
    const gl = this.gl;
    for (const texture of Object.values(this.tex)) gl.deleteTexture(texture);
    for (const part of [this.hair, this.tail]) { gl.deleteVertexArray(part.vao); gl.deleteBuffer(part.vbo); }
    gl.deleteBuffer(this.pointBuffer);
  }
}

export class TrackPlayer {
  // onFrame({time, at, camera, labels}) runs after every drawn frame; labels are [{kind, x, y, text, alpha}] in CSS pixels.
  constructor(canvas, {onFrame = null, shadowSize = 1024} = {}) {
    const gl = canvas.getContext('webgl2', {antialias: true, alpha: false, powerPreference: 'high-performance'});
    if (!gl) throw new Error('这个浏览器不支持 WebGL2，无法显示 3D 演示');
    this.canvas = canvas; this.gl = gl; this.onFrame = onFrame; this.shadowSize = shadowSize;
    this.shadows = Boolean(gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float'));
    this.track = null; this.time = 0; this.playing = false; this.rate = 1; this.showing = 'play'; this.follow = true;
    this.density = null;
    this.free = null; this.dirty = true; this.disposed = false; this.meshes = {}; this.sets = {};
    const program = (vs, fs, name) => new Program(gl, vs, fs, name);
    this.p = {hair: program(HAIR_VS, HAIR_FS, 'hair'), tail: program(TAIL_VS, HAIR_FS, 'tail'),
              hairDepth: program(HAIR_VS, DEPTH_FS, 'hair depth'), tailDepth: program(TAIL_VS, DEPTH_FS, 'tail depth'),
              hairOpacity: program(HAIR_VS, OPACITY_FS, 'hair opacity'), tailOpacity: program(TAIL_VS, OPACITY_FS, 'tail opacity'),
              mesh: program(MESH_VS, MESH_FS, 'mesh'), photo: program(MESH_VS, PHOTO_FS, 'photo'), floor: program(MESH_VS, FLOOR_FS, 'floor'),
              meshDepth: program(MESH_VS, MESH_DEPTH_FS, 'mesh depth'), flat: program(FLAT_VS, FLAT_FS, 'flat'), glow: program(FLAT_VS, GLOW_FS, 'glow'),
              back: program(BACK_VS, BACK_FS, 'back')};
    this.flat = {vao: gl.createVertexArray(), vbo: gl.createBuffer()};
    gl.bindVertexArray(this.flat.vao); gl.bindBuffer(gl.ARRAY_BUFFER, this.flat.vbo);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
    this.back = {vao: gl.createVertexArray(), vbo: gl.createBuffer()};
    gl.bindVertexArray(this.back.vao); gl.bindBuffer(gl.ARRAY_BUFFER, this.back.vbo);
    gl.bufferData(gl.ARRAY_BUFFER, Float32Array.of(-1, -1, 3, -1, -1, 3), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);
    this.targets();
    this.listen();
    this.loop = this.loop.bind(this);
    this.last = performance.now();
    requestAnimationFrame(this.loop);
  }

  targets() {                                    // the light's depth maps and the opacity layers
    const gl = this.gl, size = this.shadowSize;
    const depth = () => {
      const texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.DEPTH_COMPONENT32F, size, size, 0, gl.DEPTH_COMPONENT, gl.FLOAT, null);
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
      const fbo = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, texture, 0);
      gl.drawBuffers([gl.NONE]); gl.readBuffer(gl.NONE);
      return {texture, fbo};
    };
    this.first = depth(); this.meshDepth = depth();
    if (this.shadows) {
      const texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, size, size, 0, gl.RGBA, gl.HALF_FLOAT, null);
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
      const fbo = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
      if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) this.shadows = false;
      this.opacity = {texture, fbo};
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }

  mesh(rows, stride) {                           // rows of position, normal (and uv)
    const gl = this.gl, vao = gl.createVertexArray(), vbo = gl.createBuffer();
    gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, vbo); gl.bufferData(gl.ARRAY_BUFFER, rows, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride * 4, 0);
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, stride * 4, 12);
    if (stride === 8) { gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 2, gl.FLOAT, false, 32, 24); }
    gl.bindVertexArray(null);
    return {vao, vbo, count: rows.length / stride};
  }

  // ---- loading ---------------------------------------------------------------------------------------------
  async load(base, onProgress = () => {}) {
    const gl = this.gl;
    onProgress('读取演示数据', .05);
    const [manifest, buffer] = await Promise.all([
      fetch(base + 'track.json').then(r => { if (!r.ok) throw new Error('没有找到 3D 演示数据'); return r.json(); }),
      fetch(base + 'track.bin').then(r => { if (!r.ok) throw new Error('没有找到 3D 演示数据'); return r.arrayBuffer(); })]);
    const track = new Track(manifest, buffer), m = manifest, n = m.strands;
    this.unload();
    onProgress('展开发丝', .3);
    const [root, length, curve, zone, finalKeep] = await Promise.all(['root', 'length', 'curve', 'zone', 'final_keep'].map(name => track.array(name)));
    const main = new HairSet(gl, n);
    const natural = curveTexture(curve, root, n, m.curve_samples, m.curve_scale);
    main.texture('curve', natural.data, natural.width, natural.rows);
    let permed = null, postLength = null;
    if (track.has('post')) {
      const post = curveTexture(await track.array('post'), root, n, m.curve_samples, m.post_scale);
      main.texture('post', post.data, post.width, post.rows);
      [permed, postLength] = await Promise.all([track.array('permed'), track.array('post_length')]);
    }
    main.state({root});
    const colours = new Float32Array(n * 4);
    for (let i = 0; i < n; i++) if (zone[i] !== 255) {
      const c = m.zones[zone[i]].color;
      for (let k = 0; k < 3; k++) colours[i * 4 + k] = Math.pow(c[k], 2.2) * .14;
      colours[i * 4 + 3] = 1;
    }
    main.state({zone: colours});
    const blank = new Float32Array(n * 4);
    main.state({d: blank, e: blank, p: blank, q: blank, w: blank});
    const never = m.constants.NEVER;
    this.states = {original: staticState(length, length, never), final: staticState(length, finalKeep, never, permed, postLength), steps: []};
    onProgress('准备每一步', .55);
    for (const step of m.steps) {
      const names = ['a', 'b', 'c', 'd', 'e', 'p', 'q', 'w'].filter(name => track.has(`step${step.index}.${name}`));
      const arrays = await Promise.all(names.map(name => track.array(`step${step.index}.${name}`)));
      this.states.steps.push({values: Object.fromEntries(names.map((name, i) => [name, arrays[i]])), tails: await track.array(`step${step.index}.tails`)});
    }
    this.sets.main = main;
    if (m.target) {
      const [troot, tlength, tcurve] = await Promise.all(['target.root', 'target.length', 'target.curve'].map(name => track.array(name)));
      const set = new HairSet(gl, m.target.strands), shape = curveTexture(tcurve, troot, m.target.strands, m.curve_samples, m.target.curve_scale);
      set.texture('curve', shape.data, shape.width, shape.rows);
      const empty = new Float32Array(m.target.strands * 4);
      set.state({root: troot, zone: empty, d: empty, e: empty, p: empty, q: empty, w: empty, ...staticState(tlength, tlength, never)});
      this.sets.target = set;
    }
    onProgress('头部和工具', .8);
    const [bv, bn, bf] = await Promise.all(['bust.v', 'bust.n', 'bust.f'].map(name => track.array(name)));
    const uv = m.bust.uv ? await track.array('bust.uv') : null, stride = uv ? 8 : 6, soup = new Float32Array(bf.length * stride);
    for (let i = 0; i < bf.length; i++) {
      const v = bf[i] * 3, at = i * stride;
      soup.set(bv.subarray(v, v + 3), at); soup.set(bn.subarray(v, v + 3), at + 3);
      if (uv) soup.set(uv.subarray(i * 2, i * 2 + 2), at + 6);
    }
    this.meshes.bust = this.mesh(soup, stride);
    for (const name of ['hand', 'comb', 'blade', 'ring', 'rod']) this.meshes[name] = this.mesh(await track.array('prop.' + name), 6);
    const disc = [], [cx, cy] = m.center, z = m.floor_z;
    for (let i = 0; i < 64; i++) {
      const a = i / 64 * 2 * Math.PI, b = (i + 1) / 64 * 2 * Math.PI;
      disc.push(cx, cy, z, 0, 0, 1, cx + 1.1 * Math.cos(a), cy + 1.1 * Math.sin(a), z, 0, 0, 1, cx + 1.1 * Math.cos(b), cy + 1.1 * Math.sin(b), z, 0, 0, 1);
    }
    this.meshes.floor = this.mesh(Float32Array.from(disc), 6);
    this.photo = null;
    if (m.bust.texture) {
      const image = await createImageBitmap(await fetch(base + m.bust.texture).then(r => r.blob()), {imageOrientation: 'flipY'});
      this.photo = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, this.photo);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB8, gl.RGB, gl.UNSIGNED_BYTE, image);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      image.close();
    }
    this.track = track; this.m = m; this.time = 0; this.showing = 'play'; this.follow = true; this.free = null; this.dirty = true;
    onProgress('完成', 1);
    return m;
  }

  unload() {
    const gl = this.gl;
    for (const set of Object.values(this.sets)) set.dispose();
    for (const mesh of Object.values(this.meshes)) { gl.deleteVertexArray(mesh.vao); gl.deleteBuffer(mesh.vbo); }
    if (this.photo) gl.deleteTexture(this.photo);
    this.sets = {}; this.meshes = {}; this.photo = null; this.track = null; this.m = null; this.playing = false;
  }

  // ---- controls --------------------------------------------------------------------------------------------
  get duration() { return this.m ? this.m.duration : 0; }
  setDensity(percent) { this.density = percent; this.dirty = true; }
  densityStats() {
    const item = this.showing === 'target' && this.m?.target ? this.m.target : this.m;
    if (!item) return null;
    const total = item.total_strands ?? item.strands;
    return {total, available: item.strands,
            visible: Math.min(item.strands, this.density == null ? item.strands : strandsForDensity(total, this.density))};
  }
  seek(t) { this.time = Math.min(Math.max(t, 0), this.duration); this.dirty = true; }
  play() { if (this.time >= this.duration - .05) this.time = 0; this.playing = true; this.showing = 'play'; this.dirty = true; }
  pause() { this.playing = false; this.dirty = true; }
  show(what) { this.showing = what; if (what !== 'play') this.playing = false; this.dirty = true; }   // 'play' | 'before' | 'after' | 'target'
  setFollow(on) { this.follow = on; if (on) this.free = null; this.dirty = true; }

  camera() {
    const auto = cameraAt(this.m.camera_keys, this.time);
    return this.follow || !this.free ? auto : this.free;
  }

  listen() {
    const canvas = this.canvas;
    let drag = null;
    const take = () => { if (this.follow && this.m) { this.free = {...this.camera()}; this.follow = false; } };
    canvas.addEventListener('pointerdown', event => {
      if (!this.m) return;
      take(); drag = {x: event.clientX, y: event.clientY, pan: event.button !== 0 || event.shiftKey};
      canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener('pointermove', event => {
      if (!drag || !this.free) return;
      const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      drag.x = event.clientX; drag.y = event.clientY;
      if (drag.pan) {
        const {view, reach} = viewOf(this.free, this.canvas.width / this.canvas.height), k = reach * .9 / this.canvas.clientHeight;
        const right = [view[0], view[4], view[8]], up = [view[1], view[5], view[9]];
        this.free.target = this.free.target.map((v, i) => v - right[i] * dx * k + up[i] * dy * k);
      } else {
        this.free.azimuth -= dx * .4; this.free.elevation = Math.min(85, Math.max(-25, this.free.elevation + dy * .3));
      }
      this.dirty = true;
    });
    const release = () => { drag = null; };
    canvas.addEventListener('pointerup', release); canvas.addEventListener('pointercancel', release);
    canvas.addEventListener('wheel', event => {
      if (!this.m) return;
      event.preventDefault(); take();
      this.free.framed = Math.min(this.m.radius * 2.5, Math.max(.05, this.free.framed * Math.exp(event.deltaY * .0012)));
      this.dirty = true;
    }, {passive: false});
    this.observer = new ResizeObserver(() => { this.dirty = true; });
    this.observer.observe(canvas);
  }

  dispose() { this.disposed = true; this.observer.disconnect(); this.unload(); }

  // ---- drawing ---------------------------------------------------------------------------------------------
  loop(now) {
    if (this.disposed) return;
    const elapsed = Math.min((now - this.last) / 1000, .1);
    this.last = now;
    if (this.m && this.playing) {
      this.time += elapsed * this.rate;
      if (this.time >= this.duration) { this.time = this.duration; this.playing = false; }
      this.dirty = true;
    }
    if (this.m && this.dirty) {
      this.dirty = false;
      try { this.draw(); } catch (error) { this.playing = false; console.error(error); }
    }
    requestAnimationFrame(this.loop);
  }

  size() {
    const canvas = this.canvas, ratio = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(2, Math.round(canvas.clientWidth * ratio)), height = Math.max(2, Math.round(canvas.clientHeight * ratio));
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    return ratio;
  }

  lines(points, mode, mvp, colour, width) {
    const gl = this.gl, data = Float32Array.from(points), px = [2 / this.canvas.width, 2 / this.canvas.height];
    gl.bindVertexArray(this.flat.vao); gl.bindBuffer(gl.ARRAY_BUFFER, this.flat.vbo); gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
    const offsets = width <= 1 ? [[0, 0]] : [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]].slice(0, width >= 3 ? 5 : 3);   // WebGL lines are one pixel wide
    for (const [ox, oy] of offsets) {
      this.p.flat.set({u_mvp: mvp, u_color: colour, u_offset: [ox * px[0] * this.ratio * .5, oy * px[1] * this.ratio * .5], u_size: 1});
      gl.drawArrays(mode, 0, data.length / 3);
    }
  }

  draw() {
    const gl = this.gl, m = this.m, P = this.p, C = m.constants;
    this.ratio = this.size();
    const still = this.showing !== 'play';
    const at = still ? {kind: this.showing, step: null, local: 0} : moment(m, this.time);
    const set = this.showing === 'target' && this.sets.target ? this.sets.target : this.sets.main, main = this.sets.main;
    if (set === main) {                          // which strand state the moment needs
      const key = at.step ? 'step' + at.step.index : this.showing === 'before' || at.kind === 'intro' || at.kind === 'sections' || !m.steps.length ? 'original' : 'final';
      if (main.loaded !== key) {
        if (at.step) { main.state(this.states.steps[at.step.index].values); main.tails(this.states.steps[at.step.index].tails); }
        else { main.state(this.states[key]); main.tail.ranks = []; }
        main.loaded = key;
      }
    }
    const camera = this.camera(), V = viewOf(camera, this.canvas.width / this.canvas.height), L = lights(m, V);
    const {visible} = this.densityStats();
    const tails = set === main && at.step ? main.tailCount(visible) : 0;
    const points = Math.max(20, Math.min(POINTS, Math.floor(1500000 / Math.max(visible, 1))));
    const props = set === main ? stage(m, at.step, at.local, V.eye) : [];
    const shade = shading(m, at);
    const common = {u_time: at.local, u_unwind: C.UNWIND, u_clip: C.CLIP, u_fall: C.FALL, u_head: m.head, u_head_c: m.head_center, u_head_r: m.head_radii,
                    u_floor: m.floor_z, u_eye: V.eye, u_key: L.key, u_fill: L.fill, u_rim: L.rim, u_light: L.light, u_range: L.range,
                    u_layers: C.LAYERS, u_density: 1, u_texel: 1 / this.shadowSize, u_shadows: this.shadows ? 1 : 0,
                    u_alpha: .05 * (this.shadowSize / 2048) * 173000 / Math.max(Math.min(visible, 24000), 1)};
    for (const program of Object.values(P)) program.set(common);
    set.bind();
    const drawHair = (program, tailProgram, mvp, extra = {}) => {
      const cameraPass = program === P.hair;
      const drawCount = cameraPass ? visible : Math.min(visible, 24000);
      const segments = cameraPass ? points : Math.min(points, 24);
      program.set({u_mvp: mvp, u_segments: segments - 1, ...extra});
      gl.bindVertexArray(set.hair.vao);
      gl.drawArraysInstanced(gl.LINE_STRIP, 0, segments, drawCount);
      if (tails) {
        tailProgram.set({u_mvp: mvp, u_segments: TAIL_POINTS - 1, ...extra});
        gl.bindVertexArray(set.tail.vao);
        gl.drawArraysInstanced(gl.LINE_STRIP, 0, TAIL_POINTS, cameraPass ? tails : set.tailCount(drawCount));
      }
    };
    const drawMesh = (program, mesh, values) => { program.set(values); gl.bindVertexArray(mesh.vao); gl.drawArrays(gl.TRIANGLES, 0, mesh.count); };
    const unbind = unit => { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, null); };
    const one = identity();

    if (this.shadows) {
      gl.viewport(0, 0, this.shadowSize, this.shadowSize);
      for (const unit of [UNITS.s_first, UNITS.s_opacity, UNITS.s_mesh]) unbind(unit);
      // 1. first hair surface seen from the key light
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.first.fbo);
      gl.enable(gl.DEPTH_TEST); gl.depthMask(true); gl.disable(gl.BLEND); gl.clearDepth(1); gl.clear(gl.DEPTH_BUFFER_BIT);
      drawHair(P.hairDepth, P.tailDepth, L.light);
      // 2. bust, hand and tools seen from the key light
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.meshDepth.fbo);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      drawMesh(P.meshDepth, this.meshes.bust, {u_mvp: L.light, u_model: one});
      for (const prop of props) drawMesh(P.meshDepth, this.meshes[prop.mesh], {u_mvp: L.light, u_model: prop.model});
      // 3. how much hair lies within each layer behind that first surface
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.opacity.fbo);
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.disable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
      gl.activeTexture(gl.TEXTURE0 + UNITS.s_first); gl.bindTexture(gl.TEXTURE_2D, this.first.texture);
      drawHair(P.hairOpacity, P.tailOpacity, L.light);
      gl.activeTexture(gl.TEXTURE0 + UNITS.s_opacity); gl.bindTexture(gl.TEXTURE_2D, this.opacity.texture);
      gl.activeTexture(gl.TEXTURE0 + UNITS.s_mesh); gl.bindTexture(gl.TEXTURE_2D, this.meshDepth.texture);
    }

    // 4. the picture
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clearColor(0, 0, 0, 1); gl.clearDepth(1); gl.depthMask(true); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.disable(gl.BLEND); gl.disable(gl.DEPTH_TEST);
    gl.useProgram(P.back.id); gl.bindVertexArray(this.back.vao); gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    drawMesh(P.floor, this.meshes.floor, {u_mvp: V.mvp, u_model: one});
    gl.disable(gl.BLEND);
    if (this.photo) {
      gl.activeTexture(gl.TEXTURE0 + UNITS.s_photo); gl.bindTexture(gl.TEXTURE_2D, this.photo);
      drawMesh(P.photo, this.meshes.bust, {u_mvp: V.mvp, u_model: one});
    } else drawMesh(P.mesh, this.meshes.bust, {u_mvp: V.mvp, u_model: one, u_color: [.27, .265, .26], u_metal: 0, u_skin: 0});
    for (const prop of props) drawMesh(P.mesh, this.meshes[prop.mesh], {u_mvp: V.mvp, u_model: prop.model, u_color: prop.colour, u_metal: prop.metal, u_skin: prop.skin});
    drawHair(P.hair, P.tail, V.mvp, {u_base: m.colors.hair, u_tint: m.colors.tint, u_tint_gain: shade.tint, u_dim: shade.dim, u_zone_gain: shade.zone,
                                    u_wet: shade.wet, u_excess: shade.excess});
    const labels = [], toLabel = (kind, point, text, alpha) => {
      const xy = project(point, V.mvp, this.canvas.clientWidth, this.canvas.clientHeight);
      if (xy && alpha > .02) labels.push({kind, x: xy[0], y: xy[1], text, alpha});
    };
    if (set === main && at.step) {
      const overlay = guides(m, at.step, at.local);
      gl.enable(gl.BLEND); gl.depthMask(false);
      for (const line of overlay.lines) this.lines(line.points, line.strip ? (line.loop ? gl.LINE_LOOP : gl.LINE_STRIP) : gl.LINES, V.mvp, line.colour, line.width);
      for (const glow of overlay.glows) {
        gl.bindVertexArray(this.flat.vao); gl.bindBuffer(gl.ARRAY_BUFFER, this.flat.vbo); gl.bufferData(gl.ARRAY_BUFFER, Float32Array.from(glow.at), gl.DYNAMIC_DRAW);
        P.glow.set({u_mvp: V.mvp, u_color: [...m.colors.guide, glow.alpha], u_offset: [0, 0], u_size: glow.size * this.ratio});
        gl.drawArrays(gl.POINTS, 0, 1);
      }
      gl.depthMask(true); gl.disable(gl.BLEND);
      for (const label of overlay.labels) toLabel(label.kind, label.at, label.text, label.alpha);
    }
    if (set === main && at.kind === 'sections') for (const zone of m.zones) if (zone.share > 0) toLabel('zone', zone.anchor, zone.name, shade.zone);
    gl.bindVertexArray(null);
    if (this.onFrame) this.onFrame({time: this.time, at, camera, labels});
  }
}
