# Horimist 1.0.0-rc1 — release notes

Horimist is an unofficial fan project. It is not affiliated with, endorsed or sponsored by Nintendo. The Legend of
Zelda and Tears of the Kingdom are trademarks of Nintendo. Horimist contains no game code or data: it works only with
your own copy of the game, dumped from your own console.

Horimist is a fork of [totk-pc-recomp](https://github.com/valentderah/totk-pc-recomp) 0.5.2-rc1 (MIT).

## Install from your own dump, without keys

- The setup takes the game as a dump tool such as nxdumptool writes it, with the 1.1.0, 1.2.1 or 1.4.3 update
  applied: the **ExeFS folder**, and the **RomFS as a folder or as one raw image**. Nothing is decrypted, no key file
  is asked for, and the release carries no decryption tool.
- The update is recognised by its code; the RomFS is checked by a content digest of that update. A dump of another
  version, or one with a missing or extra file, stops at once with a message that says what was found.
- An install made by an earlier setup is updated in place without asking for the game again; its saves and
  settings are untouched.
- Chinese and Korean text uses Noto Sans CJK (SIL Open Font License), downloaded by the setup, or your own fonts.
- The launcher finds dumps on your PC and links to nxdumptool's page for how to make one.

## Horimist

- One name everywhere: the launcher, the setup, the game window and the in-game menu. New icon.
- Horimist launcher: guided first build, Play, storage, saves with play statistics and save profiles, Mods,
  Cheats, Amiibos, quality presets, game memory, recommended settings at first start, loading window on or off,
  and a notice when a newer release is out on GitHub (Settings turns the check off).
- Redesigned F1 menu: grouped side bar, descriptions with each option's performance impact, open and close
  motion with the game blurred behind it.

## Picture and performance

- DLSS: RCAS sharpening of the upscaled picture (`dlss_sharpness`, 80 by default) and the texture bias on the
  game's nearest-mip samplers too.
- Colour: Warm, Cinematic and Depths profiles; white balance, vibrance, shadows, highlights and a colour vision
  correction.
- Draw distance, model LOD distance and aerial haze strength settings, with the memory the game needs for them.
- Frame limit left to the pacer with NVIDIA Reflex; replay workers picked from the CPU.

## Known gaps in this release candidate

- **Ultrawide (21:9, 32:9):** the 3D view uses the whole width, but the HUD, the menus, the map and full-screen
  fades stay in the middle 16:9. The wide interface layout comes back in a later version. `hud_width` has no effect.
- Discord Rich Presence needs a Discord application you register yourself (`discord_app_id` in `totk.ini`).
- The launcher is Windows only and in English and French; the setup window has 12 languages.
- Not yet checked for this candidate: the setup's free-space error and Traditional Chinese text.
