// Store watch (debug builds only): which guest code writes a given guest address. A build whose include path holds an
// rt_watch_on.h (a debug copy of the generated folder, never the release) compiles every guest store (cpu.h ST8..ST64,
// the exclusive stores, simd.h ST128) with a check against [rt_watch_lo, rt_watch_lo + RT_WATCH_LEN); rt_watch_hit logs
// the host address of the store, which totk.map turns into the lifted guest function. Something in that build sets the
// address with rt_watch_set. Ordinary builds keep plain stores and never call these.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "host.h"
#include "platform/platform.h"

volatile uint64_t rt_watch_lo;

// The reader (the code the debug build put the call in) hands over the address each time it reads it, so its value
// is logged whenever it changes; TOTK_WATCH_ADDR=<hex> watches an address from the start instead (heap addresses
// usually repeat from one run to the next), so a store made before the first read is seen too.
// TOTK_WATCH_CHAIN=<global>,<off>,...,<field> (hex): watch a field reached through pointers: p = [global], then
// p = [p + off] for each middle offset, and the watched address is p + field. Resolved at the reader's first call once
// every pointer on the way is set.
static uint64_t chain_target(void) {
    static int state;   // 0 not read, 1 none, 2 resolved
    static uint64_t addr;
    if (state == 0) {
        const char *e = getenv("TOTK_WATCH_CHAIN");
        if (!e || !*e) { state = 1; return 0; }
        uint64_t v[8];
        int n = 0;
        char *end = (char *)e;
        while (n < 8 && *end) {
            v[n++] = strtoull(end, &end, 16);
            if (*end == ',') end++;
            else break;
        }
        if (n < 2) { state = 1; return 0; }
        uint64_t p = *(volatile uint64_t *)(uintptr_t)v[0];
        for (int i = 1; i < n - 1 && p; i++) p = *(volatile uint64_t *)(uintptr_t)(p + v[i]);
        if (!p) return 0;   // not made yet: try again at the next call
        addr = p + v[n - 1], state = 2;
        rt_log("watch: chain %s = %#llx", e, (unsigned long long)addr);
    }
    return state == 2 ? addr : 0;
}

void rt_watch_set(uint64_t a) {
    uint64_t ch = chain_target();
    if (ch) a = ch;
    static uint16_t seen = 0xffff;
    if (__atomic_exchange_n(&rt_watch_lo, a, __ATOMIC_RELAXED) != a)
        rt_log("watch: watching guest stores to %#llx (2 bytes)", (unsigned long long)a);
    uint16_t v = *(volatile uint16_t *)(uintptr_t)a;
    if (v != seen) {
        seen = v;
        rt_log("watch: the reader sees %#x at %#llx", v, (unsigned long long)a);
    }
}

__attribute__((constructor)) static void watch_from_env(void) {
    const char *e = getenv("TOTK_WATCH_ADDR");
    if (e && *e) rt_watch_lo = strtoull(e, NULL, 16);
}

#define WATCH_SITES 64
static struct { uintptr_t rip; uint64_t n, nonzero; uint64_t last; } sites[WATCH_SITES];
static int nsites;
static PlatMutex lock = PLAT_MUTEX_INIT;

__attribute__((noinline)) void rt_watch_hit(uint64_t a, uint64_t v, int size) {
    uintptr_t rip = (uintptr_t)__builtin_return_address(0);
    uint64_t lo = rt_watch_lo;
    // the bytes of v that land on the watched two
    uint64_t field = 0;
    for (int i = 0; i < size; i++) {
        uint64_t at = a + (uint64_t)i;
        if (at >= lo && at < lo + 2) field |= ((v >> (8 * i)) & 0xff) << (8 * (at - lo));
    }
    plat_mutex_lock(&lock);
    int k = 0;
    while (k < nsites && sites[k].rip != rip) k++;
    int first = k == nsites;
    if (first && nsites < WATCH_SITES) sites[nsites++].rip = rip;
    if (k < WATCH_SITES) {
        sites[k].n++;
        if (field) sites[k].nonzero++;
        int changed = sites[k].last != field;
        sites[k].last = field;
        if (first || (field && changed))
            rt_log("watch: store of %d bytes at %#llx by host %p (exe+%#llx): field now %#llx (site %d, %llu stores)", size,
                   (unsigned long long)a, (void *)rip, (unsigned long long)(rip - (uintptr_t)plat_exe_base()),
                   (unsigned long long)field, k, (unsigned long long)sites[k].n);
    }
    plat_mutex_unlock(&lock);
}

// Debug: a call the debug build put in the resource loader's shortage setter (main+0x288f8a4, x0 = the group whose load
// failed): logs the group's name ([[x0 + 0x18] + 0x20]) and the caller, a few times per group.
static int ok_ptr(uint64_t p) { return p >= 0x10000 && p < (1ull << 39); }
static void put_str(char *o, size_t n, uint64_t p) {
    size_t i = 0;
    if (ok_ptr(p))
        for (; i + 1 < n; i++) {
            char ch = *(volatile char *)(uintptr_t)(p + i);
            if (!ch) break;
            o[i] = ch >= 32 && ch < 127 ? ch : '?';
        }
    o[i] = 0;
}
void rt_watch_group(uint64_t obj, uint64_t lr) {
    static uint64_t seen[16];
    static int nseen, counts[16];
    int k = 0;
    while (k < nseen && seen[k] != obj) k++;
    if (k == nseen && nseen < 16) seen[nseen++] = obj;
    if (k < 16 && counts[k]++ >= 3) return;
    uint64_t a = ok_ptr(obj) ? *(volatile uint64_t *)(uintptr_t)(obj + 0x18) : 0;
    uint64_t name = ok_ptr(a) ? *(volatile uint64_t *)(uintptr_t)(a + 0x20) : 0;
    char s[96];
    put_str(s, sizeof s, name);
    rt_log("watch: load shortage on group %#llx \"%s\" (caller %#llx)", (unsigned long long)obj, s, (unsigned long long)lr);
}

// Debug: main+0x1fd32ec before it reads [obj + 0x10] for shortage bit 0x8: logs obj, its name and the value when bit 7
// is set, a few times per obj.
void rt_watch_bit8(uint64_t obj) {
    if (!ok_ptr(obj)) return;
    uint16_t v = *(volatile uint16_t *)(uintptr_t)(obj + 0x10);
    if (!(v & 0x80)) return;
    rt_watch_group(obj, 0x7001fd3898ull);
    rt_log("watch: bit 0x8 source %#llx: [+0x10] = %#x, [+0x68] = %#x", (unsigned long long)obj, v,
           *(volatile uint32_t *)(uintptr_t)(obj + 0x68));
}

// The game's memcpy runs on the host (nvn_api_core.c ov_memcpy), out of reach of the store macros: it reports each copy
// that covers the watched address, with the guest caller.
void rt_watch_copy(uint64_t dst, uint64_t n, uint64_t lr) {
    uint64_t lo = rt_watch_lo;
    if (__builtin_expect(!lo || dst + n <= lo || dst >= lo + 2, 1)) return;
    static int logged;
    if (logged++ > 64) return;
    rt_log("watch: memcpy of %llu bytes to %#llx by guest %#llx: field now %#x", (unsigned long long)n,
           (unsigned long long)dst, (unsigned long long)lr, *(volatile uint16_t *)(uintptr_t)lo);
}

// Debug: main+0x630a94 on the path that raises shortage bit 0x1 (an actor whose creation ended with status 5): logs the
// actor's name (the string at [+0x18]), up to 64 times per run.
void rt_watch_actor(uint64_t obj, uint64_t status, uint64_t fp) {
    static int n;
    if (n >= 64 || !ok_ptr(obj)) return;
    n++;
    char s[80];
    put_str(s, sizeof s, *(volatile uint64_t *)(uintptr_t)(obj + 0x18));
    // the guest frame records: [fp] the caller's fp, [fp + 8] the return address
    char chain[200];
    size_t at = 0;
    chain[0] = 0;
    for (int i = 0; i < 8 && ok_ptr(fp) && (fp & 7) == 0; i++) {
        uint64_t lr = *(volatile uint64_t *)(uintptr_t)(fp + 8);
        int w = snprintf(chain + at, sizeof chain - at, " %#llx", (unsigned long long)lr);
        if (w < 0 || (size_t)w >= sizeof chain - at) break;
        at += (size_t)w;
        fp = *(volatile uint64_t *)(uintptr_t)fp;
    }
    rt_log("watch: actor \"%s\" (%#llx) ended its creation with status %llu: shortage bit 0x1; callers%s", s,
           (unsigned long long)obj, (unsigned long long)status, chain);
}
