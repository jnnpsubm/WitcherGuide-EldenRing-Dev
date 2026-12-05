# Security, Privacy & Binary-to-Source Mapping (`v0.2.0-alpha`)

- **Archive:** `WitcherGuide-v0.2.0-alpha.7z` (split on GitHub Releases as `.7z.001` + `.7z.002` to stay under GitHub 2 GiB/asset limit)
- **Combined Size:** `2,756,722,974` bytes (`2.5674 GiB`)
- **Combined SHA256:** `eb3890a4ffa611bd97a9b3affed764c1751bf591e5ba6d23bf3c0a60edd030e0`
- **Upstream Content Release:** `agy-round197r2-dev-spring-provenance-cairn-gate-20261205` (`ad836a609cf6813f71f2249a06922f635903ca676358f7782c1504f8bbb13dd5`)

## Security Guarantees

1. **100% Offline (Zero Network Activity):** No internet requests, auto-updaters, or telemetry.
2. **Read-Only Game Interaction:** `MemoryProbe.exe` uses read-only `ReadProcessMemory`; `elden_ground_guide.dll` renders DX12 3D world-space navigation trails/depth occlusion without altering saves, gameplay balance, or event flags.
3. **Official Offline Loader:** Uses unmodified `Mod Engine 3` (`me3-0.13.0`, MIT/Apache-2.0) with `start_online = false` (Easy Anti-Cheat disabled, offline single-player only).
4. **Zero Copyrighted Game Assets:** No original FromSoftware textures, meshes, or audio files are bundled.

## Custom Compiled Binaries -> Source Mapping

| Binary inside `WitcherGuide-v0.2.0-alpha.7z` | Source Location in This Repo | SHA256 |
|---|---|---|
| `WitcherGuide.exe` | `src/installer/WitcherGuide/` | `2ccb1f53c81b081613284868b6e16c9625743d7efb0b685dc0aceab3c1c5efb6` |
| `WitcherGuide-Settings.exe` | `src/installer/WitcherGuideSettings/` | `648fa4c9fafe61311adc131e161512331020e577c52f546b7fbbf4b641730e11` |
| `Uninstall-WitcherGuide.exe` | `src/installer/UninstallWitcherGuide/` | `8f2abc652b78abf7e09192b0c6e79e89547b9b8785c9f373495ab876ecc75eed` |
| `app/ground-guide/elden_ground_guide.dll` | `src/elden-ground-guide/` | `cd332e0d1663981c052703769dd2111c869bd61e1216ac702863bb4fcdc0ea1d` |
| `app/hud-bin/GuideTestHud.exe` | `src/guide-hud/` | `b6acf6651625d4174e43db137dc8c4f25af53065b6a1f359a6b06820746c1663` |
| `app/hud-bin/GuideTestHud.dll` | `src/guide-hud/ (+ portable overlay)` | `74044a0ad2b9f87bea1a0ff6c270fe2e4ee0b9a08edefc605abc0617d02bff4f` |
| `app/memory-bin/MemoryProbe.exe` | `src/memory-probe/` | `b2618b16972c01e97b4bc3d70c3f5dc9591cc07b38e3c11ffbf7125891d5ab77` |
| `app/memory-bin/MemoryProbe.dll` | `src/memory-probe/` | `e611a7c25eb18a99f3e70241a6f3def5254477e951e7578e6e90ab9d3c4bb057` |
| `app/save-hotkeys/EldenSaveHotkeys.exe` | `src/save-hotkeys/` | `b5cb0b63f77361ca64bd21380c4ae7f13b1b9db8d75615d05510b6a909699206` |
| `app/save-hotkeys/EldenSaveHotkeys.dll` | `src/save-hotkeys/` | `91d554edd29cfa1114eaeaa4af677b70f5111f602f359ff61dc81dc360f8496a` |

## Unmodified Third-Party Open-Source Binaries

| Binary inside `WitcherGuide-v0.2.0-alpha.7z` | Upstream Source & License | SHA256 |
|---|---|---|
| `mods/me3-0.13.0/bin/me3.exe` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `203a726ab40ecac6ee9deaba1aa96f741d87e12def549cdeb48f99e5fe16d52d` |
| `mods/me3-0.13.0/bin/me3-launcher.exe` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `4195535ac8448d20e620bc911772a18fc75462e4c36668968164842d787d0011` |
| `mods/me3-0.13.0/bin/me3_mod_host.dll` | `garyttierney/me3 v0.13.0 (MIT/Apache-2.0)` | `e08af3dd9d7be2655e2f245fa2bfc316aa8c6af74a3f2dc7cb0598f96c769317` |

*(Plus standard unmodified Microsoft .NET Desktop Runtime under `app/dotnet/` and PSF Python 3.13 Embeddable + PyPI `numpy`/`scipy`/`zstandard` under `app/python313/`.)*
