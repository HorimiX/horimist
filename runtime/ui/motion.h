// The F1 menu's animations (ui/motion.c): an ease curve and tweens stepped by the frame's time, so an animation lasts the
// same at any frame rate. The ease is the menu prototype's cubic-bezier(.2,.8,.2,1)
// (docs/superpowers/specs/2026-12-11-f1-menu-prototype.html): fast at first, settling softly.
//
// A tween never holds up input: callers read its value to draw, and act on the real state at once. With the menu_motion
// setting off (motion_enabled() 0) callers step with animate 0 and every tween is at its target.
// Plain C, used from the C probes (ov_probe.c probe_menu_motion) and the C++ menu.
#pragma once

#ifdef __cplusplus
extern "C" {
#endif

// A value moving from `from` to `to` over `duration` seconds. Zero-initialised: at rest at 0.
typedef struct {
    float from, to, elapsed, duration;
} Tween;

float motion_ease(float x);                            // x and the result in 0..1; 0 and 1 map to themselves
void tween_set(Tween *t, float value);                 // jump to value, at rest
void tween_to(Tween *t, float target, float duration_s);   // move from the current value; the same target goes on
float tween_step(Tween *t, float dt_s, int animate);   // advance by dt_s (animate 0: snap to the target); the value
float tween_value(const Tween *t);
int motion_enabled(void);                              // the menu_motion setting (TOTK_MENU_MOTION)

#ifdef __cplusplus
}
#endif
