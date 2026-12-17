# Horimist

**Horimist** is a static recompilation of *The Legend of Zelda: Tears of the Kingdom* (Nintendo Switch, 2023) into a native x86-64 application for Windows and Linux ([docs/architecture.md](docs/architecture.md)).

> [!NOTE]
> Horimist is an unofficial fan project. It is not affiliated with, endorsed or sponsored by Nintendo. The Legend of Zelda and Tears of the Kingdom are trademarks of Nintendo. Horimist contains no game code or data: it works only with your own copy of the game, dumped from your own console.

> [!IMPORTANT]
> **No game files are included.** You need your own legally obtained copy of *Tears of the Kingdom*, dumped from your own console with the 1.1.0, 1.2.1 or 1.4.3 update applied: its ExeFS folder and its RomFS, as a dump tool such as [nxdumptool](https://github.com/DarkMatterCore/nxdumptool) writes them. The setup decrypts nothing and needs no keys.
>
> The game is built from your files on your machine, so the result contains the game. It is for your own use. Do not share it.

[Discord](https://discord.gg/v2ZReaD9nG) · [Releases](../../releases) · [Release notes](docs/release-notes-1.0.0-rc2.md)

<p align="center">
  <img src="docs/images/launcher-build.png" width="49%" alt="The Horimist launcher: build your game">
  <img src="docs/images/launcher-settings.png" width="49%" alt="The Horimist launcher: game settings before the build">
</p>

## What it is

Horimist turns your own dump of *Tears of the Kingdom* into a native PC game. It does not emulate the console: the
game's code is translated once, on your PC, into an x86-64 program with a Vulkan renderer. The Horimist launcher
guides that build, then starts the game and manages its saves, mods, cheats and settings.

Status: release candidate 1.0.0-rc2. The game is playable on Windows; visual bugs and crashes are
still possible. Report them as issues ([CONTRIBUTING.md](CONTRIBUTING.md)) or on the [Discord](https://discord.gg/v2ZReaD9nG).

## What you need

- A Nintendo Switch and your own copy of *Tears of the Kingdom*, with the 1.1.0, 1.2.1 or 1.4.3 update.
- Your dump of it: the **ExeFS folder** and the **RomFS** (a folder or one raw image), with the update applied, as
  [nxdumptool](https://github.com/DarkMatterCore/nxdumptool) writes them. Follow nxdumptool's own documentation.
  Horimist reads the dumped files as they are: it decrypts nothing and asks for no keys.
- Windows 10 or later, an x86-64 CPU with SSE4.2 (AVX2/FMA machines get a faster build), a GPU with Vulkan 1.3, and
  about 36 GiB free while building (20 GiB after).

Horimist does not provide, link to or help obtain game files, keys or firmware. Requests for them are closed.

## Features

- Native code, not emulation
- Game updates 1.1.0, 1.2.1 and 1.4.3; 1.2.1 and 1.4.3 saves carry over between them
- Takes the game as you dumped it: the ExeFS folder, and the RomFS as a folder or a raw image; nothing is decrypted
- 60 fps by default; up to 144 fps or the monitor's refresh rate (experimental)
- Custom resolutions (1080p, 2k...), supersampling and AMD FSR 1 upscaling
- NVIDIA DLSS / DLAA on RTX GPUs: the setup downloads `nvngx_dlss.dll` from NVIDIA's DLSS SDK repository
  (github.com/NVIDIA/DLSS, NVIDIA RTX SDK license) when it finds an RTX GPU; untick it in the setup to skip it
- AMD FSR 3.1 on any GPU, and AMD FSR 4 on Windows on the Radeon GPUs AMD's FSR SDK libraries support, in the same
  modes as DLSS: for FSR 4 the setup downloads AMD's signed FSR SDK libraries
  (github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK, AMD FSR SDK license), ticked by default with an AMD GPU
- Frame generation: AMD FSR 3 on any GPU, or NVIDIA DLSS frame generation (DLSS-G) on RTX 40 and newer, which also
  works with DLSS and HDR (2x, and up to 6x on RTX 50). Horimist does not ship NVIDIA's DLLs: with the NVIDIA DLSS
  option on, the setup reads them from NVIDIA's Streamline SDK 2.14.16 release on GitHub (about 8 MB of the 276 MB zip).
  By hand: copy `sl.interposer.dll`, `sl.common.dll`, `sl.dlss_g.dll`, `sl.reflex.dll`, `sl.pcl.dll` and
  `nvngx_dlssg.dll` from the zip's `bin/x64` (github.com/NVIDIA-RTX/Streamline/releases) next to `totk.exe`. Then pick
  NVIDIA DLSS-G under Frame generation in the settings menu (F1) and restart. DLSS-G Auto picks the multiplier itself,
  from none to the most the GPU allows, to reach a target rate such as the monitor's refresh rate
- HDR10 output with peak, game and HUD brightness settings
- Ultrawide monitors, 21:9 and 32:9 (2560x1080, 3440x1440, 3840x1600, 5120x2160, 3840x1080, 5120x1440, 7680x2160):
  the camera sees the whole width; in 1.0.0-rc2 the HUD, the menus and the map stay in the middle 16:9, unstretched
  (the layout that spread them over the width comes back in a later version)
- Other screen shapes from 4:3 to 32:9, each with the camera and the interface in that shape: 16:10 (Steam Deck,
  handhelds), 3:2 (Surface, Framework), 4:3 (iPads, CRT monitors) and phones (19.5:9, 20:9) for streaming; on shapes
  narrower than 16:9 the view can keep the 16:9 width (`vert_plus`, off by default)
- Anisotropic texture filtering up to 16x, for sharp ground into the distance
- Sharper sun shadows at a lower cost: `shadow_scale` draws the shadow maps up to 4x larger, and `shadow_far_scale`
  (half of it by default) draws the two far shadow layers smaller, where their extra detail barely shows
- The Horimist launcher: guided build from your dump, Play, saves with play statistics and save profiles, mods,
  cheats, amiibos, quality presets, recommended settings for your PC, and a notice when a newer Horimist is out
  (it asks GitHub at start; turn it off in the launcher's Settings)
- In-game settings menu (F1), with each option's performance impact, and performance overlay (F10)
- Play time across runs on the Game tab of the settings menu, kept in `playtime.txt` next to the saves, with one line per session in `playtime-sessions.txt` for the launcher's statistics
- Discord Rich Presence (the play time in your status), off by default, under a Discord application you register
- Setup in 12 languages, in-game menu in 12 ([Languages](#languages))
- Keyboard, mouse and gamepad with remapping, rumble and gyro
- Stereo or 5.1 surround sound output
- Xbox and PlayStation button prompts: Xbox's LB, RB, LT, RT, Menu, View and A, B, X, Y, or PlayStation's ○ × △ □, L1, R1, L2, R2, Options and Share, as labelled on the button to press, with either button layout
- Shaders prepared at install instead of during play
- Mods made for emulators: unpack a mod into the `mods` folder next to `totk.exe`; switch and order them in the menu. RomFS
  mods, TKMM's merged output and ExeFS code patches (`.ips`, `.pchtxt`) work; the game rebuilds itself for code patches
  ([docs/mods.md](docs/mods.md)). HD texture packs work: the port grows the texture heap a pack asks for by itself. Tested
  with the HDPacks.com 4K Texture Pack v1.0 on 1.4.3 and 1.2.1; other packs come with no guarantee
- Atmosphère cheats: put a cheat file into a mod and switch its cheats in the menu ([docs/cheats.md](docs/cheats.md))

## Languages

The game keeps the text and voices of every language it shipped with. The port's own setup and in-game menu (F1) come
in these; both follow the Windows display language, and the menu has its own choice on its Menu tab. A Traditional
Chinese Windows gets the Simplified Chinese setup and menu.

| Language | Setup | In-game menu |
|---|:---:|:---:|
| English | ✅ | ✅ |
| Русский | ✅ | ✅ |
| Português (Brasil) | ✅ | ✅ |
| 简体中文 | ✅ | ✅ |
| Deutsch | ✅ | ✅ |
| Français | ✅ | ✅ |
| Español | ✅ | ✅ |
| Italiano | ✅ | ✅ |
| Nederlands | ✅ | ✅ |
| 日本語 | ✅ | ✅ |
| 한국어 | ✅ | ✅ |
| Tiếng Việt | ✅ | ✅ |

Spotted a clumsy phrase, or want your language added? The setup texts are in `installer/text/<language>.json`, the
menu texts in `runtime/ui_text.c`; open an issue or a pull request ([CONTRIBUTING.md](CONTRIBUTING.md)). Fixes from
native speakers are welcome.

## Planned

- VRR

## Installing

### Windows

1. Download `Horimist-Setup-<version>.exe` from [Releases](../../releases/latest) and run it. It installs the
   launcher for your Windows user (no administrator rights). If SmartScreen warns about an unsigned app, choose
   *More info*, then *Run anyway*.
2. Start Horimist and press *Build*. Pick your ExeFS folder and your RomFS (the launcher finds dumps on your drives),
   the game's language and a build folder. The build takes about 20 minutes on a recent PC; your dump is checked
   against the update's files first.
3. Press *Play*.

With an NVIDIA RTX GPU the build can download NVIDIA DLSS, and with an AMD GPU AMD's FSR 4 libraries, each under its
maker's licence; untick them to skip. The portable `Horimist-<version>-windows.zip` holds the same files for those who
prefer no setup: start `Horimist.exe` from the unpacked folder.

To update, install a newer Horimist and build again on the same folder: saves and settings are kept, and the dump is
not asked for again. Settings are in the launcher, in the in-game menu (F1) and in `totk.ini`
([totk.ini.example](totk.ini.example) lists every key). Controls: [docs/controls.md](docs/controls.md).

### Linux

Not packaged for 1.0.0-rc2: the launcher is Windows only. The setup window and the game run on Linux; the AppImage
can be built from source ([docs/installer.md](docs/installer.md), "Linux release").

## Known issues in 1.0.0-rc2

- Ultrawide (21:9, 32:9): the 3D view uses the whole width, but the HUD, the menus and the map stay in the middle 16:9.
- Discord Rich Presence needs a Discord application you register yourself (`discord_app_id` in `totk.ini`).
- The launcher is in English and French; the setup and the in-game menu have 12 languages.

## Credits

Horimist is a fork of [totk-pc-recomp](https://github.com/valentderah/totk-pc-recomp) (MIT) and builds on the projects below. What was taken from each, with its license, is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

- [LAS Recomp](https://github.com/peiikai/LASRecomp)
- [MacNativeGames](https://github.com/ly05010419/MacNativeGames)
- [d2r-mobile](https://github.com/jhaizhou-ops/d2r-mobile) and [nxnative](https://github.com/seedds/nxnative)
- [SavageWindRecomp](https://github.com/Revivedx/SavageWindRecomp)
- [Ryujinx](https://github.com/Ryujinx/Ryujinx)
- [deko3d](https://github.com/devkitPro/deko3d)
- [SDL 3](https://libsdl.org), [Dear ImGui](https://github.com/ocornut/imgui), [AMD FSR 1](https://github.com/GPUOpen-Effects/FidelityFX-FSR), [Vulkan Memory Allocator](https://github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator), [libopus](https://opus-codec.org), [libvpx](https://chromium.googlesource.com/webm/libvpx), [Zstandard](https://github.com/facebook/zstd)
- [Switchbrew](https://switchbrew.org) and the Switch homebrew community

## License

The project's own code is under the [MIT License](LICENSE); third-party code keeps its own license ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). The license grants nothing for Nintendo's game.

Horimist is an independent, non-commercial fan project, not affiliated with or endorsed by Nintendo. *The Legend of Zelda*, *Tears of the Kingdom* and *Nintendo Switch* are trademarks of Nintendo.

## Building from source

[docs/building.md](docs/building.md) lists the toolchain and the steps. Everything the build writes stays under `build\` and `generated\`, which git ignores; run `tools/check_content.py` before a commit. Testers: [docs/tester-guide.md](docs/tester-guide.md).

Most of the code and documentation is written by AI coding agents (Claude Code) under the maintainer's direction; the maintainer plays every build and decides what is merged. [AGENTS.md](AGENTS.md) holds the rules they work under.
