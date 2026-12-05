# WitcherGuide — Portable ELDEN RING Companion & Completionist Guide

> **Author / 作者**: **Floundering Musician**（鱼店音乐人）  
> **Language / 语言**: **English** | [简体中文 (README.zh-CN.md)](./README.zh-CN.md)  
> **Adaptive Language Detection**: WitcherGuide automatically selects **Simplified Chinese** on Chinese Windows (`zh-*`) and **English** on all other systems. Override anytime via environment variable `WITCHERGUIDE_LANG=en|zh` or `"language": "en"|"zh"|"auto"` in `user-config.json`.

---

## ⚠️ Important Notice (Must Read)

1. **Launch Requirement & Anti-Cheat (EAC) Disabled**:
   - **You MUST launch the game using the shortcut created by WitcherGuide (`WitcherGuide` / `WitcherGuide.exe`, or `Launch-WitcherGuide.ps1`).**
   - **Launching through our shortcut does NOT enable Easy Anti-Cheat (EAC)** (`start_online = false` via Mod Engine 3 `me3`). This package is strictly for **offline single-player** — never use in PvP, co-op, or arenas.
   - Your base Steam installation is never modified. Launching ELDEN RING directly from Steam restores the vanilla game.
   - The launcher refuses to start if `eldenring.exe` or EAC is already running.
2. **Supported Game Builds**:
   - **Steam ELDEN RING `2.7.2.0`** (`eldenring.exe` SHA256: `F9118FEA2CFD8FA3901E8060BFADB1552CB2471771DED8A5B662C4E298FFB328`)
   - Compatible with `2.7.1.0` (`1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891`)
3. **Green & Portable**:
   - Extract anywhere (ASCII or Unicode paths supported). Zero registry edits, zero system folder changes; delete the folder (or run `Uninstall-WitcherGuide.exe`) to uninstall.

---

## Installer and upgrades

Place the complete, matching `WitcherGuide-EldenRing-PureGuide-*.zip` beside `WitcherGuide-Setup.exe`. Reassemble split files first. Setup checks each installed member against the release receipt. It preserves custom files and requests a separate installation folder when a locally modified file conflicts with the new payload. Cache cleanup targets recognized navigation cache files. Uninstall uses the release receipt and preserves personal configuration and save backups by default.

## Note on Other Mods (Not Included in This Installer or Package)

This installer and portable package **completely exclude all other mods** and contain **ONLY** WitcherGuide core components and the required open-source offline loader (`me3-0.13.0`).

For reference only, the author used the following other mods locally during testing:
| Local test mod | Source | Local configuration |
|---|---|---|
| EldenCompanion | WitcherGuide project | The local overlay aligned with the guide panel and FPS bar. |
| NGPlusCollection | WitcherGuide project | The local build used reloadable NG+ reward rules. |
| Mimic Tactics | WitcherGuide parameter presets | The local setup used basic and enhanced tactics presets over Unnerfed. |
| EldenRingAutoFPSUnlocker | luca2040/EldenRingAutoFPSUnlocker v0.1 | Used the upstream binary with a local 120 FPS configuration. |
| Unnerfed (1.17.1) | Nexus Mods, Unnerfed 1.17.1 | Used as the local base for separate tactics and NG+ rules. |
| InfiniteWeaponBuffs (60min) | Nexus Mods, InfiniteWeaponBuffs | Local testing used the 60-minute variant with the upstream DLL. |
| PersistentBuffs | Nexus Mods, PersistentBuffs | The previous inventory records an unchanged upstream binary. |
| MapForGoblins | Nexus Mods, MapForGoblins | The previous inventory records an unchanged upstream binary. |
| PostureBarMod | PostureBarMod community project | The previous inventory records an unchanged upstream binary. |
| PauseTheGame | TechieW/EldenRingMods | The previous inventory records an unchanged upstream binary. |

**Disclaimer**:
- The author may have local modifications to some of the mods listed above; any behavior or issues from those mods belong to the mods themselves rather than a compatibility issue with WitcherGuide.
- If you install other mods yourself and encounter conflicts, you may contact the author, **but compatibility with other mods is not guaranteed**.

---

## Quick Start

1. **Core Guide Features (`manifest/features-and-mods.json`)**:
   - Guide HUD Panel (`guide_hud`), 3D Ground Guidance DX12 (`ground_guide_dx12`), Auto-Advance & Next-Step Queue (`guide_auto_advance`), Cyan Map Overlay Markers (`guide_map_markers`), Offline World Path Planner (`offline_nav_planner`), ERNav v2 Voxel Router (`ernav_experimental`), Player Trajectory Recording (`trajectory_recording`, off by default), Offline Quick Save/Load (`save_hotkeys`), and Mod Engine 3 (`me3`, Required — disables EAC and mounts only `app/ground-guide/elden_ground_guide.dll`).
2. **Configure Core Features** (`WitcherGuide-Settings.exe` or `Configure-WitcherGuide.ps1`):
   - **GUI**: Run `WitcherGuide-Settings.exe` (or `Configure-WitcherGuide.ps1`), toggle core guide features or collection skip filters, and click **Save**.
   - **CLI (Reset Core Defaults & Generate Offline Profile)**:
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\Configure-WitcherGuide.ps1 -PureGuide
     ```
     Writes `user-config.json` with core guide defaults and generates `runtime/witcherguide.me3` mounting only `app/ground-guide/elden_ground_guide.dll` (zero other mod DLLs or `[[packages]]`).
3. **Launch Game Offline via WitcherGuide Shortcut**:
   - Double-click the Desktop shortcut **WitcherGuide** (`WitcherGuide.exe`), or run:
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\Launch-WitcherGuide.ps1
     ```
   - Use `-DryRun` to preview the launch plan without starting any process.
4. **Clear Regenerable Cache** (`Clear-Cache.ps1`):
   - Run `Clear-Cache.ps1` (or click **Clear Cache** in settings/launcher) to remove regenerable navigation/ERNav shard caches and logs. Never touches game saves, guide progress, or `user-config.json`.

### Switching Language (`zh` / `en`)
- **Auto (Default)**: Chinese Windows UI -> `zh`; all other Windows UI languages -> `en`.
- **Environment Variable**: `$env:WITCHERGUIDE_LANG = "en"` (or `"zh"`).
- **Config File**: Set `"language": "en"` or `"zh"` (or `"auto"`) in `user-config.json`.

---

## Directory Layout

| Path | Description |
|---|---|
| `manifest/features-and-mods.json` | Bilingual core feature manifest, launch notice, and author local-mod reference note |
| `Configure-WitcherGuide.ps1` | Bilingual WPF core feature configurator and offline `.me3` generator |
| `Launch-WitcherGuide.ps1` | Offline launcher with Steam build SHA256 verification and EAC guard |
| `GuideRuntime.ps1` | Shared language detection and feature selection helpers |
| `Clear-Cache.ps1` | Regenerable cache & log cleaner (preserves saves and guide progress) |
| `README.zh-CN.md` | 简体中文完整说明文档 |
| `app/data/i18n/en.json` | Official-terminology English translation bundle for HUD & guide library |
| `tools/build_en_i18n.py` | English `en.json` bundle generator |
| `tools/extract_release.py` | Release bundle extractor & verifier (`--dry-run` / `--include-python`) |

## External User Feedback (`.wgfb.zip`)

- Click **Feedback** in the in-game HUD to report an issue or suggestion.
- WitcherGuide automatically exports a single sanitized archive (`<timestamp>-<id>.wgfb.zip`) into `<installDir>\user-feedback\` containing your description, screenshots, route diagnostics, and a per-file SHA256 manifest.
- **Privacy Guarantee**: `.wgfb.zip` packages never include your SteamID, game save files (`ER0000.sl2`), or local Windows username paths.
- Use the **Feedback Folder** button in `WitcherGuide.exe` or `WitcherGuide-Settings.exe` to open `user-feedback\` directly and share the `.wgfb.zip` file with the developers.
- Upgrading or uninstalling WitcherGuide always preserves `<installDir>\user-feedback\`.
