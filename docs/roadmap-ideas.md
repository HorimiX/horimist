# Ideas for after 1.0.0-rc1

A list of ideas, not a plan: nothing here is scheduled. Each idea gives what the player gets and a rough cost
(S: days, M: a week or two, L: a large project). "Unverified" marks an idea that rests on a guess about the game's
engine that nobody has checked yet; check it before starting.

Measurements behind the priorities (Hyrule field, 1440p DLAA, RTX card): about 120 fps, the frame is GPU-bound, more
replay threads give no fps, the 6144² shadow maps take over 25 % of GPU time, and the sync-ahead readback guard causes
about 7 stutters a second (13 ms + 5 ms frame pairs).

## Already in the port

Checked against `docs/settings.md`, `docs/mods.md`, `docs/controls.md` and `runtime/` on 2026-12-15, so these are not
new ideas: DLSS and DLAA, FSR 3.1 and FSR 4 upscaling, FSR 3 frame generation (`frame_gen = fsr3`), Reflex, HDR
output, sharpening, anisotropic filtering, LOD bias, soft shadows (`pcss`), draw and LOD distance, field of view,
ultrawide with a centred HUD, direct mouse camera, free camera, remapping, gyro aiming, Discord Rich Presence, quick
save, the graphics pipeline library with a boot prebuild, and the mod loader (emulator `romfs` mods, `.ips` and
`.pchtxt` code patches, exlaunch subsdk plugins, Atmosphère cheats, HD texture packs, load order and conflict reports).

## Rendering

| Idea | Player gets | Cost |
|---|---|---|
| DLSS frame generation (DLSS-G), adapting upstream PR valentderah/totk-pc-recomp#1595. Check the redistribution terms of NVIDIA's DLSS-G binaries before shipping them. | About twice the shown frames on RTX 40/50 | M |
| XeSS upscaling (check the XeSS SDK licence first) | A better upscaler on Intel GPUs | M |
| GTAO-style ambient occlusion (Intel's XeGTAO is MIT). Unverified: which AO the game draws today. | Better contact shading everywhere | L |
| Grass and foliage: alpha-to-coverage on alpha-tested edges, a density and distance multiplier. Unverified: how the engine places grass. | Less shimmer, fuller fields | M-L |
| Higher-resolution volumetric fog. Unverified: the size of the game's fog volume. | Less banding and flicker in fog and light shafts | M |
| Screen-space contact shadows on top of the shadow maps | Grounded small objects and characters | M |
| Photo mode on top of the free camera: hide the HUD, pause, depth of field, exposure, a capture key | Screenshots for the community and promotion | M |
| Resume the parked `raytracing` branch | Large visual change, large GPU cost | L |

## Performance

| Idea | Player gets | Cost |
|---|---|---|
| Cache the far shadow cascades: redraw them every N frames or when the sun moves | The largest GPU cost cut down | M |
| A readback mode without the stall, opt-in and off by default, that keeps the Depths free of false gloom (study what the game reads at `main+0x407ed8` first) | Most of the 7 stutters a second gone; matters more with frame generation | L |
| Variable rate shading on foliage and distant geometry (`VK_KHR_fragment_shading_rate`) | GPU time back on dense scenes | M |
| Async compute to fill the ~1.1 ms the GPU sits idle each frame | A few percent of frame time | M |
| A first-run shader warm-up from the recorded pipeline list, with a progress bar in the launcher | Fewer first-visit hitches | M |
| On-disk cache of decompressed RomFS files and converted textures | Shorter loads | M |
| A benchmark button in the launcher: a fixed route, average fps, 1 % low, VRAM, a shareable result | Easier support and comparisons | S |

## A native mod API

The current loader runs mods made for the Switch. A native port can offer what no emulator can: code that runs as
PC code, with a stable API. Ideas taken from other recomp projects stay ideas: check every licence before reading
code closely, and copy nothing from GPL projects.

| Idea | Modders get | Cost |
|---|---|---|
| Native hooks: a mod DLL attaches before, after or instead of any game function, named by its guest address | Changes no Switch mod can make | L |
| Sandboxed scripting in WebAssembly (wasmtime, Apache-2.0) or Lua (MIT): events, read and write game state, actions | Safe mods that cannot harm the PC | L |
| A versioned API and a TOML manifest per mod (dependencies, required port version) | Mods that survive updates | M |
| Shader replacement by hash (SPIR-V) | Visual mods at the shader level | M |
| A post-process stage for mods with the depth buffer, the normals and the picture before the HUD | ReShade-like effects without ReShade's limits | M |
| Hot reload while a mod is developed | Fast iteration | M |
| Modder tools in the overlay: console, actor inspector, flags, teleport | Easier mod making and debugging | M |
| A mod browser in the launcher, fed by a public index (a GitHub repository) | One-click install | M |
| Safety: a clear warning for DLL mods, a save backup before a mod is switched on, a separate profile for mods that change saves | Fewer lost saves | S |

## Controls, comfort, accessibility

| Idea | Cost |
|---|---|
| DualSense haptics and adaptive triggers (bow, paraglider) | M |
| Accessibility: subtitle size, HUD scale, colour-blind filters | M |
| Skip the start-up logos | S |

## Launcher

| Idea | Cost |
|---|---|
| A "report a problem" zip: logs and config, never game files | S |
| Versioned automatic save backups, then an optional cloud copy | M |
| Delta updates | M |
| A controller ("big picture") mode | M |
| A screenshot gallery, fed by the photo mode's capture key | M |

## If only five

1. DLSS frame generation.
2. Cached far shadow cascades.
3. The readback mode without the stall.
4. Photo mode.
5. Native hooks with a versioned API, the base of the native mod API.
