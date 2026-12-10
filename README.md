# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (**⚠️ Updates Paused / 暂停更新**)

> ## ⚠️ CRITICAL NOTICE — Updates Paused Due to Major Navigation & Progression Bugs
>
> **Updates are temporarily paused** while we audit and fix major issues affecting recent alpha builds. Please read before downloading:
>
> 1. **Do NOT use `v0.2.11-alpha`:** Contains a confirmed **story progression deadlock** at *Burn the Erdtree* (`ag.burn-erdtree`, Mountaintops of the Giants) that can block main-story advancement, in addition to the navigation defects below.
> 2. **Major Navigation Defects (ERNav):** Recent builds suffer from impossible vertical "wall-climb / sky-jump" routes in certain dungeons (e.g., Fog Rift Catacombs `m40_00_00_00` where moving spiked-ceiling transports failed to snap) and localized clipping/order issues. We have halted further ERNav expansion and are auditing and fixing every affected route one by one.
> 3. **Least-Affected Existing Build (If You Still Want to Test):**
>    - **`v0.2.9-alpha` (Recommended fallback for now):** Does **not** have the `v0.2.11` Burn-the-Erdtree deadlock or the `v0.2.10` Farum Azula cliff-drop regressions, while retaining the DX12 crash fix, Steam exit detach, and 15m lethal-drop guardrail. Known trade-offs: higher HUD CPU usage, some ruin cellar stone doors / Castle Sol wall clips (fixed later in `v0.2.10`), and remaining impossible upward-jump routes in specific dungeons.
>    - **`v0.2.10-alpha` (Alternative):** Fixes the 24 ruin cellar doors and Castle Sol wall clips without the `v0.2.11` story deadlock, but introduces 3 dangerous cliff-drop routes in Farum Azula — watch ledges carefully there.
> 4. **Next Release:** No new release will be published until the Burn-the-Erdtree deadlock, all audited "sky-jump" routes, and all open P1 navigation bugs are individually fixed and verified. Thank you for your patience, and sorry for the rough experience.
>
> ---
>
> ## ⚠️ 重大故障公告 — 暂停更新说明
>
> 因近期测试版暴露出严重导航与流程故障，**即日起暂停版本更新**，集中逐一排雷修复。下载前请务必阅读：
>
> 1. **请勿使用 `v0.2.11-alpha`**：该版本存在已确认的**巨人山顶烧树主线剧情死锁**（`ag.burn-erdtree` 无法推进 / 选项异常），且包含下方导航缺陷。
> 2. **重大导航缺陷（ERNav）**：当前部分地下城存在无法跳上的垂直“飞天爬墙”路线（例如雾谷地下墓地 `m40_00_00_00` 因移动钉板乘具吸附失效导致指示垂直爬墙 5 米）以及局部穿模/顺序错乱。我们已暂停 ERNav 扩展，正在全库逐一清查并定点修复每一条异常路线。
> 3. **当前已发布版本中问题最少的临时选择**：
>    - **`v0.2.9-alpha`（当前最稳妥的临时版本）**：**没有** `v0.2.11` 的烧树死锁，也**没有** `v0.2.10` 引入的法姆·亚兹拉 3 处跳崖回退，且已包含 DX12 崩溃修复、Steam 退出解绑与 15 米致死落差保护。已知不足：HUD CPU 占用偏高、部分废墟地窖石门/索尔城穿墙尚未修复，且仍残余少量局部地下城高跳异常路线。
>    - **`v0.2.10-alpha`（备选）**：无烧树死锁且修了 24 扇地窖石门与索尔城穿墙，但在法姆·亚兹拉存在 3 处危险跳崖回退，行经该区域请留意脚下。
> 4. **后续计划**：在烧树死锁、全部“飞天”高跳路线与已知 P1 导航故障逐一查实修净并通过验收前，不会再推送新版本。非常抱歉给大家带来糟糕的体验。

---

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.10-alpha` → `v0.2.11-alpha`)
- Download **`WitcherGuide-Update-v0.2.11-alpha.zip`** (`427.49 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all `145` updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all `145` updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the `v0.2.2-alpha` release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.11-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.11-alpha`
- **`R226r3` Release (`5,622` Portable Ready Steps, `5,511/5,591 = 98.57%` Strict ERNav Census, `14/14` Enabled Gate Suites PASS; `fieldVerified = 0` for new changes pending live playtest):**
- **4K HDR Live-Play Micro-Stutter Elimination & `route_server.py` Memory Optimization:**
  - **Eliminated WPF Layered-Window Repaint Storm (`Program.cs`, `FixedGuideUi.cs`, `HudUiPerf.cs`):** Fixed a per-sample `state.Text` double-mutation bug in `StartProbe()` that triggered continuous `AllowsTransparency=true` WPF redraws and 4K HDR `dwm.exe` recomposition spikes even while idle; switched UI updates to change-guarded compute-then-diff helpers, offloaded `MemoryProbe` stdout parsing to a background reader with coalescing (keeping trajectory recording, death detection, and flag changes immediate), throttled collapsed stats updates, and offloaded `fixed-guide-status.json` writes to atomic background I/O.
  - **Adaptive Map Overlay Polling (`GuideMapOverlay.cs`):** Lowered `DispatcherTimer` priority to `Background` (`200ms` when world map is closed, switching immediately to `33ms` when open) with `SetTargets` and view/geometry fingerprint caching so unchanged frames never call `InvalidateVisual()`.
  - **`route_server.py` Priority & Overworld RAM Reduction (`OfflineNavigator.cs`, `ernav_router.py`):** Launches `route_server.py` at `BelowNormal` priority so background replans never preempt `eldenring.exe`, deduplicates ~99 KB `offline-navigation-status.json` disk rewrites, and safely evicts idle mega-dungeon meshes (`>350 MB`, saving ~1 GB from resident Leyndell/Haligtree caches) on overworld entry with zero routing algorithm changes.
- **Multi-Story Funnel Chord Fix & Systemic Dungeon Automatic `baked` Drop Safety Calibration:**
  - **Ashen Capital Multi-Story Wall-Teleport Fix (`ext-20261210-114658-926802f0` [P1], `ernav_router.py`):** Enforced endpoint floor matching (`abs(y_prev - (yb + off_y)) <= 0.95`) at the end of `chord_has_wall_clearance`, preventing multi-story string-pull chords from sliding onto a lower room floor into a solid brick wall and teleporting `+7.99m` vertically through the ceiling.
  - **Farum Azula Abyss-Leap & Arched-Window Plunge Fixes (`7a4800f6`, `a4e02ef4`, `4f29d71d`, `ernav_stages.py`):** Added physics-calibrated massive soft A* surcharges (`+3500` on non-Torrent high-reach `drop > 2.5m, dh > 2.75m` and downward `jump_gap > 2.5m, dh > 3.20m`; `+2500` on tiny-pad `>4.0m, <32-cell` drops) plus strengthened `>4.5m / >6m / >8m / >12m` tiers — eliminating all `6/6` real Farum Azula drop regressions (`13007450`: `6.43m -> 0.92m`, `13007470`: 3 abyss leaps `-> 0.80m`, `13007740`: eliminated `9.22m` window plunge `baked.654298`) while preserving `0` reachability regressions across all 40 strict census partitions.
- **10 Additional Surgical Live-Play Feedback Tickets (`14` Total in `R226r3`):**
  - **Fire Giant Site of Grace Prerequisite Guard (`5c95514e` [P1]):** Added `"native.grace.76509"` to `native.grace.76510.requires` so characters with Fire Giant grace unlit are automatically routed to light it before Forge of the Giants.
  - **Forge of the Giants Player Choice (`e1e0fbfb`):** Added bilingual `burn-erdtree-flame` branch allowing players to choose between inheriting the Frenzied Flame to burn themselves (`108`) or letting Melina kindle the flame (`110`).
  - **Leyndell Divine Bridge Grand Elevator Navigation (`f34cd6c0`):** Added `lift:11001535` (unified vertical lift trace, upper/lower call levers, and docked 8m x 8m platform `off_mesh` rescue in `ernav_router.py` & `lift_traces.py`).
  - **Jarburg Post-Rykard Atomic 4-Step Split (`3b3183cc`), Albinauric Rise Grated-Window Clip Fix (`23aace5f`), Consecrated Snowfield Carriage Live Tracking (`edcbd829`, Flowing Curved Sword), White Mask Varré Story Order (`f49d29f8`), & 3 Collection-Order Reorders (`b690623f`, `148c60d4`, `233f2072`).**
- **Verified Across 11/11 Historical Baselines (`v0.2.0-alpha`–`v0.2.10-alpha` → `v0.2.11-alpha`):** `4,390/4,390` files byte-exact, `0` privacy leaks, reproducible bit-exact portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.10-alpha` → `v0.2.11-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.11-alpha.zip`**（`427.49 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成 `145` 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 `v0.2.2-alpha` Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.11-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.11-alpha`。

### `v0.2.11-alpha` 重点更新
- **`R226r3` 版本（`5,622` 便携就绪步骤、40/40 严格普查 `5,511/5,591 = 98.57%`、14/14 启用门禁全通；本轮新增项当前均为 `fieldVerified = 0` 待实走验收）**：
- **4K HDR 实机微卡顿治理与 `route_server.py` 内存优化**：
  - **根除 WPF 透明窗口逐帧重绘风暴（`Program.cs`、`FixedGuideUi.cs`、`HudUiPerf.cs`）**：修复 `StartProbe()` 中每次采样重复翻转 `state.Text` 导致静止时持续触发 `AllowsTransparency=true` 重绘与 4K HDR `dwm.exe` 合成尖刺的缺陷；改为先算后比对的变更守卫写入、后台线程读取合并 `MemoryProbe` 采样（轨迹录制、死亡检测与旗标变更仍实时响应）、折叠态节流状态栏刷新、状态文件仅变更时后台原子落盘；
  - **地图叠加层自适应轮询（`GuideMapOverlay.cs`）**：定时器优先级降至 `Background`（关图 `200ms`，开图瞬间切回 `33ms`），对目标与视角做指纹缓存，空帧零重绘；
  - **`route_server.py` 优先级与大世界内存治理（`OfflineNavigator.cs`、`ernav_router.py`）**：以 `BelowNormal` 优先级运行避免后台算路抢占游戏进程、对 ~99 KB 状态文件做内容去重写入，并在切回大世界寻路时安全回收超过 `350 MB` 的闲置箱庭缓存（释放王城/圣树约 `1 GB` 驻留内存，寻路算法零改动）。
- **多层建筑漏斗串层穿墙根治与箱庭自动 `baked` 高落差系统性治理**：
  - **灰烬王城多层长廊穿墙上蹿根治（`ext-20261210-114658-926802f0` [P1]，`ernav_router.py`）**：在 `chord_has_wall_clearance` 末尾补齐终点楼层不变量校验（`abs(y_prev - (yb + off_y)) <= 0.95`），杜绝 2D 拉直弦溜入下方低层房间顶死砖墙后垂直 `+7.99m` 穿天花板回弹；
  - **法姆·亚兹拉跨深渊跳柱与穿拱窗跳楼修复（`7a4800f6`、`a4e02ef4`、`4f29d71d`，`ernav_stages.py`）**：在非骑马箱庭对高落差跨深渊自动 `baked` `drop`（`>2.5m` 且 `dh>2.75m`）与下跳 `jump_gap`（`>2.5m` 且 `dh>3.20m`）施加 `+3500` 高额软代价、对 `>4.0m` 且起落台 `<32` 格施加 `+2500` 软代价，并强化 `>4.5m / >6m / >8m / >12m` 阶梯代价——消除 Top-5 审计中全部 `6/6` 处法姆·亚兹拉落差回退（`13007450` `6.43m -> 0.92m`、`13007470` 三连深渊 `-> 0.80m`、`13007740` 彻底剔除 `9.22m` 穿窗跳楼 `baked.654298`），且 40 分区严格普查零断连回退。
- **其余 10 张精准实机反馈单（`R226r3` 累计闭环 14 单）**：
  - **火焰巨人赐福前置守卫（`5c95514e` [P1]）**：将 `"native.grace.76509"` 加入 `native.grace.76510.requires`，任何未点亮火焰巨人赐福的存档均自动先指引点亮；
  - **巨人火焰大锅烧树玩家分支选择（`e1e0fbfb`）**：新增中英双语 `burn-erdtree-flame` 选择（受赐癫火燃烧自己 `108` vs 梅琳娜引火 `110`）；
  - **王城神授桥大升降机统一导航（`f34cd6c0`）**：新增 `lift:11001535` 机关拉杆、统一轨迹线与 8m×8m 大平台停靠态 `off_mesh` 接轨；
  - **壶村拉卡德战后解包 4 步原子拆分（`3b3183cc`）、白金魔法师塔铁栅窗穿模修复（`23aace5f`）、化圣雪原马车宝箱流水曲剑实时追踪（`edcbd829`）、白面具梵雷支线剧情顺位调整（`f49d29f8`）与 3 项顺路收集提前（`b690623f`、`148c60d4`、`233f2072`）。**
- **已通过 11/11 全部历史基线（`v0.2.0-alpha`–`v0.2.10-alpha` → `v0.2.11-alpha`）真升级演练**：`4,390/4,390` 文件逐字节一致、`0` 隐私泄露、便携 `GuideTestHud.dll` 可复现字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.11-alpha`):**
  - `WitcherGuide-Update-v0.2.11-alpha.zip` (`448,262,840` bytes): `f32ce66676a2cd523dc8c39f59051893a4726690904bbf6c9acfb11cb68e2e0c`
  - `WitcherGuide-v0.2.11-alpha.7z` (`2,759,233,412` bytes): `5a1a1e250fc57253c4be8028ca395f546b8d4ea4c38a5e69c15c52172f5b4add`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
