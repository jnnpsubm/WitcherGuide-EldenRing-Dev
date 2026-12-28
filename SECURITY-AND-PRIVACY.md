# Security, Privacy & Binary-to-Source Mapping (`GraceTrail v0.3.0-alpha`)

- **Core Package:** `GraceTrail-0.3.0-alpha-Core.zip` (`57,617,963` bytes / `54.95 MiB`, `670` files)
  - **SHA-256:** `0c5e7d1292860c1f47343d1b9544a0eec6c6d11a922de89dbdd67b69a1d50024`
  - **VirusTotal:** https://www.virustotal.com/gui/file/0c5e7d1292860c1f47343d1b9544a0eec6c6d11a922de89dbdd67b69a1d50024 (**`0 / 67`** — *"No security vendors flagged this file as malicious"*)
- **Pure Data Package (`GraceTrail-2.0-Data.7z`):** `2,902,415,997` bytes (`2.70 GiB`, zero executables/scripts, `forbiddenFiles: []`)
  - **Combined SHA-256:** `fc8108255e37f76bd2129ee2385bdaa057ab4bcbefa5d90eeb698b283de06a0b`
  - **GitHub Split Volumes:**
    - `GraceTrail-2.0-Data.7z.001` (`1,572,864,000` B): `87adb4b849caaec6f391bc0916e906930ba1c27e3b3008e9004a675df9c8799f`
    - `GraceTrail-2.0-Data.7z.002` (`1,329,551,997` B): `e21bce7265e828873478455a26a9093a819aa04d9b52d10534e86f4a94b8dd4d`
  - **Nexus Mods Status:** `GraceTrail 2.0 Data` (`file_id=54826`) passed Nexus automated scanning with zero quarantine.
- **Note on Legacy Versions:** `v0.2.x` and earlier packages are **discontinued for in-place upgrades**; `v0.3.0-alpha` is distributed strictly as a clean split release.

## Security & Transparency Guarantees

1. **Zero Scripts:** `GraceTrail-0.3.0-alpha-Core.zip` contains **`0` `.cmd`**, **`0` `.ps1`**, **`0` `.bat`**, **`0` `.vbs`**, **`0` `.msi`**, **`0` `.pdb`**, **`0` nested archives**, and **`0` bundled runtimes**.
2. **Zero Auto-Download & Zero Telemetry:** No `winget`, `pip`, GitHub API, HTTP requests, or analytics anywhere in GraceTrail. Users install `7-Zip`, `me3`, `.NET 10 Desktop Runtime`, and `Python 3.11–3.13` (`numpy`, `scipy`, `zstandard`) manually from official links.
3. **Offline Single-Player Only:** `gracetrail.me3` sets `start_online = false` (Easy Anti-Cheat disabled).
4. **Local-Only IPC & Telemetry:** `elden_ground_guide.dll` reads live game state in-process and streams read-only snapshots to `GuideTestHud.exe` over local named pipe `\\.\pipe\EldenGuideTelemetry-v1` (`src/elden-ground-guide/src/memory_telemetry.rs`). Optional `ngp_randomizer` (`src/er-ngp-randomizer/`) only modifies offline single-player `ItemLotParam` tables in memory when enabled.
5. **Conditional `DOTNET_ROOT` Handling:** `src/elden-ground-guide/src/hud_launcher.rs` and `tools/launch_detached_hud.py` set `DOTNET_ROOT` / `DOTNET_ROOT_X64` / `DOTNET_MULTILEVEL_LOOKUP=0` only when a bundled `app/dotnet/dotnet.exe` exists, allowing clean zero-runtime launches with system `.NET 10`.
6. **Zero Copyrighted Game Assets / Zero Privacy Leaks:** Automated static audit (`MINIMAL_CORE_AUDIT_OK`) verified `extViolations: []`, `riskHits: []`, `privacyHits: []` (developer local paths redacted to `<USER_DIR>` in 4 provenance JSONs with hashes updated inside `content-release.json`).

## Binary-to-Source Mapping (`GraceTrail-0.3.0-alpha-Core.zip`)

| File in `GraceTrail-0.3.0-alpha-Core.zip` | Source in This Repo | SHA-256 |
| --- | --- | --- |
| `app/ground-guide/elden_ground_guide.dll` | `src/elden-ground-guide/` + `src/er-ngp-randomizer/` | `328C0B890AF1849B10490CD8FC9F446EA8EF9C964CF711550016D5B71FE6ACAF` |
| `app/hud-bin/GuideTestHud.dll` | `src/guide-hud/` (+ `src/guide-hud/portable/`) | `AE8AD82C92E4182BEA18E64116EE8BCE294ED1FF3568429FB14DC2C3B8F8E3CB` |
| `app/hud-bin/GuideTestHud.exe` | `src/guide-hud/` (.NET 10 apphost) | `06C49A3E549909B3D11D678C6CEC3449FD5F33D9C29927B84B5F53C5E24B451B` |
| `app/hud-bin/launch_detached_hud.py` | `tools/launch_detached_hud.py` | *(plaintext Python)* |
| `app/navigation/*.py` | `src/navigation/` | *(plaintext Python)* |
| `app/ernav/tools/*.py` | `src/ernav-tools/` | *(plaintext Python)* |
| `gracetrail.me3` | `profiles/gracetrail.me3` | *(plaintext TOML)* |

## Static Audit Summary (`GraceTrail-0.3.0-alpha-Core.audit.json`)
- `fileCount`: `670`
- `cmdCount`: `0`, `ps1Count`: `0`, `batCount`: `0`, `pdbCount`: `0`, `nestedArchives`: `0`, `bundledRuntimes`: `0`
- `dlls`: `2` (`elden_ground_guide.dll`, `GuideTestHud.dll`), `exes`: `1` (`GuideTestHud.exe`)
- `extViolations`: `[]`, `riskHits`: `[]`, `privacyHits`: `[]`
- File extension breakdown: `.zst` (430), `.json` (161), `.py` (67), `.txt` (5), `.dll` (2), `.md` (2), `.exe` (1), `.me3` (1), `LICENSE` (1)
