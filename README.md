# WitcherGuide for ELDEN RING / 女巫的指引 — Public Test Build (`v0.2.13-alpha`)

> ## 🧪 PUBLIC TEST BUILD (`v0.2.13-alpha`) — Help Us Catch Any Remaining Route Bugs!
>
> **`v0.2.13-alpha` is an active alpha test build (`R229`)** that fixes **24 field-reported tickets** (`2` P1 lethal Moorth Ruins sinkhole routes + `22` P2 surgical navigation, door/grate collision, shooting-ledge, and one-by-one collection-order fixes across Belurat, Castle Ensis, Cerulean Coast, Jagged Peak, Fort of Reprimand, Moorth Ruins, and Fog Rift Fort) and adds the **Dragon Communion Priestess better-ending choice branch (`dragon-priestess-concoction`)** (`5,625` ready steps, zero global weight changes).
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
> ## 🧪 公开测试版（`v0.2.13-alpha`）— 欢迎实机测试并提交问题反馈
>
> **`v0.2.13-alpha` 为公开 Alpha 测试版（`R229`）**，定点修复 **24 单实机反馈**（含 2 单 P1 穆斯废墟天坑高危路线、22 单 P2 塔之镇贝瑞特/恩希斯城/尖刺山/青蓝海岸/惩戒要塞/穆斯北路/雾谷要塞导航与顺路收集顺序修复），并新增**龙飨女巫（弗罗桑克斯）更好结局分支选择**（`dragon-priestess-concoction`，共 `5,625` 就绪步骤，零全局权重改动）。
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

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.12-alpha` → `v0.2.13-alpha`)
- Download **`WitcherGuide-Update-v0.2.13-alpha.zip`** (`429.27 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all `150` updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all `150` updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.13-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.13-alpha` (`R229`)
- **`R229` Public Test Build (`5,625` Portable Ready Steps, `14/14` Enabled Protected Regression Suites PASS, `11/11` Dev HUD & `4/4` Portable HUD Suites PASS, `13/13` Historical Baseline Upgrade Drills Byte-Exact PASS; new fixes pending live playtest `fieldVerified = 0`):**
- **P1 Lethal Route Fix — Moorth Ruins Sinkhole (`b6837e32`, `1e59dcb7`, `m61_49_44_00`):** Removed lethal chasm/wall-jump edges (`3222401`, `4190856`) and routed safely out via the northern slanted roof ramp (`<100m`, ready from ridge & bottom) with zero global weight changes.
- **Dragon Communion Priestess Better-Ending Choice (`dragon-priestess-concoction`, `+3` Ready Steps → `5,625`):** Added pre-Bayle decision branch for feeding Thiollier's Concoction at night (Florissax survival ending) vs. Priestess Heart + Flowerstone Gavel, with `100.00%` English i18n (`5,625/5,625`).
- **22 Surgical P2 Fixes (Belurat, Castle Ensis, Jagged Peak, Southern Shore, Fort of Reprimand, Moorth North, Fog Rift Fort):** Static grate/pillar barriers (`AEG410_433_2001`, `AEG070_023_2049`), trimmed `20007110` detour, canopy-to-astrolabe route (`2047447730`), dragon rock-wall west arc (`2049387020`), direct beach walk (`2050387010`), shooting/throwing ledges (`2047417110`, `65460`), and one-by-one collection-order fixes.
- **Verified Across `13/13` Historical Baselines (`v0.2.0-alpha` – `v0.2.12-alpha` → `v0.2.13-alpha`):** `4,390/4,390` tracked files byte-exact, `0` privacy leaks, reproducible bit-exact portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.12-alpha` → `v0.2.13-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.13-alpha.zip`**（`429.27 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，覆盖全部 `150` 个更新文件并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成全部 `150` 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.13-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.13-alpha`。

### `v0.2.13-alpha`（`R229`）重点更新
- **`R229` 公开测试版（`5,625` 便携就绪步骤、`14/14` 启用保护门禁全通、`11/11` 开发 HUD 与 `4/4` 便携 HUD 自测全通、`13/13` 全历史基线升级演练逐字节一致；本轮新增修复均为离线重放/门禁通过，待自然周目实走验收 `fieldVerified = 0`）**：
- **P1 高危路线定点修复 —— 穆斯废墟天坑（`b6837e32`、`1e59dcb7`，`m61_49_44_00`）**：移除危险跳沟/穿墙边（`3222401`、`4190856`），接入北侧斜屋顶安全出口路径（`<100m`），零全局权重改动。
- **龙飨女巫更好结局分支（`dragon-priestess-concoction`，`+3` 就绪步骤 → `5,625`）**：新增击败贝勒前的 HUD 分支选择（夜晚喂休里耶的秘药走龙娘存活结局 vs. 不喂秘药拿女巫心脏＋花岩槌），中英文 `100.00%` 覆盖（`5,625/5,625`）。
- **22 单 P2 定点修复（贝瑞特、恩希斯城、尖刺山、青蓝海岸、惩戒要塞、穆斯北路、雾谷要塞）**：补全铁栅栏与教堂东柱静态阻挡（`AEG410_433_2001`、`AEG070_023_2049`）、精简绕路与修正实走连接、高台射击/投掷接近点及一单一改顺路收集顺序调整。
- **已通过 `13/13` 全部历史基线（`v0.2.0-alpha`–`v0.2.12-alpha` → `v0.2.13-alpha`）真升级演练**：`4,390/4,390` 文件逐字节一致、`0` 隐私泄露、便携 `GuideTestHud.dll` 可复现字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.13-alpha`):**
  - `WitcherGuide-Update-v0.2.13-alpha.zip` (`450,121,082` bytes / `429.27 MiB`): `3a1c9752f1f444e2e579f0f46e57fa0abda2ff856147589ac1df712282a67afd`
  - `WitcherGuide-v0.2.13-alpha.7z` (`2,759,250,100` bytes / `2.570 GiB`, full reference archive): `0080e262d035454e52c64af608890f90d800142dfb4ea25d8ef6c04f7207f8e9`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
