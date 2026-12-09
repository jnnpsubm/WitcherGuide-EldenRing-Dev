# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (`v0.2.10-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## English · Download, Upgrade & Coexisting With Other Mods

### Upgrading Existing Installs (`v0.2.0-alpha` – `v0.2.9-alpha` → `v0.2.10-alpha`)
- Download **`WitcherGuide-Update-v0.2.10-alpha.zip`** (`427.39 MiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases).
- Close **ELDEN RING** (`eldenring.exe`) completely. `Apply-Update.bat` **automatically closes** WitcherGuide's own companion tools (`EldenSaveHotkeys.exe`, `GuideTestHud.exe`, `MemoryProbe.exe`, `WitcherGuide.exe`, `WitcherGuide-Settings.exe`) before copying files, while strictly refusing to force-close a running game.
- **Option 1 (Recommended — Standalone Temp Folder):** Extract the ZIP to any temporary folder (e.g. beside your `WitcherGuide/` folder) and double-click **`Apply-Update.bat`** (plaintext auditable PowerShell script — **zero unsigned updater `.exe`**). It auto-detects a sibling/parent `WitcherGuide/` folder or opens a folder picker, verifies ELDEN RING is closed, auto-closes companion tray/HUD processes, preserves `runtime/` and `user-config.json`, applies all `141` updated files, and verifies SHA-256 checksums before and after copying.
- **Option 2 (Direct In-Place Overwrite):** Extract the ZIP directly into your existing `WitcherGuide/` root folder (replace all files; the ZIP excludes `runtime/` and `user-config.json`), then double-click **`Apply-Update.bat`** inside `WitcherGuide/` to verify all `141` updated files.

### Fresh Install (New Users)
- Download **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from the `v0.2.2-alpha` release into the same folder, extract `.001` with **7-Zip** → `WitcherGuide/`, and then apply **`WitcherGuide-Update-v0.2.10-alpha.zip`** (`Apply-Update.bat`).

### What's New in `v0.2.10-alpha`
- **Cumulative `R224r2 + R225r3` Release (`5,618` Portable Ready Steps, `5,509/5,589 = 98.57%` Strict ERNav Census, `14/14` Enabled Gate Suites PASS; `fieldVerified = 0` for new changes pending live playtest):**
- **Systemic Root-Cause Fixes for Production-Mode Disconnects & Teleport Loops (`ERNAV_DEV_STRICT=0`):**
  - **24 Waived Ruin Cellar Stone Doors (`AEG004_970`) Pass-Through Bridge (`eb81911e` & 6 Cellar Rooms):** Restores unconditional bidirectional pass-through bridges across all 24 single-press ruin cellar doors (`waived-cellar-doors.json`) and waives `AEG004_970` in `incremental_rebake_overworld.py`, fixing `Inescapable Frenzy` (`1047557900`), `Sword of St. Trina` (`1047407910`), `Meteoric Ore Blade` (`1047387910`), `Rock Sling` (`1048397900`), `Perfumer's Talisman` (`altus.1036527010`), and `Sorceress Sellen` (`east.sellen-study`) under live `navblocks-prod` (`ERNAV_DEV_STRICT=0`).
  - **Reviewed-Surface Link Attachment & `R223` Masking Regression Fix (`8d6e3f61`):** Fixes curated link endpoints on authored `source-reviewed-surfaces.json` patches being stolen by unrelated lower rock polygons (`ernav_router.py`), and restricts `ernav-block-3` reviewed-surface masking to cells actually inside solid walls so open-air rock/pillar ledges (e.g. Snowfield grave pillars `1050557800`) remain intact.
  - **Missing Production Overworld Tiles & Mountaintops / Sol Castle / Top-5 Dungeon Rebakes:** Promoted `t51_52`, `t41_34`, `t51_37`, `t52_40` into `navblocks-prod`, rebaked Castle Sol (`t51_57`/`t51_58`, architectural wall clips `34 -> 0`), Guardians' Garrison (`t52_55`, `aa11d18d`/`0c2c0be8` architectural clips `-> 0`), `t50_56` (`3b673aea`), and Top-5 dungeons (`m41_02`, `m41_01`, `m13_00` Maliketh arena zigzag `376.97m -> 218.76m`, `m43_01`, `m25_00`; `97/97` read-only audit unexported instances reduced `2,940 -> 698` across `22/97 -> 17/97` dungeons). Honest disclosure: `17/97` formal dungeons (`698` instances) and `4` `true_solid_asset_blocker` routes still remain.
  - **Anti-Backtrack Warp Guard, Mountaintops Step-Up (`8bc30fe4`), Grand Lift of Rold Upper Hall (`9bc61ed3`) & Caravan Tail Fix (`f697e4d6`):** Prevents pointless backward grace warps when already near the target on the same tier, restores direct `ernav_overworld_primary` climb to `1051537700` (`383 pts`, `329.3m`), adds bilingual upper-hall Secret Medallion guidance (`9bc61ed3`), and removes the 275.37m skyward jump tail in `carriage_patrols.py`.
- **Moving-Target Route Stability & Portable Feedback Withdraw/Restore (`01268c71`, `cbfd6c56`):**
  - Stabilizes live moving-enemy targets (`OfflineNavigator.cs` world-frame `<5m` jitter hysteresis + 256m tile-seam invariance + `RouteStability.cs` corridor commitment) so the route stops flipping mid-walk.
  - Adds **Withdraw / Restore (`撤回 / 取消撤回`)** buttons to the portable Feedback History panel (`PortableFeedback.cs`, safely moving withdrawn `.wgfb.zip` packages to `user-feedback\withdrawn\`).
- **Route Ordering & Inline Pickup Polish (`c5e2d26f`, `52cd1ccb`, `6e591df1`, `99b81bf1` + 6 `R224r2` tickets):** Total **21** portable live-play tickets resolved (`6` in `R224r2` + `15` in `R225r3`).
- **Verified Across 10/10 Historical Baselines (`v0.2.0-alpha`–`v0.2.9-alpha` → `v0.2.10-alpha`):** `4,390/4,390` files byte-exact, `0` privacy leaks, reproducible bit-exact portable `GuideTestHud.dll`.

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

### 老版本无损升级（覆盖 `v0.2.0-alpha` – `v0.2.9-alpha` → `v0.2.10-alpha`）
- 前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 下载 **`WitcherGuide-Update-v0.2.10-alpha.zip`**（`427.39 MiB`）。
- 完全关闭《艾尔登法环》（`eldenring.exe`）。确认游戏已关闭后，**`Apply-Update.bat` 会自动关闭托盘存档热键管理器 `EldenSaveHotkeys.exe` 及向导 HUD 等全部辅助进程**（绝不强杀正在运行的游戏）。
- **方式一（推荐 · 解压到独立临时目录）：** 将升级包解压至任意临时文件夹（例如与 `WitcherGuide/` 同级），双击 **`Apply-Update.bat`**（纯明文可审计脚本，**无任何无签名 `.exe` 升级器**）。脚本会自动识别同级/上级 `WitcherGuide/` 目录或弹窗选择、校验游戏已关闭并自动退出向导辅助进程、保留 `runtime/` 与 `user-config.json`，并在覆盖前后逐文件校验 SHA-256。
- **方式二（直接原地覆盖）：** 将升级包直接解压覆盖到现有 `WitcherGuide/` 根目录（全部替换，包内不含 `runtime/` 与 `user-config.json`），再双击目录内的 **`Apply-Update.bat`** 完成 `141` 个更新文件的 SHA-256 校验。

### 新玩家全新安装
- 请先从 `v0.2.2-alpha` Release 下载完整分卷包 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）与 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）放在同一目录，用 **7-Zip** 右键 `.001` 提取到当前位置得到 `WitcherGuide/`，再套用 **`WitcherGuide-Update-v0.2.10-alpha.zip`**（双击 `Apply-Update.bat`）即可一步升至最新 `v0.2.10-alpha`。

### `v0.2.10-alpha` 重点更新
- **`R224r2 + R225r3` 累计收口发布（`5,618` 便携就绪步骤、40/40 严格普查 `5,509/5,589 = 98.57%`、14/14 启用门禁全通；本轮新增项当前均为 `fieldVerified = 0` 待实走验收）**：
- **生产库（`ERNAV_DEV_STRICT=0`）断连与死循环传送系统性根治**：
  - **24 扇已豁免地窖石门（`AEG004_970`）无条件通道桥（`eb81911e` 及全部 6 处同源地窖）**：新增 `waived-cellar-doors.json` 并在 `ernav_router.py` 注入无条件双向通道桥、同时在重烘器中豁免 `AEG004_970`，一并根治难耐癫火（`1047557900`）、托莉娜剑（`1047407910`）、铁陨石刀（`1047387910`）、岩石球（`1048397900`）、调香师护符（`altus.1036527010`）与拜师瑟濂（`east.sellen-study`）在实机生产库下的断连/回传死循环；
  - **审核曲面挂载缺陷与 `R223` 误杀回退修复（`8d6e3f61`）**：修复 `cur_links` 端点被下方岩石多边形抢吸导致脱离 `source-reviewed-surfaces` 审核曲面的问题，并将 `ernav-block-3` 审核曲面清理收窄为仅剔除真正埋在实心墙内的格子，恢复化圣雪原石柱（`1050557800`）全段直连；
  - **补齐生产库缺失瓦片 + 索尔城 / 监视者要塞 / Top-5 箱庭重烘**：补齐 `t51_52`（山妖咆哮 `88f35673`）、`t41_34`、`t51_37`、`t52_40` 进 `navblocks-prod`；重烘索尔城（`t51_57`/`t51_58`，建筑实墙穿模 `34 -> 0`）、监视者要塞（`t52_55`，`aa11d18d`/`0c2c0be8` 建筑实墙穿模清零）、`t50_56`（`3b673aea`）及 Top-5 箱庭（`m41_02`、`m41_01`、`m13_00` 黑剑折返 `376.97m -> 218.76m`、`m43_01`、`m25_00`；`97/97` 只读审计未导出碰撞体由 `22/97` 座 `2,940` 实例降至 `17/97` 座 `698` 实例）。诚实披露：仍有 `17/97` 座正式箱庭（`698` 实例）及 `4` 条 `true_solid_asset_blocker` 待后续治理；
  - **防倒车传送守卫、巨人山顶岩阶直连（`8bc30fe4`）、洛德大升降机上层大厅中英双语引导（`9bc61ed3`）与巡逻马车飞天末段修复（`f697e4d6`）**。
- **动态目标路线防跳切 & 便携反馈撤回/恢复（`01268c71`、`cbfd6c56`）**：
  - `OfflineNavigator.cs` 统一世界坐标防抖（`<5m` + 跨 256m 瓦片缝稳定）+ `RouteStability.cs` 走廊锁定滞回，消除追踪移动敌人时路线反复跳切；
  - 便携版反馈历史新增 **「撤回 / 取消撤回」** 按钮（安全移至 `user-feedback\withdrawn\`）。
- **共闭环 21 张实机便携反馈单**（`R224r2` 6 单 + `R225r3` 15 单，含 4 张巨人山顶顺路收集顺序优化）。
- **已通过 10/10 全部历史基线（`v0.2.0-alpha`–`v0.2.9-alpha` → `v0.2.10-alpha`）真升级演练**：`4,390/4,390` 文件逐字节一致、`0` 隐私泄露、便携 `GuideTestHud.dll` 可复现字节一致。

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.10-alpha`):**
  - `WitcherGuide-Update-v0.2.10-alpha.zip` (`448,156,234` bytes): `445e1b5968ae1a1d23ed1cb186540cafc4e45db7b7264c3fa40e05f3a061d75d`
  - `WitcherGuide-v0.2.10-alpha.7z` (`2,759,230,010` bytes): `3f8e8dfab6723e1df740b243a184033ea3ac8d4ef067101d60ee5ed3f2903743`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - Base full archive `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
