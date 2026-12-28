# Building GraceTrail (`v0.3.0-alpha`) from Source

This document explains how to rebuild every compiled binary shipped in **`GraceTrail-0.3.0-alpha-Core.zip`** (SHA-256: `0c5e7d1292860c1f47343d1b9544a0eec6c6d11a922de89dbdd67b69a1d50024`).

Only **3 compiled binaries** are shipped in `GraceTrail-0.3.0-alpha-Core.zip`:
1. `app/ground-guide/elden_ground_guide.dll`
2. `app/hud-bin/GuideTestHud.exe`
3. `app/hud-bin/GuideTestHud.dll`

*(No installer scripts, no bundled runtimes, no `MemoryProbe.exe`, and no `EldenSaveHotkeys` are included in the `v0.3.0-alpha` split release.)*

## Prerequisites (Windows 10 / 11 x64)

1. **.NET 10 SDK** (Windows Desktop / WPF workload): https://dotnet.microsoft.com/en-us/download/dotnet/10.0
2. **Rust Toolchain** (`rustup`, MSVC target `x86_64-pc-windows-msvc`) + **Visual Studio 2022 Build Tools** (C++ Desktop workload)
3. **Windows SDK** (`fxc.exe` — optional, only needed when editing `.hlsl`/`.hlsli` shaders; precompiled `.dxbc` bytecode compiled from the exact shader sources in `src/elden-ground-guide/src/shaders/` is included)
4. **Python 3.11–3.13 (x64)** with `numpy>=2.0`, `scipy>=1.13`, `zstandard>=0.22` (for offline navigation & packaging helpers)

---

## 1. Build the Rust ME3 Native Plugin (`elden_ground_guide.dll`)

`src/elden-ground-guide/Cargo.toml` depends on:
- `eldenring` and `fromsoftware-shared` from open-source `https://github.com/vswarte/fromsoftware-rs` pinned at commit `3c8c1d7633a99309fb004c9f894ea10b7967d0e0`
- Local companion crate `../er-ngp-randomizer` (included in `src/er-ngp-randomizer/`, default feature `ngp-randomizer`)

```powershell
cd src/elden-ground-guide
cargo build --release --lib
# Output: target/release/elden_ground_guide.dll
```

Run unit tests (including `hud_launcher` conditional `DOTNET_ROOT` tests):
```powershell
cargo test --lib hud_launcher
```

Notes:
- Maintains **zero static imports** of `d3d12.dll` or `dxgi.dll` to stay safe during Mod Engine 3 early loading.
- Publishes read-only game telemetry in-process over local named pipe `\\.\pipe\EldenGuideTelemetry-v1` (`src/memory_telemetry.rs`).
- Launches sibling `app/hud-bin/GuideTestHud.exe` via `launch_detached_hud.py` (or direct fallback when bundled `pythonw.exe` is absent), setting `DOTNET_ROOT` / `DOTNET_ROOT_X64` / `DOTNET_MULTILEVEL_LOOKUP=0` **only** when a bundled `app/dotnet/dotnet.exe` exists (`src/hud_launcher.rs`).

---

## 2. Build the Checklist HUD (`GuideTestHud.exe` / `GuideTestHud.dll`)

Apply the portable adapters under `src/guide-hud/portable/` (automated by `tools/portable_hud.py`) and publish framework-dependent for `win-x64`:

```powershell
dotnet publish src/guide-hud/GuideTestHud.csproj -c Release -r win-x64 --self-contained false
```

Run the HUD self-test:
```powershell
GuideTestHud.exe --self-test
```

---

## 3. Package & Audit `GraceTrail-0.3.0-alpha-Core.zip`

`tools/build_minimal_core_v030.py` builds the zero-script minimal Core zip from a verified release `dist/` tree plus the rebuilt `elden_ground_guide.dll` and `ngp-randomizer` JSON dictionaries, redacts any local user paths in provenance metadata, updates `content-release.json` hashes inside the ZIP, and runs a strict static security/privacy audit:

```powershell
python -X utf8 tools/build_minimal_core_v030.py `
  --dist-dir <dist_dir> `
  --gg-dll src/elden-ground-guide/target/release/elden_ground_guide.dll `
  --ngp-dir <ngp_randomizer_json_dir> `
  --out-zip GraceTrail-0.3.0-alpha-Core.zip `
  --version 0.3.0-alpha
```

---

## 4. Legacy Components (Not Shipped in `v0.3.0-alpha` Split Release)

Source code under `src/installer/`, `src/memory-probe/`, and `src/save-hotkeys/` is retained for historical reference only. None of those executables are bundled in `GraceTrail-0.3.0-alpha-Core.zip`. (`src/save-hotkeys/` placeholders use `YOUR_STEAM64_ID` so no personal ID is published.)
