# 女巫的指引（WitcherGuide）— 《艾尔登法环》对外绿色便携版

> **作者 / Author**: **鱼店音乐人**（Floundering Musician）  
> **语言 / Language**: [English (README.md)](./README.md) | **简体中文**  
> **系统语言自适应**：中文 Windows 系统自动显示**简体中文**，其余系统语言自动显示**英文**。可通过环境变量 `WITCHERGUIDE_LANG=zh|en` 或 `user-config.json` 中的 `"language": "zh"|"en"|"auto"` 随时手动覆盖。

---

## ⚠️ 重要使用须知（必读）

1. **必须使用本向导创建的快捷方式启动（不开启反作弊系统）**：
   - **使用本向导时，必须通过本向导创建的快捷方式（桌面「女巫的指引」/ `WitcherGuide.exe`，或 `Launch-WitcherGuide.ps1`）启动游戏。**
   - **我们的启动方式不开启反作弊系统（EAC）**：内置的 Mod Engine 3（`me3`, `start_online = false`）以纯离线模式启动游戏，**仅限单机离线游玩，严禁用于任何形式的官方联机**（入侵、合作、斗技场等）。
   - 不会修改您的 Steam 游戏本体文件；退出后正常从 Steam 启动即可恢复原版游戏。
   - 若游戏或 EAC 正在后台运行，启动器会主动拒绝拉起，确保安全。
2. **适用游戏版本**：
   - **Steam 正版《艾尔登法环》 `2.7.2.0`**（`eldenring.exe` SHA256：`F9118FEA2CFD8FA3901E8060BFADB1552CB2471771DED8A5B662C4E298FFB328`）
   - 兼容 `2.7.1.0`（SHA256：`1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891`）
3. **绿色免安装**：
   - 解压到任意纯英文或中文路径即可运行，不写系统注册表、不污染系统目录；删除整个文件夹（或运行 `Uninstall-WitcherGuide.exe`）即可完全卸载。

---

## 安装包和旧版升级

使用安装向导时，请把同版完整的 `WitcherGuide-EldenRing-PureGuide-*.zip` 放在 `WitcherGuide-Setup.exe` 旁。分卷需先合并。安装器读取发布清单并校验各文件。已有安装中的自定义文件会保留；遇到与新包同名、内容已修改的文件时，可选一个新目录安装。清缓存只处理可识别的导航缓存；卸载按发布清单清理，默认保留个人配置和存档备份。

## 关于其他 Mod 的说明（本安装包不包含任何其他 Mod）

本安装程序与便携包已**彻底去除所有其他 Mod**，仅包含《女巫的指引》向导核心组件与必需的开源离线加载器（`me3-0.13.0`）。

以下列表**仅作说明**：作者本地测试与游玩时曾使用过这些 Mod：
| 本机测试模组 | 来源 | 本地配置 |
|---|---|---|
| EldenCompanion | WitcherGuide 原创 | 本机将状态浮窗与向导面板和 FPS 栏对齐。 |
| NGPlusCollection | WitcherGuide 原创 | 本机使用多周目奖励规则并支持热重载。 |
| Mimic Tactics | WitcherGuide 参数预设 | 本机在 Unnerfed 上叠加 basic / enhanced 两组战术配置。 |
| EldenRingAutoFPSUnlocker | luca2040/EldenRingAutoFPSUnlocker v0.1 | 使用上游二进制，仅将本地配置设为 120 FPS。 |
| Unnerfed (1.17.1) | Nexus Mods，Unnerfed 1.17.1 | 本机作为参数底包，另叠加仿身战术和多周目规则。 |
| InfiniteWeaponBuffs (60min) | Nexus Mods，InfiniteWeaponBuffs | 本机使用 60 分钟版本，历史清单记录 DLL 沿用上游。 |
| PersistentBuffs | Nexus Mods，PersistentBuffs | 历史清单记录沿用上游二进制。 |
| MapForGoblins | Nexus Mods，MapForGoblins | 历史清单记录沿用上游二进制。 |
| PostureBarMod | PostureBarMod 社区项目 | 历史清单记录沿用上游二进制。 |
| PauseTheGame | TechieW/EldenRingMods | 历史清单记录沿用上游二进制。 |

**免责与兼容性说明**：
- 作者本地可能对上述部分 Mod 做过修改，但相关表现或异常属于 **Mod 本身的问题，而不是与本向导的兼容问题**。
- 如果您自行安装其他 Mod 后遇到冲突问题，可以联系作者反馈，但**本向导不保证兼容其他 Mod**。

---

## 快速开始

配置文件清单（`manifest/features-and-mods.json`）仅包含 **向导核心功能（`guide_core`）**：
- HUD 攻略面板、地面粒子导引（`elden_ground_guide.dll`）、自动推进与补位、青色地图标记、离线全图寻路规划器、ERNav 二代体素寻路（已接管区域主路由，默认开启）、角色实走轨迹记录（默认关闭）、离线快捷存取档（`EldenSaveHotkeys`）与 Mod Engine 3（`me3` 离线加载器，核心必需，负责关闭 EAC 并仅加载地面导引 DLL）。

### 1. 配置向导核心功能
- **图形化配置**：运行桌面快捷方式 **「女巫的指引设置」**（`WitcherGuide-Settings.exe`）或 `Configure-WitcherGuide.ps1`，勾选需要的核心功能或收集跳过类别，点击保存写入 `user-config.json` 与 `runtime/witcherguide.me3`。
- **命令行一键恢复默认纯净配置**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\Configure-WitcherGuide.ps1 -PureGuide
  ```
  自动启用向导核心默认项，生成仅挂载 `app/ground-guide/elden_ground_guide.dll`（零其他 Mod DLL 与 `[[packages]]`）的 `runtime/witcherguide.me3`。

### 2. 通过本向导快捷方式离线启动与清理缓存
- **离线启动（必经入口）**：双击安装生成的桌面快捷方式 **「女巫的指引」**（`WitcherGuide.exe`），或运行 `Launch-WitcherGuide.ps1`（加 `-DryRun` 可仅预演启动计划）。我们的启动不开启反作弊系统（EAC）。
- **一键清理缓存**：在配置/启动窗口点击 **「一键清理缓存」** 或直接运行 `Clear-Cache.ps1`，仅清理可自动再生的导航/ERNav 分片缓存与日志，**绝不删除角色存档、攻略进度或个人设置**。

### 3. 语言切换（`zh` / `en`）
- **默认自适应**：中文系统（`zh-*`）显示中文，非中文系统显示英文。
- **环境变量覆盖**：`$env:WITCHERGUIDE_LANG = "en"` 或 `"zh"`。
- **配置文件覆盖**：在 `user-config.json` 设置 `"language": "en"` / `"zh"` / `"auto"`。

---

## 目录结构

| 路径 | 用途 |
|---|---|
| `manifest/features-and-mods.json` | 中英双语核心功能清单、启动说明与作者本地 Mod 参考说明 |
| `Configure-WitcherGuide.ps1` | 中英自适应 WPF 向导核心配置器与离线 `.me3` 生成器 |
| `Launch-WitcherGuide.ps1` | 离线启动器（Steam SHA256 校验与 EAC 互斥保护） |
| `GuideRuntime.ps1` | 统一语言检测与功能选择公共库 |
| `Clear-Cache.ps1` | 可再生缓存与日志清理脚本（保护存档与进度） |
| `README.md` | 英文主说明文档 |
| `app/data/i18n/en.json` | HUD 与全库攻略的官方译名英文语言包 |
| `tools/build_en_i18n.py` | 英文语言包 `en.json` 生成脚本 |
| `tools/extract_release.py` | 绿色便携发布版抽离与端到端自检脚本 |

## 外部用户反馈（`.wgfb.zip`）

- 在游戏内向导 HUD 点击「问题／建议」提交反馈后，程序会自动在安装目录 `<安装目录>\user-feedback\` 下生成脱敏单文件反馈包：`<时间戳>-<编号>.wgfb.zip`。
- **隐私保护**：反馈包仅包含您的文字描述、游戏/向导截图、脱敏后的路线诊断上下文与逐文件 SHA256 防篡改清单，**绝不包含 SteamID、游戏存档原件（`ER0000.sl2`）或本机用户名绝对路径**。
- 可直接在启动器 `WitcherGuide.exe` 或设置工具 `WitcherGuide-Settings.exe` 中点击「打开用户反馈目录 (`user-feedback`)」一键定位并将 `.wgfb.zip` 发给开发者。
- 覆盖安装、升级或卸载向导时，`<安装目录>\user-feedback\` 中尚未发送的反馈包会始终完整保留，不会被误删。
