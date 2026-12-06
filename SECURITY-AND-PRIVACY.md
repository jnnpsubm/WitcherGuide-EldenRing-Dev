# Security, Privacy & Binary-to-Source Mapping (`v0.2.5-alpha`)

- **Full Portable Archive:** `WitcherGuide-v0.2.5-alpha.7z` (`2,756,932,394` bytes / `2.5676 GiB`)
  - **SHA256:** `8db5e25b6c37c18ce9f4708eafdeda346a89d3323ccbff115ce4d520a928f0f9`
- **Scheme A Cumulative Update Package (`v0.2.0-alpha`–`v0.2.4-alpha` → `v0.2.5-alpha`):** `WitcherGuide-Update-v0.2.5-alpha.zip` (`232,265,039` bytes / `221.5 MiB`)
  - **SHA256:** `cec822330464d65c6dfda7e7eca64e80d8dcd1bedd3a4292bb01b261dd0af246`
  - **Zero unsigned updater `.exe`:** Uses plaintext auditable `Apply-Update.bat` + `Apply-Update.ps1` + `update-manifest.json` with pre-write and post-write SHA-256 verification.
- **Upstream Content Release:** `agy-round213r2-dev-caria-roof-cache-14tickets-qa1422-p1-20261206` (`70903cb72cbb5a325548a452cfe8fa2d90b1dd25b3b76a1882582f4f6f839072`)

## Security & Transparency Guarantees

1. **100% Offline (Zero Network Activity):** No internet requests, auto-updaters, or telemetry.
2. **Read-Only Game Interaction:** `MemoryProbe.exe` uses read-only `ReadProcessMemory`; `elden_ground_guide.dll` renders DX12 3D world-space navigation trails/depth occlusion without altering saves, gameplay balance, or event flags.
3. **ERSS2 / DLSS FrameGen / ReShade / RenoDX Safe DX12 Attachment (`src/elden-ground-guide/src/dx12_renderer.rs`):** Automatically detects early DX12 interposers (`sl.interposer.dll`, `ERSS-FG.dll`, `ReShade64.dll`, or `dxgi.dll`/`d3d12.dll` exporting `ReShadeRegisterAddon`, plus opt-out `no-iat-early.txt`) and defers hook attachment to `post_boot_fallback` once `WorldChrMan` is live, preventing startup IAT stack-overflow crashes. Maintains zero static `d3d12.dll`/`dxgi.dll` imports.
4. **Transparent ME3 Native Auto-Launch HUD (`src/elden-ground-guide/src/hud_launcher.rs`):** When `elden_ground_guide.dll` is loaded directly by an external ME3/ME2 profile (without `WitcherGuide.exe`), after verifying official Steam `eldenring.exe` SHA256 and confirming no `GuideTestHud.exe` / named pipe is already active, it starts the sibling `..\hud-bin\GuideTestHud.exe` directly via Win32 `CreateProcessW` (no shell/`cmd`/`powershell`, strict canonical containment check, opt-out via `"auto_launch_hud_from_dll": false` in `user-config.json`).
5. **Official Offline Loader:** Uses unmodified `Mod Engine 3` (`me3-0.13.0`, MIT/Apache-2.0) with `start_online = false` (Easy Anti-Cheat disabled, offline single-player only).
6. **Zero Copyrighted Game Assets, Zero Host Paths, Zero SteamIDs:** Verified by unbounded full-archive privacy scan (`4,375` files scanned, `0` SteamIDs, `0` `.sl2`/`.co2` saves, `0` local host paths, `0` raw game assets).

## Custom Compiled Binaries -> Source Mapping (`v0.2.5-alpha`)

| Binary inside `WitcherGuide-v0.2.5-alpha.7z` | Source Location in This Repo | SHA256 |
|---|---|---|
| `WitcherGuide.exe` | `src/installer/WitcherGuide/` | `042860715115063814f1f40faf9948c5bf9834631a3eed7d05c072413aa33904` |
| `WitcherGuide-Settings.exe` | `src/installer/WitcherGuideSettings/` | `4d1f8df94b9c34dd7aa21f8928a8c9de550a06ec4c34d95873cd13212099799e` |
| `Uninstall-WitcherGuide.exe` | `src/installer/UninstallWitcherGuide/` | `12c91221da6a2c81d4a4aa1c5cfeb9fefb0faefffc2e104a71195939cc1e1d5f` |
| `app/ground-guide/elden_ground_guide.dll` | `src/elden-ground-guide/` | `f2e8f0ee6643681e46b4a380fa82ec9d1619ab6a6d48773d7bde2779e42412ae` |
| `app/hud-bin/GuideTestHud.exe` | `src/guide-hud/` | `b6acf6651625d4174e43db137dc8c4f25af53065b6a1f359a6b06820746c1663` |
| `app/hud-bin/GuideTestHud.dll` | `src/guide-hud/ (+ src/guide-hud/portable/)` | `d9d022d60cfeaad0893b5d418d91cbb6b153a1d8c0ec821438a94931ea5f220f` |
| `app/memory-bin/MemoryProbe.exe` | `src/memory-probe/` | `b2618b16972c01e97b4bc3d70c3f5dc9591cc07b38e3c11ffbf7125891d5ab77` |
| `app/memory-bin/MemoryProbe.dll` | `src/memory-probe/` | `8df2ff801762fa00ad4d5098f72b3b88bffa10c8807c6307821dfaf5b9a5dc43` |
| `app/save-hotkeys/EldenSaveHotkeys.exe` | `src/save-hotkeys/` | `b5cb0b63f77361ca64bd21380c4ae7f13b1b9db8d75615d05510b6a909699206` |
| `app/save-hotkeys/EldenSaveHotkeys.dll` | `src/save-hotkeys/` | `6b9e7a42932febc6b965f4d71c5db3902e735371efa114a46e1aaa7b6b19db62` |

## Unmodified Third-Party Open-Source Binaries

| Binary inside `WitcherGuide-v0.2.5-alpha.7z` | Upstream Source & License | SHA256 |
|---|---|---|
| `mods/me3-0.13.0/bin/me3.exe` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `203a726ab40ecac6ee9deaba1aa96f741d87e12def549cdeb48f99e5fe16d52d` |
| `mods/me3-0.13.0/bin/me3-launcher.exe` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `4195535ac8448d20e620bc911772a18fc75462e4c36668968164842d787d0011` |
| `mods/me3-0.13.0/bin/me3_mod_host.dll` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `e08af3dd9d7be2655e2f245fa2bfc316aa8c6af74a3f2dc7cb0598f96c769317` |

*(Plus standard unmodified Microsoft .NET Desktop Runtime under `app/dotnet/` and PSF Python 3.13 Embeddable + PyPI `numpy`/`scipy`/`zstandard` under `app/python313/`.)*
