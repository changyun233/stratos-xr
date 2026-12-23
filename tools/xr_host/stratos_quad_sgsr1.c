/*
 * stratos_quad_sgsr1.c — Single-pass GLES 3.0 SGSR v1 + 2.5 deg Foveal Feathering,
 * Bidirectional EGL Native Fence Sync, and PICO OS 6 Layer-Settings Policy.
 */
#include "stratos_quad_sgsr1.h"

#include <math.h>
#include <stddef.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static float clampf(float x, float lo, float hi) {
    return x < lo ? lo : (x > hi ? hi : x);
}

uint64_t stratos_pico_sanitize_layer_settings(struct stratos_pico_ls_state *state,
                                              uint32_t sr_mode,
                                              int quality,
                                              int want_sharpen) {
    if (!state) return 0;

    /* PICO OS 6 rule: Super-Resolution (mode=1) and Sharpening (mode=2 or want_sharpen)
     * are mutually exclusive on the same eye buffer; SR takes priority if both are requested. */
    if (sr_mode == 1u) {
        if (state->sr_layers_used >= STRATOS_MAX_PICO_SR_LAYERS)
            return 0; /* avoid tearing / auto-disable on 3+ layers */
        state->sr_layers_used++;
        return quality ? STRATOS_XR_LS_QUALITY_SR_BIT : STRATOS_XR_LS_NORMAL_SR_BIT;
    }

    if (sr_mode == 2u || want_sharpen) {
        return quality ? STRATOS_XR_LS_QUALITY_SHARP_BIT : STRATOS_XR_LS_NORMAL_SHARP_BIT;
    }

    return 0;
}

float stratos_feather_frac_from_deg(float feather_deg, float inset_fov_deg) {
    if (feather_deg <= 0.0f || inset_fov_deg <= 0.0f) return 0.0f;
    return clampf(feather_deg / inset_fov_deg, 0.0f, 0.45f);
}

float stratos_foveal_feather_alpha(float u, float v, float feather_frac) {
    if (feather_frac <= 0.0f) return 1.0f;
    float edge_x = u < (1.0f - u) ? u : (1.0f - u);
    float edge_y = v < (1.0f - v) ? v : (1.0f - v);
    float d = edge_x < edge_y ? edge_x : edge_y;
    if (d >= feather_frac) return 1.0f;
    if (d <= 0.0f) return 0.0f;
    float t = d / feather_frac;
    return 0.5f * (1.0f - cosf((float)M_PI * t));
}

/* 12-tap edge-directed spatial filter mirroring the GLES shader below. */
float stratos_sgsr1_ref_filter(const float g[16], float fx, float fy, float sharpness) {
    /* 4x4 layout: row-major index = y*4 + x, center quad is (1,1),(2,1),(1,2),(2,2) */
    float s11 = g[5],  s21 = g[6],  s12 = g[9],  s22 = g[10];
    float s10 = g[1],  s20 = g[2];
    float s01 = g[4],  s31 = g[7];
    float s02 = g[8],  s32 = g[11];
    float s13 = g[13], s23 = g[14];

    /* Bilinear base from central 2x2 */
    float top = s11 + (s21 - s11) * fx;
    float bot = s12 + (s22 - s12) * fx;
    float base = top + (bot - top) * fy;

    /* 12-tap min/max anti-ringing neighborhood */
    float mn = fminf(fminf(s11, s21), fminf(s12, s22));
    float mx = fmaxf(fmaxf(s11, s21), fmaxf(s12, s22));

    /* Edge-directed Laplacian using outer 8 ring taps */
    float avg_outer = 0.125f * (s10 + s20 + s01 + s31 + s02 + s32 + s13 + s23);
    float edge_dx = fabsf(s21 - s11) + fabsf(s22 - s12);
    float edge_dy = fabsf(s12 - s11) + fabsf(s22 - s21);
    float edge = clampf((edge_dx + edge_dy) * 0.5f, 0.0f, 1.0f);
    float detail = (base - avg_outer) * (sharpness * 0.25f) * (1.0f - 0.5f * edge);
    return clampf(base + detail, mn, mx);
}

const char *STRATOS_QUAD_SGSR1_VS =
    "#version 300 es\n"
    "out vec2 v_uv;\n"
    "void main() {\n"
    "    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));\n"
    "    v_uv = p;\n"
    "    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);\n"
    "}\n";

/* Single-pass Qualcomm SGSR v1-style 12-tap edge-directed spatial upscale +
 * anti-ringing sharpening + 2.5 deg raised-cosine foveal inset alpha feathering. */
const char *STRATOS_QUAD_SGSR1_FS =
    "#version 300 es\n"
    "precision highp float;\n"
    "in vec2 v_uv;\n"
    "uniform highp sampler2D u_src;\n"
    "uniform ivec4 u_rect;\n"
    "uniform vec2 u_src_size;\n"
    "uniform vec2 u_dst_size;\n"
    "uniform int u_mode;\n"
    "uniform float u_feather;\n"
    "uniform float u_sharpness;\n"
    "uniform int u_opaque_eye;\n"
    "out vec4 out_color;\n"
    "\n"
    "float luma(vec3 c) {\n"
    "    return dot(c, vec3(0.299, 0.587, 0.114));\n"
    "}\n"
    "\n"
    "vec3 sample_sgsr1(vec2 uv) {\n"
    "    vec2 inv = 1.0 / u_src_size;\n"
    "    vec2 p = uv * u_src_size - 0.5;\n"
    "    vec2 base_px = floor(p);\n"
    "    vec2 f = p - base_px;\n"
    "    vec2 c_uv = (base_px + 0.5) * inv;\n"
    "    /* Central 2x2 taps */\n"
    "    vec3 s11 = texture(u_src, c_uv).rgb;\n"
    "    vec3 s21 = texture(u_src, c_uv + vec2(inv.x, 0.0)).rgb;\n"
    "    vec3 s12 = texture(u_src, c_uv + vec2(0.0, inv.y)).rgb;\n"
    "    vec3 s22 = texture(u_src, c_uv + vec2(inv.x, inv.y)).rgb;\n"
    "    /* Outer 8 cross/ring taps (12 taps total, matching SGSR v1 footprint) */\n"
    "    vec3 s10 = texture(u_src, c_uv + vec2(0.0, -inv.y)).rgb;\n"
    "    vec3 s20 = texture(u_src, c_uv + vec2(inv.x, -inv.y)).rgb;\n"
    "    vec3 s01 = texture(u_src, c_uv + vec2(-inv.x, 0.0)).rgb;\n"
    "    vec3 s31 = texture(u_src, c_uv + vec2(2.0 * inv.x, 0.0)).rgb;\n"
    "    vec3 s02 = texture(u_src, c_uv + vec2(-inv.x, inv.y)).rgb;\n"
    "    vec3 s32 = texture(u_src, c_uv + vec2(2.0 * inv.x, inv.y)).rgb;\n"
    "    vec3 s13 = texture(u_src, c_uv + vec2(0.0, 2.0 * inv.y)).rgb;\n"
    "    vec3 s23 = texture(u_src, c_uv + vec2(inv.x, 2.0 * inv.y)).rgb;\n"
    "    vec3 base = mix(mix(s11, s21, f.x), mix(s12, s22, f.x), f.y);\n"
    "    vec3 mn = min(min(s11, s21), min(s12, s22));\n"
    "    vec3 mx = max(max(s11, s21), max(s12, s22));\n"
    "    vec3 avg_outer = 0.125 * (s10 + s20 + s01 + s31 + s02 + s32 + s13 + s23);\n"
    "    float edge = clamp(0.5 * (abs(luma(s21) - luma(s11)) + abs(luma(s22) - luma(s12)) +\n"
    "                              abs(luma(s12) - luma(s11)) + abs(luma(s22) - luma(s21))), 0.0, 1.0);\n"
    "    vec3 detail = (base - avg_outer) * (u_sharpness * 0.25) * (1.0 - 0.5 * edge);\n"
    "    return clamp(base + detail, mn, mx);\n"
    "}\n"
    "\n"
    "float feather_alpha(vec2 uv) {\n"
    "    if (u_feather <= 0.0) return 1.0;\n"
    "    float d = min(min(uv.x, 1.0 - uv.x), min(uv.y, 1.0 - uv.y));\n"
    "    if (d >= u_feather) return 1.0;\n"
    "    if (d <= 0.0) return 0.0;\n"
    "    return 0.5 * (1.0 - cos(3.14159265 * (d / u_feather)));\n"
    "}\n"
    "\n"
    "void main() {\n"
    "    vec2 st = gl_FragCoord.xy / u_dst_size;\n"
    "    vec2 src_px = vec2(u_rect.xy) + vec2(st.x, 1.0 - st.y) * vec2(u_rect.zw);\n"
    "    vec2 uv = src_px / u_src_size;\n"
    "    vec3 rgb = (u_mode == 1) ? sample_sgsr1(uv) : texture(u_src, uv).rgb;\n"
    "    float a = (u_opaque_eye != 0) ? 1.0 : feather_alpha(st);\n"
    "    out_color = vec4(rgb, a);\n"
    "}\n";

#ifdef ANDROID
#include <android/log.h>
#include <poll.h>
#include <unistd.h>

#define SXR_LOG(...) __android_log_print(ANDROID_LOG_INFO, "StratosSGSR1", __VA_ARGS__)

static GLuint compile_stage(GLenum type, const char *src) {
    GLint ok = 0;
    GLuint s = glCreateShader(type);
    glShaderSource(s, 1, &src, NULL);
    glCompileShader(s);
    glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[512];
        glGetShaderInfoLog(s, sizeof(log), NULL, log);
        SXR_LOG("shader compile failed: %s", log);
        glDeleteShader(s);
        return 0;
    }
    return s;
}

int stratos_quad_sgsr1_init(struct stratos_quad_sgsr1_prog *p) {
    GLuint vs, fs, prog;
    GLint ok = 0;
    if (!p) return -1;
    p->program = 0;
    p->vao = 0;
    vs = compile_stage(GL_VERTEX_SHADER, STRATOS_QUAD_SGSR1_VS);
    fs = compile_stage(GL_FRAGMENT_SHADER, STRATOS_QUAD_SGSR1_FS);
    if (!vs || !fs) {
        if (vs) glDeleteShader(vs);
        if (fs) glDeleteShader(fs);
        return -1;
    }
    prog = glCreateProgram();
    glAttachShader(prog, vs);
    glAttachShader(prog, fs);
    glLinkProgram(prog);
    glDeleteShader(vs);
    glDeleteShader(fs);
    glGetProgramiv(prog, GL_LINK_STATUS, &ok);
    if (!ok) {
        SXR_LOG("program link failed");
        glDeleteProgram(prog);
        return -1;
    }
    p->program = prog;
    glGenVertexArrays(1, &p->vao);
    p->u_src = glGetUniformLocation(prog, "u_src");
    p->u_rect = glGetUniformLocation(prog, "u_rect");
    p->u_src_size = glGetUniformLocation(prog, "u_src_size");
    p->u_dst_size = glGetUniformLocation(prog, "u_dst_size");
    p->u_mode = glGetUniformLocation(prog, "u_mode");
    p->u_feather = glGetUniformLocation(prog, "u_feather");
    p->u_sharpness = glGetUniformLocation(prog, "u_sharpness");
    p->u_opaque_eye = glGetUniformLocation(prog, "u_opaque_eye");
    return 0;
}

void stratos_quad_sgsr1_destroy(struct stratos_quad_sgsr1_prog *p) {
    if (!p) return;
    if (p->vao) { glDeleteVertexArrays(1, &p->vao); p->vao = 0; }
    if (p->program) { glDeleteProgram(p->program); p->program = 0; }
}

int stratos_quad_sgsr1_draw(const struct stratos_quad_sgsr1_prog *p,
                            GLuint src_tex,
                            int src_w, int src_h,
                            const int32_t rect[4],
                            int dst_w, int dst_h,
                            int mode,
                            float feather_frac,
                            float sharpness,
                            int opaque_eye) {
    GLint prev_prog, prev_vao, prev_active, prev_tex, prev_vp[4];
    GLboolean blend, depth, cull, scissor;
    if (!p || !p->program || src_w <= 0 || src_h <= 0 || dst_w <= 0 || dst_h <= 0)
        return -1;

    glGetIntegerv(GL_CURRENT_PROGRAM, &prev_prog);
    glGetIntegerv(GL_VERTEX_ARRAY_BINDING, &prev_vao);
    glGetIntegerv(GL_ACTIVE_TEXTURE, &prev_active);
    glActiveTexture(GL_TEXTURE0);
    glGetIntegerv(GL_TEXTURE_BINDING_2D, &prev_tex);
    glGetIntegerv(GL_VIEWPORT, prev_vp);
    blend = glIsEnabled(GL_BLEND);
    depth = glIsEnabled(GL_DEPTH_TEST);
    cull = glIsEnabled(GL_CULL_FACE);
    scissor = glIsEnabled(GL_SCISSOR_TEST);

    glDisable(GL_BLEND);
    glDisable(GL_DEPTH_TEST);
    glDisable(GL_CULL_FACE);
    glDisable(GL_SCISSOR_TEST);
    glViewport(0, 0, dst_w, dst_h);
    glUseProgram(p->program);
    glBindVertexArray(p->vao);
    glBindTexture(GL_TEXTURE_2D, src_tex);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    glUniform1i(p->u_src, 0);
    glUniform4i(p->u_rect, rect[0], rect[1], rect[2], rect[3]);
    glUniform2f(p->u_src_size, (float)src_w, (float)src_h);
    glUniform2f(p->u_dst_size, (float)dst_w, (float)dst_h);
    glUniform1i(p->u_mode, mode);
    glUniform1f(p->u_feather, feather_frac);
    glUniform1f(p->u_sharpness, sharpness > 0.0f ? sharpness : 2.0f);
    glUniform1i(p->u_opaque_eye, opaque_eye);
    glDrawArrays(GL_TRIANGLES, 0, 3);

    glBindTexture(GL_TEXTURE_2D, (GLuint)prev_tex);
    glActiveTexture((GLenum)prev_active);
    glBindVertexArray((GLuint)prev_vao);
    glUseProgram((GLuint)prev_prog);
    glViewport(prev_vp[0], prev_vp[1], prev_vp[2], prev_vp[3]);
    if (blend) glEnable(GL_BLEND);
    if (depth) glEnable(GL_DEPTH_TEST);
    if (cull) glEnable(GL_CULL_FACE);
    if (scissor) glEnable(GL_SCISSOR_TEST);
    return 0;
}

static PFNEGLCREATESYNCKHRPROC p_eglCreateSyncKHR;
static PFNEGLWAITSYNCKHRPROC p_eglWaitSyncKHR;
static PFNEGLDESTROYSYNCKHRPROC p_eglDestroySyncKHR;
static PFNEGLDUPNATIVEFENCEFDANDROIDPROC p_eglDupNativeFenceFDANDROID;

static int load_egl_fences(void) {
    static int loaded;
    if (!loaded) {
        p_eglCreateSyncKHR = (PFNEGLCREATESYNCKHRPROC)eglGetProcAddress("eglCreateSyncKHR");
        p_eglWaitSyncKHR = (PFNEGLWAITSYNCKHRPROC)eglGetProcAddress("eglWaitSyncKHR");
        p_eglDestroySyncKHR = (PFNEGLDESTROYSYNCKHRPROC)eglGetProcAddress("eglDestroySyncKHR");
        p_eglDupNativeFenceFDANDROID =
            (PFNEGLDUPNATIVEFENCEFDANDROIDPROC)eglGetProcAddress("eglDupNativeFenceFDANDROID");
        loaded = (p_eglCreateSyncKHR && p_eglWaitSyncKHR &&
                  p_eglDestroySyncKHR && p_eglDupNativeFenceFDANDROID) ? 1 : -1;
    }
    return loaded > 0;
}

int stratos_egl_wait_acquire_fd(EGLDisplay dpy, int acquire_fd) {
    if (acquire_fd < 0) return 0;
    if (!load_egl_fences()) {
        struct pollfd pfd = { acquire_fd, POLLIN, 0 };
        int ready = poll(&pfd, 1, 50);
        close(acquire_fd);
        return ready > 0 && pfd.revents == POLLIN ? 0 : -1;
    }
    const EGLint attrs[] = { EGL_SYNC_NATIVE_FENCE_FD_ANDROID, acquire_fd, EGL_NONE };
    EGLSyncKHR sync = p_eglCreateSyncKHR(dpy, EGL_SYNC_NATIVE_FENCE_ANDROID, attrs);
    if (sync == EGL_NO_SYNC_KHR) {
        struct pollfd pfd = { acquire_fd, POLLIN, 0 };
        int ready = poll(&pfd, 1, 50);
        close(acquire_fd);
        return ready > 0 && pfd.revents == POLLIN ? 0 : -1;
    }
    EGLint waited = p_eglWaitSyncKHR(dpy, sync, 0);
    p_eglDestroySyncKHR(dpy, sync);
    return waited == EGL_TRUE ? 0 : -1;
}

int stratos_egl_export_release_fd(EGLDisplay dpy) {
    if (!load_egl_fences()) return -1;
    const EGLint attrs[] = { EGL_NONE };
    EGLSyncKHR sync = p_eglCreateSyncKHR(dpy, EGL_SYNC_NATIVE_FENCE_ANDROID, attrs);
    if (sync == EGL_NO_SYNC_KHR) return -1;
    glFlush(); /* ensure native fence fd is backed by a real kernel sync_file */
    int fd = p_eglDupNativeFenceFDANDROID(dpy, sync);
    p_eglDestroySyncKHR(dpy, sync);
    return fd;
}
#endif /* ANDROID */
