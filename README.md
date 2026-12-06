# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (`v0.2.6-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.5-alpha` → `v0.2.6-alpha`)
- Download **`WitcherGuide-Update-v0.2.6-alpha.zip`** (`324.5 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close ELDEN RING and WitcherGuide (`GuideTestHud.exe` / `WitcherGuide.exe`) completely.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, checks that the game/HUD are closed, preserves `runtime/` and `user-config.json`, applies all 54 updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all 54 updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the `v0.2.2-alpha` release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.6-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.6-alpha`
- **Default `post_boot_fallback` DX12 Attachment — Fixes Overlay Startup Black-Screen Instant Crashes:** `dx12_renderer.rs` now disables early `DllMain` IAT patching by default and safely attaches all 9 DX12 vtable hooks (`Present`, `Present1`, `ResizeBuffers`, `ResizeBuffers1`, `ExecuteCommandLists`, `CreateDepthStencilView`, `ResourceBarrier`, `OMSetRenderTargets`, `ClearDepthStencilView`) via `post_boot_fallback` once `WorldChrMan` is live (~2s post-boot). Eliminates vanilla + **NVIDIA App / SteelSeries GG / ReShade / RenoDX / ERSS-FG** boot-time crashes with **zero visual or 4K soft depth-occlusion loss** (`probe_discover_depth_from_barrier` discovers the scene depth buffer on frame 1; opt-in `enable-iat-early.txt` retained, overridden by `no-iat-early.txt` or detected interposers; 0 static `d3d12.dll`/`dxgi.dll` imports; 97/97 Rust & real RTX 5080 GPU tests passing).
- **Steam-Detached HUD Auto-Launcher (`hud_launcher.rs` + `launch_detached_hud.py`):** Detaches the auto-launched HUD from Steam's process tree and job object (`SteamAppId`/`SteamGameId` stripped, `CREATE_BREAKAWAY_FROM_JOB` + Win32/named-pipe dedup guards), preventing Steam from remaining stuck on **"Running"** after exiting ELDEN RING (11/11 standalone Python tests + Rust tests passing).
- **Fixed `Apply-Update.ps1` Standalone Temp-Folder Detection (`v0.2.5` Updater Bug Fix):** Fixes `Test-WitcherGuideDir` misidentifying standalone extracted update folders as in-place installs (`Test-IsStandaloneUpdateDir` with corrupt-JSON resilience and nested subfolder parent discovery). Verified across **6/6 real historical baselines (`v0.2.0`–`v0.2.5` → `v0.2.6`)** in Chinese+space+parenthesis paths (`4,374/4,374` files byte-exact) plus direct in-place overwrite and refusal guards (`no_target=3`, `wrong_dir=3`, `corrupt_manifest=2`, `lock=5`, `tamper=6`).
- **Synced Frozen `R214r2` Navigation & Content Fixes (`5,617` Portable Ready Steps):** Includes **19 Siofra River & Caelid** route/ticket fixes, all **18 dungeon naming modules** synchronized, `true_solid_asset` wall-clipping reduced (`6 → 5`), and full unbounded privacy audit (`4,376` unpacked files scanned, `0` SteamIDs, `0` `.sl2`/`.co2` saves, `0` local host paths).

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.5-alpha` → `v0.2.6-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.6-alpha.zip`**（`324.5 MiB`）。
- 完全关闭《艾尔登法环》与女巫的指引（`GuideTestHud.exe` / `WitcherGuide.exe`）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验进程已关闭、保留 `runtime/` 与 `user-config.json`，并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成 SHA-256 校验。

### 新玩家全新安装
- 请先从 `v0.2.2-alpha` Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.6-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.6-alpha`。

### `v0.2.6-alpha` 重点更新
- **默认切换为 `post_boot_fallback` 延迟挂接 — 根治覆盖层启动黑屏闪退**：`dx12_renderer.rs` 默认不再在 `DllMain` 阶段修改游戏 IAT，而在 `WorldChrMan` 就绪后约 2 秒安全挂接全部 9 个 DX12 虚表接口，彻底规避原版叠加 **NVIDIA App / SteelSeries GG / ReShade / RenoDX / ERSS-FG** 的启动黑屏闪退，且**完全保留首帧 4K 柔和深度遮挡**（0 静态 DX12/DXGI 导入；RTX 5080 97/97 单元测试全绿；保留 `enable-iat-early.txt` 手动开启入口）。
- **脱离 Steam 进程树的 HUD 自动拉起器（`hud_launcher.rs` + `launch_detached_hud.py`）**：剥离 `SteamAppId`/`SteamGameId` 环境变量并启用 `CREATE_BREAKAWAY_FROM_JOB` 与进程/命名管道防重入守护，避免退出游戏后 Steam 长时间卡在“正在运行”（11/11 独立 Python 单元测试全绿）。
- **修复 `Apply-Update.ps1` 独立临时目录误判 Bug**：新增 `Test-IsStandaloneUpdateDir` 区分独立升级包与真实安装目录（含损坏 JSON 容错与嵌套子目录自动识别），已通过 **6/6 全部历史版本（`v0.2.0`–`v0.2.5` → `v0.2.6`）中文+空格+括号路径无参自动升级演练**（4,374/4,374 文件逐字节一致）、原地覆盖与边界拒绝全套演练。
- **同步冻结版 `R214r2` 导航与地牢命名修复（5,617 便携就绪步骤）**：含 19 项希芙拉河/盖利德工单修复、全部 18 个地牢命名模块同步、实体真穿模下降（`6 → 5`），以及 4,376 文件无上限零本机路径/零 SteamID 隐私净化。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.6-alpha`):**
  - `WitcherGuide-Update-v0.2.6-alpha.zip` (`340,233,266` bytes): `14fecbd9393f47d682051dde23a173881a11ced8a8f928d75573eed90abea4f1`
  - `WitcherGuide-v0.2.6-alpha.7z` (`2,757,183,736` bytes): `0f462290aad803e95d3ba44207d1cbef1d7e80178471c30746720861ee0eadde`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
