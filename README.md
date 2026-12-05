# WitcherGuide for ELDEN RING / 女巫的指引 — Dev & Early Testing (`v0.2.2-alpha`)

**Author / 作者:** Floundering Musician (鱼店音乐人)  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**Supported Version / 适用版本:** Steam ELDEN RING (`2.7.2.0` / `2.7.1.0`) — **Offline Only / 仅限离线单机 (EAC Off)**

---

## 简体中文 · 下载与与其他 Mod 共存启动指南（从最容易开始）

> GitHub Releases 限制单文件不超过 2 GiB，请前往 [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) 将 **`WitcherGuide-v0.2.2-alpha.7z.001`**（`1.46 GiB`）和 **`WitcherGuide-v0.2.2-alpha.7z.002`**（`1.10 GiB`）下载到**同一个文件夹**，用 **7-Zip** 右键 `.001` → **提取到当前位置**，得到完整的 `WitcherGuide/` 目录（约 `2.98 GiB`）。

### 启动方式（由简到繁，任选其一）

1. **方式 1 · 最简单（无其他 Mod，一键开玩）**
   - 直接双击 **`WitcherGuide\WitcherGuide.exe`**。
   - 自动通过内置 Mod Engine 3（`me3-0.13.0`）关闭 EAC 离线启动游戏，同时拉起双语 HUD 与 3D 地面导航线。
   - *(注意：请先彻底关闭已运行的《艾尔登法环》再点启动器，不要先从 Steam 开了游戏再点，否则游戏内不会加载 3D 绘制组件。)*

2. **方式 2 · 最推荐与其他 ME3 Mod 共存（只需在自己的 `.me3` 加 2 行，HUD 自动弹出！）**
   - `v0.2.2-alpha` 内置了 **ME3 原生自动拉起 HUD** 能力：你**完全不需要再手动点 `WitcherGuide.exe`**。
   - 打开你平时用来加载其他 Mod 的 `.me3` 配置文件，在末尾加上两行（**按原路径引用，不要把 DLL 复制走**）：
     ```toml
     [[natives]]
     path = "D:\你的解压路径\WitcherGuide\app\ground-guide\elden_ground_guide.dll"
     ```
   - 照常用你自己的 ME3 启动游戏，`elden_ground_guide.dll` 会在游戏加载完成后**自动拉起同目录的 `GuideTestHud.exe` 与 3D 地面导航线**，和你原有的画质/ReShade/外观/QoL Mod 无缝共存！
   - *(如需关闭 DLL 自动拉起 HUD，可在 `WitcherGuide\user-config.json` 中加入 `"auto_launch_hud_from_dll": false`。)*

3. **方式 3 · 直接使用自带 `.me3` / Mod 管理器（ME3 Manager / Vortex / Mod Organizer 2）**
   - 压缩包根目录自带标准相对路径配置 **`WitcherGuide\witcherguide-mod.me3`**（零绝对路径）：
     - 命令行 / ME3 Manager 可直接运行：`me3 launch --profile WitcherGuide\witcherguide-mod.me3`；
     - **Vortex / MO2** 可直接安装或部署 `WitcherGuide/` 目录（`elden_ground_guide.dll` 已原生适配 Vortex 硬链接/跨盘符号链接与 MO2 USVFS 虚拟目录，且不把 `.NET`/`Python` 系统 DLL 散落到根目录）。

4. **方式 4 · 与 Mod Engine 2（ME2）其他 Mod 共存**
   - 在你的 ME2 `config_eldenring.toml` 的 `external_dlls` 数组里加上原路径（不要复制 DLL）：
     ```toml
     external_dlls = [
         "D:\你的解压路径\WitcherGuide\app\ground-guide\elden_ground_guide.dll"
     ]
     ```
   - 用你的 ME2 启动游戏即可自动拉起 HUD 与 3D 地面线。

> **共存边界提示**：画质/ReShade/HDR/解锁帧率/外观/QoL 类 Mod 通常可直接共存；若使用大幅改写地图地形、物品位置或事件旗标的大型魔改 Mod（如 Convergence / Reforged），组件不会崩溃但全收集坐标与网格将与原版不一致。

---

### `v0.2.2-alpha` 重点更新（相比 `v0.2.0-alpha`）
- **ME3 / Mod 管理器原生兼容（方案 C）**：`elden_ground_guide.dll` 支持外部 ME3/ME2 加载时自动拉起同目录 HUD（内置双启动防重入、Vortex 符号链接与 MO2 USVFS 兼容、0 静态 DX12 导入），附带顶层相对路径 `witcherguide-mod.me3`，并给启动器新增「游戏已提前运行」防 455 秒卡死提示。
- **完整中英双语反馈对话框 & 便携版界面清理**：修复英文 HUD 缺失英文反馈对话框的问题（分类、模板、截图预览、错误提示与历史搜索全面英文化），移除便携版历史页中的开发专用按钮，且剔除内部开发单号保持零隐私泄漏。
- **活体泪滴粪金龟附近提示修复**：修复 `NearbyCollectibles` 将活体永久奖励圣甲虫误归为 `enemy_drop` 导致附近不提示的问题（覆盖 86 只固定圣甲虫）。
- **16 项最新实机反馈修复（离线验证，尚未真机复走）**：
  - **史东薇尔城（8 项）**：外墙深坑与兵器库升降机实时状态检测（踏空指机关、到位直指踩点）、葛托克单向电梯捷径、城墙塔安全下落、教堂/庭院上层收集顺序调整、罗德莉卡与修古 6 阶段对话导航精准拆分；
  - **宁姆格福 & 啜泣半岛（8 项）**：雷击圣甲虫收集顺序修正、晨星锤圣甲虫提前、城墙前方高落差收紧、风暴关卡与巡礼教堂穿模治本（重烘 `t43_34`）、歌唱蝙蝠路线消环、≤1000m 跨世界洞口支持直导（赐福传送可选，同时防传送门/残线劫持）、监牢石剑钥匙石像前置指向。

---

## English · Download & Coexisting With Other Mods (Easiest First)

> GitHub Releases limits single files to 2 GiB, so download **both** **`WitcherGuide-v0.2.2-alpha.7z.001`** (`1.46 GiB`) and **`WitcherGuide-v0.2.2-alpha.7z.002`** (`1.10 GiB`) from [Releases](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases) into the **same folder**, right-click `.001` with **7-Zip** → **Extract Here** (`WitcherGuide/`, ~`2.98 GiB` unpacked).

### Launch Options (From Easiest to Advanced)

1. **Method 1 · Easiest Standalone Launch (No Other Mods)**
   - Double-click **`WitcherGuide\WitcherGuide.exe`**.
   - Automatically disables EAC and launches Steam ELDEN RING offline via bundled Mod Engine 3 (`me3-0.13.0`), starting both the bilingual HUD and DX12 3D ground trails.
   - *(Make sure `eldenring.exe` is completely closed before launching so ME3 can load the native DLL.)*

2. **Method 2 · Recommended for Coexisting With Other ME3 Mods (Just 2 Lines, Auto-HUD!)**
   - `v0.2.2-alpha` introduces **native ME3 auto-HUD launch** — you don't even need to click `WitcherGuide.exe`.
   - Append these 2 lines to your own `.me3` profile (**reference the original path; do NOT copy the DLL out of `WitcherGuide/`**):
     ```toml
     [[natives]]
     path = "D:\YourPath\WitcherGuide\app\ground-guide\elden_ground_guide.dll"
     ```
   - Launch ELDEN RING through your own ME3 profile as usual: `elden_ground_guide.dll` automatically launches sibling `GuideTestHud.exe` with the bundled `.NET` runtime and connects 3D ground trails alongside your other mods! *(Opt-out anytime via `"auto_launch_hud_from_dll": false` in `user-config.json`.)*

3. **Method 3 · Built-in `.me3` Profile / Mod Managers (ME3 Manager / Vortex / Mod Organizer 2)**
   - The root folder ships a portable relative-path profile **`WitcherGuide\witcherguide-mod.me3`** (`me3 launch --profile WitcherGuide\witcherguide-mod.me3`).
   - Compatible with **ME3 Manager**, **Vortex** (hardlink & cross-drive symlink), and **Mod Organizer 2** (USVFS), keeping a clean single top-level `WitcherGuide/` root with zero stray runtime DLLs.

4. **Method 4 · Coexisting With Mod Engine 2 (ME2)**
   - Add the original path `"D:\YourPath\WitcherGuide\app\ground-guide\elden_ground_guide.dll"` to `external_dlls` in `config_eldenring.toml`, then launch via ME2 — HUD & 3D trails start automatically.

### What's New in `v0.2.2-alpha` (vs `v0.2.0-alpha`)
- **ME3 / Mod Manager Native Support (Option C):** Auto-launch sibling HUD from `elden_ground_guide.dll` (duplicate-launch safe, Vortex symlink & MO2 USVFS aware, 0 static DX12 imports), relative-path `witcherguide-mod.me3`, and already-running-game launcher guard.
- **Complete English Feedback Dialog & Portable UI Cleanup:** Full English localization for Feedback Submit/History/Screenshot Preview/Search/Errors, clean portable History buttons, and sanitized `feedback-categories.json` (0 internal dev ticket IDs).
- **Live Teardrop Scarab Nearby Markers:** Fixed `NearbyCollectibles` so 86 fixed live `c4191` Teardrop Scarabs surface cleanly instead of being hidden as `enemy_drop`.
- **16 Real-Play Feedback Fixes (offline-verified, `fieldVerified = 0`):** Stormveil live lift plate-vs-lever detection & Gostoc shortcut, Rampart drop, Chapel/Upper Yard order, 6-phase Roderika/Hewg ESD targeting, Lightning Scarab / Morningstar Scarab ordering, Rampart/Stormgate/Church of Pilgrimage clipping fixes (`t43_34` rebake), loop erasure, ≤1000m cross-world walk-first routing with portal/partial-route guards, and Evergaol Stonesword Key imp statue targeting.

---

## Build, Security & AI Disclosure / 构建、安全与 AI 声明

- Build from source / 源码编译指南：**[BUILD.md](BUILD.md)**
- Binary-to-source SHA256 mapping & offline guarantee / 二进制校验与离线安全说明：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **SHA256 Checksums (`v0.2.2-alpha`):**
  - `WitcherGuide-v0.2.2-alpha.7z.001`: `f78b025e03aeedf60f13826de075d51f600991c5422d13ac38daadc8118adcf6`
  - `WitcherGuide-v0.2.2-alpha.7z.002`: `5b6cdae6c1e4ec238b73f20215ee3a4bd11bccbff1c9e92d8e2d848004f00d19`
  - Combined `WitcherGuide-v0.2.2-alpha.7z`: `3c7783ded51446bb80371fba57587fecd82d903172cc56320b65974681b7ed5b`
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (鱼店音乐人)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
