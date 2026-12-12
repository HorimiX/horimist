// The aerial haze's strength (TOTK_FOG_STRENGTH; docs/settings.md fog_strength). The game's composite pass, the full-screen
// draws that bring the lit G-buffer into the scene colour, ends each pixel with surface x T + in-scatter: T, the share
// of the surface's light that reaches the camera through the air, is the alpha of the texture at handle 0x2C (slot
// 18, a 1280x720 RGBA8 target at 1440p), and the light the air adds on the way is the texture at handle 0x2A (slot 17,
// R11G11B10F). Read from the SPIR-V of the 16 composite shaders in a 1.4.3 shader cache: each output channel is
// fma(lit, t18.a, t17.c) (for example the module of guest fs 6809cb4a8942b83d, ending at its color output's stores).
// vk_fog_patch scales both after each sample of those textures: the in-scatter times f, T raised toward 1 as
// 1 - (1 - T) f. So f = 1 is the game's haze, 0 none: the surface as lit, with no air in front of it. Only modules
// that read the composite's whole set of textures (handles 0x8, 0xA, 0x10, 0x12, 0x28, 0x2A, 0x2C, 0x40) are
// changed; the sky, the clouds and the transparent surfaces draw their own air elsewhere and keep it. The SPIR-V is
// changed in memory, after vk_hdr_shader_swap; at the default (100 %) nothing changes.
#include "gfx.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"

enum { OP_NAME = 5, OP_TYPE_FLOAT = 22, OP_TYPE_VECTOR = 23, OP_CONSTANT = 43, OP_CONSTANT_COMPOSITE = 44,
       OP_FUNCTION = 54, OP_LOAD = 61, OP_SAMPLED_IMAGE = 86, OP_SAMPLE_IMPLICIT = 87, OP_SAMPLE_EXPLICIT = 88,
       OP_FETCH = 95, OP_FADD = 129, OP_FMUL = 133 };

// The composite's texture variables, by name (fp_t_tcb_<handle in hex>, as the translator names them).
static const char *const SET[] = {"fp_t_tcb_8", "fp_t_tcb_A", "fp_t_tcb_10", "fp_t_tcb_12",
                                  "fp_t_tcb_28", "fp_t_tcb_2A", "fp_t_tcb_2C", "fp_t_tcb_40"};
enum { NSET = sizeof SET / sizeof *SET, IN_SCATTER = 5, TRANSMIT = 6 };

static float g_f = -1.0f;

static int name_is(const uint32_t *a, uint32_t len, const char *s) {
    size_t n = strlen(s);
    return (len - 2) * 4 >= n + 1 && !memcmp(a + 1, s, n + 1);
}

static int is_sample(uint32_t op) { return op == OP_SAMPLE_IMPLICIT || op == OP_SAMPLE_EXPLICIT || op == OP_FETCH; }

void vk_fog_patch(uint32_t **spirv, uint64_t *words) {
    if (g_f < 0.0f) {
        int s = cfg_int("TOTK_FOG_STRENGTH");
        g_f = (float)(s < 0 ? 0 : s > 100 ? 100 : s) / 100.0f;
        if (g_f < 1.0f) rt_log("fog: the composite's haze at %.0f%%", g_f * 100.0f);
    }
    if (!*spirv || *words < 5 || g_f >= 1.0f) return;
    const uint32_t *w = *spirv;
    uint64_t n = *words;
    uint32_t var[NSET] = {0}, tfloat = 0, tvec4 = 0, bound = w[3];
    // id -> 1 + which of the two textures it holds (the variable's load, or a sampled image made from it)
    uint8_t *src = calloc(bound, 1);
    if (!src) return;
    uint64_t first_fn = 0;
    int samples = 0;
    for (uint64_t i = 5; i < n;) {   // first pass: the variables and types, and which samples read the two textures
        uint32_t op = w[i] & 0xffff, len = w[i] >> 16;
        if (!len || i + len > n) goto out;
        const uint32_t *a = w + i + 1;
        if (op == OP_NAME && len >= 3)
            for (int k = 0; k < NSET; k++)
                if (name_is(a, len, SET[k])) var[k] = a[0];
        if (op == OP_TYPE_FLOAT && len == 3 && a[1] == 32) tfloat = a[0];
        else if (op == OP_TYPE_VECTOR && len == 4 && a[1] == tfloat && tfloat && a[2] == 4) tvec4 = a[0];
        else if (op == OP_FUNCTION && !first_fn) first_fn = i;
        else if (op == OP_LOAD && len >= 4 && a[1] < bound) {
            if (var[IN_SCATTER] && a[2] == var[IN_SCATTER]) src[a[1]] = 1;
            if (var[TRANSMIT] && a[2] == var[TRANSMIT]) src[a[1]] = 2;
        } else if (op == OP_SAMPLED_IMAGE && len >= 5 && a[1] < bound && a[2] < bound && src[a[2]])
            src[a[1]] = src[a[2]];
        else if (is_sample(op) && len >= 5 && a[2] < bound && src[a[2]] && a[0] == tvec4 && tvec4)
            samples++;
        i += len;
    }
    for (int k = 0; k < NSET; k++)
        if (!var[k]) samples = 0;   // not the composite
    if (!samples || !first_fn) goto out;
    // second pass: copy; before the first function the constants (f, 1, 0, 1 - f and three vec4s); after each sample
    // of the in-scatter a multiply by (f, f, f, f), after each of the transmittance a multiply by (1, 1, 1, f) and an
    // add of (0, 0, 0, 1 - f). The last instruction takes over the sample's result id.
    uint64_t m = n + 4 * 4 + 7 * 3 + 9 * (uint64_t)samples;
    uint32_t *o = malloc(m * 4);
    if (!o) goto out;
    uint32_t next = bound, cf = next++, c1 = next++, c0 = next++, cr = next++;
    uint32_t vscat = next++, vmul = next++, vadd = next++;
    float vals[4] = {g_f, 1.0f, 0.0f, 1.0f - g_f};
    uint32_t ids[4] = {cf, c1, c0, cr};
    uint64_t j = 0;
    for (uint64_t i = 0; i < n;) {
        if (i < 5) {
            o[j++] = w[i++];
            continue;
        }
        if (i == first_fn) {
            for (int k = 0; k < 4; k++) {
                uint32_t bits;
                memcpy(&bits, &vals[k], 4);
                o[j++] = 4u << 16 | OP_CONSTANT, o[j++] = tfloat, o[j++] = ids[k], o[j++] = bits;
            }
            uint32_t comp[3][4] = {{cf, cf, cf, cf}, {c1, c1, c1, cf}, {c0, c0, c0, cr}}, vid[3] = {vscat, vmul, vadd};
            for (int k = 0; k < 3; k++) {
                o[j++] = 7u << 16 | OP_CONSTANT_COMPOSITE, o[j++] = tvec4, o[j++] = vid[k];
                for (int c = 0; c < 4; c++) o[j++] = comp[k][c];
            }
        }
        uint32_t op = w[i] & 0xffff, len = w[i] >> 16;
        const uint32_t *a = w + i + 1;
        memcpy(o + j, w + i, len * 4);
        int which = is_sample(op) && len >= 5 && a[2] < bound && a[0] == tvec4 ? src[a[2]] : 0;
        if (which == 1) {
            uint32_t res = a[1], fresh = next++;
            o[j + 2] = fresh;
            j += len;
            o[j++] = 5u << 16 | OP_FMUL, o[j++] = tvec4, o[j++] = res, o[j++] = fresh, o[j++] = vscat;
        } else if (which == 2) {
            uint32_t res = a[1], fresh = next++, mid = next++;
            o[j + 2] = fresh;
            j += len;
            o[j++] = 5u << 16 | OP_FMUL, o[j++] = tvec4, o[j++] = mid, o[j++] = fresh, o[j++] = vmul;
            o[j++] = 5u << 16 | OP_FADD, o[j++] = tvec4, o[j++] = res, o[j++] = mid, o[j++] = vadd;
        } else
            j += len;
        i += len;
    }
    o[3] = next;
    free(*spirv);
    *spirv = o;
    *words = j;
    static volatile int32_t patched;
    int c = plat_inc32(&patched);
    if (c <= 3 || c % 10 == 0) rt_log("fog: %d haze samples scaled in a composite shader (%d so far)", samples, c);
out:
    free(src);
}
