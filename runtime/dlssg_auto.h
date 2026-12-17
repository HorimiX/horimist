// Dynamic DLSS frame generation (dlssg_frames = auto): the multiplier, off to 6x, that brings the pictures shown to a
// target rate. Streamline's own dynamic mode (DLSSGMode::eDynamic) is D3D12-only in 2.14 (ProgrammingGuideDLSS_G.md,
// 6.3), so the port measures the game's drawn rate and picks the multiplier itself. Plain C with no dependency, so
// tests/dlssg_auto_check.c runs it on modelled frame rates.
#pragma once

#ifdef __cplusplus
extern "C" {
#endif

typedef struct DlssgAuto {
    unsigned mult;     // the multiplier in use: 1 is no generation, 2 to 6 the pictures shown per drawn frame
    unsigned up, down; // windows in a row that asked for more or for fewer pictures
    unsigned settle;   // windows still to skip after a switch: the drawn rate moves while generation changes
} DlssgAuto;

void dlssg_auto_init(DlssgAuto *a, unsigned mult);

// The rate the game could draw at over a window of `frames` presents lasting `window_ns`, `wait_ns` of which it spent
// waiting for its present slot (nvn_api_obj.c nvnWindowAcquireTexture): frames over the time it worked, at most the
// frame limit's own rate (1 s / limit_period_ns; 0: no limit). Auto caps the game at target / multiplier as a fixed
// multiplier with dlssg_fps does, so the pictures do not overshoot the monitor; the drawn rate is then the cap, and this
// is what tells it whether one step less would do. 0 for an empty window.
double dlssg_auto_capacity(unsigned frames, unsigned long long window_ns, unsigned long long wait_ns,
                           unsigned long long limit_period_ns);

// One measurement window (vk_dlssg.cpp: half a second of play with no menu or fade): base is the rate the game drew at
// over it with the multiplier in use, target the rate of pictures wanted, max the largest multiplier Streamline offers.
// It switches up when the pictures fall 5 % short of the target over 2 windows in a row, straight to the multiplier the
// measured rate asks for, and down one step when one step less would still reach 99 % of the target over 4 windows in a row.
// Generation costs drawn frames, so the drawn rate after a switch down is higher, never lower, than the one measured
// before it, and the pictures stay above the 95 % that would switch up again: the 5 % gap keeps measurement noise from
// cycling. Returns the multiplier for the next window.
unsigned dlssg_auto_step(DlssgAuto *a, double base, double target, unsigned max);

#ifdef __cplusplus
}
#endif
