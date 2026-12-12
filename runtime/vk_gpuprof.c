// Profiling aids for players and developers (docs/profiling-guide.fr.md), all off by default:
//
//  - TOTK_FRAME_CSV (frame_csv): one CSV row per presented frame with its interval, the render thread's waits, the
//    replay time and the GPU time that completed during it; at exit a summary (mean fps, 1% and 0.1% lows,
//    percentiles, worst frame, stutters) goes to the log and next to the CSV. 1 writes perf/frames-<date>.csv beside
//    the exe; any other value is the CSV path.
//  - TOTK_GPU_PASS_TIMES (gpu_pass_times): a timestamp pair around every render pass and dispatch of the replay, at
//    the pass marks (vk.h vk_pass_mark_begin). Sampled frames go to <csv prefix>-passes.csv (one row per pass), and at
//    exit every pass shape (kind, size, formats, first shaders) is ranked by its total GPU time in
//    <prefix>-pass-summary.csv. 1 samples every 30th frame, N every Nth, "all" every frame.
//  - TOTK_GPU_LABELS (gpu_labels): VK_EXT_debug_utils labels around the same passes and dispatches, named by size,
//    attachment formats and shader ids, so Nsight Graphics, Nsight Systems and RenderDoc show a readable event list.
//
// Both GPU parts ride on the pass marks: vk_crumbs.c vk_pass_mark_cmd calls vk_gpuprof_mark_cmd on the thread that
// records the command buffer (the recorder thread when it owns it, vk_rec.h), in order with the replay's commands. The
// begin mark is emitted after the replay filled the mark's record (vk_pass_mark_open), so the label can name it.
// The query and label commands are called through device function pointers, never through the recorder's macros.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "nvn_api.h"
#include "vk.h"
#include "platform/platform.h"

int vk_gpuprof_on;   // labels or pass times: the pass marks must be made

static int labels_on, times_on;
static unsigned sample_every;   // pass times: frames between two sampled frames (1: every frame)

static PFN_vkCmdBeginDebugUtilsLabelEXT label_begin;
static PFN_vkCmdEndDebugUtilsLabelEXT label_end;
static PFN_vkCmdResetQueryPool reset_qp;
static PFN_vkCmdWriteTimestamp2 write_ts;
static VkQueryPool qpool;
static double ts_period;   // ns per tick
static uint64_t ts_mask;

// Per mark slot (id & (VK_PASS_MARKS - 1)): the present count when the mark was opened, and whether its begin
// timestamp was written (a mark opened while times were off has none).
static uint64_t slot_frame[VK_PASS_MARKS];
static uint32_t slot_id[VK_PASS_MARKS];

static int want(const char *key) {
    const char *e = cfg_get(key);
    return e && *e && strcmp(e, "0") != 0;
}

int vk_gpuprof_want_debug_utils(void) { return want("TOTK_GPU_LABELS"); }

// ---- names

static const char *fmt_name(VkFormat f) {
    switch (f) {
    case VK_FORMAT_UNDEFINED: return "-";
    case VK_FORMAT_R8_UNORM: return "r8";
    case VK_FORMAT_R8G8_UNORM: return "rg8";
    case VK_FORMAT_R8G8B8A8_UNORM: return "rgba8";
    case VK_FORMAT_R8G8B8A8_SRGB: return "rgba8srgb";
    case VK_FORMAT_B8G8R8A8_UNORM: return "bgra8";
    case VK_FORMAT_B8G8R8A8_SRGB: return "bgra8srgb";
    case VK_FORMAT_A2B10G10R10_UNORM_PACK32: return "rgb10a2";
    case VK_FORMAT_B10G11R11_UFLOAT_PACK32: return "r11g11b10f";
    case VK_FORMAT_R16_SFLOAT: return "r16f";
    case VK_FORMAT_R16G16_SFLOAT: return "rg16f";
    case VK_FORMAT_R16G16B16A16_SFLOAT: return "rgba16f";
    case VK_FORMAT_R16_UNORM: return "r16";
    case VK_FORMAT_R16G16_UNORM: return "rg16";
    case VK_FORMAT_R16G16B16A16_UNORM: return "rgba16";
    case VK_FORMAT_R32_SFLOAT: return "r32f";
    case VK_FORMAT_R32G32_SFLOAT: return "rg32f";
    case VK_FORMAT_R32G32B32A32_SFLOAT: return "rgba32f";
    case VK_FORMAT_R32_UINT: return "r32u";
    case VK_FORMAT_R8_UINT: return "r8u";
    case VK_FORMAT_D16_UNORM: return "d16";
    case VK_FORMAT_D32_SFLOAT: return "d32f";
    case VK_FORMAT_D24_UNORM_S8_UINT: return "d24s8";
    case VK_FORMAT_D32_SFLOAT_S8_UINT: return "d32fs8";
    case VK_FORMAT_S8_UINT: return "s8";
    default: return NULL;
    }
}

static int put_fmt(char *o, size_t size, VkFormat f) {
    const char *n = fmt_name(f);
    return n ? snprintf(o, size, "%s", n) : snprintf(o, size, "f%d", (int)f);
}

static unsigned long long shader_id(const GfxShader *s) {   // the first 8 bytes of its input id (vk_crumbs.c describe_mark)
    if (!s) return 0;
    const uint8_t *iid = gfx_shader_input_id(s);
    unsigned long long v = 0;
    for (int i = 0; i < 8; i++) v = v << 8 | iid[i];
    return v;
}

// A short name for a pass or dispatch: "P12 1920x1080 rgba8,rgba16f+d32f vs:.. fs:..". The shader ids are the first
// draw's (vk_exec.c vk_exec_pass_begin) and, with the input ids of TOTK_DUMP and the shader cache, identify the pass.
static void mark_name(const VkPassMark *m, char *o, size_t size) {
    if (m->kind == VK_MARK_DISPATCH) {
        snprintf(o, size, "CS%u %ux%ux%u cs:%012llx", m->step, m->w, m->h, m->d, shader_id(m->first[0]) >> 16);
        return;
    }
    size_t n = (size_t)snprintf(o, size, "P%u %ux%u%s", m->step, m->w, m->h, m->d > 1 ? "xL" : "");
    for (int i = 0; i < m->ncolor && i < 8 && n + 1 < size; i++) {
        n += (size_t)snprintf(o + n, size - n, i ? "," : " ");
        if (n < size) n += (size_t)put_fmt(o + n, size - n, m->color[i]);
    }
    if (m->depth != VK_FORMAT_UNDEFINED && n + 1 < size) {
        n += (size_t)snprintf(o + n, size - n, m->ncolor ? "+" : " ");
        if (n < size) n += (size_t)put_fmt(o + n, size - n, m->depth);
    }
    if (n + 1 < size)
        snprintf(o + n, size - n, " vs:%012llx fs:%012llx", shader_id(m->first[0]) >> 16, shader_id(m->first[1]) >> 16);
}

// ---- the commands (recording thread of cb, in order with the replay's own)

void vk_gpuprof_mark_cmd(VkCommandBuffer cb, uint32_t id, int end) {
    uint32_t s = id & (VK_PASS_MARKS - 1);
    const VkPassMark *m = vk_pass_mark_record(id);
    if (labels_on) {
        if (!end) {
            char name[160];
            if (m) mark_name(m, name, sizeof name);
            else snprintf(name, sizeof name, "mark %u", id);
            float col[4] = {0.25f, 0.6f, 1.0f, 1.0f};
            if (m && m->kind == VK_MARK_DISPATCH) col[0] = 1.0f, col[1] = 0.6f, col[2] = 0.2f;
            VkDebugUtilsLabelEXT l = {.sType = VK_STRUCTURE_TYPE_DEBUG_UTILS_LABEL_EXT, .pLabelName = name,
                                      .color = {col[0], col[1], col[2], col[3]}};
            label_begin(cb, &l);
        } else
            label_end(cb);
    }
    if (times_on) {
        if (!end) {
            reset_qp(cb, qpool, 2 * s, 2);   // outside a render pass: the begin mark precedes vkCmdBeginRendering
            write_ts(cb, VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, qpool, 2 * s);
            __atomic_store_n(&slot_id[s], id, __ATOMIC_RELEASE);
        } else if (__atomic_load_n(&slot_id[s], __ATOMIC_ACQUIRE) == id)
            write_ts(cb, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, qpool, 2 * s + 1);
    }
}

// Replay thread, as a mark opens: the frame it belongs to.
void vk_gpuprof_mark_opened(uint32_t id) {
    if (times_on) slot_frame[id & (VK_PASS_MARKS - 1)] = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED);
}

// ---- pass times: reading and the files

static FILE *pass_csv;
static char prefix[PLAT_PATH_MAX];   // the CSV path without ".csv": the pass files take its name
static uint32_t rd_next = 1;         // next mark id to read
static uint64_t lost, read_n;

#define SIG_N 2048
typedef struct {
    uint64_t key;
    uint8_t kind, ncolor;
    uint32_t w, h, d;
    VkFormat color[8], depth;
    unsigned long long vs, fs;
    uint64_t n, total_ns, max_ns;
    char name[160];
} Sig;
static Sig *sigs;
static int nsig;

static uint64_t sig_key(const VkPassMark *m) {
    uint64_t h = 1469598103934665603ull;
#define MIX(v) (h = (h ^ (uint64_t)(v)) * 1099511628211ull)
    MIX(m->kind), MIX(m->w), MIX(m->h), MIX(m->d), MIX(m->ncolor), MIX(m->depth);
    for (int i = 0; i < m->ncolor && i < 8; i++) MIX(m->color[i]);
    MIX(shader_id(m->first[0])), MIX(shader_id(m->first[1]));
#undef MIX
    return h ? h : 1;
}

static void sig_add(const VkPassMark *m, uint64_t ns) {
    if (!sigs) return;
    uint64_t k = sig_key(m);
    uint32_t i = (uint32_t)(k % SIG_N);
    for (int probe = 0; probe < SIG_N; probe++, i = (i + 1) % SIG_N) {
        Sig *s = &sigs[i];
        if (s->key == k) {
            s->n++, s->total_ns += ns;
            if (ns > s->max_ns) s->max_ns = ns;
            return;
        }
        if (!s->key) {
            if (nsig >= SIG_N * 3 / 4) return;   // full: later shapes go uncounted
            nsig++;
            s->key = k, s->kind = m->kind, s->ncolor = m->ncolor, s->w = m->w, s->h = m->h, s->d = m->d;
            memcpy(s->color, m->color, sizeof s->color);
            s->depth = m->depth, s->vs = shader_id(m->first[0]), s->fs = shader_id(m->first[1]);
            s->n = 1, s->total_ns = s->max_ns = ns;
            mark_name(m, s->name, sizeof s->name);
            return;
        }
    }
}

// Render thread, once per present: the marks whose submission completed. Stops at the first mark not finished.
static void read_marks(void) {
    VkCtx *c = vk_ctx();
    if (!c || !qpool) return;
    uint32_t made = vk_pass_marks_made();
    uint64_t done = vk_sync_fence_done();
    if (made - rd_next > VK_PASS_MARKS / 2) {   // fell behind: the ring took those slots
        uint32_t skip = made - VK_PASS_MARKS / 4;
        lost += skip - rd_next;
        rd_next = skip;
    }
    for (; (int32_t)(made - rd_next) >= 0; rd_next++) {
        uint32_t id = rd_next, s = id & (VK_PASS_MARKS - 1);
        const VkPassMark *m = vk_pass_mark_record(id);
        if (!m || __atomic_load_n(&slot_id[s], __ATOMIC_ACQUIRE) != id) { lost++; continue; }
        if (m->fence > done) break;
        if (m->draws == UINT32_MAX) break;   // its end is not recorded yet
        uint64_t v[4];
        VkResult r = vkGetQueryPoolResults(c->device, qpool, 2 * s, 2, sizeof v, v, 2 * sizeof v[0],
                                           VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WITH_AVAILABILITY_BIT);
        if (r != VK_SUCCESS || !v[1] || !v[3]) { lost++; continue; }
        uint64_t a = v[0] & ts_mask, b = v[2] & ts_mask;
        if (b < a) { lost++; continue; }
        uint64_t ns = (uint64_t)((double)(b - a) * ts_period);
        read_n++;
        sig_add(m, ns);
        uint64_t fr = slot_frame[s];
        if (pass_csv && (sample_every <= 1 || fr % sample_every == 0)) {
            char name[160];
            mark_name(m, name, sizeof name);
            fprintf(pass_csv, "%llu,%llu,%s,%u,%u,%u,%u,%u,%.3f,\"%s\"\n", (unsigned long long)fr,
                    (unsigned long long)m->fence, m->kind == VK_MARK_DISPATCH ? "dispatch" : "pass", m->step, m->w, m->h,
                    m->d, m->kind == VK_MARK_DISPATCH ? 0 : m->draws, ns / 1000.0, name);
        }
    }
}

static int cmp_sig(const void *a, const void *b) {
    const Sig *x = a, *y = b;
    return x->total_ns < y->total_ns ? 1 : x->total_ns > y->total_ns ? -1 : 0;
}

static void write_pass_summary(uint64_t frames) {
    if (!sigs || !nsig) return;
    Sig *list = malloc(sizeof *list * (size_t)nsig);
    if (!list) return;
    int n = 0;
    for (int i = 0; i < SIG_N; i++)
        if (sigs[i].key) list[n++] = sigs[i];
    qsort(list, (size_t)n, sizeof *list, cmp_sig);
    char path[PLAT_PATH_MAX + 32];
    snprintf(path, sizeof path, "%s-pass-summary.csv", prefix);
    FILE *f = fopen(path, "w");
    uint64_t all = 0;
    for (int i = 0; i < n; i++) all += list[i].total_ns;
    if (f) {
        fprintf(f, "rank,kind,count,per_frame,total_ms,mean_us,max_us,share_pct,name\n");
        for (int i = 0; i < n; i++)
            fprintf(f, "%d,%s,%llu,%.2f,%.3f,%.2f,%.2f,%.2f,\"%s\"\n", i + 1, list[i].kind == VK_MARK_DISPATCH ? "dispatch" : "pass",
                    (unsigned long long)list[i].n, frames ? (double)list[i].n / frames : 0.0, list[i].total_ns / 1e6,
                    list[i].total_ns / 1e3 / list[i].n, list[i].max_ns / 1e3, all ? 100.0 * list[i].total_ns / all : 0.0,
                    list[i].name);
        fclose(f);
    }
    rt_log("gpuprof: %llu passes and dispatches timed, %llu lost, %d shapes; GPU time in them %.1f ms per frame; the "
           "costliest:", (unsigned long long)read_n, (unsigned long long)lost, n, frames ? all / 1e6 / frames : 0.0);
    for (int i = 0; i < n && i < 12; i++)
        rt_log("gpuprof:   %5.1f%%  %.3f ms/frame  %6.1f us mean  x%.1f/frame  %s", all ? 100.0 * list[i].total_ns / all : 0.0,
               frames ? list[i].total_ns / 1e6 / frames : 0.0, list[i].total_ns / 1e3 / list[i].n,
               frames ? (double)list[i].n / frames : 0.0, list[i].name);
    if (f) rt_log("gpuprof: pass summary written to %s", path);
    free(list);
}

// ---- frame CSV

static FILE *frame_csv;
static char frame_path[PLAT_PATH_MAX];
static float *ft;   // frame intervals in ms
static size_t nft, capft, first_world = SIZE_MAX;   // the first frame with a world clock
static uint64_t gpu_prev, t_start, frames_seen;

static void default_path(char *o, size_t size) {
    char dir[PLAT_PATH_MAX];
    int len = plat_exe_path(dir, sizeof dir - 64);
    char *cut = len ? plat_last_sep(dir) : NULL;
    if (cut) *cut = 0;
    else strcpy(dir, ".");
    char sub[PLAT_PATH_MAX + 8];
    snprintf(sub, sizeof sub, "%s/perf", dir);
    plat_file_mkdir_p(sub);
    struct tm tm;
    plat_local_time(&tm);
    snprintf(o, size, "%s/frames-%04d%02d%02d-%02d%02d%02d.csv", sub, tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
             tm.tm_hour, tm.tm_min, tm.tm_sec);
}

static int cmp_float_desc(const void *a, const void *b) {
    float x = *(const float *)a, y = *(const float *)b;
    return x < y ? 1 : x > y ? -1 : 0;
}

// The mean of the slowest share of frames, as fps ("1% low" in the sense of most benchmark tools: the average fps of
// the worst 1% of frames).
static double low_fps(const float *desc, size_t n, double share) {
    size_t k = (size_t)((double)n * share);
    if (k < 1) k = 1;
    double s = 0;
    for (size_t i = 0; i < k; i++) s += desc[i];
    return s > 0 ? 1000.0 * k / s : 0;
}

// Over the frames from the world clock on (play, not the boot and the title), or over all of them in a run that never
// reached the world.
static void frame_summary(void) {
    size_t from = first_world != SIZE_MAX ? first_world : 0;
    if (!ft || nft - from < 2) return;
    float *all = ft;
    ft += from, nft -= from;
    float *d = malloc(sizeof *d * nft);
    if (!d) { ft = all; return; }
    memcpy(d, ft, sizeof *d * nft);
    qsort(d, nft, sizeof *d, cmp_float_desc);
    double sum = 0;
    for (size_t i = 0; i < nft; i++) sum += d[i];
    double mean = sum / nft, med = d[nft / 2];
    size_t stutters = 0;
    for (size_t i = 0; i < nft; i++)   // a frame at least twice the median and 8 ms over it reads as a hitch
        if (ft[i] >= 2 * med && ft[i] >= med + 8) stutters++;
    char line[512];
    snprintf(line, sizeof line,
             "frames %zu over %.1f s; mean %.2f fps (%.2f ms); median %.2f ms; p95 %.2f ms; p99 %.2f ms; p99.9 %.2f ms; "
             "1%% low %.2f fps; 0.1%% low %.2f fps; worst %.2f ms; stutters (>= 2x median and +8 ms) %zu (%.2f per minute)",
             nft, sum / 1000.0, 1000.0 / mean, mean, med, d[nft / 20], d[nft / 100], d[nft / 1000], low_fps(d, nft, 0.01),
             low_fps(d, nft, 0.001), d[0], stutters, sum > 0 ? stutters * 60000.0 / sum : 0.0);
    rt_log("framecsv: %s: %s", from ? "from the world clock on" : "whole run (the world clock never started)", line);
    char path[PLAT_PATH_MAX + 16];
    snprintf(path, sizeof path, "%s-summary.txt", prefix);
    FILE *f = fopen(path, "w");
    if (f) {
        fprintf(f, "%s\n%s\n%s\n", frame_path, from ? "from the world clock on" : "whole run", line);
        fclose(f);
    }
    free(d);
    nft += from, ft = all;
}

void vk_gpuprof_frame(uint64_t frame, uint64_t now, uint64_t d, const uint64_t *wait, uint64_t replay) {
    if (times_on) read_marks();
    if (!frame_csv) return;
    frames_seen++;
    if (!t_start) t_start = now;
    uint64_t busy = perf_gpu_busy_total(), gpu = busy - gpu_prev;
    gpu_prev = busy;
    int64_t world = frame_step_world_us();
    if (!d) return;   // the first present has no interval
    fprintf(frame_csv, "%llu,%.4f,%.4f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f\n", (unsigned long long)frame,
            (now - t_start) / 1e9, world >= 0 ? world / 1e6 : -1.0, d / 1e6, replay / 1e6, wait[PERF_PACE] / 1e6,
            wait[PERF_FENCE] / 1e6, wait[PERF_DRAIN] / 1e6, wait[PERF_PIPE] / 1e6, wait[PERF_XLATE] / 1e6,
            wait[PERF_TEX] / 1e6, wait[PERF_ASTC] / 1e6, gpu / 1e6);
    if (world >= 0 && first_world == SIZE_MAX) first_world = nft;
    if (nft == capft) {
        size_t cap = capft ? capft * 2 : 65536;
        float *p = realloc(ft, sizeof *p * cap);
        if (!p) return;
        ft = p, capft = cap;
    }
    ft[nft++] = (float)(d / 1e6);
}

int vk_gpuprof_frame_csv_on(void) { return frame_csv != NULL; }

void vk_gpuprof_exit(void) {
    static int done;
    if (__atomic_exchange_n(&done, 1, __ATOMIC_ACQ_REL)) return;
    if (frame_csv) {
        frame_summary();
        fclose(frame_csv);
        frame_csv = NULL;
        rt_log("framecsv: written to %s", frame_path);
    }
    if (times_on) {
        if (pass_csv) fclose(pass_csv), pass_csv = NULL;
        write_pass_summary(frames_seen ? frames_seen : gfx_counters.frames);
    }
}

// Start of the run (perf.c prof_start): the frame CSV. Its path names the pass files too. perf.c perf_summary_flush
// calls vk_gpuprof_exit at exit, on the _exit path of boot.c too.
void vk_gpuprof_start(void) {
    const char *e = cfg_get("TOTK_FRAME_CSV");
    int csv = e && *e && strcmp(e, "0") != 0;
    int passes = want("TOTK_GPU_PASS_TIMES");
    if (!csv && !passes) return;
    if (csv && strcmp(e, "1") != 0) {
        snprintf(frame_path, sizeof frame_path, "%s", e);
        char dir[PLAT_PATH_MAX];
        snprintf(dir, sizeof dir, "%s", frame_path);
        char *cut = plat_last_sep(dir), *fs = strrchr(dir, '/');
        if (fs > cut) cut = fs;
        if (cut) *cut = 0, plat_file_mkdir_p(dir);   // the folder of a given path may not exist yet
    } else
        default_path(frame_path, sizeof frame_path);
    snprintf(prefix, sizeof prefix, "%s", frame_path);
    size_t pl = strlen(prefix);
    if (pl > 4 && !strcmp(prefix + pl - 4, ".csv")) prefix[pl - 4] = 0;
    if (csv) {
        frame_csv = fopen(frame_path, "w");
        if (!frame_csv) rt_log("framecsv: cannot write %s", frame_path);
        else {
            setvbuf(frame_csv, NULL, _IOFBF, 1 << 20);
            fprintf(frame_csv, "frame,time_s,world_s,frame_ms,replay_ms,wait_pace_ms,wait_fence_ms,wait_drain_ms,"
                               "wait_pipeline_ms,wait_xlate_ms,wait_texture_ms,wait_astc_ms,gpu_busy_ms\n");
            rt_log("framecsv: writing %s (one row per presented frame)", frame_path);
        }
    }
}

// vk_crumbs.c vk_crumbs_init, once the device and the allocator exist.
void vk_gpuprof_init(VkCtx *c) {
    labels_on = want("TOTK_GPU_LABELS") && c->has_debug_utils;
    if (want("TOTK_GPU_LABELS") && !c->has_debug_utils)
        rt_log("gpuprof: TOTK_GPU_LABELS: VK_EXT_debug_utils is not available; no labels");
    if (labels_on) {
        label_begin = (PFN_vkCmdBeginDebugUtilsLabelEXT)vkGetDeviceProcAddr(c->device, "vkCmdBeginDebugUtilsLabelEXT");
        label_end = (PFN_vkCmdEndDebugUtilsLabelEXT)vkGetDeviceProcAddr(c->device, "vkCmdEndDebugUtilsLabelEXT");
        if (!label_begin || !label_end) labels_on = 0;
        else rt_log("gpuprof: debug labels on every render pass and dispatch of the replay (TOTK_GPU_LABELS)");
    }
    const char *e = cfg_get("TOTK_GPU_PASS_TIMES");
    if (e && *e && strcmp(e, "0") != 0) {
        sample_every = !strcmp(e, "all") ? 1 : strcmp(e, "1") == 0 ? 30 : (unsigned)atoi(e);
        if (!sample_every) sample_every = 30;
        float period = c->props.limits.timestampPeriod;
        uint32_t nq = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(c->phys, &nq, NULL);
        VkQueueFamilyProperties *qp = calloc(nq ? nq : 1, sizeof *qp);
        uint32_t bits = 0;
        if (qp) {
            vkGetPhysicalDeviceQueueFamilyProperties(c->phys, &nq, qp);
            bits = c->gfx_family < nq ? qp[c->gfx_family].timestampValidBits : 0;
            free(qp);
        }
        VkQueryPoolCreateInfo qi = {.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO, .queryType = VK_QUERY_TYPE_TIMESTAMP,
                                    .queryCount = 2 * VK_PASS_MARKS};
        reset_qp = (PFN_vkCmdResetQueryPool)vkGetDeviceProcAddr(c->device, "vkCmdResetQueryPool");
        write_ts = (PFN_vkCmdWriteTimestamp2)vkGetDeviceProcAddr(c->device, "vkCmdWriteTimestamp2");
        sigs = calloc(SIG_N, sizeof *sigs);
        if (!bits || period <= 0 || !reset_qp || !write_ts || !sigs ||
            vkCreateQueryPool(c->device, &qi, NULL, &qpool) != VK_SUCCESS) {
            rt_log("gpuprof: TOTK_GPU_PASS_TIMES: no GPU timestamps on this queue; pass times off");
            qpool = VK_NULL_HANDLE;
        } else {
            ts_period = period;
            ts_mask = bits >= 64 ? ~0ull : (1ull << bits) - 1;
            times_on = 1;
            char path[PLAT_PATH_MAX + 16];
            snprintf(path, sizeof path, "%s-passes.csv", prefix[0] ? prefix : "gpu");
            pass_csv = fopen(path, "w");
            if (pass_csv) {
                setvbuf(pass_csv, NULL, _IOFBF, 1 << 20);
                fprintf(pass_csv, "frame,submission,kind,step,w,h,d,draws,gpu_us,name\n");
            }
            rt_log("gpuprof: GPU time of every render pass and dispatch (TOTK_GPU_PASS_TIMES), every %u%s frame into %s",
                   sample_every, sample_every == 1 ? "" : "th", path);
        }
    }
    vk_gpuprof_on = labels_on || times_on;
}

void vk_gpuprof_release(void) {
    VkCtx *c = vk_ctx();
    if (qpool && c) vkDestroyQueryPool(c->device, qpool, NULL);
    qpool = VK_NULL_HANDLE;
    times_on = labels_on = vk_gpuprof_on = 0;
}
