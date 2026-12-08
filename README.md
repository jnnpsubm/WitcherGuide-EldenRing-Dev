# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (`v0.2.9-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.8-alpha` → `v0.2.9-alpha`)
- Download **`WitcherGuide-Update-v0.2.9-alpha.zip`** (`359.80 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all 99 updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all 99 updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the `v0.2.2-alpha` release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.9-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.9-alpha`
- **Cumulative `R223r2` Release (`5,618` Portable Ready Steps, `5,503/5,589 = 98.46%` Strict ERNav Census, `14/14` Enabled Gate Suites PASS; `fieldVerified = 0` for new R223r2 changes pending live playtest):**
- **Low-Overhead 3-Mode On-Demand Trace Recorder (`Off` / `Verify Only` / `Full`):**
  - Upgrades the HUD trajectory toggle to 3 modes (`关闭` / `按需验收` / `全量录制`) with stationary compression (`<0.15m` & unchanged HP/grounded throttled to `0.5Hz`, keeping full `25Hz` during jumps/falls/HP drops).
  - In **`Verify Only` (`按需验收`)** mode, ships real `data/guides/verified-steps.json` (`4,934` stable walked steps gated to **zero continuous disk writes**; `625` pending/modified + `67` unwalked steps automatically stream). On verified steps, a lightweight 30-second RAM ring buffer automatically flushes to `field-traces/` on `>=15%` HP drop, one-shot fatal fall (`HP -> 0`), interrupted map-change during pending HP drop, or manual feedback export so safety/bug evidence is never lost.
- **All 18 Open Portable Feedback Tickets Resolved (`R223r2`) + 4 Overworld Tiles Rebaked (`t41_50`, `t42_50`, `t51_56`, `t52_56`):**
  - **P1 Clipping & Terrain Fixes:** Rebaked 4 overworld tiles to `ernav-block-3` to eliminate severe boulder/terrain clipping at Fallingstar Beast (`7b50359d`, `m60_42_50_00`), Mountaintops Rune Arc (`99624093`, `m60_51_56_00`), and Minor Erdtree Avatar (`14a99e62`, `m60_52_56_00`).
  - **Teleporter Chest NavMesh Cache Self-Healing (`53682998`):** Fixes stale route/navmesh frame retention after teleporter-chest map jumps (`OfflineNavigator.cs` `ShouldDrainStaleFrame`).
  - **Stargazers' Ruins Jellyfish Sisters Event (`f488a46a`):** Adds `story.stargazers.jellyfish-gravestone` arrival region and step guidance around `AEG099_090_9001`.
  - **Route Ordering & Inline Pickup Polish (12 tickets):** Fixes Shaded Castle (`765952ea`, `3c86ff61`, `2e4a70ac`, `937f20bc`), Golden Sunflower shop removal (`a874e81a`), Auriza Hero's Grave (`91e3780a`, `aa04079f`, `1707e56c`), Treespear (`d9060af2`), and Leyndell (`9614bd54`, `eea8ebfc`, `fbcd2d9d`, `1ddabae2`).
- **Cliff-Edge Clearance Tuning & Jump-Up Anomaly Fixes:** Tuned dungeon cliff-edge clearance weights (`34117110` wide-walkway `<1m` improved, `1040537030` narrow ledge audited), fixed overworld `noRideZone` `mount_jump` (`2047457180`) and Deeproot `+16.84m` anomalous `step_jump` (`deeproot.12037380`). Honest disclosure: `22/97` formal dungeons (`2,940` static instances / `150` models) still await batched collision rebake; `4` `true_solid_asset_blocker` routes remain outside `m11/m16/m14`.
- **Verified Across 9/9 Historical Baselines (`v0.2.0-alpha`–`v0.2.8-alpha` → `v0.2.9-alpha`):** `4,377/4,377` files byte-exact, `0` privacy leaks, reproducible bit-exact portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.8-alpha` → `v0.2.9-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.9-alpha.zip`**（`359.80 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成 99 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 `v0.2.2-alpha` Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.9-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.9-alpha`。

### `v0.2.9-alpha` 重点更新
- **`R223r2` 全面收口发布（`5,618` 便携就绪步骤、40/40 严苛普查 `5,503/5,589 = 98.46%`、14/14 启用门禁全通；本轮新增项当前均为 `fieldVerified = 0` 待实走验收）**：
- **低开销 3 档按需实走录制升级（`关闭` / `按需验收` / `全量录制`）**：
  - 新增静止压缩（位移 `<0.15m` 且 HP/落地状态不变时降至 `0.5Hz`，跳跃/下落/掉血仍保持 `25Hz`）；
  - **`按需验收 (Verify Only)`** 随包下发 `data/guides/verified-steps.json`（`4,934` 个已稳定走过步骤**零连续写盘**；`625` 个待验收/新修步骤 + `67` 个未走步骤自动开启连续录制）；已验收步骤仅在内存维持轻量 30 秒环形缓冲，遇 `>=15%` 掉血、一击摔死（`HP -> 0`）、掉血后切图/读档中断或手动提交反馈时自动落盘取证，兼顾极低磁盘开销与排雷证据不丢。
- **全部 18 张剩余便携实机反馈单闭环 + 4 块大世界图块重烘（`t41_50`、`t42_50`、`t51_56`、`t52_56`）**：
  - **穿模与地形修复**：重烘 4 块大世界图块至 `ernav-block-3`，消除坠星兽物大石穿模（`7b50359d`）、巨人山顶卢恩弯弧（`99624093`）及古遗迹山谷黄金树化身（`14a99e62`）路线穿模/错路；
  - **传送箱切图 NavMesh 缓存自愈（`53682998`）**：修复传送箱强制跨图后旧帧缓存残留（`OfflineNavigator.cs` `ShouldDrainStaleFrame`）；
  - **观星废墟水母姐妹墓碑事件（`f488a46a`）**：补齐 `story.stargazers.jellyfish-gravestone` 到达区与引导；
  - **顺路收集与顺序优化（12 单）**：覆盖日荫城、去掉金轮草购买、亚雷萨英雄墓地、大树矛与王城罗德尔（腐败苔药、黑键木桩、英雄卢恩 2F、拉达冈雕像周边）。
- **悬崖离边权重调优 & 2 条上跳审计异常边治理**：调优箱庭悬崖离边权重并修复大世界禁马区 `mount_jump`（`2047457180`）与深根底层 `+16.84m` 异常 `step_jump`（`deeproot.12037380`）。诚实披露：`22/97` 座正式箱庭（`2,940` 实例 / `150` 模型）静态碰撞体仍待后续分批重烘、`m11/m16/m14` 外仍有 `4` 条 `true_solid_asset_blocker`。
- **已通过 9/9 全部历史基线（`v0.2.0-alpha`–`v0.2.8-alpha` → `v0.2.9-alpha`）真升级演练**：`4,377/4,377` 文件逐字节一致、`0` 隐私泄露、便携 `GuideTestHud.dll` 可复现字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.9-alpha`):**
  - `WitcherGuide-Update-v0.2.9-alpha.zip` (`377,276,499` bytes): `9d2c4049e257f379400da06b7f94829107247c04680dd3741ceb3738959a2f6c`
  - `WitcherGuide-v0.2.9-alpha.7z` (`2,751,213,263` bytes): `cf7bed56e4a687227d931a9fc70d6a39853dd72a7488453d6a8405f066903666`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
