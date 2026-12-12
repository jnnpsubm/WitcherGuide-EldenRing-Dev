# WitcherGuide for ELDEN RING / 女巫的指引 — Public Test Build (`v0.2.18-alpha`)

> ## 🧪 PUBLIC TEST BUILD (`v0.2.18-alpha`) — Help Us Catch Any Remaining Route Bugs!
>
> **`v0.2.18-alpha` is an active alpha test build (`R234`)** that adds **customizable 4-corner magnetic snapping on secondary monitors** (resolving [Issue #1](https://github.com/jnnpsubm/WitcherGuide-EldenRing/issues/1)), ships **6 field-walk accepted P1 fixes + 2 Mountaintops floor-piercing guards + 11 surgical P2 fixes** (NG+ Melina accord flag `4680`, Ancient Ruins of Rauh / Red Bear / Belurat / Enir-Ilim / Waypoint Ruins; `5,627` ready steps, `100.00%` bilingual i18n, zero global weight or ERNav config changes), and upgrades the F11 Auto-Save Manager.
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
> ## 🧪 公开测试版（`v0.2.18-alpha`）— 欢迎实机测试并提交问题反馈
>
> **`v0.2.18-alpha` 为公开 Alpha 测试版（`R234`）**，新增**副屏四角自定义磁吸位置**（解决 [Issue #1](https://github.com/jnnpsubm/WitcherGuide-EldenRing/issues/1)），收录 **6 项已实走验收通过的 P1 修复 + 2 处巨人山顶穿地防护 + 11 项 P2 定点修复**（多周目梅琳娜协议原生旗标 `4680`、拉乌夫古遗迹 / 北方无名灵庙红熊 / 贝瑞特 / 艾尼尔·伊利姆 / 驿站街遗迹；共 `5,627` 就绪步骤、`100.00%` 双语覆盖，零全局权重或 ERNav 配置改动），并升级 F11 自动存档管理器。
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

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.16-alpha` → `v0.2.18-alpha`)
- Download **`WitcherGuide-Update-v0.2.18-alpha.zip`** (`429.28 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all `150` updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all `150` updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.18-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.18-alpha` (`R234`)
- **Customizable Secondary Monitor 4-Corner Snap ([Issue #1](https://github.com/jnnpsubm/WitcherGuide-EldenRing/issues/1)):** Supports **Top-Right / Top-Left / Bottom-Right / Bottom-Left** magnetic snapping on secondary monitors via the corner button beside `Game Screen` or `Settings & Tools → 2nd Snap`, persisted in `hud-display-settings.json`.
- **Field-Walk Accepted P1s & Mountaintops Guards:** NG+ Melina accord flag `60100 → 4680` (`923d2c1f`), Ancient Ruins of Rauh floor/wall-clipping guards (`b4e82f5a`, `85878a33`), Northern Nameless Mausoleum Red Bear walked south staircase (`2e4a051f`), and Mountaintops solid-ledge guards (`14332506`, `14334595`).
- **11 Surgical P2 Fixes:** Enir-Ilim walked drop (`8f07a784`), Belurat lift bottom height (`389c45a3`) & cross-map lift route (`a32586ce`), 7 pass-by pickup order adjustments in `dlc.zy.p18.a` / `dlc.zy.p18.c`, and Waypoint Ruins localized wall guard (`4c60640f`).
- **F11 Auto-Save Manager:** F5/F9-decoupled `save-noted.request` direct noted-save trigger + one-click **Mark Accepted** (`验收通过`) button.
- **Full Upgrade Compatibility (`v0.2.0-alpha` – `v0.2.16-alpha` → `v0.2.18-alpha`):** `17` baselines supported, `14/14` protected regressions PASS, `13/13` `TestR222PortableTickets` OK, `5,627/5,627` (`100.00%`) bilingual i18n, `0` privacy leaks, bit-exact reproducible portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.16-alpha` → `v0.2.18-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.18-alpha.zip`**（`429.28 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，覆盖全部 `150` 个更新文件并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成全部 `150` 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.18-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.18-alpha`。

### `v0.2.18-alpha`（`R234`）重点更新
- **副屏四角自定义磁吸位置（解决 [Issue #1](https://github.com/jnnpsubm/WitcherGuide-EldenRing/issues/1)）**：支持副屏 **右上 / 左上 / 右下 / 左下** 4 角自由吸附；切到副屏后「回主屏」旁提供一键循环按钮，也可在「更多设置与工具 → 副屏吸附」中预设，写入 `hud-display-settings.json` 跨重启记忆。
- **6 项已实走 P1 与 2 处巨人山顶穿地守护**：多周目梅琳娜协议判定修正为本轮原生旗标 `4680`（`923d2c1f`）、拉乌夫古遗迹穿地板/穿墙封禁（`b4e82f5a`、`85878a33`）、北方无名灵庙红熊南侧正门石阶实走通路（`2e4a051f`）、巨人山顶实体岩层下落封禁（`14332506`、`14334595`）。
- **11 项 P2 定点修复**：艾尼尔·伊利姆锻造石【８】×3 实走跳落（`8f07a784`）、贝瑞特 `lift:20001520` 底台防埋地（`389c45a3`）与跨图升降梯 `lift:20011535` 4 点标准路线（`a32586ce`）、`dlc.zy.p18.a` / `dlc.zy.p18.c` 7 项顺路重排、驿站街遗迹照明石×2 绕门防穿墙（`4c60640f`）。
- **F11 自动存档管理器升级**：与 F5/F9 解耦的独立精准备注写档通道 + 列表一键 **「验收通过」** 按钮。
- **全历史基线升级支持（`v0.2.0-alpha`–`v0.2.16-alpha` → `v0.2.18-alpha`）**：兼容全部 `17` 个基线、`14/14` 保护回归门禁全通、`13/13` 专项单测全通、`5,627/5,627`（`100.00%`）双语覆盖、`0` 隐私泄露、便携 `GuideTestHud.dll` 两次独立构建逐字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.18-alpha`):**
  - `WitcherGuide-Update-v0.2.18-alpha.zip` (`450,135,238` bytes / `429.28 MiB`): `f18248e8b7c317bccf1e2afbc44adfc43367315a857ec8b3ab6f80b6c9b82fb0`
  - `WitcherGuide-Update-v0.2.18-alpha.zip.sha256` (`104` bytes): `29429725dab625afd5027132fefdf1a5d1944f16d07c641a80b10fe538feacc8`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
