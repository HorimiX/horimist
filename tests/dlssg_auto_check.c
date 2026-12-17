// Checks of the dynamic DLSS-G multiplier (runtime/dlssg_auto.c) on made-up measurement windows: a model game whose
// drawn rate drops a little with each generated picture, and the edge cases the controller must hold to.
#include <math.h>
#include <stdio.h>
#include "dlssg_auto.h"

static int failures;
#define CHECK(c, ...) do { if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

// a game that draws `off` fps without generation, `cost` fewer per extra multiplier step, capped at `cap` (fps_limit)
static double model(double off, double cost, double cap, unsigned m) {
    double b = off - cost * (m - 1);
    return b < cap ? b : cap;
}

// runs n windows of the model and returns the last multiplier; *changes counts the switches
static unsigned run(DlssgAuto *a, double off, double cost, double cap, double target, unsigned max, int n, int *changes) {
    unsigned m = a->mult;
    for (int i = 0; i < n; i++) {
        unsigned next = dlssg_auto_step(a, model(off, cost, cap, m), target, max);
        if (next != m && changes) ++*changes;
        m = next;
    }
    return m;
}

int main(void) {
    DlssgAuto a;
    int ch;

    // the bench's numbers: 143 fps without, about 124 at 2x, on a 240 Hz monitor: 2x and it stays there
    dlssg_auto_init(&a, 1);
    ch = 0;
    CHECK(run(&a, 143, 19, 1000, 240, 6, 40, &ch) == 2 && ch == 1, "143 fps to 240 Hz: %ux after %d switches", a.mult, ch);

    // fps_limit 60 and a 240 Hz monitor: 4x, reached in one switch
    dlssg_auto_init(&a, 2);
    ch = 0;
    CHECK(run(&a, 300, 5, 60, 240, 6, 40, &ch) == 4 && ch == 1, "60 fps cap to 240: %ux after %d switches", a.mult, ch);

    // seen in game: fps_limit 60 measures a hair under 60 (59.98), which must not round 240 / 60 up to 5x
    dlssg_auto_init(&a, 2);
    ch = 0;
    CHECK(run(&a, 300, 5, 59.98, 240, 6, 40, &ch) == 4 && ch == 1, "59.98 fps cap to 240: %ux after %d switches", a.mult, ch);

    // a dip and back with fps_limit 60 (measured 59.98) on a 240 Hz monitor: back to 4x, not stuck at 5x or 6x
    dlssg_auto_init(&a, 2);
    run(&a, 300, 5, 59.98, 240, 6, 20, NULL);
    run(&a, 300, 5, 50, 240, 6, 20, NULL);
    CHECK(run(&a, 300, 5, 59.98, 240, 6, 60, NULL) == 4, "fps_limit 60 after a dip to 50: %ux", a.mult);

    // fps_limit = display on a 144 Hz monitor (measured 143.97): a dip to 120 and back turns generation off again
    dlssg_auto_init(&a, 1);
    run(&a, 300, 5, 143.97, 144, 6, 20, NULL);
    run(&a, 300, 5, 120, 144, 6, 20, NULL);
    CHECK(run(&a, 300, 5, 143.97, 144, 6, 60, NULL) == 1, "144 Hz after a dip to 120: %ux", a.mult);

    // seen in game: a 120 target, 143 fps without generation and 125 at 2x: the game alone is enough, so off
    dlssg_auto_init(&a, 2);
    CHECK(run(&a, 143, 18, 1000, 120, 6, 40, NULL) == 1, "143 fps (125 at 2x) to 120: %ux", a.mult);

    // the game already reaches the target: generation goes off, and stays off
    dlssg_auto_init(&a, 2);
    ch = 0;
    CHECK(run(&a, 200, 10, 1000, 144, 6, 40, &ch) == 1 && ch == 1, "200 fps to 144: %ux after %d switches", a.mult, ch);

    // no flapping: a game right at the edge keeps one multiplier over a long run, whether generation costs it much
    // or almost nothing
    static const double costs[] = {0.5, 2, 12};
    for (int c = 0; c < 3; c++)
        for (double off = 40; off <= 260; off += 1) {
            double cost = costs[c];
            dlssg_auto_init(&a, 2);
            run(&a, off, cost, 1000, 240, 6, 20, NULL);
            ch = 0;
            unsigned m = run(&a, off, cost, 1000, 240, 6, 400, &ch);
            CHECK(ch == 0, "%.0f fps off, cost %.1f: %d switches after settling (at %ux)", off, cost, ch, m);
            CHECK(m == 1 || model(off, cost, 1000, m) * m >= 240 * 0.95 || m == 6,
                  "%.0f fps off, cost %.1f: settles at %ux below the target", off, cost, m);
        }

    // the target out of reach: the largest multiplier Streamline offers, never more
    dlssg_auto_init(&a, 2);
    CHECK(run(&a, 30, 1, 1000, 240, 4, 20, NULL) == 4, "30 fps with 4x at most: %ux", a.mult);

    // a card limited to 2x: never above it, even when asked for more
    dlssg_auto_init(&a, 5);
    CHECK(dlssg_auto_step(&a, 40, 240, 2) <= 2, "clamped to the reported 2x: %ux", a.mult);

    // a window without a measure (no frame, unknown target) changes nothing
    dlssg_auto_init(&a, 3);
    CHECK(dlssg_auto_step(&a, 0, 240, 6) == 3 && dlssg_auto_step(&a, 50, 0, 6) == 3, "no measure moved it to %ux", a.mult);

    // a short dip (one window) does not switch up; a lasting one does
    dlssg_auto_init(&a, 2);
    for (int i = 0; i < 10; i++) dlssg_auto_step(&a, 124, 240, 6);
    CHECK(dlssg_auto_step(&a, 90, 240, 6) == 2, "one slow window switched to %ux", a.mult);
    dlssg_auto_step(&a, 124, 240, 6);
    unsigned m = 2;
    for (int i = 0; i < 6; i++) m = dlssg_auto_step(&a, 90, 240, 6);
    CHECK(m == 3, "a lasting 90 fps at 2x for 240: %ux", m);

    // the rate the game could draw at, from a capped window: 30 frames in 500 ms with 250 ms waiting for the cap is
    // 120 fps of work, held to the frame limit when that is lower; no wait is the plain rate
    CHECK(fabs(dlssg_auto_capacity(30, 500000000ull, 250000000ull, 1000000000ull / 144) - 120) < 0.01, "capped window: %.2f",
          dlssg_auto_capacity(30, 500000000ull, 250000000ull, 1000000000ull / 144));
    CHECK(fabs(dlssg_auto_capacity(30, 500000000ull, 250000000ull, 1000000000ull / 60) - 60) < 0.01,
          "capped window under fps_limit 60: %.2f", dlssg_auto_capacity(30, 500000000ull, 250000000ull, 1000000000ull / 60));
    CHECK(fabs(dlssg_auto_capacity(62, 500000000ull, 0, 0) - 124) < 0.01, "no wait, no limit: %.2f",
          dlssg_auto_capacity(62, 500000000ull, 0, 0));
    // waits as long as the window (a stall counted twice, a clock step) do not divide by zero or blow up
    double c = dlssg_auto_capacity(30, 500000000ull, 600000000ull, 0);
    CHECK(c > 0 && c <= 30 / 0.025 + 0.01, "wait over the window: %.2f", c);
    CHECK(dlssg_auto_capacity(0, 500000000ull, 0, 0) == 0 && dlssg_auto_capacity(30, 0, 0, 0) == 0, "empty window");

    printf("dlssg_auto_check: %s (%d failures)\n", failures ? "FAILED" : "passed", failures);
    return failures ? 1 : 0;
}
