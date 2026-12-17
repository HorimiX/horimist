// Two-pane settings pages (option_rows.h): rows on the left, the selected or hovered row's description on the right.
//
// Adapted from SavageWindRecomp's runtime/ui/option_rows.mm (https://github.com/Revivedx/SavageWindRecomp @
// 575ad88e02f9a89a9a885d90039d48af33c982f4, MIT, Copyright (c) 2026 Revivedx and the Savage Wind Recomp contributors,
// Copyright (c) 2026 Peiikai): the row look, the two panes, the left / right stepping and the hold speed-up. The rows
// read and write cfg keys instead of a settings struct, take their text from the menu catalog (menu_text), and show
// the default, "after restart" and environment notes; the text field, radio and on-screen keyboard rows are not ported.
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <unordered_map>

#include "imgui.h"
#include "imgui_internal.h"   // SetKeyOwner, SetFocusID, NavCursorVisible

#include "ui/option_rows.h"
#include "ui/motion.h"
#include "ui/theme.h"

extern "C" {
#include "cfg.h"
#include "platform/platform.h"
#include "ui_text.h"
// host.h pulls in cpu.h, which is C only: the one function needed from it, as declared there.
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
}


static float g_scale = 1;
static bool g_focus_req, g_take_first;   // opt_focus_first: requested / this page's first row takes it
static char g_focus_key[64];             // opt_focus_key: the row that takes the cursor when it is next drawn
static bool g_held;                      // the last row's left / right has been held a while (steppers go faster)
static float g_bottom;                   // opt_reserve_bottom: kept free under the panes
static bool g_disable_next;              // opt_disable_next: the next row is greyed out with g_disable_note
static bool g_layout;                    // opt_layout was called: the page's areas below are set
static ImVec2 g_rows_min, g_rows_max, g_desc_min, g_desc_max;
static const char *g_disable_note;
// The rows' motion (ui/motion.h), per ImGui id; dropped when another page shows.
struct RowAnim {
    bool seen;
    Tween focus, on, frac, bump;
    char shown[64];   // the value drawn last: a different one comes in with the bump
};
static std::unordered_map<ImGuiID, RowAnim> g_anim;
static char g_page[64];        // the page the rows' motion belongs to
static float g_dt;             // this frame's seconds
static int g_motion;           // menu_motion: 0 shows every change at once
static bool g_prev_row;        // the item above is a row: a hairline separates them
static float g_prev_lit;       // how lit that row is (its hairlines fade with it)

// ---- performance impact: how much a setting can cost, shown as a card under its description and as a coloured mark on
// its row. The levels are judgements for the whole range of the setting, not for its current value. Rows with a
// measured note cite our own runs (RTX 5070, Ryzen 7 7700, 2560x1440, Hyrule Field bench); the others are estimates
// from what the setting makes the GPU or CPU do, and the card says so. A key without an entry shows no card.
enum { RES_CPU = 1, RES_GPU = 2, RES_VRAM = 4 };
enum { COST_PLAIN, COST_UP, COST_ON, COST_GAIN };   // how the cost follows the value (the card's sentence)
struct Impact {
    const char *key;
    unsigned char level;   // 0 none .. 4 very high
    unsigned char res;     // RES_* the cost lands on
    unsigned char cost;    // COST_*
    int note;              // UiTextId of a note; 0 none
    bool measured;         // the note gives our own measurement
};
static const Impact kImpacts[] = {
    {"TOTK_FULLSCREEN", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_MENU_MOTION", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_VK_PRESENT", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_PERF_OVERLAY", 1, RES_CPU, COST_ON, 0, false},
    {"TOTK_ASPECT", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_MOVIE_ASPECT", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_FOV", 1, RES_CPU | RES_GPU, COST_UP, 0, false},
    {"TOTK_VERT_PLUS", 1, RES_CPU | RES_GPU, COST_ON, 0, false},
    {"TOTK_COLOR_PRESET", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_BRIGHTNESS", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_CONTRAST", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_SATURATION", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_GAMMA", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_TEMPERATURE", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_TINT", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_VIBRANCE", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_SHADOWS", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_HIGHLIGHTS", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_COLOR_BLIND", 1, RES_GPU, COST_ON, 0, false},
    {"TOTK_HDR", 1, RES_GPU, COST_ON, 0, false},
    {"TOTK_HDR_PEAK_NITS", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_HDR_GAME_NITS", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_HDR_UI_NITS", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_HDR_HUE", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_GFX_PRESET", 3, RES_CPU | RES_GPU | RES_VRAM, COST_UP, 0, false},
    {"TOTK_OUTPUT_RES", 4, RES_GPU | RES_VRAM, COST_UP, 0, false},
    {"TOTK_HUD_WIDTH", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_RENDER_SCALE", 4, RES_GPU | RES_VRAM, COST_UP, 0, false},
    {"TOTK_DYNAMIC_RES", 2, RES_GPU, COST_GAIN, 0, false},
    {"TOTK_SCENE_UPSCALER", 2, RES_GPU | RES_VRAM, COST_PLAIN, UI_MENU_IMPACT_NOTE_SCENE_UPSCALER, true},
    {"TOTK_DLSS", 3, RES_GPU, COST_GAIN, 0, false},
    {"TOTK_FSR_SHARPNESS", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_DLSS_SHARPNESS", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_DLSS_PRESET", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_DLSS_CHAR_MASK", 1, RES_GPU, COST_ON, 0, false},
    {"TOTK_DLSS_FIXED_EXPOSURE", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_SHADOW_RES", 2, RES_GPU | RES_VRAM, COST_UP, 0, false},
    {"TOTK_SHADOW_SCALE", 4, RES_GPU | RES_VRAM, COST_UP, UI_MENU_IMPACT_NOTE_SHADOW_SCALE, true},
    {"TOTK_SHADOW_FAR_SCALE", 2, RES_GPU, COST_UP, 0, false},
    {"TOTK_SHADOW_RANGE", 2, RES_CPU | RES_GPU, COST_UP, 0, false},
    {"TOTK_PCSS", 2, RES_GPU, COST_UP, 0, false},
    {"TOTK_CONTACT_SHADOWS", 2, RES_GPU, COST_UP, 0, false},
    {"TOTK_DRAW_DISTANCE", 1, RES_CPU | RES_GPU, COST_UP, 0, false},
    {"TOTK_LOD_DISTANCE", 3, RES_GPU | RES_VRAM, COST_UP, 0, false},
    {"TOTK_LOD_STEADY", 1, RES_GPU, COST_ON, 0, false},
    {"TOTK_GRASS_RANGE", 3, RES_CPU | RES_GPU, COST_UP, 0, false},
    {"TOTK_FOG_STRENGTH", 0, 0, COST_PLAIN, UI_MENU_IMPACT_NOTE_FOG, false},
    {"TOTK_ANISO", 1, RES_GPU, COST_UP, 0, false},
    {"TOTK_UPSCALER", 1, RES_GPU, COST_PLAIN, 0, false},
    {"TOTK_SHARPNESS", 0, 0, COST_PLAIN, 0, false},
    {"TOTK_FXAA", 1, RES_GPU, COST_ON, 0, false},
    {"TOTK_FPS_LIMIT", 4, RES_CPU | RES_GPU, COST_UP, 0, false},
    {"TOTK_FRAME_GEN", 2, RES_GPU | RES_VRAM, COST_GAIN, 0, false},
    {"TOTK_DLSSG_FRAMES", 2, RES_GPU | RES_VRAM, COST_GAIN, 0, false},
    {"TOTK_FRAME_QUEUE", 1, RES_CPU, COST_GAIN, 0, false},
    {"TOTK_REFLEX", 0, 0, COST_PLAIN, UI_MENU_IMPACT_NOTE_REFLEX, true},
    {"TOTK_REPLAY_WORKERS", 1, RES_CPU, COST_PLAIN, UI_MENU_IMPACT_NOTE_REPLAY, true},
};

static const Impact *impact_of(const char *key) {
    for (const Impact &i : kImpacts)
        if (!strcmp(i.key, key)) return &i;
    return NULL;
}

// The description pane: this frame's hovered and selected rows, the page's first row, and the last one shown.
struct Desc { char title[160], key[64], text[UI_DESC_BYTES]; };
static Desc g_hover, g_focus, g_first, g_shown;

// label: the row's name, the pane's heading. disabled: the note of a row opt_disable_next greyed out, else NULL.
static void desc_set(Desc &d, const char *label, const char *desc, const char *key, const CfgMeta *m,
                     const char *disabled) {
    snprintf(d.title, sizeof d.title, "%s", label ? label : "");
    snprintf(d.key, sizeof d.key, "%s", key ? key : "");
    int n = snprintf(d.text, sizeof d.text, "%s", desc);
    if (n < 0 || n >= (int)sizeof d.text) return;
    if (disabled)
        snprintf(d.text + n, sizeof d.text - n, "\n\n%s", disabled);
    else if (cfg_from_env(key))
        snprintf(d.text + n, sizeof d.text - n, "\n\n%s %s", menu_text(UI_MENU_SET_BY_ENV), key);
    else if (m && !m->live)
        snprintf(d.text + n, sizeof d.text - n, "\n\n%s", menu_text(UI_MENU_AFTER_RESTART));
}

void opt_focus_first(void) { g_focus_req = true; }

void opt_focus_key(const char *key) { snprintf(g_focus_key, sizeof g_focus_key, "%s", key); }

void opt_reserve_bottom(float h) { g_bottom = h; }
float opt_bottom(void) { return g_bottom; }

void opt_disable_next(UiTextId note) { opt_disable_next_text(menu_text(note)); }

void opt_disable_next_text(const char *note) {
    g_disable_next = true;
    g_disable_note = note;
}

void opt_layout(ImVec2 rows_min, ImVec2 rows_max, ImVec2 desc_min, ImVec2 desc_max) {
    g_layout = true;
    g_rows_min = rows_min, g_rows_max = rows_max, g_desc_min = desc_min, g_desc_max = desc_max;
}

void opt_begin(const char *id, float scale) {
    g_scale = scale;
    if (strcmp(g_page, id)) {   // another page: its own rows' motion, and no description left from the last page
        g_anim.clear();
        snprintf(g_page, sizeof g_page, "%s", id);
        g_shown.title[0] = g_shown.key[0] = g_shown.text[0] = 0;
    }
    g_dt = ImGui::GetIO().DeltaTime;
    g_motion = motion_enabled();
    g_prev_row = false;
    g_take_first = g_focus_req;
    g_focus_req = false;
    if (g_take_first) ImGui::NavMoveRequestCancel();   // this frame's move goes to the first row instead
    g_hover.text[0] = g_focus.text[0] = g_first.text[0] = 0;
    ImVec2 avail = ImGui::GetContentRegionAvail();
    avail.y -= g_bottom;
    ImGui::PushID(id);
    ImVec2 size(avail.x * 0.58f, avail.y);
    if (g_layout) {
        ImGui::SetCursorScreenPos(g_rows_min);
        size = ImVec2(g_rows_max.x - g_rows_min.x, g_rows_max.y - g_rows_min.y);
    }
    ImGui::BeginChild("##rows", size, ImGuiChildFlags_NavFlattened);
    // rows touch, a hairline between them (row_text); headings and text keep their own margins
    ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing, ImVec2(ImGui::GetStyle().ItemSpacing.x, 0));
}

// Text wrapped to w at size, drawn at (x, y) with lines line_h times the size apart (paragraph breaks at '\n');
// returns its height.
static float draw_para(ImDrawList *dl, ImFont *font, float x, float y, float w, float size, ImU32 col, const char *t,
                       float line_h) {
    float y0 = y, step = size * line_h;
    const char *end = t + strlen(t);
    while (t < end) {
        if (*t == '\n') {
            y += step;
            t++;
            continue;
        }
        const char *nl = (const char *)memchr(t, '\n', end - t), *stop = nl ? nl : end;
        const char *brk = font->CalcWordWrapPositionA(size / font->FontSize, t, stop, w);
        if (brk == t) brk = t + 1;   // a word wider than the pane: one character a line rather than none
        dl->AddText(font, size, ImVec2(x, y), col, t, brk);
        y += step;
        t = brk;
        while (t < stop && *t == ' ') t++;
        if (t == stop && nl) t = nl + 1;
    }
    return y - y0;
}

// The performance impact card at (x, y), w wide: the heading and the level, the four-segment gauge in the level's
// colour (gauge: how far its segments have blended in), the resources it lands on as chips, how the cost follows the
// value, the note, and whether the figure is measured. Returns its height.
static float impact_card(ImDrawList *dl, float x, float y, float w, const Impact &im, float alpha, float gauge) {
    float u = th_unit(g_scale), fs = ImGui::GetFontSize(), small = fs * 11.5f / 14, body = fs * 12.5f / 14,
          pad = 14 * u;
    float ix = x + pad, iw = w - pad * 2, cy = y + pad;
    ImFont *font = ImGui::GetFont();
    dl->ChannelsSplit(2);
    dl->ChannelsSetCurrent(1);
    dl->AddText(font, small, ImVec2(ix, cy), th_col(TH_INK3, alpha), menu_text(UI_MENU_IMPACT_TITLE));
    static const UiTextId levels[5] = {UI_MENU_IMPACT_NONE, UI_MENU_IMPACT_LOW, UI_MENU_IMPACT_MEDIUM,
                                       UI_MENU_IMPACT_HIGH, UI_MENU_IMPACT_VERY_HIGH};
    const char *lv = menu_text(levels[im.level > 4 ? 4 : im.level]);
    float lw = font->CalcTextSizeA(small, FLT_MAX, 0, lv).x;
    dl->AddText(font, small, ImVec2(ix + iw - lw, cy), th_impact_col(im.level, alpha), lv);
    cy += small + 10 * u;
    th_gauge(dl, ImVec2(ix, cy), iw, u, im.level, gauge);
    cy += 4 * u + 10 * u;
    static const struct { int bit; UiTextId name; } res[] = {
        {RES_CPU, UI_MENU_IMPACT_CPU}, {RES_GPU, UI_MENU_IMPACT_GPU}, {RES_VRAM, UI_MENU_IMPACT_VRAM}};
    float chip_x = ix;
    for (const auto &r : res)
        if (im.res & r.bit) chip_x += th_chip(dl, ImVec2(chip_x, cy), u, menu_text(r.name), alpha) + 6 * u;
    if (chip_x > ix) cy += 10.5f * u + 4 * u + 10 * u;
    static const UiTextId costs[] = {(UiTextId)0, UI_MENU_IMPACT_UP, UI_MENU_IMPACT_ON, UI_MENU_IMPACT_GAIN};
    if (im.cost != COST_PLAIN)
        cy += draw_para(dl, font, ix, cy, iw, body, th_col(TH_INK2, alpha), menu_text(costs[im.cost]), 1.45f) + 4 * u;
    if (im.note)
        cy += draw_para(dl, font, ix, cy, iw, body, th_col(TH_INK2, alpha), menu_text((UiTextId)im.note), 1.45f) + 4 * u;
    if (im.measured || im.level > 0)   // a setting that costs nothing needs no caveat
        cy += draw_para(dl, font, ix, cy, iw, small, th_col(TH_INK3, alpha),
                        menu_text(im.measured ? UI_MENU_IMPACT_MEASURED : UI_MENU_IMPACT_ESTIMATE), 1.4f);
    else
        cy -= 10 * u;
    float h = cy + pad - y;
    dl->ChannelsSetCurrent(0);
    dl->AddRectFilled(ImVec2(x, y), ImVec2(x + w, y + h), th_col(TH_INK, 0.025f * alpha), 12 * u);
    dl->AddRect(ImVec2(x, y), ImVec2(x + w, y + h), th_col(TH_LINE, alpha), 12 * u);
    dl->ChannelsMerge();
    return h;
}

void opt_end(void) {
    ImGui::PopStyleVar();
    ImGui::EndChild();
    // the hovered row (mouse) wins, else the selected one (controller), else the last shown, else the first row
    if (g_hover.text[0]) g_shown = g_hover;
    else if (g_focus.text[0]) g_shown = g_focus;
    else if (!g_shown.text[0] && g_first.text[0]) g_shown = g_first;   // a page without rows shows none
    ImGui::SameLine(0, 0);
    ImVec2 p = ImGui::GetCursorScreenPos(), avail = ImGui::GetContentRegionAvail();
    avail.y -= g_bottom;
    float gap = 18 * g_scale;
    ImVec2 pad(20 * g_scale, 16 * g_scale);
    if (g_layout) {   // the shell's right column: a hairline on its left and a faint wash from the top
        float u = th_unit(g_scale);
        ImDrawList *wl = ImGui::GetWindowDrawList();
        wl->AddRectFilledMultiColor(g_desc_min, g_desc_max, th_col(TH_INK, 0.02f), th_col(TH_INK, 0.02f), 0, 0);
        wl->AddLine(g_desc_min, ImVec2(g_desc_min.x, g_desc_max.y), th_col(TH_LINE));
        p = g_desc_min;
        avail = ImVec2(g_desc_max.x - g_desc_min.x, g_desc_max.y - g_desc_min.y);
        gap = 0;
        pad = ImVec2(24 * u, 30 * u);
    } else {   // the pane: a panel of its own beside the rows
        ImGui::GetWindowDrawList()->AddRectFilled(ImVec2(p.x + gap, p.y), ImVec2(p.x + avail.x, p.y + avail.y),
                                                  IM_COL32(0, 0, 0, 70), 12 * g_scale);
        ImGui::GetWindowDrawList()->AddRect(ImVec2(p.x + gap, p.y), ImVec2(p.x + avail.x, p.y + avail.y),
                                            IM_COL32(236, 194, 84, 50), 12 * g_scale);
    }
    ImGui::SetCursorScreenPos(ImVec2(p.x + gap, p.y));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, pad);
    ImGui::BeginChild("##desc", ImVec2(avail.x - gap, avail.y), ImGuiChildFlags_AlwaysUseWindowPadding,
                      ImGuiWindowFlags_NoNav);
    ImGui::PopStyleVar();
    // the row's name in serif, the description, then the performance impact card; a new row's text fades in over
    // 140 ms and its gauge blends in over 350 ms
    ImDrawList *dl = ImGui::GetWindowDrawList();
    ImVec2 o = ImGui::GetCursorScreenPos();
    float w = ImGui::GetContentRegionAvail().x, fs = ImGui::GetFontSize(), y = o.y, u = th_unit(g_scale);
    static Tween desc_in, gauge_in;
    static char shown_id[sizeof g_shown.title + sizeof g_shown.key];
    char now_id[sizeof shown_id];
    snprintf(now_id, sizeof now_id, "%s|%s", g_shown.title, g_shown.key);
    if (strcmp(now_id, shown_id)) {
        snprintf(shown_id, sizeof shown_id, "%s", now_id);
        tween_set(&desc_in, 0);
        tween_set(&gauge_in, 0);
    }
    tween_to(&desc_in, 1, 0.14f);
    tween_to(&gauge_in, 1, 0.35f);
    float da = tween_step(&desc_in, g_dt, g_motion), ga = tween_step(&gauge_in, g_dt, g_motion);
    ImFont *font = ImGui::GetFont();
    if (g_shown.title[0]) {
        ImFont *tf = th_title_font(TH_TITLE_SMALL, g_shown.title);
        float ts = 20 * u;
        ImFont *f = tf ? tf : font;
        ImVec2 sz = f->CalcTextSizeA(ts, FLT_MAX, w, g_shown.title);
        dl->AddText(f, ts, ImVec2(o.x, y), th_col(TH_INK, da), g_shown.title, NULL, w);
        y += sz.y + 10 * u;
    }
    y += draw_para(dl, font, o.x, y, w, fs * 13.0f / 14, th_col(TH_INK2, da), g_shown.text, 1.6f);
    if (const Impact *im = g_shown.key[0] ? impact_of(g_shown.key) : NULL) {
        y += 22 * u;
        y += impact_card(dl, o.x, y, w, *im, da, ga);
    }
    ImGui::Dummy(ImVec2(w, y - o.y));
    ImGui::EndChild();
    ImGui::PopID();
}

// What a row shows besides its label.
enum RowKind { ROW_TEXT, ROW_CHOICE, ROW_TOGGLE, ROW_SLIDER };
struct RowView {
    const char *value;   // right side; "" for none
    bool is_default;     // the value is the setting's default: the "default" mark, the value not highlighted
    bool arrows;         // a stepper: < value >, the arrows click too
    const char *note;    // under the value instead of the "default" mark; NULL for none
    RowKind kind = ROW_TEXT;
    bool on = false;     // ROW_TOGGLE: the switch's state
    float frac = 0;      // ROW_SLIDER: the value's place between the ends, 0..1
};

// A chevron pointing left (dir -1) or right (+1), centred at c, for a choice row's arrows: the font has no arrow glyphs.
static void chevron(ImDrawList *dl, ImVec2 c, float u, int dir, ImU32 col) {
    float hw = 3 * u, hh = 5 * u;
    dl->PathLineTo(ImVec2(c.x - hw * dir, c.y - hh));
    dl->PathLineTo(ImVec2(c.x + hw * dir, c.y));
    dl->PathLineTo(ImVec2(c.x - hw * dir, c.y + hh));
    dl->PathStroke(col, 0, 1.6f * u);
}

// One row: draws it, handles A / click and left / right while selected. Returns 2 (A / click), -1 / +1 (left / right),
// 3 / 4 (move up / down, movable rows only) or 0; always 0 for a row the environment fixes (greyed out, still selectable
// so its description shows). movable: the top / left face buttons, Ctrl+Up / Ctrl+Down and two drawn arrows move it.
// Drawn as the prototype's rows (docs/superpowers/specs/2026-12-11-f1-menu-prototype.html): a hairline between rows, the
// selected one lit in gold, a switch, a slider or < value > on the right; the value fades in from above when it changes.
static int row_text(const char *key, const char *label, const char *desc, const RowView &v, bool movable) {
    const CfgMeta *m = cfg_meta(key);
    const char *disabled = g_disable_next ? g_disable_note : NULL;
    g_disable_next = false;
    bool off = disabled || cfg_from_env(key) != 0;
    ImGui::PushID(key);
    ImVec2 p = ImGui::GetCursorScreenPos();
    const float u = th_unit(g_scale);
    // h whole pixels: ImGui truncates cursor positions, which rounds a fractional height the other way above the window's
    // top (negative y), so the page grew a pixel per row scrolled out and a row scrolled to the bottom was cut off
    float fs = ImGui::GetFontSize(), w = ImGui::GetContentRegionAvail().x, h = floorf(44 * u);
    ImGui::PushStyleColor(ImGuiCol_NavCursor, ImVec4(0, 0, 0, 0));   // the row's own outline shows the selection
    bool clicked = ImGui::InvisibleButton("##row", ImVec2(w, h), ImGuiButtonFlags_EnableNav);
    ImGui::PopStyleColor();
    ImGuiID id = ImGui::GetItemID();
    bool to_key = g_focus_key[0] && !strcmp(key, g_focus_key);
    if (g_take_first || to_key) {
        ImGui::SetFocusID(id, ImGui::GetCurrentWindow());
        ImGui::SetNavCursorVisible(true);
        if (g_take_first) ImGui::SetScrollY(0);   // the page's top: text and a heading above the first row show
        else ImGui::ScrollToItem(ImGuiScrollFlags_KeepVisibleEdgeY);   // as a cursor move would (the last row whole)
        g_take_first = false;
        if (to_key) g_focus_key[0] = 0;
    }
    bool hov = ImGui::IsItemHovered(), foc = ImGui::IsItemFocused() && ImGui::GetCurrentContext()->NavCursorVisible;
    int step = clicked && !off ? 2 : 0;
    g_held = false;
    if (foc && !off) {
        // the left stick arrives as the D-pad (menu.cpp pad_events)
        if (ImGui::IsKeyPressed(ImGuiKey_GamepadDpadLeft) || ImGui::IsKeyPressed(ImGuiKey_LeftArrow)) step = -1;
        if (ImGui::IsKeyPressed(ImGuiKey_GamepadDpadRight) || ImGui::IsKeyPressed(ImGuiKey_RightArrow)) step = 1;
        static const ImGuiKey steps[] = {ImGuiKey_GamepadDpadLeft, ImGuiKey_GamepadDpadRight, ImGuiKey_LeftArrow,
                                         ImGuiKey_RightArrow};
        for (ImGuiKey k : steps) {
            if (ImGui::GetKeyData(k)->DownDuration > 1.0f) g_held = true;
            // left and right belong to the row (navigation would otherwise move sideways into the description pane)
            ImGui::SetKeyOwner(k, id);
        }
        if (movable) {
            bool ctrl = ImGui::GetIO().KeyCtrl;
            if (ImGui::IsKeyPressed(ImGuiKey_GamepadFaceUp, false) || (ctrl && ImGui::IsKeyPressed(ImGuiKey_UpArrow)))
                step = 3;
            if (ImGui::IsKeyPressed(ImGuiKey_GamepadFaceLeft, false) || (ctrl && ImGui::IsKeyPressed(ImGuiKey_DownArrow)))
                step = 4;
        }
    }
    if (foc) {
        desc_set(g_focus, label, desc, key, m, disabled);
        // TOTK_MENU_TEST_LOG=1: each row the controller's cursor reaches, for scripted walks (docs/agents/running.md)
        static char logged[64];
        const char *tl = cfg_get("TOTK_MENU_TEST_LOG");
        if (tl && !strcmp(tl, "1") && strcmp(logged, key)) {
            snprintf(logged, sizeof logged, "%s", key);
            rt_log("menu: focus %s", key);
        }
    }
    if (hov) desc_set(g_hover, label, desc, key, m, disabled);
    if (!g_first.text[0]) desc_set(g_first, label, desc, key, m, disabled);

    // the row's motion: its light, the switch, the slider, and the value's entrance after a change. The drawn value
    // is always the setting's; only its place and alpha move.
    RowAnim &an = g_anim[id];
    if (!an.seen) {
        an.seen = true;
        tween_set(&an.on, v.on ? 1.0f : 0.0f);
        tween_set(&an.frac, v.frac);
        tween_set(&an.bump, 1);
        snprintf(an.shown, sizeof an.shown, "%s", v.value);
    }
    if (strcmp(an.shown, v.value)) {
        snprintf(an.shown, sizeof an.shown, "%s", v.value);
        tween_set(&an.bump, 0);
    }
    tween_to(&an.focus, foc ? 1.0f : hov ? 0.45f : 0.0f, 0.25f);
    tween_to(&an.on, v.on ? 1.0f : 0.0f, 0.30f);
    tween_to(&an.frac, v.frac, 0.30f);
    tween_to(&an.bump, 1, 0.25f);
    float lit = tween_step(&an.focus, g_dt, g_motion), on = tween_step(&an.on, g_dt, g_motion),
          frac = tween_step(&an.frac, g_dt, g_motion), bump = tween_step(&an.bump, g_dt, g_motion);
    const float alpha = off ? 0.45f : 1.0f;

    ImDrawList *dl = ImGui::GetWindowDrawList();
    ImFont *font = ImGui::GetFont();
    const float small = fs * 11.0f / 14, vs = fs * 13.5f / 14, pad = 14 * u;
    // the hairline over the row, gone next to a lit row
    if (g_prev_row) {
        float sa = 1 - fmaxf(lit, g_prev_lit);
        if (sa > 0) dl->AddLine(ImVec2(p.x + pad, p.y), ImVec2(p.x + w - pad, p.y), th_col(TH_LINE, sa));
    }
    th_focus(dl, ImVec2(p.x + 1, p.y + 1), ImVec2(p.x + w - 1, p.y + h - 1), u, lit * (off ? 0.6f : 1.0f));

    const char *note = disabled        ? disabled
                     : off             ? menu_text(UI_MENU_SET_BY_ENV)
                     : m && !m->live ? menu_text(UI_MENU_AFTER_RESTART)
                                     : NULL;
    // the label block (label, and its note under it) and the value block, each centred in the row
    float ty = p.y + (h - (note ? fs + 2 * u + small : fs)) * 0.5f;
    const char *vnote = v.note ? v.note : v.is_default ? menu_text(UI_MENU_DEFAULT_MARK) : NULL;
    if (vnote && !vnote[0]) vnote = NULL;
    float vy = p.y + h * 0.5f - (vnote ? (small + 2 * u) * 0.5f : 0);   // the value line's middle
    float right = p.x + w - pad, value_left = right;
    ImU32 vcol = v.is_default ? th_col(TH_INK, alpha) : th_mix(th_col(TH_INK, alpha), th_col(TH_GOLD, alpha), 0.6f);
    ImU32 bcol = (vcol & 0x00FFFFFFu) | (ImU32)((float)(vcol >> 24) * bump + 0.5f) << 24;
    float drop = (1 - bump) * 6 * u;   // the new value comes down from above
    float mx = ImGui::GetIO().MousePos.x;
    switch (v.kind) {
    case ROW_TOGGLE: {
        float sx = right - 38 * u;
        th_switch(dl, ImVec2(sx, vy - 11 * u), u, on, alpha);
        float cw = font->CalcTextSizeA(10.5f * u, FLT_MAX, 0, v.value).x + 14 * u;
        value_left = sx - 10 * u - cw;
        th_chip(dl, ImVec2(value_left, vy - (10.5f * u + 4 * u) * 0.5f), u, v.value, alpha);
        right = sx;
        break;
    }
    case ROW_SLIDER: {
        float tw = fminf(150 * u, w * 0.28f), tx = right - tw;
        th_slider(dl, ImVec2(tx, vy), tw, u, frac, alpha);
        float vw = font->CalcTextSizeA(vs, FLT_MAX, 0, v.value).x;
        value_left = tx - 14 * u - vw;
        dl->AddText(font, vs, ImVec2(value_left, vy - vs * 0.5f - drop), bcol, v.value);
        if (clicked && !off && mx >= tx - 8 * u) step = mx < tx + tw * frac ? -1 : 1;   // a click either side of the knob
        right = tx;
        break;
    }
    default: {
        float vw = font->CalcTextSizeA(vs, FLT_MAX, 0, v.value).x, x = right - vw;
        if (v.arrows && v.value[0]) {   // < value >; the arrows show on the lit row and click
            float gap = 10 * u, rcx = right - 3 * u, lcx;
            x = rcx - 3 * u - gap - vw;
            lcx = x - gap - 3 * u;
            ImU32 ac = th_col(TH_GOLD, alpha * fminf(1.0f, lit * 1.6f));
            chevron(dl, ImVec2(lcx, vy), u, -1, ac);
            chevron(dl, ImVec2(rcx, vy), u, 1, ac);
            if (clicked && !off) {
                if (mx >= lcx - gap && mx <= lcx + gap) step = -1;
                else if (mx >= rcx - gap && mx <= rcx + gap) step = 1;
            }
            value_left = lcx - 3 * u;
            right = rcx - 3 * u - gap;
        } else {
            value_left = x;
        }
        if (movable) {   // up and down arrows left of the value; a click on one moves the row
            // a fixed value column (On / Off differ in width) keeps the arrows of the rows in one line
            float aw = fs * 0.42f, gap = fs * 0.55f;
            float cx = right - fmaxf(vw, fs * 2.8f) - gap * 2 - aw;
            float uy = vy - fs * 0.40f, dy = vy + fs * 0.40f;
            ImU32 ac = th_mix(th_col(TH_INK3, alpha), th_col(TH_GOLD, alpha), lit);
            dl->AddTriangleFilled(ImVec2(cx, uy + aw * 0.7f), ImVec2(cx + aw, uy + aw * 0.7f), ImVec2(cx + aw * 0.5f, uy), ac);
            dl->AddTriangleFilled(ImVec2(cx, dy - aw * 0.7f), ImVec2(cx + aw, dy - aw * 0.7f), ImVec2(cx + aw * 0.5f, dy), ac);
            if (clicked && !off) {
                ImVec2 mp = ImGui::GetIO().MousePos;
                if (mp.x >= cx - gap * 0.5f && mp.x <= cx + aw + gap * 0.5f) step = mp.y < vy ? 3 : 4;
            }
            value_left = cx - gap;
        }
        if (v.value[0]) dl->AddText(font, vs, ImVec2(x, vy - vs * 0.5f - drop), bcol, v.value);
        break;
    }
    }
    if (vnote) {   // under the value, right-aligned with it: the default mark or the row's note
        float tw = font->CalcTextSizeA(small, FLT_MAX, 0, vnote).x;
        float nx = v.kind == ROW_TOGGLE || v.kind == ROW_SLIDER ? p.x + w - pad - tw : right - tw;
        dl->AddText(font, small, ImVec2(nx, vy + 11 * u * 0.5f + 4 * u), v.note ? th_col(TH_GOLD, 0.85f * alpha)
                                                                                   : th_col(TH_INK3, alpha), vnote);
        value_left = fminf(value_left, nx);
    }
    // the impact as a small dot in its colour before the label (none: no dot), then the label and its note
    float lx = p.x + pad + 12 * u;
    if (const Impact *im = impact_of(key))
        if (im->level > 0) dl->AddCircleFilled(ImVec2(p.x + pad + 3 * u, ty + fs * 0.52f), 3 * u, th_impact_col(im->level, alpha));
    ImVec4 clip(p.x, p.y, value_left - 12 * u, p.y + h);
    dl->AddText(font, fs, ImVec2(lx, ty), th_col(TH_INK, alpha), label, NULL, 0, &clip);
    if (note)
        dl->AddText(font, small, ImVec2(lx, ty + fs + 2 * u), off ? th_col(TH_GOLD, 0.8f) : th_col(TH_INK3), note, NULL, 0,
                    &clip);
    g_prev_row = true;
    g_prev_lit = lit;
    ImGui::PopID();
    return off ? 0 : step;
}

static int row(const char *key, UiTextId label, UiTextId desc, const RowView &v) {
    return row_text(key, menu_text(label), menu_text(desc), v, false);
}

int opt_text_row(const char *id, const char *label, const char *value, const char *note, const char *desc,
                 bool movable) {
    RowView v = {value ? value : "", false, false, note};
    return row_text(id, label, desc, v, movable);
}

// ---- writing a setting: at once in memory (live settings follow), to totk.ini a moment later (opt_save_tick)
static uint64_t g_save_at;   // plat_now_ns deadline of the pending write; 0 none
static bool g_save_logged;

static void apply(const char *key, const char *value) {
    if (*value) {
        cfg_set(key, value);
    } else {   // the automatic choice: the key unset, its line removed from totk.ini
        const char *k = key;
        cfg_reset(&k, 1);
    }
    opt_save_soon();
}

void opt_save_soon(void) { g_save_at = plat_now_ns() + 400000000ull; }

int opt_save_tick(int force) {
    if (!g_save_at || (!force && plat_now_ns() < g_save_at)) return g_save_at != 0;
    g_save_at = 0;
    if (!cfg_save() && !g_save_logged) {
        g_save_logged = true;
        rt_log("menu: could not write totk.ini; the changed settings hold for this session");
    }
    return 0;
}

// ---- rows

bool opt_toggle(const char *key, UiTextId label, UiTextId desc, bool inverted) {
    const CfgMeta *m = cfg_meta(key);
    bool set = cfg_bool(key) != 0, def = m && strcmp(m->def, "0") != 0;
    bool on = set != inverted;   // what the row shows
    RowView v = {menu_text(on ? UI_MENU_ON : UI_MENU_OFF), set == def, false, NULL, ROW_TOGGLE, on};
    if (!row(key, label, desc, v)) return false;   // any step flips it
    apply(key, set ? "0" : "1");
    return true;
}

bool opt_button(const char *id, UiTextId label, UiTextId desc, const char *value) {
    RowView v = {value ? value : "", false, false, NULL};
    return row(id, label, desc, v) == 2;   // A or a click; left and right do nothing
}

bool opt_toggle_text(const char *id, const char *label, const char *desc, bool on, const char *value) {
    // off is the plain state: its value drawn dim, without the "default" mark
    RowView v = {value ? value : menu_text(on ? UI_MENU_ON : UI_MENU_OFF), !on, false, on ? NULL : "",
                 value ? ROW_TEXT : ROW_TOGGLE, on};
    return row_text(id, label, desc, v, false) != 0;   // any step flips it
}

// A group heading: small text at ink3 in its own case (ImGui cannot uppercase accented or Cyrillic text) and a hairline
// from its end to the right edge that fades out.
static void heading(const char *title) {
    float u = th_unit(g_scale), size = ImGui::GetFontSize() * 12.0f / 14;
    ImGui::Dummy(ImVec2(0, 14 * u));
    ImVec2 p = ImGui::GetCursorScreenPos();
    float w = ImGui::GetContentRegionAvail().x, x = p.x + 4 * u;
    ImFont *font = ImGui::GetFont();
    ImVec2 sz = font->CalcTextSizeA(size, FLT_MAX, w - 8 * u, title);
    ImDrawList *dl = ImGui::GetWindowDrawList();
    dl->AddText(font, size, ImVec2(x, p.y), th_col(TH_INK3), title, NULL, w - 8 * u);
    float rx = x + sz.x + 10 * u;
    if (p.x + w > rx) th_rule(dl, ImVec2(rx, p.y + size * 0.55f), p.x + w - rx, th_col(TH_INK, 0.14f));
    ImGui::Dummy(ImVec2(w, sz.y + 6 * u));
    g_prev_row = false;
}

void opt_group_text(const char *title) { heading(title); }

void opt_text_str(const char *text, bool warn) {
    ImGui::Dummy(ImVec2(0, 4 * th_unit(g_scale)));
    ImGui::PushTextWrapPos(0);
    ImGui::PushStyleColor(ImGuiCol_Text, warn ? th_impact_col(3) : th_col(TH_INK2));
    ImGui::TextUnformatted(text);
    ImGui::PopStyleColor();
    ImGui::PopTextWrapPos();
    ImGui::Dummy(ImVec2(0, 4 * th_unit(g_scale)));
    g_prev_row = false;
}

void opt_group(UiTextId title) { heading(menu_text(title)); }

void opt_text(UiTextId text, bool warn) { opt_text_str(menu_text(text), warn); }

bool opt_choice_list(const char *key, UiTextId label, const char *const *values, const char *const *names, int n,
                     UiTextId desc, int cur, const char *note) {
    const CfgMeta *m = cfg_meta(key);
    const char *now = cfg_value(key);
    if (cur < 0)
        for (int i = 0; i < n; i++)
            if (!strcmp(values[i], now)) cur = i;
    int def = -1;
    for (int i = 0; m && i < n; i++)
        if (!strcmp(values[i], m->def)) def = i;
    RowView v = {cur >= 0 ? names[cur] : now, cur == def, true, note, ROW_CHOICE};
    int step = row(key, label, desc, v);
    if (!step || n <= 0) return false;
    int nv;
    if (cur < 0) nv = 0;
    else if (step == 2) nv = (cur + 1) % n;               // A / click: the next value, round to the first
    else nv = cur + step < 0 ? 0 : cur + step >= n ? n - 1 : cur + step;   // left / right stop at the ends
    if (nv == cur) return false;
    apply(key, values[nv]);
    return true;
}

bool opt_choice(const char *key, UiTextId label, const UiTextId *names, int n, UiTextId desc, const char *note) {
    enum { MAX = 32 };
    const CfgMeta *m = cfg_meta(key);
    const char *values[MAX], *shown[MAX];
    char buf[256];
    int k = 0;
    if (m && !m->def[0]) values[k++] = "";   // the automatic choice
    snprintf(buf, sizeof buf, "%s", m && m->values ? m->values : "");
    for (char *s = buf, *e; *s && k < MAX; s = e) {
        e = strchr(s, '|');
        if (e) *e++ = 0;
        else e = s + strlen(s);
        values[k++] = s;
    }
    if (n > k) n = k;
    for (int i = 0; i < n; i++) shown[i] = menu_text(names[i]);
    return opt_choice_list(key, label, values, shown, n, desc, -1, note);
}

bool opt_slider(const char *key, UiTextId label, float lo, float hi, UiTextId desc, float step, const char *fmt,
                const char *note, const char *fallback) {
    const char *set = cfg_get(key);
    const char *src = fallback && !(set && *set) ? fallback : key;   // unset: show the value in effect, the fallback's
    const CfgMeta *m = cfg_meta(src);
    // A key without a table default of its own (the per-stick dead zones) defaults to its fallback: the "default" mark
    // follows the fallback's default, not 0, even once the key is set.
    if (fallback && m && !m->def[0]) m = cfg_meta(fallback);
    double v = cfg_double(src), def = m && m->def[0] ? strtod(m->def, NULL) : lo;
    char shown[48];
    snprintf(shown, sizeof shown, fmt, v);
    float frac = hi > lo ? (float)((v - lo) / (hi - lo)) : 0;
    RowView rv = {shown, fabs(v - def) < step * 0.01, true, note, ROW_SLIDER, false, frac < 0 ? 0 : frac > 1 ? 1 : frac};
    int s = row(key, label, desc, rv);
    if (!s) return false;
    int steps = g_held && (hi - lo) > 40 * step ? 10 : 1;   // held: ten steps at a time over a long range
    double n = round(v / step) * step + (s == 2 ? step : s * step * steps);
    if (s == 2 && n > hi + step * 0.01) n = lo;   // A / click past the top goes round; left / right stop at the ends
    n = n < lo ? lo : n > hi ? hi : n;
    if (fabs(n - v) < step * 0.01) return false;
    char out[32];
    if (step >= 1) snprintf(out, sizeof out, "%d", (int)lround(n));
    else snprintf(out, sizeof out, "%g", round(n / step) * step);
    // Landing on the fallback's value unsets the key (its line leaves totk.ini), so the row follows the fallback again.
    apply(key, fallback && fabs(n - cfg_double(fallback)) < step * 0.01 ? "" : out);
    return true;
}

// ---- binding rows (the remapping rows of the Controls tab): a label and three cells, each its own nav item

// Text centred (left-aligned when centred is false) in [x0, x1] on a row from y to y + h, at the font size or smaller so
// a long name ("Нажатие правого стика", "Стрелка вправо") fits; under 65 % it is clipped instead.
static void fit_text(ImDrawList *dl, float x0, float x1, float y, float h, ImU32 col, const char *t, bool centred) {
    ImFont *font = ImGui::GetFont();
    float fs = ImGui::GetFontSize(), room = x1 - x0, tw = font->CalcTextSizeA(fs, FLT_MAX, 0, t).x;
    if (tw > room) {
        fs = fmaxf(fs * room / tw, fs * 0.65f);
        tw = font->CalcTextSizeA(fs, FLT_MAX, 0, t).x;
    }
    float x = centred && tw < room ? x0 + (room - tw) * 0.5f : x0;
    ImVec4 clip(x0, y, x1, y + h);
    dl->AddText(font, fs, ImVec2(x, y + (h - fs) * 0.5f), col, t, NULL, 0, &clip);
}

// The label column and the three cells of a binding row of width w.
static void bind_columns(float x, float w, float cx[3], float *cw) {
    float lw = floorf(w * 0.34f), gap = floorf(8 * g_scale);
    *cw = floorf((w - lw - gap * 3) / 3);
    for (int c = 0; c < 3; c++) cx[c] = x + lw + gap + c * (*cw + gap);
}

void opt_bind_header(UiTextId c0, UiTextId c1, UiTextId c2) {
    ImVec2 p = ImGui::GetCursorScreenPos();
    float w = ImGui::GetContentRegionAvail().x, cx[3], cw, fs = ImGui::GetFontSize() * 0.8f;
    bind_columns(p.x, w, cx, &cw);
    const UiTextId cols[3] = {c0, c1, c2};
    ImFont *font = ImGui::GetFont();
    for (int c = 0; c < 3; c++) {
        const char *t = menu_text(cols[c]);
        float tw = font->CalcTextSizeA(fs, FLT_MAX, 0, t).x;
        ImGui::GetWindowDrawList()->AddText(font, fs, ImVec2(cx[c] + (cw - tw) * 0.5f, p.y), th_col(TH_INK3), t);
    }
    ImGui::Dummy(ImVec2(w, fs * 1.2f));
}

int opt_bind_row(const char *key, const char *label, UiTextId desc, const char *const cells[3], const bool enabled[3],
                 const char *note) {
    ImGui::PushID(key);
    ImVec2 p = ImGui::GetCursorScreenPos();
    float fs = ImGui::GetFontSize(), w = ImGui::GetContentRegionAvail().x, h = floorf(fs * 1.9f), cx[3], cw;
    bind_columns(p.x, w, cx, &cw);
    ImDrawList *dl = ImGui::GetWindowDrawList();
    float u = th_unit(g_scale), r = 10 * u, pad = 6 * g_scale;
    g_prev_row = false;
    fit_text(dl, p.x + 14 * u, cx[0] - fs * 0.3f, p.y, h, th_col(TH_INK), label, false);
    int result = -1;
    bool row_foc = false, row_hov = false;
    for (int c = 0; c < 3; c++) {
        ImVec2 a(cx[c], p.y), b(cx[c] + cw, p.y + h);
        const char *t = cells[c] && cells[c][0] ? cells[c] : "-";
        if (!enabled[c]) {   // not a nav item: the cursor skips it
            dl->AddRect(a, b, th_col(TH_LINE, 0.6f), r);
            fit_text(dl, a.x + pad, b.x - pad, a.y, h, th_col(TH_INK3, 0.7f), t, true);
            continue;
        }
        ImGui::SetCursorScreenPos(a);
        ImGui::PushID(c);
        ImGui::PushStyleColor(ImGuiCol_NavCursor, ImVec4(0, 0, 0, 0));   // the cell's own border shows the selection
        bool clicked = ImGui::InvisibleButton("##cell", ImVec2(cw, h), ImGuiButtonFlags_EnableNav);
        ImGui::PopStyleColor();
        char id[80];
        snprintf(id, sizeof id, "%s#%d", key, c);
        bool to_key = g_focus_key[0] && !strcmp(id, g_focus_key);
        if (g_take_first || to_key) {
            ImGui::SetFocusID(ImGui::GetItemID(), ImGui::GetCurrentWindow());
            ImGui::SetNavCursorVisible(true);
            if (g_take_first) ImGui::SetScrollY(0);
            else ImGui::ScrollToItem(ImGuiScrollFlags_KeepVisibleEdgeY);
            g_take_first = false;
            if (to_key) g_focus_key[0] = 0;
        }
        bool hov = ImGui::IsItemHovered(), foc = ImGui::IsItemFocused() && ImGui::GetCurrentContext()->NavCursorVisible;
        row_foc |= foc;
        row_hov |= hov;
        if (clicked) result = c;
        if (foc && (ImGui::IsKeyPressed(ImGuiKey_Delete, false) || ImGui::IsKeyPressed(ImGuiKey_Backspace, false) ||
                    ImGui::IsKeyPressed(ImGuiKey_GamepadFaceUp, false)))
            result = 10 + c;
        dl->AddRectFilled(a, b, th_col(TH_INK, 0.04f), r);
        dl->AddRect(a, b, th_col(TH_LINE), r);
        th_focus(dl, a, b, u, foc ? 1.0f : hov ? 0.45f : 0.0f);
        fit_text(dl, a.x + pad, b.x - pad, a.y, h, th_col(TH_INK), t, true);
        ImGui::PopID();
    }
    char k[64];
    snprintf(k, sizeof k, "TOTK_%s", key);
    if (row_foc) desc_set(g_focus, label, menu_text(desc), k, NULL, NULL);
    if (row_hov) desc_set(g_hover, label, menu_text(desc), k, NULL, NULL);
    if (!g_first.text[0]) desc_set(g_first, label, menu_text(desc), k, NULL, NULL);
    if (note && (row_foc || row_hov)) {   // e.g. what moved here, after the description
        Desc &d = row_hov ? g_hover : g_focus;
        size_t n = strlen(d.text);
        snprintf(d.text + n, sizeof d.text - n, "\n\n%s", note);
    }
    ImGui::SetCursorScreenPos(p);
    ImGui::Dummy(ImVec2(w, h));
    ImGui::PopID();
    return result;
}
