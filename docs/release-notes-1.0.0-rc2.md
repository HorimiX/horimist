# Horimist 1.0.0-rc2 — release notes

Horimist is an unofficial fan project. It is not affiliated with, endorsed or sponsored by Nintendo. The Legend of
Zelda and Tears of the Kingdom are trademarks of Nintendo. Horimist contains no game code or data: it works only with
your own copy of the game, dumped from your own console.

Horimist is a fork of [totk-pc-recomp](https://github.com/valentderah/totk-pc-recomp) 0.5.2-rc1 (MIT). The notes of
the first release candidate are in [release-notes-1.0.0-rc1.md](release-notes-1.0.0-rc1.md).

## Faster and smoother

Measured against 1.0.0-rc1 on the same PC (RTX 5070), same settings and same 40 s route, two runs each, frame
generation off:

| Scene | Frames per second | 95 % of frames under | 1 % low | Stutters a minute |
|---|---|---|---|---|
| Hyrule Field, 1440p, `shadow_res 2048`, `shadow_scale 4` | 140 → 155 (+11 %) | 13.0 → 9.2 ms | 60 → 67 | about 100 → 35 |
| Faron jungle, 1440p, same settings | 101 → 118 (+17 %) | 15.8 → 11.7 ms | 48 → 56 | too irregular to compare |
| Hyrule Field, 720p, render scale 50 % (the CPU limits) | 188 → 188 | 6.9 → 6.8 ms | 91 → 91 | 9 → 10 |

Where it comes from:

- **Far shadows at a lower cost.** `shadow_far_scale` (`auto` by default: half of `shadow_scale`) draws the two far
  sun shadow layers smaller. Near shadows keep their full sharpness. About +10 % with large shadow maps.
- **Fewer waits for the GPU.** With frame-ahead, the game reads a few small GPU results right after its frame wait.
  Two of those reads made the game wait for the whole frame on the GPU, which showed as stutters:
  - one-pixel readbacks written while the frame is recorded on several threads: that recording now stays on one
    thread when the read would wait too long;
  - a small map the game renders every frame (the grass map): it now goes back to the game from the frame before,
    without a wait, instead of a full wait every 17 frames.

## NVIDIA DLSS frame generation

- **DLSS-G** on RTX 40 and newer through NVIDIA Streamline (`frame_gen = dlssg`), with DLSS and HDR: 2x, and up to 6x
  on RTX 50.
- **DLSS-G Auto** (`dlssg_frames = auto`): the multiplier follows the game, from none to the most the GPU allows, to
  reach a target rate (`dlssg_fps`, the monitor's refresh rate by default) without going over it.
- The setup downloads the DLSS-G files from NVIDIA's Streamline release on GitHub when the NVIDIA DLSS option is
  ticked (about 8 MB). Horimist does not ship them. The launcher shows DLSS-G once they are installed.

## Updating

Install this setup over 1.0.0-rc1 and build again on the same folder: saves and settings are kept, and the dump is
not asked for again. The new settings take their defaults in an existing `totk.ini`.

## Known gaps in this release candidate

- **Ultrawide (21:9, 32:9):** the 3D view uses the whole width, but the HUD, the menus and the map stay in the
  middle 16:9.
- Discord Rich Presence needs a Discord application you register yourself (`discord_app_id` in `totk.ini`).
- The launcher is Windows only and in English and French; the setup window has 12 languages.
- Some stutters remain at high frame rates: a 256x256 map the game renders every few dozen frames still makes it
  wait for the whole frame.
