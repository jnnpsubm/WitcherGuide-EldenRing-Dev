# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (`v0.2.5-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.4-alpha` → `v0.2.5-alpha`)
- Download **`WitcherGuide-Update-v0.2.5-alpha.zip`** (`221.5 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close ELDEN RING and WitcherGuide, extract the update ZIP to a temporary folder, and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**).
- It verifies your existing `WitcherGuide/` folder and base version, checks that the game/HUD are closed, preserves `runtime/` and `user-config.json`, applies all updated files, and verifies SHA-256 checksums before and after copying.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the `v0.2.2-alpha` release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.5-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.5-alpha`
- **Critical Startup Crash Fix — ERSS2 / DLSS FrameGen (`sl.interposer.dll`) + ReShade / RenoDX (Live-Verified):** Fixed a startup stack overflow (`ntdll.dll`) when `elden_ground_guide.dll` patched `D3D12CreateDevice`/`GetProcAddress` IAT during `DllMain` while `sl.interposer.dll` or ReShade/RenoDX proxies were loaded. `dx12_renderer.rs` now automatically detects early DX12 interposers (`sl.interposer.dll`, `ERSS-FG.dll`, `ReShade64.dll`, `dxgi.dll`/`d3d12.dll` exporting `ReShadeRegisterAddon`, or `no-iat-early.txt`) and cleanly defers to `post_boot_fallback` once `WorldChrMan` is live (0 static DX12/DXGI imports; 88/88 Rust & real-GPU tests passing).
- **First Scheme A Safe Cumulative Updater (`v0.2.0`–`v0.2.4` → `v0.2.5-alpha`):** Pure `.zip` + `update-manifest.json` + plaintext `Apply-Update.bat`/`Apply-Update.ps1` with pre-write and post-write SHA-256 verification and automatic preservation of `runtime/` and `user-config.json`.
- **Includes All `R211r2`–`R213r2` Navigation & HUD Fixes (Offline-Verified):**
  - Raya Lucaria Academy true wall-clipping eliminated (`0` true clips);
  - `m12_02` large underground dungeon instant route emission + background preloading;
  - Caria Manor disconnection & route cache optimization;
  - Kingsrealm Ruins cellar ceiling clearance & `damageExpected` HUD safety notice;
  - Full unbounded privacy sanitization (`0` SteamIDs, `0` saves, `0` local host paths across all `4,375` files).

### Launch Options (From Easiest to Advanced)

1. **Method 1 · Easiest Standalone Launch (No Other Mods):** Double-click **`WitcherGuide\WitcherGuide.exe`** (ensure `eldenring.exe` is completely closed first).
2. **Method 2 · Recommended for Coexisting With Other ME3 Mods (Just 2 Lines, Auto-HUD):** Append to your `.me3` profile (reference original path; do NOT move the DLL):
   ```toml
   [[natives]]
   path = "D:\YourPath\WitcherGuide\app\ground-guide\elden_ground_guide.dll"
   ```
3. **Method 3 · Built-in `.me3` Profile / Mod Managers (ME3 Manager / Vortex / MO2):** Use `WitcherGuide\witcherguide-mod.me3` (`me3 launch --profile WitcherGuide\witcherguide-mod.me3`).
4. **Method 4 · Coexisting With Mod Engine 2 (ME2):** Add `"D:\YourPath\WitcherGuide\app\ground-guide\elden_ground_guide.dll"` to `external_dlls` in `config_eldenring.toml`.

---

## 简体中文 · 下载、无损升级与 Mod 共存指南

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.4-alpha` → `v0.2.5-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.5-alpha.zip`**（`221.5 MiB`）。
- 关闭《艾尔登法环》与女巫的指引后，将升级包解压至任意临时目录，双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。
- 脚本会自动检测你的 `WitcherGuide/` 目录与底包版本、校验进程已关闭、保留 `runtime/` 与 `user-config.json`，并在覆盖前后逐文件校验 SHA-256。

### 新玩家全新安装
- 请先从 `v0.2.2-alpha` Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.5-alpha.zip`**（双击 `Apply-Update.bat`）即可升至最新 `v0.2.5-alpha`。

### `v0.2.5-alpha` 重点更新
- **【紧急崩溃修复 · 实机已验证】修复 ERSS2 / DLSS FrameGen (`sl.interposer.dll`) + ReShade / RenoDX 启动期 DX12 堆栈溢出闪退**：`elden_ground_guide.dll` 自动检测早期 DX12 代理层（`sl.interposer.dll` / `ERSS-FG.dll` / `ReShade64.dll` / 导出 `ReShadeRegisterAddon` 的 `dxgi.dll`/`d3d12.dll` 及 `no-iat-early.txt`），跳过 `DllMain` 早期 IAT 钩子并在 `WorldChrMan` 就绪后走 `post_boot_fallback` 无损挂接（0 静态 DX12 导入；88/88 单元测试与真机 RTX 5080 GPU 测试全通过）。
- **首个方案 A 安全累积升级包**：单个 `221.5 MiB` 纯 `.zip` 覆盖 `v0.2.0`–`v0.2.4` 全部老版本，双击 `Apply-Update.bat` 自动版本校验 + 覆盖前后 SHA-256 校验，完整保留用户配置与进度。
- **同步 `R211r2`–`R213r2` 全部离线验证修复**：魔法学院真穿模清零、`m12_02` 大地牢秒出线与后台预加载、卡利亚城寨断连与缓存优化、王室废墟地下室顶棚净空与高落差掉血 HUD 提示、以及全包 4,375 个文件零本机路径/零 SteamID 隐私净化。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.5-alpha`):**
  - `WitcherGuide-Update-v0.2.5-alpha.zip` (`232,265,039` bytes): `cec822330464d65c6dfda7e7eca64e80d8dcd1bedd3a4292bb01b261dd0af246`
  - `WitcherGuide-v0.2.5-alpha.7z` (`2,756,932,394` bytes): `8db5e25b6c37c18ce9f4708eafdeda346a89d3323ccbff115ce4d520a928f0f9`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
