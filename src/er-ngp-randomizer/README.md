# `er-ngp-randomizer`

Standalone Elden Ring NG+ deterministic upgrade & smart randomizer engine extracted from `ngp-me3-host` (`conversion.rs`).

## Dependencies
- `eldenring` (`ItemLotParam_enemy`, `SoloParamRepository`, `ITEMLOT_PARAM_ST`)
- `serde` / `serde_json`
- Zero internal dependencies on `ngp-me3-host`, `mlua`, D3D12/DXGI, or `windows`.

## External Data Inputs
- `data/collectibles-classified.json` — classified map item-lot catalog (`4,928` rows)
- `devloop/rules/conversion-rules.json` — hot-reloadable v4 upgrade & randomizer rules

## Safety Invariant
- Never modifies `getItemFlagId`; `apply_to_repo_report()` verifies `actual_flag == expected_flag` before mutating any slot and tracks originals for `restore_all_count()`.
- Standalone usage without `ng-plus-collection` passes `vault_banked: None` and an empty `merge_pickups` map.
