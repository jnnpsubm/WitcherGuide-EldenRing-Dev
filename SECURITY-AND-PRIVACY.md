# Security, Privacy & Binary-to-Source Mapping (`v0.2.6-alpha`)

- **Full Portable Archive:** `WitcherGuide-v0.2.6-alpha.7z` (`2,757,183,736` bytes / `2.5678 GiB`)
  - **SHA256:** `0f462290aad803e95d3ba44207d1cbef1d7e80178471c30746720861ee0eadde`
- **Scheme A Cumulative Update Package (`v0.2.0-alpha`–`v0.2.5-alpha` → `v0.2.6-alpha`):** `WitcherGuide-Update-v0.2.6-alpha.zip` (`340,233,266` bytes / `324.5 MiB`, 54 files)
  - **SHA256:** `14fecbd9393f47d682051dde23a173881a11ced8a8f928d75573eed90abea4f1`
  - **Zero unsigned updater `.exe`:** Uses plaintext auditable `Apply-Update.bat` + `Apply-Update.ps1` + `update-manifest.json` with pre-write and post-write SHA-256 verification and standalone temp-folder detection (`Test-IsStandaloneUpdateDir`).
- **Upstream Content Release:** `agy-round214r2-dev-siofra-caelid-c261df4a-dsub-naming-20261206` (`fc1d82fbe7b43a8e94378da5ebdb86066fb6999a8122a2c0c1c8c85b092fba9f`)

## Security & Transparency Guarantees

1. **100% Offline (Zero Network Activity):** No internet requests, auto-updaters, or telemetry.
2. **Read-Only Game Interaction:** `MemoryProbe.exe` uses read-only `ReadProcessMemory`; `elden_ground_guide.dll` renders DX12 3D world-space navigation trails/depth occlusion without altering saves, gameplay balance, or event flags.
3. **Default `post_boot_fallback` DX12 Attachment (`src/elden-ground-guide/src/dx12_renderer.rs`):** Disables early `DllMain` IAT patching by default and safely attaches all 9 DX12 COM vtable hooks (`Present`, `Present1`, `ResizeBuffers`, `ResizeBuffers1`, `ExecuteCommandLists`, `CreateDepthStencilView`, `ResourceBarrier`, `OMSetRenderTargets`, `ClearDepthStencilView`) via `post_boot_fallback` once `WorldChrMan` is live (~2s post-boot), preventing startup black-screen crashes with NVIDIA App / SteelSeries GG / ReShade / RenoDX / ERSS-FG while retaining frame-1 4K soft depth occlusion (`probe_discover_depth_from_barrier`). Legacy early IAT hooking is strictly opt-in via `enable-iat-early.txt` (overridden by `no-iat-early.txt` or detected early DX12 interposers). Maintains zero static `d3d12.dll`/`dxgi.dll` imports.
4. **Transparent Steam-Detached ME3 Native Auto-Launch HUD (`src/elden-ground-guide/src/hud_launcher.rs` + `tools/launch_detached_hud.py`):** When `elden_ground_guide.dll` is loaded directly by an external ME3/ME2 profile (without `WitcherGuide.exe`), after verifying official Steam `eldenring.exe` SHA256 and confirming no `GuideTestHud.exe` / named pipe is already active, it launches the bundled plaintext `app/hud-bin/launch_detached_hud.py` (via bundled `app/python313/pythonw.exe` with strict canonical containment checks; falls back to direct `GuideTestHud.exe` only if the helper is absent). The helper strips `SteamAppId`/`SteamGameId` environment variables and spawns sibling `GuideTestHud.exe` via Win32 `CreateProcessW` with `CREATE_BREAKAWAY_FROM_JOB` (no shell/`cmd`/`powershell`, strict containment & Win32/pipe dedup guards, opt-out via `"auto_launch_hud_from_dll": false` in `user-config.json`), preventing Steam from staying stuck on "Running" after exiting ELDEN RING.
5. **Official Offline Loader:** Uses unmodified `Mod Engine 3` (`me3-0.13.0`, MIT/Apache-2.0) with `start_online = false` (Easy Anti-Cheat disabled, offline single-player only).
6. **Zero Copyrighted Game Assets, Zero Host Paths, Zero SteamIDs:** Verified by unbounded full-archive privacy scan (`4,376` unpacked files scanned, `0` SteamIDs, `0` `.sl2`/`.co2` saves, `0` local host paths, `0` raw game assets).

## Custom Compiled Binaries & Helper Scripts -> Source Mapping (`v0.2.6-alpha`)

| Artifact inside `WitcherGuide-v0.2.6-alpha.7z` | Source Location in This Repo | SHA256 |
|---|---|---|
| `WitcherGuide.exe` | `src/installer/WitcherGuide/` | `042860715115063814f1f40faf9948c5bf9834631a3eed7d05c072413aa33904` |
| `WitcherGuide-Settings.exe` | `src/installer/WitcherGuideSettings/` | `4d1f8df94b9c34dd7aa21f8928a8c9de550a06ec4c34d95873cd13212099799e` |
| `Uninstall-WitcherGuide.exe` | `src/installer/UninstallWitcherGuide/` | `12c91221da6a2c81d4a4aa1c5cfeb9fefb0faefffc2e104a71195939cc1e1d5f` |
| `app/ground-guide/elden_ground_guide.dll` | `src/elden-ground-guide/` | `b44a718a724288580c86db32151fe87353a6fa0a22ce2289e72b1bafb1a47733` |
| `app/hud-bin/GuideTestHud.exe` | `src/guide-hud/` | `b6acf6651625d4174e43db137dc8c4f25af53065b6a1f359a6b06820746c1663` |
| `app/hud-bin/GuideTestHud.dll` | `src/guide-hud/ (+ src/guide-hud/portable/)` | `a26bfe371e3b6e7879df9425bf9999a18967065fc3eff05b1503f55a5958e00b` |
| `app/hud-bin/launch_detached_hud.py` | `tools/launch_detached_hud.py` | `002e90fc4ab086a1728540c67ac660b3e7a151b34906b4711a05e488d1b6c9d6` |
| `app/memory-bin/MemoryProbe.exe` | `src/memory-probe/` | `b2618b16972c01e97b4bc3d70c3f5dc9591cc07b38e3c11ffbf7125891d5ab77` |
| `app/memory-bin/MemoryProbe.dll` | `src/memory-probe/` | `8df2ff801762fa00ad4d5098f72b3b88bffa10c8807c6307821dfaf5b9a5dc43` |
| `app/save-hotkeys/EldenSaveHotkeys.exe` | `src/save-hotkeys/` | `b5cb0b63f77361ca64bd21380c4ae7f13b1b9db8d75615d05510b6a909699206` |
| `app/save-hotkeys/EldenSaveHotkeys.dll` | `src/save-hotkeys/` | `f335ab4467c3cc605489cdeb98947ad6e29fcca37351fa02776d90d3f117d790` |

## Unmodified Third-Party Open-Source Binaries

| Binary inside `WitcherGuide-v0.2.6-alpha.7z` | Upstream Source & License | SHA256 |
|---|---|---|
| `mods/me3-0.13.0/bin/me3.exe` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `203a726ab40ecac6ee9deaba1aa96f741d87e12def549cdeb48f99e5fe16d52d` |
| `mods/me3-0.13.0/bin/me3-launcher.exe` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `4195535ac8448d20e620bc911772a18fc75462e4c36668968164842d787d0011` |
| `mods/me3-0.13.0/bin/me3_mod_host.dll` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `e08af3dd9d7be2655e2f245fa2bfc316aa8c6af74a3f2dc7cb0598f96c769317` |

*(Plus standard unmodified Microsoft .NET Desktop Runtime under `app/dotnet/` and PSF Python 3.13 Embeddable + PyPI `numpy`/`scipy`/`zstandard` under `app/python313/`.)*
