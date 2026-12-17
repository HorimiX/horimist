// Dynamic DLSS frame generation's multiplier (dlssg_auto.h): our own controller, from the measured drawn rate.
#include "dlssg_auto.h"

#include <math.h>

enum { UP_WINDOWS = 2, DOWN_WINDOWS = 4 };
#define SHORT_BY 0.95   // switch up below 95 % of the target
// A switch up aims at 99 % of the target, and a switch down needs one step less to give that much: a frame limit
// measures a hair under its value (fps_limit 60 as 59.98), and 240 / 59.98 is neither 5x on the way up nor short of
// 4x on the way down. 99 % is still above the 95 % that switches up, so the gap holds.
#define AIM 0.99

double dlssg_auto_capacity(unsigned frames, unsigned long long window_ns, unsigned long long wait_ns,
                           unsigned long long limit_period_ns) {
    if (!frames || !window_ns) return 0;
    // a wait over most of the window (a stall counted while the window was cut short) counts the work as 5 % of it
    unsigned long long floor = window_ns / 20, work = wait_ns < window_ns - floor ? window_ns - wait_ns : floor;
    double rate = frames * 1e9 / (double)work;
    if (limit_period_ns) {
        double limit = 1e9 / (double)limit_period_ns;
        if (rate > limit) rate = limit;
    }
    return rate;
}

void dlssg_auto_init(DlssgAuto *a, unsigned mult) {
    a->mult = mult < 1 ? 1 : mult;
    a->up = a->down = a->settle = 0;
}

static unsigned set(DlssgAuto *a, unsigned mult) {
    a->mult = mult;
    a->up = a->down = 0;
    a->settle = 1;
    return mult;
}

unsigned dlssg_auto_step(DlssgAuto *a, double base, double target, unsigned max) {
    if (max < 1) max = 1;
    if (a->mult > max) return set(a, max);
    if (!(base > 0) || !(target > 0)) return a->mult;
    if (a->settle) {
        a->settle--;
        return a->mult;
    }
    if (base * a->mult < target * SHORT_BY && a->mult < max) {
        a->down = 0;
        if (++a->up < UP_WINDOWS) return a->mult;
        double want = ceil(target * AIM / base);
        unsigned m = want > max ? max : (unsigned)want;
        return set(a, m > a->mult ? m : a->mult + 1);
    }
    if (a->mult > 1 && base * (a->mult - 1) >= target * AIM) {
        a->up = 0;
        if (++a->down < DOWN_WINDOWS) return a->mult;
        return set(a, a->mult - 1);
    }
    a->up = a->down = 0;
    return a->mult;
}
