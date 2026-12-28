# GraceTrail (formerly WitcherGuide) for ELDEN RING — Split Public Test Build (`v0.3.0-alpha`)

> [!IMPORTANT]
> **New Split Release Format (`v0.3.0-alpha`) — Legacy Upgrades Discontinued**
>
> Starting with **`v0.3.0-alpha`**, GraceTrail switches to a **minimal, zero-script, zero-auto-download split release** (`Core.zip` + pure-data `Data.7z` volumes) launched directly via **Mod Engine 3 (`me3`)**.
> **Previous versions (`v0.2.x` and earlier) are no longer supported for in-place upgrades** — please perform a clean install using the split archives in the [`v0.3.0-alpha` Release](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.3.0-alpha).
>
> **全新分离版发布（`v0.3.0-alpha`）—— 不再支持旧版本覆盖升级**
>
> 自 **`v0.3.0-alpha`** 起，GraceTrail（赐福引路，原名 WitcherGuide / 女巫的指引）改为**零脚本、零自动下载、直接通过 Mod Engine 3（`me3`）启动的分离版**（`Core.zip` + 纯数据 `Data.7z` 分卷）。
> **此前所有旧版本（`v0.2.x` 及更早）不再支持原地升级**，请直接前往 [`v0.3.0-alpha` Release](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.3.0-alpha) 全新下载解压安装。

**Author / 作者:** Floundering Musician (`jnnpsubm`)  
**Supported Game / 适用版本:** Steam **ELDEN RING `2.7.2.0`** (compatible `2.7.1.0`) — **Strictly Offline Single-Player Only / 仅限离线单机 (`start_online = false`, EAC disabled)**  
**Showcase Video / 演示视频:** https://www.youtube.com/watch?v=u2s9sCck4_A  
**VirusTotal (`GraceTrail-0.3.0-alpha-Core.zip`):** https://www.virustotal.com/gui/file/0c5e7d1292860c1f47343d1b9544a0eec6c6d11a922de89dbdd67b69a1d50024 (**`0 / 67`** — *"No security vendors flagged this file as malicious"*)

---

## English

### Overview & Alpha Status
- Full **100% completionist guide (`5,630` steps)** with glowing DX12 3D ground paths and an auto-skipping checklist HUD.
- Optional offline **NG+ loot randomizer & scaling** (`ngp_randomizer`) turns filler pickups into randomized rewards that scale with NG+ cycle.
- **Alpha public test build**: 100% completion is achievable, though route ordering is continuously refined — route-optimization feedback is very welcome via **[GitHub Issues](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/issues/new)**. Story-only mode and heavy manual skipping are less tested.

### Security & Offline Declaration
- **Zero scripts**: `0` `.cmd`, `0` `.ps1`, `0` `.bat` files inside `GraceTrail-0.3.0-alpha-Core.zip`.
- **Zero auto-download / zero bundled runtimes / zero telemetry**: never invokes `winget`, `pip`, GitHub API, or external servers. All pathfinding and telemetry stay local (in-process named pipe between `elden_ground_guide.dll` and `GuideTestHud.exe`).
- **Only 3 compiled binaries** (`0` `.pdb`, `0` nested archives):
  - `app/ground-guide/elden_ground_guide.dll`
  - `app/hud-bin/GuideTestHud.exe`
  - `app/hud-bin/GuideTestHud.dll`
- **No copyrighted game assets** are included (`Data.7z` contains pure offline baked navigation data).

### Prerequisites (Install Manually from Official Sources)
1. **7-Zip** (to extract `Data.7z.001` / `.002`): https://www.7-zip.org/download.html
2. **Mod Engine 3 (`me3`)**: https://github.com/garyttierney/me3/releases
3. **.NET 10 Desktop Runtime (x64)**: https://dotnet.microsoft.com/en-us/download/dotnet/10.0
4. **Python 3.11–3.13 (x64)**: https://www.python.org/downloads/windows/  
   Then install the 3 required Python packages once in terminal:
   ```text
   pip install numpy scipy zstandard
   ```
   (Or run `pip install -r app/navigation/requirements.txt` inside the extracted folder.)

### Installation (Clean Split Install — Manual Download Recommended)
1. Download all 3 files from the [`v0.3.0-alpha` Release](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.3.0-alpha) into the same folder:
   - `GraceTrail-0.3.0-alpha-Core.zip` (`54.95 MiB`)
   - `GraceTrail-2.0-Data.7z.001` (`1.46 GiB`)
   - `GraceTrail-2.0-Data.7z.002` (`1.24 GiB`)
   *(If you already have `GraceTrail-2.0-Data.7z` from Nexus Mods, you do not need to re-download `.001`/`.002` — it is identical.)*
2. Use **7-Zip** to extract **`GraceTrail-2.0-Data.7z.001`** (7-Zip automatically merges `.002`) into a folder, then extract **`GraceTrail-0.3.0-alpha-Core.zip`** into the **same root folder** so `app/` merges (`app/data/navmesh`, `app/ernav/data`, `app/data/guides`, `app/navigation`, `app/hud-bin`, `app/ground-guide`, and `gracetrail.me3` at the same level).
3. **Manager compatibility**: **Manual download** is recommended. Directly compatible with **ME3 Manager** (import `gracetrail.me3` after merging both archives). **Vortex / MO2** can download files, but default extensions do **not** automatically merge split archives, configure `.me3`, or install `.NET 10` / Python dependencies — use an ME3 extension or merge manually.

### Migrating from `v0.2.x` (Existing Users)
1. **Extract into a brand-new folder** — do **not** overwrite your old `WitcherGuide/` folder (avoids leftover `.cmd`/`.ps1` scripts, `app/dotnet/`, `app/python313/`, `MemoryProbe.exe`, and `EldenSaveHotkeys/`).
2. **Install the 4 prerequisites above** manually (`7-Zip`, `me3`, `.NET 10 Desktop Runtime`, `Python 3.11–3.13` + `pip install numpy scipy zstandard`).
3. **Your in-game progress is safe:** GraceTrail reads live game event flags directly, so completed items auto-sync on first launch.
4. **Optional files to copy from old `WitcherGuide\app\` → new `app\`:**
   - Branch choices, manual skips & confirmation state: `fixed-guide-progress.json`, `fixed-guide-progress.json.slots.json`
   - Checklist state: `todo-progress*.json`
   - HUD & trail preferences: `hud-display-settings.json`, `ui-language.json`, `world-markers-settings.json`, `map-route-overlay.json`, `hud-visibility.json`
   - Keep `user-feedback\` (root) and `app\auto-snapshots\` in your old folder as a backup until you confirm the new install works (`EldenSaveHotkeys` F11 helper is no longer bundled in `v0.3.0-alpha`).

### Launch
- **Recommended (official `me3` installer)**: simply **double-click `gracetrail.me3`**.
- **Portable `me3` fallback (CLI)**: `me3 launch --profile gracetrail.me3`
- **Co-existing with other mods**: copy the `[[natives]]` entry from `gracetrail.me3` into your existing `.me3` profile (adjusting `path`).
- When the game loads, `elden_ground_guide.dll` automatically launches sibling `app/hud-bin/GuideTestHud.exe` (or run `app/hud-bin/GuideTestHud.exe` manually).

### What's New (`v0.2.35-alpha` → `v0.3.0-alpha`, Cumulative Since `v0.2.34-alpha`)
- **Brand, Architecture & Split Release:** Rebranded to **GraceTrail**; in-process Rust named-pipe telemetry (`memory_telemetry.rs`, replacing standalone `MemoryProbe.exe`); optional offline **NG+ loot randomizer & scaling** (`er-ngp-randomizer` + required `ngp-randomizer/*.json`); **zero-script, zero-auto-download split package** (VT **`0/67`**) with conditional `DOTNET_ROOT` guard.
- **`69` Cumulative Ticket Fixes (`v0.2.35` → `v0.3.0`):**
  - **`v0.3.0-alpha` (9 tickets, pending live acceptance):** `5c2dd069`, `da54f154`, `ad0ba09d`, `be07860a` (`-54.4%`), `bb5e2ebc`, `011cb7e2` (Furnace Golem `2246420300` live tracking), `255ed08e`, `10c2a234`, `91ee2da5` (`m21_00` `21007380` crate-hop exclusion).
  - **`v0.2.38-alpha` (2 tickets + extras):** `fe281ba0` (Shadow Keep brick-seam guard), `adac32de` (sluice-gate `42021603`), `igon-bayle` summon sign, `Ctrl+J / Ctrl+K` HUD hover/reorder shortcuts.
  - **`v0.2.37-alpha` (Snowfield/Haligtree + 7 tickets + playback):** D2/D5 & `m30_17` locks, `ad3-tower`, Castle Sol Death Rite Bird, `65200` move, Haligtree `af9-crystal-loft` rollback, Farum Azula `01715124`/`20119c7c`/`939e93ce` (`-36%`), Ashen Capital `b666c23c`/`d4053fdc`, DLC `74200` (`cae05ee9`), `nearby-entities.json`, `Ctrl+X` playback, `simulateNg`, secondary-monitor exit fix, `honesty-and-deploy-guards`.
  - **`v0.2.36-alpha` (32 tickets + 1 deferred):** Mountaintops 13+32 reorder, Borealis marker, forge grace `76510`, Snowfield reorder keeping Night's Cavalry, 3 verbatim `m32_11` `field_walk` links, 4 marker coords, Mohgwyn 5 tickets (`215729-877d323c` deferred), Haligtree `af3-plaza`, Dung Eater delayed until after Malenia, checkbox-only skip + cascade warning + auto-prune (`58f1201c`).
  - **`v0.2.35-alpha` (19 tickets):** Leyndell East Gate 8-step move (`c5b391ea`), `11007170` blocker, `11007660` balcony shortcut (`-45.7%`), stale-route clear on `navmesh_disconnected` (`d08631d2`), Hermit Merchant NG+ filter (`db66e6f7`), grace `76300` handoff, `76521` reorder, multi-segment lookahead map overlay.
- Full item-by-item changelog: **[CHANGELOG.md](CHANGELOG.md)** and the **[`v0.3.0-alpha` Release](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.3.0-alpha)**.

---

## 简体中文

### 简介与 Alpha 测试说明
- 提供完整 **100% 收集攻略（`5,630` 步）**、DX12 3D 地面发光引导线与自动跳过清单 HUD。
- 内置可选离线 **多周目战利品随机化与随周目成长**（`ngp_randomizer`），将低价值拾取转为随周目成长的随机奖励。
- **Alpha 公开测试版**：100% 收集已可达成，但路线顺序仍在持续优化，欢迎在 **[GitHub Issues](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/issues/new)** 提交反馈；纯剧情模式与大量跳过暂未充分测试。

### 安全与离线声明
- **零脚本**：`GraceTrail-0.3.0-alpha-Core.zip` 内含 `0` 个 `.cmd`、`0` 个 `.ps1`、`0` 个 `.bat`。
- **零自动下载 / 零捆绑运行时 / 零联网遥测**：不会调用 `winget`、`pip`、GitHub API 或任何外部服务器，导航计算与遥测均在本机命名管道完成。
- **仅 3 个编译二进制文件**（无 `.pdb`、无嵌套压缩包）：`elden_ground_guide.dll`、`GuideTestHud.exe`、`GuideTestHud.dll`。
- **不含任何游戏原始版权资源**（`Data.7z` 为纯离线烘焙导航数据）。

### 前置依赖（请自行从官方下载安装）
1. **7-Zip**（用于解压 `Data.7z.001` / `.002`）：https://www.7-zip.org/download.html
2. **Mod Engine 3（`me3`）**：https://github.com/garyttierney/me3/releases
3. **.NET 10 Desktop Runtime (x64)**：https://dotnet.microsoft.com/en-us/download/dotnet/10.0
4. **Python 3.11–3.13 (x64)**：https://www.python.org/downloads/windows/  
   安装完 Python 后在终端执行一次：
   ```text
   pip install numpy scipy zstandard
   ```
   （或在解压后的根目录执行 `pip install -r app/navigation/requirements.txt`。）

### 安装方式（全新分离版 · 不再支持旧版升级）
1. 前往 [`v0.3.0-alpha` Release](https://github.com/jnnpsubm/WitcherGuide-EldenRing-Dev/releases/tag/v0.3.0-alpha) 下载以下 3 个文件到同一目录：
   - `GraceTrail-0.3.0-alpha-Core.zip`（`54.95 MiB`）
   - `GraceTrail-2.0-Data.7z.001`（`1.46 GiB`）
   - `GraceTrail-2.0-Data.7z.002`（`1.24 GiB`）
   *（若已有 Nexus 上的 `GraceTrail-2.0-Data.7z`，内容完全一致，无需重复下载 `.001`/`.002`。）*
2. 用 **7-Zip** 解压 **`GraceTrail-2.0-Data.7z.001`**（会自动合并读取 `.002`），再将 **`GraceTrail-0.3.0-alpha-Core.zip`** 解压到**同一个根目录**让 `app/` 合并（`app/data/navmesh`、`app/ernav/data`、`app/data/guides`、`app/navigation`、`app/hud-bin`、`app/ground-guide` 与 `gracetrail.me3` 在同一层）。
3. **管理器说明**：推荐 **Manual download（手动下载）**。直接兼容 **ME3 Manager**（合并后导入 `gracetrail.me3`）。**Vortex / MO2** 仅支持下载，默认扩展不会自动合并分包、配置 `.me3` 或安装 `.NET 10` / Python 依赖，需配合 ME3 扩展或手动合并。

### 老用户迁移说明（`v0.2.x` → `v0.3.0-alpha`）
1. **解压到全新目录，不要直接覆盖旧目录**：避免残留旧版 `.cmd`/`.ps1`、`app/dotnet/`、`app/python313/`、`MemoryProbe.exe`、`EldenSaveHotkeys/`。
2. **先手动装好上述 4 个官方前置**：`7-Zip`、`me3`、`.NET 10 Desktop Runtime`、`Python 3.11–3.13`（并执行 `pip install numpy scipy zstandard`）。
3. **游戏收集进度不会丢**：向导直接读取游戏事件旗标，启动新版自动识别已完成项。
4. **可选从旧 `WitcherGuide\app\` 复制到新 `app\` 的个人文件**：
   - 分支选择 / 手动跳过 / 确认状态：`fixed-guide-progress.json`、`fixed-guide-progress.json.slots.json`
   - 清单状态：`todo-progress*.json`
   - 界面与线条偏好：`hud-display-settings.json`、`ui-language.json`、`world-markers-settings.json`、`map-route-overlay.json`、`hud-visibility.json`
   - 根目录 `user-feedback\` 与 `app\auto-snapshots\` 建议先随旧目录保留作备份，确认新版稳定后再删（`v0.3.0-alpha` 分离版不再内置 F11 `EldenSaveHotkeys`）。

### 启动方式
- **推荐（官方 `me3` 安装版）**：直接**双击 `gracetrail.me3`** 启动。
- **便携版 `me3` 兜底（命令行）**：`me3 launch --profile gracetrail.me3`
- **与其他 Mod 共存**：把 `gracetrail.me3` 中的 `[[natives]]` 配置合并进你自己的 `.me3` 文件（按实际路径调整 `path`）。
- 游戏加载 `elden_ground_guide.dll` 后会自动拉起同级 `app/hud-bin/GuideTestHud.exe`（也可手动启动）。

---

## Checksums / 文件校验 (`v0.3.0-alpha`)

| File | Size | SHA-256 |
| --- | --- | --- |
| `GraceTrail-0.3.0-alpha-Core.zip` | `57,617,963` B | `0c5e7d1292860c1f47343d1b9544a0eec6c6d11a922de89dbdd67b69a1d50024` |
| `GraceTrail-2.0-Data.7z.001` | `1,572,864,000` B | `87adb4b849caaec6f391bc0916e906930ba1c27e3b3008e9004a675df9c8799f` |
| `GraceTrail-2.0-Data.7z.002` | `1,329,551,997` B | `e21bce7265e828873478455a26a9093a819aa04d9b52d10534e86f4a94b8dd4d` |
| Combined `GraceTrail-2.0-Data.7z` | `2,902,415,997` B | `fc8108255e37f76bd2129ee2385bdaa057ab4bcbefa5d90eeb698b283de06a0b` |

- Build instructions / 源码构建说明：**[BUILD.md](BUILD.md)**
- Security, privacy & binary-to-source mapping / 安全隐私与哈希映射：**[SECURITY-AND-PRIVACY.md](SECURITY-AND-PRIVACY.md)**
- **AI Usage Disclosure / AI 使用声明:** Built with AI coding assistance (Google Gemini, Anthropic Claude, OpenAI Codex) under human direction, design, playtesting, and curation by **Floundering Musician (`jnnpsubm`)**. No AI voice cloning and no copyrighted FromSoftware game assets are included.
