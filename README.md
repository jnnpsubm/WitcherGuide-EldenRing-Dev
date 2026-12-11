# WitcherGuide for ELDEN RING / 女巫的指引 — Public Test Build (`v0.2.14-alpha`)

> ## 🧪 PUBLIC TEST BUILD (`v0.2.14-alpha`) — Help Us Catch Any Remaining Route Bugs!
>
> **`v0.2.14-alpha` is an active alpha test build (`R230`)** that fixes **14 field-reported tickets** (`4` P1 Stone Coffin Fissure one-pass ordering, in-dungeon warp removal & stone coffin ramp connectivity + `10` P2 surgical rock/pillar/boulder/cliff-corner obstacle masks across Stone Coffin Fissure `m22_00_00_00` and Shadow Keep main approach `m61_48_47_00`; `5,625` ready steps, zero global weight or ERNav config changes).
>
> Because this is an **alpha test build**, if you run into **any abnormal route, wall-clip, impossible jump, or navigation bug**, please open a **[GitHub Issue](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/issues/new)** — every report helps us fix routes one by one!
>
> ### How to Submit an Issue / Feedback Package
> 1. **In-game**, when you hit a bad route or bug, click **`Feedback`** (or **`问题／建议`** in Chinese UI) on the HUD.
> 2. Pick a **category**, briefly describe what went wrong, and submit.
> 3. WitcherGuide automatically saves a **privacy-scrubbed diagnostic package** (`*.wgfb.zip` — coordinates, route snapshot, screenshot; **zero Steam ID or save files**) under **`WitcherGuide\user-feedback\`**.
> 4. Open **[GitHub Issues → New Issue](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/issues/new)**, mention the **area / item name**, and attach the `.wgfb.zip` file (**rename `.wgfb.zip` to `.zip`** if GitHub rejects the double extension, or attach the screenshot + description directly).
>
> ---
>
> ## 🧪 公开测试版（`v0.2.14-alpha`）— 欢迎实机测试并提交问题反馈
>
> **`v0.2.14-alpha` 为公开 Alpha 测试版（`R230`）**，定点修复 **14 单实机反馈**（含 4 单 P1 石棺大洞补遗顺路重排、移除箱庭内强传与倾斜石棺斜坡连通 + 10 单 P2 石棺大洞与幽影城正门岩角/巨石/石棺柱局部定点屏蔽；共 `5,625` 就绪步骤，零全局权重或 ERNav 配置改动）。
>
> 本版本仍处于 **Alpha 测试阶段**；游玩中若遇到任何**异常路线、穿模、飞天跳墙或导航 Bug**，请随时前往 **[GitHub Issues](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/issues/new)** 提交反馈，我们会按单定点逐一修复！
>
> ### 问题反馈提交教程
> 1. **在游戏内**遇到异常路线时，点击 HUD 面板上的 **`问题／建议`**（英文界面为 **`Feedback`**）。
> 2. 选择对应的**问题分类**，简短描述遇到的异常并点击提交。
> 3. 向导会自动在 **`WitcherGuide\user-feedback\`** 目录下生成一份**已脱敏的诊断包**（`*.wgfb.zip` —— 仅含坐标、路线快照与截图，**不含任何 Steam ID 或游戏存档文件**）。
> 4. 打开 **[GitHub Issues → New Issue](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/issues/new)**，写明所在**区域 / 物品名称**并上传该 `.wgfb.zip` 文件（如果 GitHub 提示不支持 `.wgfb.zip` 后缀，**将文件重命名为 `.zip`** 后上传，或直接附上截图与文字说明即可）。

---

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.13-alpha` → `v0.2.14-alpha`)
- Download **`WitcherGuide-Update-v0.2.14-alpha.zip`** (`429.27 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all `150` updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all `150` updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.14-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.14-alpha` (`R230`)
- **`R230` Public Test Build (`5,625` Portable Ready Steps, `14/14` Enabled Protected Regression Suites PASS `20261211T040337Z`, `10/10` `TestR222PortableTickets` PASS under `ERNAV_DEV_STRICT=0`, `0` Privacy Leaks):**
- **4 P1 Stone Coffin Fissure Fixes (`ed211fdb`, `70d4f432`, `f899c420`, `73a0df63`):** Moved `22007170` (Grave Glovewort [5]) to the natural end of `dlc.zy.p10.b`, removed stale in-dungeon warp `grace.native.pickup.22007170`, and connected the stone coffin ramp (`m22.coffin-ramp-22007170.up/.down`) so `22007000 → 22007240 → 22007150 → 22007160 → 22007170 → 22007190` routes continuously via `ernav_primary` with zero warps.
- **10 Surgical P2 Clip Masks (`m22_00_00_00` & `m61_48_47_00`):** Localized rock-corner / wall / boulder / stone-coffin obstacle exclusions (`0c4546bd`, `18743b97`, `453817d9`/`a29fb00e`, `622eafe1`, `92eac401`/`4311c9b6`, `b950bf7c`/`af60e87c`, `23c1bf8d`) hugging live field traces within `0.53m`–`1.73m` median offset, with zero global weight or config changes.
- **Full Upgrade Compatibility (`v0.2.0-alpha` – `v0.2.13-alpha` → `v0.2.14-alpha`):** `4,390` payload files verified, `0` privacy leaks, bit-exact reproducible portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.13-alpha` → `v0.2.14-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.14-alpha.zip`**（`429.27 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，覆盖全部 `150` 个更新文件并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成全部 `150` 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.14-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.14-alpha`。

### `v0.2.14-alpha`（`R230`）重点更新
- **`R230` 公开测试版（`5,625` 便携就绪步骤、`14/14` 启用保护门禁全通 `20261211T040337Z`、`10/10` 便携回归全通、`0` 隐私泄露）**：
- **4 单 P1 石棺大洞一气呵成全链条连通（`ed211fdb`、`70d4f432`、`f899c420`、`73a0df63`）**：将 `22007170`（墓地铃兰【５】）移至 `dlc.zy.p10.b` 段末，删除箱庭内强传 `grace.native.pickup.22007170`，并补齐倾斜石棺上下斜坡定向通路（`m22.coffin-ramp-22007170.up/.down`），全程 `ernav_primary` 零传送连续连通。
- **10 单 P2 局部障碍定点屏蔽（石棺大洞 & 幽影城正门）**：定点屏蔽 `0c4546bd`、`18743b97`、`453817d9`/`a29fb00e`、`622eafe1`、`92eac401`/`4311c9b6`、`b950bf7c`/`af60e87c`、`23c1bf8d` 对应岩角/石壁/巨石/石棺柱局部盒（实测紧贴实走轨迹 `0.53m`–`1.73m` 中位偏差），零全局权重或配置改动。
- **全历史基线升级支持（`v0.2.0-alpha`–`v0.2.13-alpha` → `v0.2.14-alpha`）**：`4,390` 载荷文件完整校验、`0` 隐私泄露、便携 `GuideTestHud.dll` 两次独立构建逐字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.14-alpha`):**
  - `WitcherGuide-Update-v0.2.14-alpha.zip` (`450,123,192` bytes / `429.27 MiB`): `ba8671e8a79d83e13397080503ad5d74c7c7e4dcbcb6c9fd15db53fc8d7bee50`
  - `WitcherGuide-v0.2.14-alpha.7z` (`2,759,248,070` bytes / `2.570 GiB`, full reference archive): `8cb1fd5a95347c247d623b66658b8a35fed3f45b43688088fc3dfa08ff364fcd`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
