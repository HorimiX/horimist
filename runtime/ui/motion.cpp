// The F1 menu's ease curve and tweens (ui/motion.h). C linkage so the C probes (ov_probe.c probe_menu_motion) call them;
// a .cpp because the build collects ui/*.cpp (tools/build_game.py runtime_sources).
#include "motion.h"

extern "C" {
#include "cfg.h"
}

// The cubic bezier from (0,0) to (1,1) with control points (x1,y1) (x2,y2), at parameter t.
static float bezier(float p1, float p2, float t) {
    float u = 1 - t;
    return 3 * u * u * t * p1 + 3 * u * t * t * p2 + t * t * t;
}

// cubic-bezier(.2,.8,.2,1): find the t whose x is x (x(t) rises monotonically, so bisection), then return y(t).
// 30 halvings put t within 1e-9, far below a pixel or a frame.
extern "C" float motion_ease(float x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    float lo = 0, hi = 1;
    for (int i = 0; i < 30; i++) {
        float m = (lo + hi) * 0.5f;
        if (bezier(0.2f, 0.2f, m) < x)
            lo = m;
        else
            hi = m;
    }
    return bezier(0.8f, 1.0f, (lo + hi) * 0.5f);
}

extern "C" float tween_value(const Tween *t) {
    if (t->elapsed >= t->duration) return t->to;
    return t->from + (t->to - t->from) * motion_ease(t->elapsed / t->duration);
}

extern "C" void tween_set(Tween *t, float value) {
    t->from = t->to = value;
    t->elapsed = t->duration = 0;
}

extern "C" void tween_to(Tween *t, float target, float duration_s) {
    if (target == t->to) return;   // already going there (or there): keep the motion as it is
    t->from = tween_value(t);
    t->to = target;
    t->elapsed = 0;
    t->duration = duration_s > 0 ? duration_s : 0;
}

extern "C" float tween_step(Tween *t, float dt_s, int animate) {
    if (!animate || t->elapsed + dt_s >= t->duration)
        t->elapsed = t->duration;   // at the target, exactly
    else if (dt_s > 0)
        t->elapsed += dt_s;
    return tween_value(t);
}

extern "C" int motion_enabled(void) { return cfg_bool("TOTK_MENU_MOTION"); }
