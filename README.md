# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (`v0.2.8-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.7-alpha` → `v0.2.8-alpha`)
- Download **`WitcherGuide-Update-v0.2.8-alpha.zip`** (`342.95 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all 83 updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all 83 updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the `v0.2.2-alpha` release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.8-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.8-alpha`
- **Cumulative `R217–R222r5` Release (`5,618` Portable Ready Steps, `5,503/5,589 = 98.46%` Strict ERNav Census, `14/14` Enabled Gate Suites PASS; `fieldVerified = 0` pending live playtest):**
- **Physics-Calibrated On-Foot Upward Jump Avoidance (`e7900bbf` / Leyndell `11007580` & `35007000`):** Replaces legacy flat low jump penalties in non-Torrent dungeons and overworld `no_ride` zones with tiered physics-calibrated surcharges (`<=0.85m` unchanged; `0.85–1.00m` `+45m`/`+80m` steep; `1.00–1.35m` `+300m`; `>1.35m` or steep `>1.00m` `+1000m` fallback-only). Verified across all `154` non-Torrent `>1.00m` routes (`0` disconnects; `59` impossible wall/window climbs cleanly restored to normal stairs/ladders, incl. `11007580` & `35007000`).
- **Mid-Air Cliff-Lip Drop Safety Guard & Unsafe Shortcut Retirement (`16007050` / `dfd8103e`):** Intercepts mid-air takeoff (`snap < 0`) `>=5m` dungeon cliff-lip drops onto `<0.35m` narrow ledges (fixing Volcano Manor `16007050` `23m` route-induced cliff fall -> `maxSegDrop = 2.15m`) and retires the `15.335m–16.08m` Gelmir cliff shortcut (`dfd8103e`), preserving the safe `<=15.05m` ladder route.
- **Leyndell Watchtower Stonesword Key (`0525f670` / `11007800`) & Stale `approach_snap.py` Cleanup:** Fixes `11007800` stale 2026-10-23 outdoor dirt-mound snap back to the 2F timber platform (`[-271.75, -29.47, -242.25]`), restores `11007780 -> 11007800` order, and fixes 2 additional same-class stale snaps (`2047397080`, `21017460`).
- **Unified Lift Polylines, HUD & Save Hotkeys Hardening (`R217–R222r5`):** Unified 4-point lift polylines across passable states, C# `FixedGuide` death-reload/restart self-healing, `RyaManorApproach` Dectus Lift local anchor + single bilingual map pin + nearest grace `76301` (`ee74dc6c`), real `item-names.json` lookup in `EldenSaveHotkeys` (`7264e242`), Volcano Manor Patches/door `16001556`/route order fixes, and general dungeon cliff-edge clearance cost (honest disclosure: `22/97` formal dungeons / `2,940` static instances still await batched collision rebake; `34117110` wide-walkway `<1m` exposure is `39 -> 41`, overall `196 -> 174`).
- **Verified Across 8/8 Historical Baselines (`v0.2.0-alpha`–`v0.2.7-alpha` → `v0.2.8-alpha`):** `4,376/4,376` files byte-exact, `0` privacy leaks, reproducible bit-exact portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.7-alpha` → `v0.2.8-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.8-alpha.zip`**（`342.95 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成 83 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 `v0.2.2-alpha` Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.8-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.8-alpha`。

### `v0.2.8-alpha` 重点更新
- **累计 `R217–R222r5` 统一发布（`5,618` 便携就绪步骤、40/40 严苛普查 `5,503/5,589 = 98.46%`、14/14 启用门禁全通；本轮新增项当前均为 `fieldVerified = 0` 待实走验收）**：
- **非骑马区步行跳跃物理分级校准（紧急单 `e7900bbf` · 王城 `11007580` / `35007000`）**：替代旧版一刀切低边权，对非骑马副本与大世界禁马区未认证烘焙上跳边按物理高度施加分级软代价（`<=0.85m` 不变；`0.85–1.00m` `+45m`/`+80m` 贴墙；`1.00–1.35m` `+300m`；`>1.35m` 或贴墙 `>1.00m` `+1000m` 仅兜底）。全库 `154` 条原 `>1.00m` 路线实测 **`0` 断路**，**`59` 条**假翻窗/爬墙捷径无痛恢复正规楼梯/梯子路。
- **箱庭悬空崖边下坠通用护栏 & 超余量跳崖捷径撤回（`16007050` / `dfd8103e`）**：拦截火山官邸 `16007050` 悬空起跳 `23m` 路线诱导坠亡（改走 `maxSegDrop = 2.15m` 安全屋顶路），撤回格密尔 `15.335m–16.08m` 超余量跳崖捷径、保留安全梯子路。
- **王城二楼木平台石剑钥匙紧急修复（`0525f670` · `11007800`）与旧版 `approach_snap.py` 清查**：修正 `11007800` 楼外土堆错吸坐标回二楼木平台（`[-271.75, -29.47, -242.25]`）、恢复 `11007780 → 11007800` 顺序，并同步修正 `2047397080` 与 `21017460` 两处同类旧错吸。
- **电梯 4 点统一、HUD 读档自愈、存档热键物品名与火山官邸等全部 15 张实机反馈单闭环**：完整覆盖 `R217–R222r5` 全部工程修复；诚实披露 `22/97` 座正式箱庭（`2,940` 实例）静态碰撞体待后续分批重烘、`34117110` 宽过道 `<1m` 离边点为 `39 → 41`（总计 `196 → 174`）。
- **已通过 8/8 全部历史基线（`v0.2.0-alpha`–`v0.2.7-alpha` → `v0.2.8-alpha`）真升级演练**：`4,376/4,376` 文件逐字节一致、`0` 隐私泄露、便携 `GuideTestHud.dll` 可复现字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.8-alpha`):**
  - `WitcherGuide-Update-v0.2.8-alpha.zip` (`359,609,208` bytes): `a807d9f6104103cc167acb5635f37db023969b929a5294092a69c4eab395a52f`
  - `WitcherGuide-v0.2.8-alpha.7z` (`2,755,189,118` bytes): `de8e44cf5a6fe65310011b713080b73b7c8ef5ac77863f747c6e13535aa49ba6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
