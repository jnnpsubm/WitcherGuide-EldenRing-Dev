# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (`v0.2.7-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.6-alpha` → `v0.2.7-alpha`)
- Download **`WitcherGuide-Update-v0.2.7-alpha.zip`** (`324.5 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` now **automatically closes** WitcherGuide's own companion tools (including the tray Save Hotkeys manager `EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, and `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all 55 updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all 55 updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the `v0.2.2-alpha` release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.7-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.7-alpha`
- **Overworld `>15.05m` Lethal Cliff-Drop Guardrail & HUD Fall-Damage Warning Banner:** Enforces a strict `<=15.05m` per-segment/steep-drop safety redline across overworld navigation (fixing 3 Caelid/Dragonbarrow `>15m` lethal cliff-drop routes offline — `11/11` P0-1 replay cases `<=15.05m` + Redmane Castle graces `76419`/`76420` `ready`) and displays a bilingual HUD warning banner whenever a safe survivable route still entails non-lethal fall damage (`damageExpected`).
- **HUD Title-Bar Version Badge (`v0.2.7-alpha · R216`):** The HUD title bar now displays the public release version alongside the internal content round (`v0.2.7-alpha · R216`), reading from `content-release.json` / portable `release-meta.json` with full build metadata in the tooltip.
- **`Apply-Update.ps1` Auto-Closes Tray `EldenSaveHotkeys.exe` & Companion Tools:** Hard-blocks (`exit 5`) ONLY for a running `eldenring.exe` (never force-kills the game), then gracefully closes and stops WitcherGuide's own companion processes (`EldenSaveHotkeys`, `GuideTestHud`, `MemoryProbe`, `WitcherGuide`, `WitcherGuide-Settings`) with bilingual status output before writing any file. Verified across **7/7 real historical baselines (`v0.2.0`–`v0.2.6` → `v0.2.7`)** in Chinese+space+parenthesis paths (`4,374/4,374` files byte-exact), in-place overwrite, refusal guards, and a live windowless tray-process auto-close drill.
- **7 Live-Play Feedback Fixes (`R216` Frozen Content — `5,617` Portable Ready Steps, `5,503/5,588` ERNav Census):**
  1. **Sellia East Tower (`5118ff74`):** Soft-penalizes sheer near-vertical candidate mount wall climbs (`dz>1.5m, dh<0.75m`, `>2.0m`), dropping the Sellia climb from `2.59m / 84.3°` to a gentle `1.405m / 14.8°` natural tree-root ramp without severing sole-passage links elsewhere.
  2. **Great Jar Caelid Colosseum (`debbdde6`):** Adds stationary giant NPC cylinder avoidance around Great Jar (`c4492`) so routes to `1047427000` skirt cleanly past (`minDist 3.96m → 8.27m`) while routing to `npc.great-jar.arsenal` stays `ready`.
  3. **Dragonbarrow Cave (`dc83f3cf`):** Aligns `m31_10_00_00` shared cave-floor seam (`[2.5, 160.4, 85.0]`), eliminating the `+3.04m` ceiling clip / `+10.67m` north shift into rock walls.
  4. **Blaidd Evergaol & Iji Quest Timing (`4b78c2cf`):** Moves `story.blaidd-gaol-iji` immediately before `nokron.arrival` across all 3 guides (`requires: ["festival.blaidd-post"]`) to match `common.emevd` Event 3619.
  5. **Ancestral Woods En-Route Pickups (`113bcb19`):** Reorders `12027690` (Golden Rune [12]) & Ghost Glovewort [5] before `12027090` (Ancestral Infant's Head).
  6. **Aqueduct-Facing Cliffs Grace Before Warp (`1f3bb254`):** Collects Silver Tear Husk (`12027760`) & lights Aqueduct-Facing Cliffs grace (`71225`) right after dropping down for Stonesword Key (`12027750`) before warping back.
  7. **Nox Flowing Hammer Shortcut (`8985958c`):** Trims 30 redundant native-hallway points from `field.walk.nokron.nox-hammer-east` (`172.23m / 59 actions → 69.88m / 29 actions`, `-59.4%`).
- **Retains All `v0.2.6-alpha` Core Stability Fixes:** Default `post_boot_fallback` DX12 attachment (0 static `d3d12.dll`/`dxgi.dll` imports, NVIDIA App / SteelSeries GG / ReShade / RenoDX / ERSS-FG compatible) and Steam-detached HUD launcher (`launch_detached_hud.py`).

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.6-alpha` → `v0.2.7-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.7-alpha.zip`**（`324.5 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 现已支持自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成 55 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 `v0.2.2-alpha` Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.7-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.7-alpha`。

### `v0.2.7-alpha` 重点更新
- **开放世界 `>15.05m` 致死跳崖红线护栏 + HUD 跌落扣血预警横幅**：离线根治 3 条盖利德/龙墓 `>15m` 致死跳崖路线（11/11 P0-1 回放全部 `<=15.05m`、红狮子城双赐福 `76419`/`76420` 均 `ready`），并对存在非致死跌落扣血的安全路线在 HUD 顶部展示双语预警横幅（`damageExpected`）。
- **HUD 标题栏版本号升级为 `v0.2.7-alpha · R216`**：自动读取便携发布版本号与内部内容轮次号并同时展示（悬停提示含完整发布名与时间戳）。
- **`Apply-Update.ps1` 自动关闭托盘 `EldenSaveHotkeys.exe` 与向导辅助进程**：仅在检测到 `eldenring.exe` 运行时硬拦截（`exit 5`），游戏关闭后自动温和退出/关闭托盘存档热键管理器与 HUD 等 5 个向导伴生进程，彻底避免托盘常驻导致升级覆盖失败；已通过 **7/7 全部历史版本（`v0.2.0`–`v0.2.6` → `v0.2.7`）中文+空格+括号路径无参自动升级演练**（4,374/4,374 文件逐字节一致）、原地覆盖、无窗口辅助进程实测自动关闭及全部边界拒绝演练。
- **7 项实机反馈工单集中修复（冻结版 `R216`，5,617 便携就绪步骤，40/40 普查 `5,503/5,588` 零退化）**：
  1. **瑟利亚东塔（`5118ff74`）**：对近垂直贴墙候选灵马跳施加软惩罚，放弃 `2.59m / 84.3°` 极限爬墙、改走 `1.405m / 14.8°` 自然树根坡道，且不误伤全图唯一通路。
  2. **盖利德大壶（`debbdde6`）**：新增静止巨型 NPC 圆柱避让，绕开大壶模型（最小距离 `3.96m → 8.27m`），前往大壶自身交互仍保持 `ready`。
  3. **龙墓洞窟（`dc83f3cf`）**：对齐 `m31_10_00_00` 洞口共享地面接缝，消除 `+3.04m` 穿顶与 `+10.67m` 穿墙偏移。
  4. **伊吉对话与释放狼哥（`4b78c2cf`）**：依解包 `common.emevd` Event 3619 将 `story.blaidd-gaol-iji` 前移至全部 3 条路线下永恒之城（`nokron.arrival`）正前方。
  5. **祖灵森林顺路两件收集（`113bcb19`）**：提前拾取路径上的黄金卢恩【12】与灵依墓地铃兰【5】。
  6. **导水桥悬崖先收集开赐福再传送（`1f3bb254`）**：下落捡石剑钥匙后先顺手拾取银色泪滴幼体壳并点亮「希芙拉导水桥（悬崖）」赐福再传送，省去回头重走单向崖。
  7. **诺克斯流体锤精简冗余实走（`8985958c`）**：裁剪 30 个原生可行走走廊冗余实走点，路线从 `172.23m`（59 动作）精简至 `69.88m`（29 动作，缩短 59.4%）。
- **保留 `v0.2.6-alpha` 全部核心稳定性改进**：默认 `post_boot_fallback` DX12 挂接（兼容 NVIDIA App / SteelSeries GG / ReShade / RenoDX / ERSS-FG，0 静态 DX12/DXGI 导入）与脱离 Steam 进程树的 HUD 自动拉起器。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.7-alpha`):**
  - `WitcherGuide-Update-v0.2.7-alpha.zip` (`340,255,914` bytes): `f09d252654f77f74e9d5d68a9830401d9a6c182dbd55cc93dad1eacb811782cf`
  - `WitcherGuide-v0.2.7-alpha.7z` (`2,757,197,195` bytes): `a94394ee2d10dd9df84d9880f26599a337fc3964a995a2024e86c5e1bc0c7a92`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
