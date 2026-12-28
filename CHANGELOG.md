# Changelog / 更新日志 (`GraceTrail v0.2.35-alpha` – `v0.3.0-alpha`)

This changelog covers all cumulative changes since the previous GitHub release (`v0.2.34-alpha`, `2026-12-23`).

---

## `v0.3.0-alpha` (`2026-12-28` — Split Offline Release, Legacy Upgrades Discontinued)
- **Format & Brand:** Rebranded from WitcherGuide to **GraceTrail（赐福引路）**. Switched to a zero-script, zero-auto-download split release (`GraceTrail-0.3.0-alpha-Core.zip` + `GraceTrail-2.0-Data.7z.001`/`.002`) launched directly via Mod Engine 3 (`me3`). Previous versions (`v0.2.x` and earlier) are no longer supported for in-place upgrades.
- **In-Process Rust Telemetry (`memory_telemetry.rs`):** Streams read-only game state over local named pipe `\\.\pipe\EldenGuideTelemetry-v1`, removing standalone `MemoryProbe.exe` from the split release.
- **Offline NG+ Loot Randomizer & Scaling (`er-ngp-randomizer`, `ngp_randomizer.rs`):** Converts filler pickups into randomized rewards scaling with NG+ cycle plus enemy drop upgrades; bundles required `app/ground-guide/ngp-randomizer/{collectibles-classified,conversion-rules}.json`.
- **Zero-Script Audit & Conditional `DOTNET_ROOT`:** `0` `.cmd`/`.ps1`/`.bat`/`.pdb`/nested archives/bundled runtimes; conditional `DOTNET_ROOT` guard in `hud_launcher.rs` & `launch_detached_hud.py`; VirusTotal `0/67`.
- **Protected Regression Gate:** `20261227T194918Z` (`17/17 ALL PASSED`, `ready=5,630` steps, `route-isolation` `blocked=0` / `stale=[]` / `newInvalidPairs=0`).
- **9 Feedback Tickets (`2026-12-26` + `2026-12-27`, in-game acceptance pending):**
  1. `20261226-131928-5c2dd069` (`m20_00`): moved `20007070` (Messmerfire Grease) before `20007080` (Black Pyrefly ×3); `20007100→20008564` `148.38m → 46.82m`.
  2. `20261226-132428-da54f154` (`m20_00`): swapped `20007470` (String ×4) ↔ `20007460` (Redflesh Mushroom ×5); `163.70m → 130.46m` (`-20.3%`).
  3. `20261226-133257-ad0ba09d` (`m20_00`): moved `20007280` (Fire Serpent Poison Arrows ×8) before `20007310` (Knot Resin ×5); `109.08m → 74.68m`.
  4. `20261226-134032-be07860a` (`m20_00`): disabled stale loopy link `claude.fw-20261102-144642-4f07e64e-20007690`; `180.57m → 82.29m` (`-54.4%`, `drop 1.59m → 0.35m`).
  5. `20261226-153710-bb5e2ebc` (`m61_49_39`): moved `2049397000` (Red Fulgurbloom ×3) before `68810` (Igon's Cookbook [1]); `453.40m → 136.94m`.
  6. `20261226-161115-011cb7e2` (`m61_46_42` / `m61_47_41`): added Furnace Golem `native.pickup.65470` (`entityId: 2246420300`, `npcId: 51706000`) to `live-tracked-targets.json` (`ready`, `202.19m`). Pending live memory acceptance.
  7. `20261226-174513-255ed08e` (`m61_49_46`): moved `2049467010` (Gravebird Anklet) before `2049440990`; `329.98m → 77.76m`.
  8. `20261226-191133-10c2a234` (`m61_48_46`): swapped hanging scarab `540904` (Ash of War: Rolling Sparks) before `2048467030`.
  9. `20261227-133852-91ee2da5` (`m21_00`): goal-scoped crate/railing hop exclusion strictly for `21007380` (`106.31m → 104.25m`, `maxDrop 0.96m → 0.21m`, removed `baked.132442`/`137669`; `baked.138967` tiny jump remains). Pending in-game acceptance.

## `v0.2.38-alpha` (`2026-12-27`, Gate `20261226T193016Z`, 16/16 + route-isolation)
- `20261226-213510-fe281ba0` (P1, `m21_01_00_00`, accepted locally): blocked `<48`-cell brick-seam jumps (`jump_up`/`jump_gap`, `dy > 0.35m`) on Shadow Keep Storehouse.
- `20261226-171128-adac32de` (P2, `m42_02_00_00`, accepted locally): exempted `door:42020601` while riding sluice gate `asset:42021603`, `platformRejoin.radius 0.25 → 0.5`.
- Added `igon-bayle` summon sign (`npc-summon-signs.json`, pending boss-fight check).
- Added HUD hover & reorder shortcuts (`Ctrl+J / Ctrl+K`).

## `v0.2.37-alpha` (`2026-12-26`, Gate `20261225T165044Z`, 17/17 ALL PASSED)
- Consecrated Snowfield & Mountaintops order locks: D2/D5 (`1049547300`/`1049547310` before `67090` in `76550`; `62052` & `1049567350` in `76551`; `m30_17` tail fixed), `1050557300`/`1050557310` → `snowfield.ad3-tower`, Sol Death Rite Bird `boss.1050570800` → `mountaintops.sweep.76522`, Crimsonwhorl Bubbletear `65200` → `mountaintops.sweep.76507[22]` (`22.9m` vs prior `502.4m` cliff jump).
- Haligtree rollback (`20261224-231218-e91fc212`, accepted locally): moved `haligtree.af9-crystal-loft` (`15007750`) back after `af8-below-rampart` and before `af10-inner-wall`.
- Farum Azula (`01715124`, `20119c7c` `+11.0m`, `939e93ce` 109-pt verbatim `field_walk` `-36%`), Ashen Capital (`b666c23c`, `d4053fdc` goal-scoped `field-blockers.json`), DLC `74200` (`cae05ee9` `nearestGrace` → `76811`, `770.7 → 318.5m`) — all accepted locally.
- HUD & Playback: `nearby-entities.json`, alt-tab multi-segment route overlay (`orderDebugMode`, up to 10 segments), `Ctrl+X` playback, `simulateNg`, secondary-monitor exit ping-pong fix (`PortableHudPosition.cs`), permanent 17th protected suite `honesty-and-deploy-guards`.
- `20261225-215720-0e3f8b42`: step-complete trigger for legacy optional `EldenSaveHotkeys` (not bundled in `v0.3.0-alpha` split release).

## `v0.2.36-alpha` (`2026-12-25`, Gate `20261224T235149Z`, 16/16 ALL PASSED)
- Mountaintops & Evergaols (16 tickets): 13 early steps ahead of Borealis / giant statue in `76504`; Borealis `1254560800` marker fixed; 32 steps reordered across `76506`/`76507`; `boss.1033420800` → `liurnia.sweep.76250`, `boss.1049390850` → `caelid.sweep.76410`.
- Forge grace `76510` moved to `snowfield.sweep.m30_20[0]` (`dd5c6ddf`, `23b09724`); `orderDebugToggle` moved into collapsed Settings (`fd6316a8`).
- Consecrated Snowfield reorder keeping Night's Cavalry (`9e8a8a4a → 012cd5c7`); `65130`/`65170` after `1050570850`; 3 verbatim `m32_11` `field_walk` links (`80.1m`, `39.8m`, `65.1m`); 4 Snowfield marker coords updated (`1049577700`, `1049577710`, `1050560500`, `1046570500`).
- Mohgwyn (5 tickets fixed; `215729-877d323c` `varre-invasion` live invaded-world NPC tracking deferred/open).
- Haligtree `af3-plaza` (2 tickets), Dung Eater delayed until after Malenia (`803ca684`), checkbox-only skip + cascade warning + non-`guardUnlocks` auto-prune (`58f1201c`), atomic `guide-progress-summary.json` exporter.

## `v0.2.35-alpha` (`2026-12-24`, Gate `20261224T032915Z`, 15/15 PASS)
- All 19 `2026-12-23` tickets: Altus/Outskirts reorders (`6805c3b1`, `378b2b53`, `680dfe8e`, `b87d79d1`, `213ec5d7`, `e393462b`, `660b8c2a`), Hermit Merchant NG+ equipment filter (`db66e6f7`), grace `76300` handoff (`536712c2`), Leyndell East Gate 8-step move (`c5b391ea`), `11007170` under-stair blocker (`277295c0`), verbatim `11007660` balcony shortcut (`9f301766`, `-45.7%`), sewers lever swap (`77d4479a`), stale-route clear on genuine `navmesh_disconnected` (`d08631d2`), Mountaintops `30187010` (`a2c1a66d`), `76521` reorder (`ea720b20`, `4da87f75`, `8e203657`, `a9e0a467`).
- Multi-segment lookahead map overlay (minimap & big map only; 3D ground wire stays single-segment).
