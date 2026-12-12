// The F1 menu's look (ui/theme.cpp): the Horimist palette of the launcher (launcher/ui/style.css), the serif title font
// read from the system, and the drawing helpers the menu shell (ui/menu.cpp) and the rows (ui/option_rows.cpp) share.
// Shapes and sizes follow the approved prototype, docs/superpowers/specs/2026-12-11-f1-menu-prototype.html; `u` is one
// prototype pixel in screen pixels (th_unit).
#pragma once
#include <stdint.h>

#include "imgui.h"

enum ThColour { TH_BG, TH_INK, TH_INK2, TH_INK3, TH_LINE, TH_GOLD, TH_RED, TH_GREEN };
ImU32 th_col(ThColour c, float alpha = 1.0f);   // alpha multiplies the colour's own
ImU32 th_impact_col(int level, float alpha = 1.0f);   // impact level 0 none .. 4 very high
ImU32 th_mix(ImU32 a, ImU32 b, float t);         // per channel, t 0..1

// One prototype pixel at the menu scale (menu.cpp menu_scale, 1 at 1080 lines): the prototype was drawn for a desk
// distance, the menu is read from a couch, so everything is 1.5 times larger.
float th_unit(float scale);

// The serif title font in two sizes (30 and 20 prototype pixels), added to the atlas after the body font. Tries Sitka
// (SitkaVF.ttf: stb_truetype reads its default instance, Sitka Text Regular, a usable weight), then Georgia Bold;
// none (Linux, or neither file readable) keeps titles in the body font. Returns the file data, to free once the atlas
// texture is made; NULL when no font was added.
uint8_t *th_fonts_add(ImFontAtlas *fa, float scale, const ImWchar *ranges);
enum ThTitle { TH_TITLE_LARGE, TH_TITLE_SMALL };
// The title font for text, or NULL (draw it with the body font) when there is none or it lacks one of text's glyphs:
// Japanese, Korean and Chinese text, a cheat named in another script.
ImFont *th_title_font(ThTitle size, const char *text);
// menu.cpp font_usable: 1 when ImGui's font parser can take the file.
int menu_font_usable(const uint8_t *d, uint64_t n);

enum ThIcon {
    TH_ICON_PICTURE, TH_ICON_GRAPHICS, TH_ICON_PERFORMANCE, TH_ICON_GAME, TH_ICON_CONTROLS,
    TH_ICON_SOUND, TH_ICON_MODS, TH_ICON_CHEATS, TH_ICON_AMIIBO, TH_ICON_ADVANCED
};
void th_icon(ImDrawList *dl, ThIcon icon, ImVec2 centre, float size, ImU32 col);

void th_panel(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float alpha);      // shadow, gradient, border, highlight
void th_contours(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float alpha);   // the contour lines, clipped to a..b
void th_glass(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float alpha);      // the help bar's glass capsule
void th_focus(ImDrawList *dl, ImVec2 a, ImVec2 b, float u, float amount);     // outline, fill and glow at amount 0..1
void th_switch(ImDrawList *dl, ImVec2 pos, float u, float on, float alpha);   // 38x22 u from pos (top left), on 0..1
void th_slider(ImDrawList *dl, ImVec2 pos, float width, float u, float frac, float alpha);   // pos: track's left middle
void th_gauge(ImDrawList *dl, ImVec2 pos, float width, float u, int level, float amount);    // 4 segments, top left
float th_chip(ImDrawList *dl, ImVec2 pos, float u, const char *text, float alpha);           // returns its width
float th_pad_key(ImDrawList *dl, ImVec2 pos, float u, const char *glyph, float alpha);       // returns its width
void th_rule(ImDrawList *dl, ImVec2 a, float width, ImU32 col);                              // fades to the right

// Over a popup the menu opens (confirmations, the key capture), right after its Begin: the menu's text size.
void th_popup(void);
// A button; primary draws it gold with dark text (the action a confirmation asks for), else in the quiet glass style.
bool th_button(const char *label, ImVec2 size, bool primary);

void th_style(ImGuiStyle &s);   // the palette on ImGui's own widgets: popups, buttons, scroll bars
