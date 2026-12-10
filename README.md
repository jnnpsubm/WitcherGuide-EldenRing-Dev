# WitcherGuide for ELDEN RING / 女巫的指引 — Public Test Build (`v0.2.12-alpha`)

> ## 🧪 PUBLIC TEST BUILD (`v0.2.12-alpha`) — Help Us Catch Any Remaining Route Bugs!
>
> **`v0.2.12-alpha` is an active alpha test build** that resolves the `v0.2.11-alpha` *Burn the Erdtree* story deadlock, Fog Rift Catacombs (`m40_00`) spiked-board anchors, Ruined Forge Lava Intake (`m42_00`) routes, Belurat closed main door (`c4d9e8d1`) loop, surgical dungeon sky-jump cleanup, and adds HUD CPU/perf optimizations + dual-screen toggle.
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
> ## 🧪 公开测试版（`v0.2.12-alpha`）— 欢迎实机测试并提交问题反馈
>
> **`v0.2.12-alpha` 为公开 Alpha 测试版**，已修复 `v0.2.11-alpha` 巨人山顶烧树主线死锁、雾谷地下墓地（`m40_00`）4 处移动钉板乘具、熔岩筒锻造遗迹（`m42_00`）路线、塔之镇贝瑞特主门死循环（`c4d9e8d1`）、定点飞天高跳清理，并包含 HUD CPU 性能优化（`perf2`/`perf3`）与双屏切换开关。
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

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.11-alpha` → `v0.2.12-alpha`)
- Download **`WitcherGuide-Update-v0.2.12-alpha.zip`** (`429.26 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all `150` updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all `150` updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.12-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.12-alpha` (`R228`)
- **`R228` Public Test Build (`5,622` Portable Ready Steps, `14/14` Enabled Protected Regression Suites PASS, `11/11` Dev HUD & `4/4` Portable HUD Suites PASS, `12/12` Historical Baseline Upgrade Drills Byte-Exact PASS; new fixes pending live playtest `fieldVerified = 0`):**
- **Story Progression & Critical P1 Fixes:**
  - **Fixed `v0.2.11-alpha` *Burn the Erdtree* Deadlock (`ag.burn-erdtree`):** Resolved the Forge of the Giants main-story progression deadlock / choice branch stall that affected `v0.2.11-alpha`.
  - **Fog Rift Catacombs (`m40_00_00_00`) 4 Spiked-Board Anchors Fixed (`726f404d`, `39fa36c7`, `cyclic-transports.json`):** Re-aligned all 4 broken moving spiked-ceiling transport anchors to real standing ledges (`31/31` cyclic transports snap cleanly; `18/18` `m40_00` steps ready with **0** vertical sky-jumps).
  - **Belurat Tower Settlement Closed Main Door Crash-Loop Fix (`c4d9e8d1`, `mechanism.m20_00_00_00.main-door.20000542`, `ernav_stages.py`):** Returns a complete `leg1` without `partialRoute=True` when `targetKind == "door_operation"` is within `2.5m` of `interiorPosition`, eliminating the `OfflineNavigator.ParseReady` replan crash-loop.
  - **Ruined Forge Lava Intake (`m42_00_00_00`) & Additional Navigation Fixes (`39be492b`):** Fixed `m42_00` dungeon navblocks/routes, `6ef63ff1` lift transition handling, `f3e33be4` post-landing settle guard, and `m11_05` `SHARED_FRAMES` consistency.
- **Surgical Sky-Jump Cleanup (Zero Global Weight Changes):**
  - Added a surgical `blockedTransitions` baked-ledge hook in `ernav_stages.py` honoring directed exclusions in `reviewed-action-blocks.json` without modifying global routing weights or configuration.
  - Cleaned 2 real-trace-verified impossible baked sky-jumps (`agy.m35_00.block.baked-204026` on `69740`, `agy.m11_00.block.leyndell-p39-gold-to-hall` on `11007100`) while **100% preserving all 35 real-walked A-class + 4 wide-ledge jumps**.
- **HUD Performance (`perf2`/`perf3`) & Dual-Screen Support:**
  - Further reduced idle and active HUD CPU usage (`16Hz` render/UI throttling, nav-distance throttling, background `MemoryProbe` coalescing, adaptive map overlay polling, and status disk-write deduplication).
  - Added a **dual-screen HUD toggle** so multi-monitor players can dock or move the HUD cleanly across displays.
- **Verified Across `12/12` Historical Baselines (`v0.2.0-alpha` – `v0.2.11-alpha` → `v0.2.12-alpha`):** `4,390/4,390` tracked files byte-exact, `0` privacy leaks, reproducible bit-exact portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.11-alpha` → `v0.2.12-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.12-alpha.zip`**（`429.26 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，覆盖全部 `150` 个更新文件并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成全部 `150` 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 [`v0.2.2-alpha`](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.2.2-alpha) Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.12-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.12-alpha`。

### `v0.2.12-alpha`（`R228`）重点更新
- **`R228` 公开测试版（`5,622` 便携就绪步骤、`14/14` 启用保护门禁全通、`11/11` 开发 HUD 与 `4/4` 便携 HUD 自测全通、`12/12` 全历史基线升级演练逐字节一致；本轮新增修复均为离线重放/门禁通过，待自然周目实走验收 `fieldVerified = 0`）**：
- **主线阻断与关键 P1 导航缺陷定点修复**：
  - **修复 `v0.2.11-alpha` 巨人山顶烧树主线死锁（`ag.burn-erdtree`）**：解除烧树步骤流程卡死与分支阻塞问题。
  - **雾谷地下墓地（`m40_00_00_00`）4 处移动钉板乘具锚点修复（`726f404d`、`39fa36c7`，`cyclic-transports.json`）**：将全部 4 处失效的移动钉板锚点重新对齐至真实可站立平台（`31/31` 周期乘具全部正常吸附，`m40_00` 全部 `18/18` 步骤就绪且 **0** 处飞天跳墙）。
  - **塔之镇贝瑞特关闭主门死循环修复（`c4d9e8d1`，`mechanism.m20_00_00_00.main-door.20000542`，`ernav_stages.py`）**：当 `targetKind == "door_operation"` 与 `interiorPosition` 距离在 `2.5m` 内时直接返回完整 `leg1`（不再附加 `partialRoute=True`），彻底消除 `OfflineNavigator.ParseReady` 循环重算崩溃。
  - **熔岩筒锻造遗迹（`m42_00_00_00`）与补充修复（`39be492b`）**：修复 `m42_00` 导航与网格、`6ef63ff1` 升降机过渡、`f3e33be4` 落地稳定守卫及 `m11_05` `SHARED_FRAMES` 一致性。
- **飞天高跳定点清理（零全局权重改动）**：
  - 在 `ernav_stages.py` 新增定点 `blockedTransitions` 烘焙边钩子，精准执行 `reviewed-action-blocks.json` 中的有向烘焙边屏蔽，不改动任何全局寻路权重或配置。
  - 定点清除 2 处经实走轨迹核实的不可跳烘焙高跳（`69740` 的 `agy.m35_00.block.baked-204026`、`11007100` 的 `agy.m11_00.block.leyndell-p39-gold-to-hall`），同时 **100% 保留全部 35 处 A 级实走跳跃与 4 处宽台跳跃**。
- **HUD CPU 性能优化（`perf2`/`perf3`）与双屏切换**：
  - 进一步降低待机与游玩时 HUD CPU 占用（`16Hz` 界面节流、导航距离节流、`MemoryProbe` 后台合并采样、地图叠加层自适应轮询与状态文件去重落盘）。
  - 新增**双屏 HUD 切换开关**，方便多显示器玩家自由停靠与移动向导窗口。
- **已通过 `12/12` 全部历史基线（`v0.2.0-alpha`–`v0.2.11-alpha` → `v0.2.12-alpha`）真升级演练**：`4,390/4,390` 文件逐字节一致、`0` 隐私泄露、便携 `GuideTestHud.dll` 可复现字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.12-alpha`):**
  - `WitcherGuide-Update-v0.2.12-alpha.zip` (`450,113,492` bytes / `429.26 MiB`): `21d291a92824ae1ae9c49f981f5eac6d268193359a68831b4d2fa3d9e15264d6`
  - `WitcherGuide-v0.2.12-alpha.7z` (`2,759,239,487` bytes / `2.570 GiB`, full reference archive): `f313ee6ac175e2a012738c67a8a422546b6e4ba7d14ac091cc07b29a15361db3`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
