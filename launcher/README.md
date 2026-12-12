# Horimist

The launcher. It finds the dumped ExeFS and RomFS on the PC, runs the installer (`python -m installer`, [docs/installer.md](../docs/installer.md)) and shows its progress, starts the game, and shows each build's storage and saves. It is a Tauri 2 app: Rust in `src/`, the page in `ui/` as plain HTML, CSS and JavaScript (no npm, no bundler).

Windows only for now. On Linux, Tauri draws with WebKitGTK, which is LGPL; that question is open, so the Tk setup stays the Linux path.

## Build and test

Needs Rust (stable) and the MSVC build tools. WebView2 is part of Windows 10 and 11.

```
cd launcher
cargo build --release      # target/release/horimist.exe
cargo test
python tools/licences.py   # the licence check of THIRD_PARTY_NOTICES.md, section "Horimist launcher"
```

## Where it looks and what it writes

- The release folder: `HORIMIST_ROOT`, else the nearest folder above the exe that holds `installer/__main__.py`. Python: that folder's `python/` (a release), then `build/py314-embed/py/` and `.venv-py314/` (a checkout).
- Its state: `%LOCALAPPDATA%\Horimist\launcher.json`, the builds it knows and its settings. On first start it takes the build named in the Tk setup's `%LOCALAPPDATA%\TotK Recomp\setup.json`.
- A build folder is only written by the installer, with one exception: restoring an automatic backup (`profile/save-backup/<time>`) replaces `profile/save/<uid>`. It runs only with the game closed and no save commit waiting in `profile/save-tx` (runtime/fs_host.c), and copies the saves it replaces to `%LOCALAPPDATA%\Horimist\save-safety\<time>` first.
- "Back up now", and removing a build, copy its saves to `Documents\Horimist\Saves`.
- A release has it at its root as `Horimist.exe` (tools/make_release.py, which also writes the licence files). `--setup` packs the release into `Horimist-Setup.exe` (`setup/horimist.nsi`, NSIS 3), which installs it in `%LOCALAPPDATA%\Programs\Horimist` with shortcuts and an uninstaller.
- Rebuilding after a code mod (`build-cache/rebuild.txt`) still goes through `installer/gui.py --rebuild`.

## Debugging

A debug build reads `HORIMIST_PAGE`: the page to open first (`welcome`, `home`, `files`, `update`, `settings`, `storage`, `saves`, `prefs`); `build:<folder>` to run the installer on that folder at once with only `--dest` (a resume); `full:<folder>` to run it with the files the scan picks, as the wizard would; `cancel<n>:full:<folder>` to cancel that run after n seconds. Release builds ignore it.

The launcher's own text is in `ui/text.js` (English and French; other languages fall back to English). The installer's steps, phases and messages come from `installer/text/<lang>.json`.

The approved look is `design/mockup-v3.html` (open it in a browser; `?screen=` picks a page).
