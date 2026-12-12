// Draw distance above 100 % (TOTK_DRAW_DISTANCE, resolution.c res_draw_distance_live does the part below 100): the
// distances at which the game creates and shows its actors. RSDB/ActorInfo.Product.<ver>.rstbl.byml.zs gives about
// 14,000 actors a DisplayRadius (shown within it, 45 m to several km) and a LoadRadius (created within it, mostly
// DisplayRadius + 100 m), and a few actor packs carry their own ActorSystem/LifeCondition with the same keys. Both are
// BYML documents the game decodes through its zstd decoder, which runs on the host (ov_zstd.c); right after a decode,
// draw_distance_byml multiplies every float DisplayRadius and LoadRadius of a BYML by draw_distance / 100. CalcRadius
// (where actors update) and the create / delete offsets are left: more actors updating costs CPU without showing more.
// Actors with a far stand-in (ActorInfo has a row "<name>_Far" too, by __RowId: 2,650 in 1.4.3, cave entrances, ruins, Death Mountain's
// plume) keep their own radii: the game shows the stand-in once the actor itself is loaded no more, and the actor's
// model only draws within its own range, so a near actor loaded 4 times further hid its stand-in and drew nothing
// either (draw_distance 400 on 1.4.3: Death Mountain's smoke and a farmhouse in Hyrule Field gone). Their stand-ins
// are scaled, so they now reach further.
// The tables are read when the game loads them, so a change applies at the next start. Measured on 1.4.3 only; the
// structure is generic BYML, so another version with the same keys gets the same treatment.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"

static float factor(void) {
    static float k = -1;
    if (k < 0) {
        int pct = cfg_int("TOTK_DRAW_DISTANCE");
        const char *ar = cfg_get("TOTK_ACTOR_RADIUS");   // percent: the radii alone, apart from the rest of draw_distance
        if (ar && *ar) pct = atoi(ar);
        k = pct > 100 ? (pct > 400 ? 4.0f : pct / 100.0f) : 1.0f;
        if (k > 1) rt_log("draw distance: actors' DisplayRadius and LoadRadius times %.2f (TOTK_DRAW_DISTANCE=%d)", k, pct);
    }
    return k;
}

typedef struct {
    uint8_t *p;
    size_t n;
    int key_display, key_load, key_name;
    uint32_t strs;   // the string table
    uint64_t *far;   // FNV-1a hashes of the names that have a "<name>_Far" row; FAR_SLOTS slots, 0 free
    float k;
    uint8_t *done;   // one bit per 4 bytes: a value already scaled (a BYML may share a node)
    unsigned scaled;
} Walk;

static uint32_t rd32(const Walk *w, size_t at) {
    uint32_t v;
    memcpy(&v, w->p + at, 4);
    return v;
}

#define FAR_SLOTS 8192u
static uint64_t name_hash(const char *s, size_t len) {
    uint64_t h = 1469598103934665603ull;
    for (size_t i = 0; i < len; i++) h = (h ^ (uint8_t)s[i]) * 1099511628211ull;
    return h ? h : 1;
}

// The __RowId string of row dictionary `off` (the actor's name; a far stand-in's ends in "_Far"), NULL when none.
static const char *row_name(const Walk *w, size_t off, size_t *len) {
    if (w->key_name < 0 || !w->strs || off + 4 > w->n || w->p[off] != 0xC1) return NULL;
    uint32_t count = rd32(w, off) >> 8, ns = rd32(w, w->strs) >> 8;
    if (off + 4 + 8ull * count > w->n) return NULL;
    for (uint32_t i = 0; i < count; i++) {
        size_t e = off + 4 + 8ull * i;
        if ((int)(rd32(w, e) & 0xffffff) != w->key_name || w->p[e + 3] != 0xA0) continue;
        uint32_t idx = rd32(w, e + 4);
        if (idx >= ns || w->strs + 4 + 4ull * idx + 4 > w->n) return NULL;
        size_t at = w->strs + rd32(w, w->strs + 4 + 4ull * idx);
        if (at >= w->n) return NULL;
        const char *s = (const char *)w->p + at;
        const char *z = memchr(s, 0, w->n - at);
        if (!z) return NULL;
        *len = (size_t)(z - s);
        return s;
    }
    return NULL;
}

static int far_has(const Walk *w, uint64_t h) {
    for (uint32_t i = (uint32_t)h & (FAR_SLOTS - 1), k = 0; k < FAR_SLOTS && w->far[i]; i = (i + 1) & (FAR_SLOTS - 1), k++)
        if (w->far[i] == h) return 1;
    return 0;
}

static void far_add(Walk *w, uint64_t h) {
    for (uint32_t i = (uint32_t)h & (FAR_SLOTS - 1), k = 0; k < FAR_SLOTS; i = (i + 1) & (FAR_SLOTS - 1), k++)
        if (!w->far[i] || w->far[i] == h) { w->far[i] = h; return; }
}

static void node(Walk *w, size_t off, int depth) {
    if (depth > 24 || off + 4 > w->n) return;
    uint8_t type = w->p[off];
    uint32_t count = rd32(w, off) >> 8;
    if (type == 0xC0) {   // array: count type bytes, padded to 4, then count values
        size_t vo = off + 4 + ((count + 3u) & ~3u);
        if (vo + 4ull * count > w->n) return;
        for (uint32_t i = 0; i < count; i++) {
            uint8_t t = w->p[off + 4 + i];
            if (t == 0xC0 || t == 0xC1) node(w, rd32(w, vo + 4ull * i), depth + 1);
        }
    } else if (type == 0xC1) {   // dictionary: entries of a 24-bit key index, a type byte and a value
        if (off + 4 + 8ull * count > w->n) return;
        size_t len = 0;
        const char *name = w->far ? row_name(w, off, &len) : NULL;
        if (name && far_has(w, name_hash(name, len))) return;   // an actor with a far stand-in keeps its radii
        for (uint32_t i = 0; i < count; i++) {
            size_t e = off + 4 + 8ull * i;
            int key = (int)(rd32(w, e) & 0xffffff);
            uint8_t t = w->p[e + 3];
            if (t == 0xD2 && (key == w->key_display || key == w->key_load)) {
                size_t at = e + 4, bit = at / 4;
                if (w->done[bit / 8] & (1u << (bit % 8))) continue;
                w->done[bit / 8] |= (uint8_t)(1u << (bit % 8));
                float f;
                memcpy(&f, w->p + at, 4);
                if (f > 0 && f < 1e6f) {
                    f *= w->k;
                    memcpy(w->p + at, &f, 4);
                    w->scaled++;
                }
            } else if (t == 0xC0 || t == 0xC1) {
                node(w, rd32(w, e + 4), depth + 1);
            }
        }
    }
}

// A decoded file of n bytes at p (guest memory, the game's own output buffer).
void draw_distance_byml(uint8_t *p, size_t n) {
    if (n < 16 || p[0] != 'Y' || p[1] != 'B') return;
    float k = factor();
    if (k <= 1) return;
    Walk w = {.p = p, .n = n, .key_display = -1, .key_load = -1, .key_name = -1, .k = k};
    uint32_t kt = rd32(&w, 4), root = rd32(&w, 12);
    if (!kt || kt + 4 > n || p[kt] != 0xC2) return;   // the key table is a string table
    uint32_t nk = rd32(&w, kt) >> 8;
    if (kt + 4 + 4ull * nk > n) return;
    for (uint32_t i = 0; i < nk; i++) {
        uint32_t o = rd32(&w, kt + 4 + 4ull * i);
        if (kt + o >= n) return;
        const char *s = (const char *)p + kt + o;
        size_t room = n - (kt + o);
        if (room > 14 && !memcmp(s, "DisplayRadius", 14)) w.key_display = (int)i;
        else if (room > 11 && !memcmp(s, "LoadRadius", 11)) w.key_load = (int)i;
        else if (room > 8 && !memcmp(s, "__RowId", 8)) w.key_name = (int)i;   // "<name>" or "<name>_Far"
    }
    if (w.key_display < 0 && w.key_load < 0) return;
    if (!root || root >= n) return;
    w.done = calloc(n / 32 + 1, 1);
    if (!w.done) return;
    // A table of rows with names (ActorInfo): first the names that have a "_Far" row
    unsigned kept = 0;
    w.strs = rd32(&w, 8);
    if (w.key_name >= 0 && w.strs && w.strs + 4 <= n && p[w.strs] == 0xC2 && p[root] == 0xC0 && (w.far = calloc(FAR_SLOTS, 8))) {
        uint32_t count = rd32(&w, root) >> 8;
        size_t vo = root + 4 + ((count + 3u) & ~3u);
        for (uint32_t i = 0; vo + 4ull * count <= n && i < count; i++) {
            size_t len = 0;
            const char *nm = p[root + 4 + i] == 0xC1 ? row_name(&w, rd32(&w, vo + 4ull * i), &len) : NULL;
            if (nm && len > 4 && !memcmp(nm + len - 4, "_Far", 4)) far_add(&w, name_hash(nm, len - 4)), kept++;
        }
    }
    node(&w, root, 0);
    free(w.far);
    free(w.done);
    if (w.scaled) rt_log("draw distance: %u actor radii scaled in a %zu-byte table, %u actors with a far stand-in kept", w.scaled, n, kept);
}

// ---- memory shortage watch (TOTK_TRACE=perf or draw_distance above 100; 1.4.3 only): what makes the game start its
// panic Blood Moon. Read at each present from fixed 1.4.3 globals, without writing anything:
//  - the request: bit 0x80000 of [[main+0x395dc20]] + 0x60, which SeqExecuteRequestBloodyMoonIfMemoryShortage
//    (main+0x1fdc8cc) sets when the shortage flags are not 0;
//  - the texture loader's failure flag, bit 0 of [[main+0x395dc78]] + 0x17c (main+0x52ddd0 sets it, main+0x1fd32ec turns
//    it into shortage bit 0x40 and clears it);
//  - the terrain loader's failure flag, [[[[main+0x396a958]] + 0x20] + 0x38] + 0x68 == 1 (main+0x288f8a4; shortage bits
//    0x10 and 0x8);
//  - the count main+0x1fd32ec compares with 364 (0x16c) for shortage bit 0x20, [[main+0x395dbd0]] + 0x3c.
// The two failure flags live only until the shortage pass clears them, so a present may miss one; the request bit and
// the game's own "メモリ確保失敗" lines do not miss.
#define MAIN 0x7000000000ull
static uint64_t rd64(uint64_t a) { return a ? *(volatile uint64_t *)(uintptr_t)a : 0; }
static uint64_t rt_mem_alias_used(void) {
    uint64_t u, r;
    mem_alias_usage(&u, &r);
    return u;
}
static uint32_t rd32g(uint64_t a) { return a ? *(volatile uint32_t *)(uintptr_t)a : 0; }

// The shortage manager's flag bits, as main+0x1fd32ec raises them: what each one was seen to mean, "bit N" for the others
static void shortage_names(char *o, size_t n, uint32_t f) {
    static const struct { uint32_t bit; const char *name; } k[] = {
        {0x8, "0x8 NinVirtualAddressHeap nearly full or a load into it failed"},
        {0x10, "0x10 resource load failure"},
        {0x20, "0x20 count at 364"},
        {0x40, "0x40 texture load failure"},
    };
    size_t at = 0;
    o[0] = 0;
    if (!f) { snprintf(o, n, "none"); return; }
    for (int b = 0; b < 16 && at + 1 < n; b++) {
        if (!(f >> b & 1)) continue;
        const char *nm = NULL;
        for (size_t i = 0; i < sizeof k / sizeof k[0]; i++)
            if (k[i].bit == 1u << b) nm = k[i].name;
        int w = nm ? snprintf(o + at, n - at, "%s%s", at ? ", " : "", nm)
                   : snprintf(o + at, n - at, "%s%#x", at ? ", " : "", 1u << b);
        if (w < 0) break;
        at += (size_t)w;
    }
}

void draw_distance_memory_poll(uint64_t frame) {
    static int on = -1;
    if (on < 0) on = rt_game_version == 143 && (factor() > 1 || (rt_trace & RT_TRACE_PERF));
    if (!on) return;
    static uint64_t last_log, requests, tex_seen, terrain_seen;
    static uint32_t count_max, prev_req;
    static uint64_t alias_max;
    uint64_t mgr = rd64(rd64(MAIN + 0x395dc20));
    uint32_t req = mgr ? rd32g(mgr + 0x60) & 0x80000u : 0;
    uint64_t texo = rd64(rd64(MAIN + 0x395dc78));
    uint32_t tex = texo ? rd32g(texo + 0x17c) & 1u : 0;
    uint64_t t = rd64(rd64(MAIN + 0x396a958));
    t = t ? rd64(t + 0x20) : 0;
    t = t ? rd64(t + 0x38) : 0;
    uint32_t terrain = t ? rd32g(t + 0x68) == 1 : 0;
    // NinVirtualAddressHeap's state: bit 7 of the u16 at +0x10 is "nearly full", which main+0x1fd32ec turns into
    // shortage bit 0x8 (observed 0x66 -> 0xa6 at draw_distance 200)
    uint32_t va_full = t ? (*(volatile uint16_t *)(uintptr_t)(t + 0x10) >> 7) & 1u : 0;
    static uint32_t prev_va_full;
    static uint64_t va_full_frames;
    va_full_frames += va_full;
    if (va_full != prev_va_full)
        rt_log("mem: NinVirtualAddressHeap %s at frame %llu (physical memory %llu MiB in use)",
               va_full ? "reports itself nearly full" : "no longer reports itself nearly full", (unsigned long long)frame,
               (unsigned long long)(rt_mem_alias_used() >> 20));
    prev_va_full = va_full;
    uint64_t co = rd64(rd64(MAIN + 0x395dbd0));
    uint32_t count = co ? rd32g(co + 0x3c) : 0;
    if (count > count_max) count_max = count;
    uint64_t alias_used, alias_room;
    mem_alias_usage(&alias_used, &alias_room);
    if (alias_used > alias_max) alias_max = alias_used;
    tex_seen += tex, terrain_seen += terrain;
    // The shortage manager's flags (u16 at +0x218), when the shortlog patch set left its address on page +168
    uint8_t *page = rt_patch_page();
    uint64_t smgr = page ? *(volatile uint64_t *)(page + 168) : 0;
    uint32_t sflags = smgr >= 0x10000 && smgr < (1ull << 39) ? *(volatile uint16_t *)(uintptr_t)(smgr + 0x218) : 0;
    static uint32_t prev_sflags;
    // The actor creation slots (patches-v143.txt, set slots): the table's size, and the fewest free over the minute
    uint32_t slots = rd32g(MAIN + 0x3ad6db0), slots_free = rd32g(MAIN + 0x3ad6d88);
    static uint32_t slots_seen, slots_free_min = ~0u;
    if (slots && slots != slots_seen) rt_log("mem: actor creation slots: %u", slots), slots_seen = slots;
    if (slots && slots_free < slots_free_min) slots_free_min = slots_free;
    // gsys's model LOD mode (patches-v143.txt, set lodscale): the byte at main+0x3acdef8 picks the linear depth way (set)
    // or the projected size table (clear); logged when it changes, so a lod_distance test knows which sites ran
    uint32_t lod_mode = rd32g(MAIN + 0x3acdef8) & 0xffu;
    static uint32_t lod_mode_seen = ~0u;
    if (lod_mode != lod_mode_seen) rt_log("gfx: model LOD mode byte %u (%s)", lod_mode, lod_mode ? "linear on depth" : "projected size table"), lod_mode_seen = lod_mode;
    if (sflags != prev_sflags) {
        char names[160];
        shortage_names(names, sizeof names, sflags);
        rt_log("mem: shortage flags %#x -> %#x at frame %llu (%s)", prev_sflags, sflags, (unsigned long long)frame, names);
        prev_sflags = sflags;
    }
    if (req && !prev_req) {
        requests++;
        char names[160];
        shortage_names(names, sizeof names, sflags);
        rt_log("mem: the game asks for its memory shortage Blood Moon at frame %llu (shortage flags %#x: %s; texture load "
               "failure %s, resource load failure %s, count %u of 364; tex_heap_extra_mb and va_heap_extra_mb give room)",
               (unsigned long long)frame, sflags, names, tex ? "pending" : "not pending", terrain ? "pending" : "not pending",
               count);
    }
    prev_req = req;
    uint64_t now = kern_now_ns();
    if (!last_log) last_log = now;
    if (now - last_log >= 60000000000ull) {
        rt_log("mem: shortage watch over the last minute: Blood Moon requests %llu, texture load failures seen %llu, resource "
               "load failures seen %llu, count peak %u of 364; NinVirtualAddressHeap physical memory peak %llu of %llu MiB "
               "(va_heap_extra_mb), nearly full %llu frames", (unsigned long long)requests, (unsigned long long)tex_seen,
               (unsigned long long)terrain_seen, count_max, (unsigned long long)(alias_max >> 20),
               (unsigned long long)(alias_room >> 20), (unsigned long long)va_full_frames);
        if (slots) rt_log("mem: actor creation slots over the last minute: fewest free %u of %u (actor_slots)", slots_free_min,
                          slots);
        slots_free_min = ~0u;
        requests = tex_seen = terrain_seen = 0, count_max = 0, alias_max = 0, va_full_frames = 0, last_log = now;
    }
}
