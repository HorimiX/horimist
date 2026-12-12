// The F1 menu's look (ui/theme.h). Colours from launcher/ui/style.css; every shape redraws a piece of the approved
// prototype's CSS (docs/superpowers/specs/2026-12-11-f1-menu-prototype.html) with ImDrawList, in our own code.
#include "theme.h"
#include "imgui_internal.h"   // ImTextCharFromUtf8, IM_PI

#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern "C" {
#include "platform/platform.h"
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
}

static ImU32 rgba(int r, int g, int b, float a) { return IM_COL32(r, g, b, (int)(a * 255.0f + 0.5f)); }

static float clamp01(float x) { return x < 0 ? 0 : x > 1 ? 1 : x; }

ImU32 th_col(ThColour c, float alpha) {
    alpha = clamp01(alpha);
    switch (c) {
    case TH_BG: return rgba(15, 21, 19, alpha);
    case TH_INK: return rgba(236, 229, 211, alpha);
    case TH_INK2: return rgba(236, 229, 211, 0.66f * alpha);
    case TH_INK3: return rgba(236, 229, 211, 0.45f * alpha);
    case TH_LINE: return rgba(236, 229, 211, 0.10f * alpha);
    case TH_GOLD: return rgba(214, 179, 94, alpha);
    case TH_RED: return rgba(229, 138, 127, alpha);
    case TH_GREEN: return rgba(123, 199, 154, alpha);
    }
    return 0;
}

ImU32 th_impact_col(int level, float alpha) {
    static const unsigned char c[5][3] = {{123, 199, 154}, {164, 201, 124}, {214, 179, 94}, {228, 152, 98}, {229, 118, 105}};
    int l = level < 0 ? 0 : level > 4 ? 4 : level;
    return rgba(c[l][0], c[l][1], c[l][2], clamp01(alpha));
}

ImU32 th_mix(ImU32 a, ImU32 b, float t) {
    t = clamp01(t);
    ImU32 out = 0;
    for (int sh = 0; sh < 32; sh += 8) {
        float x = (float)(a >> sh & 255), y = (float)(b >> sh & 255);
        out |= (ImU32)(x + (y - x) * t + 0.5f) << sh;
    }
    return out;
}

static ImU32 with_alpha(ImU32 c, float alpha) {
    return (c & 0x00FFFFFFu) | (ImU32)((float)(c >> 24) * clamp01(alpha) + 0.5f) << 24;
}

float th_unit(float scale) { return scale * 1.5f; }

// ---- title font
static ImFont *g_title[2];

uint8_t *th_fonts_add(ImFontAtlas *fa, float scale, const ImWchar *ranges) {
    g_title[0] = g_title[1] = NULL;
    const char *dir = getenv("WINDIR");
    static const struct { const char *file, *name; } kTry[] = {{"SitkaVF.ttf", "Sitka"}, {"georgiab.ttf", "Georgia"}};
    uint8_t *data = NULL;
    uint64_t size = 0;
    const char *name = "default";
    for (size_t i = 0; dir && i < sizeof kTry / sizeof *kTry && !data; i++) {
        char path[512];
        snprintf(path, sizeof path, "%s\\Fonts\\%s", dir, kTry[i].file);
        if (!(data = plat_file_read(path, &size))) continue;
        if (!menu_font_usable(data, size)) {
            rt_log("menu: title font %s left out: the font parser cannot read it", path);
            free(data);
            data = NULL;
            continue;
        }
        name = kTry[i].name;
    }
    rt_log("menu: title font %s", name);
    if (!data) return NULL;
    float u = th_unit(scale);
    const float sizes[2] = {30 * u, 20 * u};
    for (int k = 0; k < 2; k++) {
        ImFontConfig fc;
        fc.FontDataOwnedByAtlas = false;
        g_title[k] = fa->AddFontFromMemoryTTF(data, (int)size, sizes[k], &fc, ranges);
    }
    return data;
}

ImFont *th_title_font(ThTitle size, const char *text) {
    ImFont *f = g_title[size == TH_TITLE_SMALL];
    if (!f || !text) return NULL;
    for (const char *p = text; *p;) {
        unsigned c = 0;
        int n = ImTextCharFromUtf8(&c, p, NULL);
        if (n <= 0) break;
        p += n;
        if (c > ' ' && !f->FindGlyphNoFallback((ImWchar)c)) return NULL;
    }
    return f;
}

// ---- icons: the prototype's 16x16 line drawings
void th_icon(ImDrawList *dl, ThIcon icon, ImVec2 centre, float size, ImU32 col) {
    float k = size / 16.0f, w = 1.35f * k;
    auto P = [&](float x, float y) { return ImVec2(centre.x + (x - 8) * k, centre.y + (y - 8) * k); };
    auto line = [&](float x0, float y0, float x1, float y1) { dl->AddLine(P(x0, y0), P(x1, y1), col, w); };
    auto poly = [&](const float *xy, int n) {
        for (int i = 0; i < n; i++) dl->PathLineTo(P(xy[2 * i], xy[2 * i + 1]));
        dl->PathStroke(col, ImDrawFlags_Closed, w);
    };
    auto rect = [&](float x0, float y0, float x1, float y1, float r) { dl->AddRect(P(x0, y0), P(x1, y1), col, r * k, 0, w); };
    switch (icon) {
    case TH_ICON_PICTURE:
        rect(2, 3, 14, 12, 2);
        line(5, 14, 11, 14);
        break;
    case TH_ICON_GRAPHICS: {
        static const float h[] = {8, 2, 14, 5.5f, 14, 10.5f, 8, 14, 2, 10.5f, 2, 5.5f};
        poly(h, 6);
        break;
    }
    case TH_ICON_PERFORMANCE:
        dl->PathArcTo(P(8, 12), 6 * k, IM_PI, 2 * IM_PI, 20);
        dl->PathStroke(col, 0, w);
        line(8, 12, 11, 8);
        break;
    case TH_ICON_GAME: {
        static const float s[] = {8, 2, 9.8f, 6, 14, 6.4f, 10.8f, 9.2f, 11.8f, 13.5f, 8, 11.3f, 4.2f, 13.5f, 5.2f, 9.2f, 2, 6.4f, 6.2f, 6};
        poly(s, 10);
        break;
    }
    case TH_ICON_CONTROLS:
        rect(1.5f, 5, 14.5f, 12, 3.5f);
        line(5, 7, 5, 10);
        line(3.5f, 8.5f, 6.5f, 8.5f);
        break;
    case TH_ICON_SOUND: {
        static const float s[] = {3, 6, 5, 6, 8, 3, 8, 13, 5, 10, 3, 10};
        poly(s, 6);
        dl->PathArcTo(P(8.55f, 8), 3.5f * k, -0.795f, 0.795f, 12);
        dl->PathStroke(col, 0, w);
        break;
    }
    case TH_ICON_MODS:
        rect(3, 3, 7, 7, 0);
        rect(9, 3, 13, 7, 0);
        rect(3, 9, 7, 13, 0);
        rect(9, 9, 13, 13, 0);
        break;
    case TH_ICON_CHEATS:
        line(8, 2, 8, 5); line(8, 11, 8, 14); line(2, 8, 5, 8); line(11, 8, 14, 8);
        line(4, 4, 6, 6); line(10, 10, 12, 12); line(12, 4, 10, 6); line(6, 10, 4, 12);
        break;
    case TH_ICON_AMIIBO:
        dl->AddCircle(P(8, 4.5f), 2.2f * k, col, 16, w);
        dl->PathLineTo(P(4, 14));
        dl->PathBezierCubicCurveTo(P(4, 11), P(5.8f, 9), P(8, 9));
        dl->PathBezierCubicCurveTo(P(10.2f, 9), P(12, 11), P(12, 14));
        dl->PathStroke(col, 0, w);
        break;
    case TH_ICON_ADVANCED:
        dl->AddCircle(P(8, 8), 2.3f * k, col, 16, w);
        line(8, 1.5f, 8, 3.5f); line(8, 12.5f, 8, 14.5f); line(1.5f, 8, 3.5f, 8); line(12.5f, 8, 14.5f, 8);
        line(3.4f, 3.4f, 4.8f, 4.8f); line(11.2f, 11.2f, 12.6f, 12.6f); line(12.6f, 3.4f, 11.2f, 4.8f);
        line(4.8f, 11.2f, 3.4f, 12.6f);
        break;
    }
}

// A rounded rectangle filled with a vertical gradient: ImGui has no rounded gradient, so the top and bottom bands
// (as tall as the rounding) are plain rounded fills and the middle carries the gradient.
static void rounded_gradient(ImDrawList *dl, ImVec2 a, ImVec2 b, float r, ImU32 top, ImU32 bottom) {
    r = fminf(r, fminf(b.x - a.x, b.y - a.y) * 0.5f);
    if (r < 1) {
        dl->AddRectFilledMultiColor(a, b, top, top, bottom, bottom);
        return;
    }
    dl->AddRectFilled(a, ImVec2(b.x, a.y + r + 1), top, r, ImDrawFlags_RoundCornersTop);
    dl->AddRectFilledMultiColor(ImVec2(a.x, a.y + r), ImVec2(b.x, b.y - r), top, top, bottom, bottom);
    dl->AddRectFilled(ImVec2(a.x, b.y - r - 1), b, bottom, r, ImDrawFlags_RoundCornersBottom);
}

// box-shadow: 0 dy blur rgba(0,0,0,strength) as layers of growing, fading rounded rectangles
static void soft_shadow(ImDrawList *dl, ImVec2 a, ImVec2 b, float r, float dy, float blur, float strength) {
    const int n = 8;
    for (int i = n; i >= 1; i--) {
        float t = (float)i / n, g = blur * t * 0.5f;
        dl->AddRectFilled(ImVec2(a.x - g, a.y - g + dy), ImVec2(b.x + g, b.y + g + dy), rgba(0, 0, 0, strength * (1 - t) * 0.35f),
                          r + g);
    }
}

void th_panel(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float alpha) {
    float r = 22 * u;
    soft_shadow(dl, a, b, r, 40 * u, 120 * u, 0.55f * alpha);
    rounded_gradient(dl, a, b, r, rgba(18, 25, 22, 0.92f * alpha), rgba(12, 17, 15, 0.94f * alpha));
    dl->AddRect(a, b, th_col(TH_LINE, alpha), r, 0, fmaxf(1.0f, u * 0.75f));
    dl->AddLine(ImVec2(a.x + r, a.y + 1.5f), ImVec2(b.x - r, a.y + 1.5f), rgba(255, 255, 255, 0.06f * alpha), 1.0f);
}

// The prototype's contour lines: four curves and three rings in a 400x300 box stretched over the panel and 40 px past
// each edge; each S segment's first control point is the previous one reflected about the joint.
void th_contours(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float alpha) {
    ImVec2 o(a.x - 40 * u, a.y - 40 * u);
    float sx = (b.x - a.x + 80 * u) / 400.0f, sy = (b.y - a.y + 80 * u) / 300.0f;
    auto P = [&](float x, float y) { return ImVec2(o.x + x * sx, o.y + y * sy); };
    ImU32 col = th_col(TH_INK, 0.06f * alpha);
    float w = fmaxf(1.0f, 0.6f * sx);
    static const float c[4][14] = {
        {-20, 60, 60, 20, 120, 90, 200, 50, 280, 10, 340, 30, 420, 70},
        {-20, 90, 60, 50, 130, 120, 210, 80, 290, 40, 340, 60, 420, 100},
        {-20, 200, 80, 160, 140, 240, 230, 200, 320, 160, 350, 170, 420, 210},
        {-20, 230, 80, 190, 150, 270, 240, 230, 330, 190, 350, 200, 420, 240},
    };
    dl->PushClipRect(a, b, true);
    for (const float *p : c) {
        dl->PathLineTo(P(p[0], p[1]));
        dl->PathBezierCubicCurveTo(P(p[2], p[3]), P(p[4], p[5]), P(p[6], p[7]));
        dl->PathBezierCubicCurveTo(P(p[8], p[9]), P(p[10], p[11]), P(p[12], p[13]));
        dl->PathStroke(col, 0, w);
    }
    static const float rings[3][2] = {{40, 22}, {70, 40}, {100, 58}};
    for (const float *r : rings) dl->AddEllipse(P(300, 150), ImVec2(r[0] * sx, r[1] * sy), col, 0, 64, w);
    dl->PopClipRect();
}

void th_glass(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float alpha) {
    float r = (b.y - a.y) * 0.5f;
    soft_shadow(dl, a, b, r, 10 * u, 30 * u, 0.35f * alpha);
    // over the panel, not over the blurred game: a dark base so the white glass reads
    dl->AddRectFilled(a, b, rgba(14, 20, 18, 0.80f * alpha), r);
    rounded_gradient(dl, a, b, r, rgba(255, 255, 255, 0.09f * alpha), rgba(255, 255, 255, 0.04f * alpha));
    dl->AddRect(a, b, rgba(255, 255, 255, 0.10f * alpha), r, 0, 1.0f);
    dl->AddLine(ImVec2(a.x + r, a.y + 1.5f), ImVec2(b.x - r, a.y + 1.5f), rgba(255, 255, 255, 0.08f * alpha), 1.0f);
}

void th_focus(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float amount) {
    amount = clamp01(amount);
    if (amount <= 0) return;
    float r = 12 * u;
    for (int i = 4; i >= 1; i--) {   // 0 0 24px rgba(gold,.08)
        float g = 6 * u * i;
        dl->AddRectFilled(ImVec2(a.x - g * 0.5f, a.y - g * 0.5f), ImVec2(b.x + g * 0.5f, b.y + g * 0.5f),
                          th_col(TH_GOLD, 0.025f * amount * (5 - i) / 4), r + g * 0.5f);
    }
    dl->AddRectFilled(a, b, th_col(TH_GOLD, 0.07f * amount), r);
    dl->AddRect(ImVec2(a.x + 0.5f, a.y + 0.5f), ImVec2(b.x - 0.5f, b.y - 0.5f), th_col(TH_GOLD, 0.45f * amount), r, 0,
                fmaxf(1.0f, u * 0.75f));
}

void th_switch(ImDrawList *dl, ImVec2 pos, float u, float on, float alpha) {
    on = clamp01(on);
    ImVec2 b(pos.x + 38 * u, pos.y + 22 * u);
    dl->AddRectFilled(pos, b, th_mix(th_col(TH_INK, 0.14f * alpha), th_col(TH_GOLD, alpha), on), 11 * u);
    ImVec2 knob(pos.x + (3 + 8 + 16 * on) * u, pos.y + 11 * u);
    dl->AddCircleFilled(knob, 8 * u, th_mix(th_col(TH_INK, alpha), rgba(26, 20, 8, alpha), on), 24);
}

void th_slider(ImDrawList *dl, ImVec2 pos, float width, float u, float frac, float alpha) {
    frac = clamp01(frac);
    float h = 2 * u;
    dl->AddRectFilled(ImVec2(pos.x, pos.y - h), ImVec2(pos.x + width, pos.y + h), th_col(TH_INK, 0.14f * alpha), h);
    float x = pos.x + width * frac;
    if (frac > 0) dl->AddRectFilled(ImVec2(pos.x, pos.y - h), ImVec2(x, pos.y + h), th_col(TH_GOLD, alpha), h);
    dl->AddCircleFilled(ImVec2(x, pos.y), 11 * u, th_col(TH_GOLD, 0.25f * alpha), 24);
    dl->AddCircleFilled(ImVec2(x, pos.y), 7 * u, th_col(TH_INK, alpha), 24);
}

void th_gauge(ImDrawList *dl, ImVec2 pos, float width, float u, int level, float amount) {
    float gap = 4 * u, w = (width - 3 * gap) / 4, h = 4 * u;
    for (int i = 0; i < 4; i++) {
        ImVec2 a(pos.x + i * (w + gap), pos.y);
        ImU32 off = th_col(TH_INK, 0.10f), lit = th_impact_col(level);
        dl->AddRectFilled(a, ImVec2(a.x + w, a.y + h), i < level ? th_mix(off, lit, amount) : off, 2 * u);
    }
}

static float small_text(ImDrawList *dl, ImVec2 pos, float size, ImU32 col, const char *text) {
    ImFont *f = ImGui::GetFont();
    ImVec2 ts = f->CalcTextSizeA(size, FLT_MAX, 0, text);
    dl->AddText(f, size, pos, col, text);
    return ts.x;
}

float th_chip(ImDrawList *dl, ImVec2 pos, float u, const char *text, float alpha) {
    float size = 10.5f * u, px = 7 * u, py = 2 * u;
    float tw = ImGui::GetFont()->CalcTextSizeA(size, FLT_MAX, 0, text).x;
    ImVec2 b(pos.x + tw + 2 * px, pos.y + size + 2 * py);
    dl->AddRect(pos, b, th_col(TH_LINE, alpha), 6 * u, 0, 1.0f);
    small_text(dl, ImVec2(pos.x + px, pos.y + py), size, th_col(TH_INK2, alpha), text);
    return b.x - pos.x;
}

float th_pad_key(ImDrawList *dl, ImVec2 pos, float u, const char *glyph, float alpha) {
    float size = 11 * u, h = 20 * u;
    float tw = ImGui::GetFont()->CalcTextSizeA(size, FLT_MAX, 0, glyph).x;
    float w = fmaxf(h, tw + 10 * u);
    dl->AddRectFilled(pos, ImVec2(pos.x + w, pos.y + h), th_col(TH_INK, 0.15f * alpha), h * 0.5f);
    small_text(dl, ImVec2(pos.x + (w - tw) * 0.5f, pos.y + (h - size) * 0.5f), size, th_col(TH_INK, alpha), glyph);
    return w;
}

void th_rule(ImDrawList *dl, ImVec2 a, float width, ImU32 col) {
    ImU32 clear = with_alpha(col, 0);
    dl->AddRectFilledMultiColor(a, ImVec2(a.x + width, a.y + 1), col, clear, clear, col);
}

void th_popup(void) { ImGui::SetWindowFontScale(0.8f); }   // as the menu window (menu.cpp layout_menu)

bool th_button(const char *label, ImVec2 size, bool primary) {
    if (!primary) return ImGui::Button(label, size);
    ImGui::PushStyleColor(ImGuiCol_Button, th_col(TH_GOLD, 0.92f));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered, th_col(TH_GOLD));
    ImGui::PushStyleColor(ImGuiCol_ButtonActive, th_mix(th_col(TH_GOLD), rgba(255, 240, 200, 1), 0.3f));
    ImGui::PushStyleColor(ImGuiCol_Text, rgba(26, 20, 8, 1));
    bool r = ImGui::Button(label, size);
    ImGui::PopStyleColor(4);
    return r;
}

void th_style(ImGuiStyle &s) {
    s.PopupRounding = 16;
    s.PopupBorderSize = 1;
    ImVec4 *c = s.Colors;
    auto v = [](ImU32 x) { return ImGui::ColorConvertU32ToFloat4(x); };
    c[ImGuiCol_WindowBg] = v(rgba(15, 21, 19, 0.94f));
    c[ImGuiCol_PopupBg] = v(rgba(18, 25, 22, 0.98f));
    c[ImGuiCol_Border] = v(th_col(TH_LINE));
    c[ImGuiCol_Text] = v(th_col(TH_INK));
    c[ImGuiCol_TextDisabled] = v(th_col(TH_INK3));
    c[ImGuiCol_Button] = v(th_col(TH_INK, 0.07f));
    c[ImGuiCol_ButtonHovered] = v(th_col(TH_GOLD, 0.20f));
    c[ImGuiCol_ButtonActive] = v(th_col(TH_GOLD, 0.32f));
    c[ImGuiCol_FrameBg] = v(th_col(TH_INK, 0.06f));
    c[ImGuiCol_FrameBgHovered] = v(th_col(TH_GOLD, 0.14f));
    c[ImGuiCol_FrameBgActive] = v(th_col(TH_GOLD, 0.22f));
    c[ImGuiCol_Header] = v(th_col(TH_GOLD, 0.12f));
    c[ImGuiCol_HeaderHovered] = v(th_col(TH_GOLD, 0.20f));
    c[ImGuiCol_HeaderActive] = v(th_col(TH_GOLD, 0.30f));
    c[ImGuiCol_Tab] = v(th_col(TH_INK, 0.05f));
    c[ImGuiCol_TabHovered] = v(th_col(TH_GOLD, 0.18f));
    c[ImGuiCol_TabSelected] = v(th_col(TH_GOLD, 0.14f));
    c[ImGuiCol_TabSelectedOverline] = v(th_col(TH_GOLD));
    c[ImGuiCol_NavCursor] = v(th_col(TH_GOLD));
    c[ImGuiCol_Separator] = v(th_col(TH_LINE));
    c[ImGuiCol_CheckMark] = v(th_col(TH_GOLD));
    c[ImGuiCol_SliderGrab] = v(th_col(TH_GOLD));
    c[ImGuiCol_SliderGrabActive] = v(th_col(TH_GOLD));
    c[ImGuiCol_ScrollbarBg] = v(0);
    c[ImGuiCol_ScrollbarGrab] = v(th_col(TH_INK, 0.14f));
    c[ImGuiCol_ScrollbarGrabHovered] = v(th_col(TH_INK, 0.24f));
    c[ImGuiCol_ScrollbarGrabActive] = v(th_col(TH_GOLD, 0.45f));
    c[ImGuiCol_ModalWindowDimBg] = v(rgba(5, 8, 7, 0.55f));
}
