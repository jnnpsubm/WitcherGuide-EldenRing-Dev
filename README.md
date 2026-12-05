# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing Builds (`v0.2.0-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机**

---

## English

System-adaptive Bilingual (English / Simplified Chinese) Offline Progression HUD & DX12 3D Ground Navigation Guide for **Steam ELDEN RING**.

> **Dev / Testing Channel:** This repository hosts the source code and split pre-release portable test archives (`WitcherGuide-v0.2.0-alpha.7z.001` + `.002`, combined SHA256 `eb3890a4ffa611bd97a9b3affed764c1751bf591e5ba6d23bf3c0a60edd030e0`, `2,756,722,974` bytes) for early testing and bug hunting. Pre-baked navigation datasets (~2.57 GiB) are attached as split GitHub Release assets and are not checked into Git.

### Quick Download & Install (GitHub Releases)
1. Download **both** `WitcherGuide-v0.2.0-alpha.7z.001` (`1.46 GiB`) and `WitcherGuide-v0.2.0-alpha.7z.002` (`1.10 GiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) into the **same folder**.
2. Right-click `WitcherGuide-v0.2.0-alpha.7z.001` with **7-Zip** → **Extract Here** (do not extract `.002` separately; produces `WitcherGuide/`).
3. Run `WitcherGuide\WitcherGuide.exe` (launches Steam ELDEN RING strictly offline with Easy Anti-Cheat disabled via Mod Engine 3 `me3-0.13.0`).
4. **Offline Only:** Do not use online. Requires a genuine Steam copy of ELDEN RING.

### What is New in `v0.2.0-alpha` (vs `v0.1.0-alpha`)
- **Spiritspring Drop Safety & DLC Cairn-Seal Gating:** All 5,555 `torrent_spring_drop` edges validated at runtime against verified `MountJumpFall` / `LockedMountJumpFall` cylinders; blocks 690 cairn-sealed DLC drops until unlocked (`EnableEventFlagID`) and rejects 264 unanchored/outside-cylinder drops.
- **High-Drop & Lift Routing Fixes:** Restored `lift:2044451510:b` usage in `m61_44_45` and main-staircase routing in `m21_01` (removing multi-drop chains).
- **Dungeon Clip Governance:** Registered `m20_01` interactive double door (`AEG417_012_0504`), Layer-0 filtering, and reduced offline dungeon clip triage to `lod0=0`, `true_clip=7` (-91.4%), `corner_graze=13` (-85.4%).
- **Includes all `v0.1.0-alpha` fixes:** Pure-vanilla DX12 particle hooks, dynamic-resolution / scaled depth occlusion (`elden_ground_guide.dll`), wide bilingual WPF launcher, and cold-start HUD countdown.

---

## 简体中文

面向 **Steam《艾尔登法环》** 的系统自适应中英双语离线全收集向导 HUD 与 DX12 3D 地面实景导航工具。

> **开发测试通道：** 本仓库用于存放开源源码以及拆分为 2 卷的早期测试便携包（`WitcherGuide-v0.2.0-alpha.7z.001` + `.002`，合并 SHA256 `eb3890a4ffa611bd97a9b3affed764c1751bf591e5ba6d23bf3c0a60edd030e0`）。约 `2.57 GiB` 的离线导航数据仅挂在 GitHub Releases 附件中，未提交进 Git 仓库。

### 快速下载与安装（GitHub Releases）
1. 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 将 **`WitcherGuide-v0.2.0-alpha.7z.001`**（`1.46 GiB`）和 **`WitcherGuide-v0.2.0-alpha.7z.002`**（`1.10 GiB`）下载到**同一个文件夹**。
2. 安装 **7-Zip**，右键 **`WitcherGuide-v0.2.0-alpha.7z.001`** →「提取到当前位置」（不要单独解压 `.002`），得到 `WitcherGuide/` 目录（约 `2.98 GiB`）。
3. 双击 `WitcherGuide\WitcherGuide.exe`，工具会自动通过 Mod Engine 3 (`me3-0.13.0`) 关闭 EAC 并离线启动 Steam 正版《艾尔登法环》。
4. **严禁联机使用**：纯离线单机辅助工具，不修改存档或游戏平衡，遇到路线或界面问题可通过游戏内快捷键导出 `.wgfb.zip` 反馈包提交。

### `v0.2.0-alpha` 主要更新
- **灵魂气流下落安全与 DLC 石堆封印门控**：全图 `5,555` 条 `torrent_spring_drop` 运行时逐条核验安全柱体，拦停 `690` 条未打碎石堆的封印气流下落（最高 `78.8m`）及 `264` 条越界/无锚点边，并修正合法灵泉的 HUD 提示。
- **高落差与电梯路线修复**：修复 `m61_44_45` 绕过电梯 `lift:2044451510:b` 的高落差，及 `m21_01` 物种保藏库改走主楼梯消除连续下落链。
- **箱庭穿模治理**：登记 `m20_01` 交互双扇门并清理失效仪式屏障与潜行草丛假碰撞（离线复查 `lod0=0`、`true_clip=7`、切角 `13`）。
- **内置全部 `v0.1.0-alpha` 修复**：纯原版 DX12 粒子挂钩、动态分辨率缩放深度遮挡、加宽双语启动器与冷启动提示。

---

## Repository Layout / 仓库结构

- `src/installer/` — C# WPF Launcher (`WitcherGuide.exe`), Settings, Uninstaller, and Setup Wizard / 启动器与设置工具
- `src/elden-ground-guide/` — Rust DX12 3D world-space trail & depth-occlusion renderer (`elden_ground_guide.dll`) + HLSL shaders / DX12 3D 地面导虫与深度遮挡渲染器
- `src/guide-hud/` — C# WPF read-only progression HUD (`GuideTestHud.exe` / `.dll`) / 只读攻略进度 HUD
- `src/memory-probe/` — C# read-only process state reader (`MemoryProbe.exe` / `.dll`) / 只读游戏状态读取器
- `src/save-hotkeys/` — C# offline save backup/restore helper (`EldenSaveHotkeys.exe` / `.dll`) / 离线存档备份助手
- `src/navigation/` — Python offline ERNav voxel/navmesh routing engine / 离线体素与网格寻路引擎
- `tools/` & `scripts/` — Portable packaging, versioned 7z builder, hotfix, and PowerShell launch scripts / 打包与启动脚本

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **AI Usage Disclosure / AI 使用声明：** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
