# Building WitcherGuide from Source

This document explains how to rebuild every compiled binary shipped in the `WitcherGuide.7z` (`v0.1.0-alpha`) Nexus Mods archive.

## Prerequisites (Windows 10 / 11 x64)

1. **.NET 10 SDK** (Windows Desktop / WPF workload): https://dotnet.microsoft.com/download
2. **Rust Toolchain** (`rustup`, MSVC x86_64 target `x86_64-pc-windows-msvc`) + **Visual Studio 2022 Build Tools** (C++ Desktop workload)
3. **Windows SDK** (`fxc.exe` — optional, only needed if modifying `.hlsl` shaders; precompiled `.dxbc` bytecode compiled from the exact `.hlsl` sources in `src/elden-ground-guide/src/shaders/` is included alongside the HLSL sources)
4. **Python 3.13+** (for running offline navigation scripts and packaging helpers)

---

## 1. Build the Rust DX12 3D Ground Renderer (`elden_ground_guide.dll`)

```powershell
cd src/elden-ground-guide
cargo build --release --lib
# Output: target/release/elden_ground_guide.dll
```

Run the unit & real-GPU DX12 tests:
```powershell
cargo test --lib -- --test-threads=1
```

*(Note: `elden_ground_guide.dll` uses zero static imports of `d3d12.dll` or `dxgi.dll` to remain safe during Mod Engine 3 early loading, and relies on open-source `fromsoftware-rs` at commit `3c8c1d7633a99309fb004c9f894ea10b7967d0e0`.)*

If you modify HLSL shaders in `src/elden-ground-guide/src/shaders/`:
```powershell
fxc /T vs_5_0 /E main /Fo arrow_vs.dxbc arrow_vs.hlsl
fxc /T vs_5_0 /E main /Fo flat_vs.dxbc flat_vs.hlsl
fxc /T ps_5_0 /E main /Fo overlay_ps.dxbc overlay_ps.hlsl
fxc /T vs_5_0 /E main /Fo grace_vs.dxbc grace_vs.hlsl
fxc /T ps_5_0 /E main /Fo grace_ps.dxbc grace_ps.hlsl
```

---

## 2. Build the Launcher, Settings, and Uninstaller Suite (C# WPF)

```powershell
dotnet publish src/installer/WitcherGuide/WitcherGuide.csproj -c Release -r win-x64 --self-contained false
dotnet publish src/installer/WitcherGuideSettings/WitcherGuideSettings.csproj -c Release -r win-x64 --self-contained false
dotnet publish src/installer/UninstallWitcherGuide/UninstallWitcherGuide.csproj -c Release -r win-x64 --self-contained false
```

Run the launcher diagnostics self-test:
```powershell
WitcherGuide.exe --test-diagnostics
```

---

## 3. Build the Read-Only Memory Probe (`MemoryProbe.exe` / `.dll`)

```powershell
dotnet publish src/memory-probe/MemoryProbe.csproj -c Release -r win-x64 --self-contained false
```

---

## 4. Build the Progression HUD (`GuideTestHud.exe` / `.dll`)

The portable build applies the portable adapters in `src/guide-hud/portable/` (see `tools/portable_hud.py`) and publishes:

```powershell
dotnet publish src/guide-hud/GuideTestHud.csproj -c Release -r win-x64 --self-contained false
```

---

## 5. Build the Save Backup Helper (`EldenSaveHotkeys.exe` / `.dll`)

```powershell
dotnet publish src/save-hotkeys/SaveHotkeys.csproj -c Release -r win-x64 --self-contained false
```

---

## 6. Third-Party Open-Source Runtimes (Unmodified Upstream Distributions)

The portable `WitcherGuide.7z` archive bundles unmodified official binaries of:
- **Mod Engine 3 (`me3-0.13.0`)**: https://github.com/garyttierney/me3 (MIT / Apache-2.0)
- **.NET Desktop Runtime (`win-x64`)**: https://github.com/dotnet/runtime (MIT)
- **Python 3.13 Embeddable Package (`win-amd64`)**: https://www.python.org/downloads/windows/ (PSF License), with PyPI wheels `numpy`, `scipy`, and `zstandard` (BSD / MIT).
