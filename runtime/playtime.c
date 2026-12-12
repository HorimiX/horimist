// Play time: how long the player has spent in the game, across runs, shown on the Game tab of the settings menu
// (ui/menu.cpp tab_game). The game itself keeps no play time a player can see, and the Switch's own play log is not
// there to read, so the port counts it.
//
// One host thread (it never holds a virtual core, as discord_rpc.c's) wakes every second and adds the time since its
// last wake when the window has the focus (gfx_window_focused) and the game presented at least one frame meanwhile
// (gfx_stats). So the shader prewarm before the first frame, a window left in the background and a hung game do not
// count; loading screens and the game's own menus do, as they present frames. One wake adds at most TICK_CAP_MS, so a
// machine that slept with the game open adds two seconds, not the night.
//
// The total lives in <profile>/playtime.txt, next to account.uid and the saves, so it stays with them when the
// install is updated or moved. It is plain text, "total_seconds <n>", written atomically (plat_file_write_atomic)
// every SAVE_EVERY_MS while it grows and once more when the game exits (playtime_save from boot.c, svc.c and
// gfx_present.c, next to prof_write); a crash loses at most SAVE_EVERY_MS. A file that does not read as that is kept
// as playtime.txt.bad and the count starts again from zero. If reading or keeping that copy fails, counting stays off
// for this run so a later write cannot replace the unread total. A scripted run (--seconds) reads the total and adds nothing.
//
// Each run that is played also gets a line in <profile>/playtime-sessions.txt, "<start> <seconds>": the wall-clock
// second it started (Unix time, UTC) and the seconds it counted, rewritten with the total. The launcher's statistics
// read it (launcher/src/stats.rs); playtime.txt stays as it was, so older readers see no change. Lines that do not
// read so are dropped, and the oldest go past SESSIONS_MAX. If the file cannot be read, sessions are not written this
// run, so the earlier ones are not replaced.
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "gfx.h"
#include "host.h"
#include "platform/platform.h"

#define TICK_MS 1000
#define TICK_CAP_MS 2000
#define SAVE_EVERY_MS 30000
#define TOTAL_CAP_S (100ull * 365 * 24 * 3600)   // a hundred years: anything larger is a damaged file
#define SESSIONS_MAX 5000                        // lines kept in playtime-sessions.txt (about 100 KiB)

static PlatMutex lock = PLAT_MUTEX_INIT;   // the totals and the file
static uint64_t total_ms, session_ms, saved_ms;
static int loaded;                         // 1 once read (or found missing), -1 when the counter is unavailable
static char path[1100];
static char sessions_path[1100];
static char *sessions_before;              // the earlier sessions' lines, read at start; NULL: do not write sessions
static size_t sessions_before_n;
static int64_t session_start;              // this run's wall-clock start, Unix seconds

// The seconds of a playtime.txt: "total_seconds <n>", a line end or nothing after it, a UTF-8 byte order mark before it
// (an editor may add one). 1 when the file reads so and n is at most TOTAL_CAP_S.
static int parse(const uint8_t *b, uint64_t n, uint64_t *seconds) {
    if (n >= 3 && !memcmp(b, "\xEF\xBB\xBF", 3)) b += 3, n -= 3;
    char text[64] = {0};
    memcpy(text, b, n < sizeof text - 1 ? n : sizeof text - 1);
    unsigned long long s = 0;
    char tail = 0;
    if (sscanf(text, "total_seconds %llu%c", &s, &tail) < 1 || (tail && tail != '\n' && tail != '\r') ||
        s > TOTAL_CAP_S)
        return 0;
    *seconds = s;
    return 1;
}

// A sessions line: "<start> <seconds>", both decimal, the start after 2000 and the seconds under a week.
static int session_line(const char *l, size_t n) {
    char t[48];
    if (!n || n >= sizeof t) return 0;
    memcpy(t, l, n);
    t[n] = 0;
    long long start = 0;
    unsigned long long secs = 0;
    char tail = 0;
    return sscanf(t, "%lld %llu%c", &start, &secs, &tail) == 2 && start > 946684800LL && secs < 7 * 24 * 3600ull;
}

// Holding lock: the earlier sessions of dir's playtime-sessions.txt, the good lines and at most SESSIONS_MAX - 1 of
// them, into sessions_before (an empty file or none: an empty list).
static void load_sessions(const char *dir) {
    free(sessions_before);
    sessions_before = NULL, sessions_before_n = 0;
    if (snprintf(sessions_path, sizeof sessions_path, "%s/playtime-sessions.txt", dir) >= (int)sizeof sessions_path) return;
    uint64_t n = 0;
    int64_t size = plat_file_size(sessions_path);   // -1: no file yet (an empty list), 0: an empty one
    uint8_t *b = size > 0 ? plat_file_read(sessions_path, &n) : NULL;
    if (!b && size > 0) {
        rt_log("playtime: cannot read %s; sessions are not written this run", sessions_path);
        return;
    }
    char *out = malloc((size_t)n + 1);
    if (!out) {
        free(b);
        return;
    }
    size_t lines = 0, k = 0;
    for (uint64_t i = 0; b && i < n;) {   // count the good lines, to keep the newest
        uint64_t e = i;
        while (e < n && b[e] != '\n') e++;
        uint64_t m = e - i;
        if (m && b[i + m - 1] == '\r') m--;
        lines += session_line((const char *)b + i, (size_t)m);
        i = e + 1;
    }
    size_t skip = lines >= SESSIONS_MAX ? lines - (SESSIONS_MAX - 1) : 0;
    for (uint64_t i = 0; b && i < n;) {
        uint64_t e = i;
        while (e < n && b[e] != '\n') e++;
        uint64_t m = e - i;
        if (m && b[i + m - 1] == '\r') m--;
        if (session_line((const char *)b + i, (size_t)m)) {
            if (skip) skip--;
            else memcpy(out + k, b + i, (size_t)m), k += (size_t)m, out[k++] = '\n';
        }
        i = e + 1;
    }
    free(b);
    out[k] = 0;
    sessions_before = out, sessions_before_n = k;
}

// Holding lock. dir: the profile directory.
static void load(const char *dir) {
    if (loaded) return;
    if (!dir || !*dir || snprintf(path, sizeof path, "%s/playtime.txt", dir) >= (int)sizeof path) {
        loaded = -1;
        rt_log("playtime: no profile directory; play time is not counted");
        return;
    }
    loaded = 1;
    load_sessions(dir);
    session_start = (int64_t)time(NULL);
    uint64_t n = 0, s = 0;
    int err;
    PlatFile *f = plat_fs_open(path, 0, &err);
    if (!f) {
        if (err == PLAT_FS_NOT_FOUND) {
            rt_log("playtime: no %s yet; counting from zero", path);
            return;
        }
        loaded = -1;
        rt_log("playtime: cannot read %s; play time is not counted", path);
        return;
    }
    PlatFileId id;
    uint8_t *b = NULL;
    if (plat_file_id(f, &id) && id.size < (1ull << 30)) {
        n = id.size;
        b = malloc((size_t)n + 1);
        if (b && n && plat_file_pread(f, b, (uint32_t)n, 0) != (int64_t)n) free(b), b = NULL;
    }
    plat_file_close(f);
    if (!b) {
        loaded = -1;
        rt_log("playtime: cannot read %s; play time is not counted", path);
        return;
    }
    b[n] = 0;
    if (parse(b, n, &s)) {
        free(b);
        total_ms = saved_ms = s * 1000;
        rt_log("playtime: %llu h %02llu min played before this run (%s)", (unsigned long long)(s / 3600),
               (unsigned long long)(s / 60 % 60), path);
        return;
    }
    char bad[1110];
    snprintf(bad, sizeof bad, "%s.bad", path);
    int kept = plat_file_write_atomic(bad, b, (size_t)n);   // the whole file, for the player to recover the number
    free(b);
    if (!kept) loaded = -1;
    rt_log("playtime: %s does not read as \"total_seconds <n>\"; %s", path,
           kept ? "kept as playtime.txt.bad, counting from zero" : "could not keep a copy; play time is not counted");
}

// Holding lock.
static void save_locked(void) {
    if (loaded != 1 || total_ms / 1000 == saved_ms / 1000) return;
    char text[48];
    int n = snprintf(text, sizeof text, "total_seconds %" PRIu64 "\n", total_ms / 1000);
    if (plat_file_write_atomic(path, text, (size_t)n)) saved_ms = total_ms;
    else rt_log("playtime: cannot write %s", path);
    if (!sessions_before || session_ms < 1000) return;
    size_t cap = sessions_before_n + 48;
    char *all = malloc(cap);
    if (!all) return;
    memcpy(all, sessions_before, sessions_before_n);
    int m = snprintf(all + sessions_before_n, 48, "%lld %" PRIu64 "\n", (long long)session_start, session_ms / 1000);
    if (!plat_file_write_atomic(sessions_path, all, sessions_before_n + (size_t)m))
        rt_log("playtime: cannot write %s", sessions_path);
    free(all);
}

void playtime_save(void) {
    plat_mutex_lock(&lock);
    save_locked();
    plat_mutex_unlock(&lock);
}

int playtime_get(uint64_t *total_s, uint64_t *session_s) {
    plat_mutex_lock(&lock);
    int ok = loaded == 1;
    *total_s = total_ms / 1000;
    *session_s = session_ms / 1000;
    plat_mutex_unlock(&lock);
    return ok;
}

// Holding lock: the time since the last tick, d ms, when the game was played meanwhile; the file every SAVE_EVERY_MS.
static void tick_locked(uint64_t now, uint64_t d, int playing, uint64_t *last_save) {
    if (d > TICK_CAP_MS) d = TICK_CAP_MS;
    if (playing) total_ms += d, session_ms += d;
    if (now - *last_save >= SAVE_EVERY_MS) save_locked(), *last_save = now;
}

static void playtime_main(void *arg) {
    (void)arg;
    plat_thread_priority(PLAT_PRIO_BELOW_NORMAL);
    uint64_t last = plat_now_ms(), last_save = last, frames = gfx_stats().frames;
    for (;;) {
        plat_sleep_ms(TICK_MS);
        uint64_t now = plat_now_ms(), f = gfx_stats().frames;
        int playing = f != frames && gfx_window_focused();
        plat_mutex_lock(&lock);
        tick_locked(now, now - last, playing, &last_save);
        plat_mutex_unlock(&lock);
        last = now, frames = f;
    }
}

// The file is read at once, so the Game tab shows the total from the first frame. A scripted run (--seconds: benches,
// menu shots, input scripts) shows it but adds nothing: those runs are not play.
void playtime_init(void) {
    static int32_t started;
    if (plat_xchg32(&started, 1)) return;
    plat_mutex_lock(&lock);
    load(rt_config()->profile);
    int on = loaded == 1;
    plat_mutex_unlock(&lock);
    if (!on) return;
    if (rt_config()->seconds > 0) {
        rt_log("playtime: a scripted run (--seconds); play time is shown, not counted");
        return;
    }
    if (!plat_thread_spawn(playtime_main, NULL, "playtime", 0))
        rt_log("playtime: cannot start its thread; play time is not counted");
}

// --probe-playtime: the file's parsing, a missing, a valid and a damaged file, the periodic save and the tick's cap, in
// a directory next to totk.exe. Needs no game files.
static int fails;
#define CHECK(c, what) do { if (!(c)) { fails++; fprintf(stderr, "FAIL playtime: %s\n", what); } } while (0)

static void reset(void) {
    total_ms = session_ms = saved_ms = 0, loaded = 0, path[0] = 0;
    free(sessions_before);
    sessions_before = NULL, sessions_before_n = 0;
}

// The seconds of the last line of a sessions file, -1 when there is none; *count: its good lines.
static long long last_session(const char *p, int *count) {
    uint64_t n = 0;
    char *b = (char *)plat_file_read(p, &n);
    long long secs = -1;
    *count = 0;
    for (char *l = b; b && l < b + n;) {
        char *e = memchr(l, '\n', (size_t)(b + n - l));
        if (!e) break;
        long long st;
        if (sscanf(l, "%lld %lld", &st, &secs) == 2) (*count)++;
        l = e + 1;
    }
    free(b);
    return secs;
}

static int file_is(const char *p, const char *want) {
    uint64_t n = 0;
    uint8_t *b = plat_file_read(p, &n);
    int ok = b && n == strlen(want) && !memcmp(b, want, n);
    free(b);
    return ok;
}

int probe_playtime(void) {
    uint64_t s = 0;
    CHECK(parse((const uint8_t *)"total_seconds 42\n", 17, &s) && s == 42, "a line with LF");
    CHECK(parse((const uint8_t *)"total_seconds 42\r\n", 18, &s) && s == 42, "a line with CRLF");
    CHECK(parse((const uint8_t *)"total_seconds 42", 16, &s) && s == 42, "no line end");
    CHECK(parse((const uint8_t *)"\xEF\xBB\xBFtotal_seconds 7\n", 19, &s) && s == 7, "a byte order mark");
    CHECK(!parse((const uint8_t *)"total_seconds 42x", 17, &s), "a character after the number");
    CHECK(!parse((const uint8_t *)"total_seconds -1\n", 17, &s), "a negative number");
    CHECK(!parse((const uint8_t *)"total_seconds 3153600001\n", 25, &s), "over a hundred years");
    CHECK(!parse((const uint8_t *)"seconds 42\n", 11, &s), "another key");
    CHECK(!parse((const uint8_t *)"", 0, &s), "an empty file");

    char dir[1024];
    if (!plat_exe_path(dir, sizeof dir)) return 1;
    char *cut = plat_last_sep(dir);
    if (!cut) return 1;
    strcpy(cut + 1, "playtime-probe");
    plat_file_mkdir_p(dir);
    char file[1100], bad[1110], sess[1100];
    snprintf(file, sizeof file, "%s/playtime.txt", dir);
    snprintf(bad, sizeof bad, "%s.bad", file);
    snprintf(sess, sizeof sess, "%s/playtime-sessions.txt", dir);
    plat_file_delete(file);
    plat_file_delete(bad);
    plat_file_delete(sess);

    uint64_t total, session, last_save = 0;
    reset();
    load(dir);
    CHECK(playtime_get(&total, &session) && total == 0, "a missing file counts from zero");
    tick_locked(1000, 1000, 1, &last_save);
    tick_locked(2000, 1000, 0, &last_save);
    CHECK(plat_file_size(file) < 0, "nothing is written before SAVE_EVERY_MS");
    tick_locked(2000 + 3600000, 3600000, 1, &last_save);   // a machine that slept: one tick adds TICK_CAP_MS, and saves
    playtime_get(&total, &session);
    CHECK(total == 3 && session == 3, "played ticks count, an idle one does not, a long one is capped");
    CHECK(file_is(file, "total_seconds 3\n"), "the save after SAVE_EVERY_MS writes the total");
    int count = 0;
    CHECK(last_session(sess, &count) == 3 && count == 1, "the save writes this run's session line");

    reset();
    load(dir);
    playtime_get(&total, &session);
    CHECK(total == 3 && session == 0, "the next run reads the total back");
    tick_locked(1000, 1000, 1, &last_save);
    tick_locked(1000 + SAVE_EVERY_MS * 2, 1000, 1, &last_save);
    CHECK(last_session(sess, &count) == 2 && count == 2, "the next run adds its own line after the earlier one");
    static const char junk[] = "1800000000 60\nnot a line\n12 5\r\n1800000100 70\r\n";
    plat_file_write_atomic(sess, junk, sizeof junk - 1);
    reset();
    load(dir);
    CHECK(sessions_before_n == strlen("1800000000 60\n1800000100 70\n"), "lines that do not read are dropped, CRLF ones kept");
    plat_file_delete(sess);

    static const char damaged[] = "total_seconds twelve\n";
    plat_file_write_atomic(file, damaged, sizeof damaged - 1);
    reset();
    load(dir);
    playtime_get(&total, &session);
    CHECK(total == 0, "a damaged file counts from zero");
    CHECK(file_is(bad, damaged), "a damaged file is kept whole as playtime.txt.bad");

    plat_file_delete(file);
    plat_file_delete(bad);
    plat_file_delete(sess);
    reset();
    fprintf(stderr, "playtime: %s (%d failures)\n", fails ? "FAILED" : "ok", fails);
    return fails ? 1 : 0;
}
