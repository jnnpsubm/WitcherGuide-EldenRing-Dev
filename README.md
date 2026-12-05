# WitcherGuide for ELDEN RING — Dev & Early Testing Builds (`v0.2.0-alpha`)

**Author:** Floundering Musician (鱼店音乐人)  
**Showcase Video:** https://www.youtube.com/watch?v=u2s9sCck4_A

System-adaptive Bilingual (English / Simplified Chinese) Offline Progression HUD & DX12 3D Ground Navigation Guide for **Steam ELDEN RING (2.7.2.0 / 2.7.1.0)**.

> **Dev / Testing Channel:** This repository hosts source code and split pre-release portable test archives (`WitcherGuide-v0.2.0-alpha.7z.001` + `.002`, combined SHA256 `eb3890a4ffa611bd97a9b3affed764c1751bf591e5ba6d23bf3c0a60edd030e0`, `2,756,722,974` bytes) for early testing and bug hunting. Pre-baked navigation datasets (~2.57 GiB) are attached as split GitHub Release assets and are not checked into Git.

## Quick Download & Install (GitHub Release)

1. Download **both** `WitcherGuide-v0.2.0-alpha.7z.001` and `WitcherGuide-v0.2.0-alpha.7z.002` from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) into the **same folder**.
2. Right-click `WitcherGuide-v0.2.0-alpha.7z.001` with **7-Zip** and choose **Extract Here** (produces `WitcherGuide/`).
3. Run `WitcherGuide\WitcherGuide.exe` (launches Steam ELDEN RING strictly offline with Easy Anti-Cheat disabled via Mod Engine 3 `me3-0.13.0`).
4. **Offline Only:** Do not use online. Requires a genuine Steam copy of ELDEN RING.

## What is New in `v0.2.0-alpha` (vs `v0.1.0-alpha`)

- **Spiritspring Drop Safety & DLC Cairn-Seal Gating:** All 5,555 `torrent_spring_drop` edges validated at runtime against verified `MountJumpFall` / `LockedMountJumpFall` cylinders; blocks 690 cairn-sealed DLC drops until unlocked (`EnableEventFlagID`) and rejects 264 unanchored/outside-cylinder drops.
- **High-Drop & Lift Routing Fixes:** Restored `lift:2044451510:b` usage in `m61_44_45` and main-staircase routing in `m21_01` (removing multi-drop chains).
- **Dungeon Clip Governance:** Registered `m20_01` interactive double door (`AEG417_012_0504`), Layer-0 filtering, and reduced offline dungeon clip triage to `lod0=0`, `true_clip=7` (-91.4%), `corner_graze=13` (-85.4%).
- **Includes all `v0.1.0-alpha` fixes:** Pure-vanilla DX12 particle hooks, dynamic-resolution / scaled depth occlusion (`elden_ground_guide.dll`), wide bilingual WPF launcher, and cold-start HUD countdown.

## Repository Layout

- `src/installer/` — C# WPF Launcher (`WitcherGuide.exe`), Settings, Uninstaller, and Setup Wizard
- `src/elden-ground-guide/` — Rust DX12 3D world-space trail & depth-occlusion renderer (`elden_ground_guide.dll`) + HLSL shaders
- `src/guide-hud/` — C# WPF read-only progression HUD (`GuideTestHud.exe` / `.dll`) and portable overlays
- `src/memory-probe/` — C# read-only process state reader (`MemoryProbe.exe` / `.dll`)
- `src/save-hotkeys/` — C# offline save backup/restore helper (`EldenSaveHotkeys.exe` / `.dll`)
- `src/navigation/` — Python offline ERNav voxel/navmesh routing engine (`route_server.py`, `ernav_router.py`, `ernav_stages.py`, `slim_formats.py`)
- `tools/` & `scripts/` — Portable packaging, versioned 7z builder, hotfix, and PowerShell launch scripts

## Build, Security & AI Disclosure

- Build from source: **[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee: **[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **AI Usage Disclosure:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
