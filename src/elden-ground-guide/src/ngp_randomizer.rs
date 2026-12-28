//! Static `er-ngp-randomizer` integration for `elden_ground_guide.dll`.
//!
//! Safety invariants:
//! - Only writes/restores `ItemLotParam_map` / `ItemLotParam_enemy` when
//!   `ConversionEngine::is_owned_by("guide-hud")` is `true`.
//! - Never modifies `getItemFlagId` (enforced inside `er-ngp-randomizer`).
//! - Never patches on NG0 (`ng_lvl == 0`); restores all tracked slots when owned.
//! - Runs only inside `ChrIns_PostPhysics` after `bootstrap_engine_hooks`.
//! - Throttled to ~400ms ticks and dirty-fingerprinted on
//!   `(ng_cycle, gear_fp, capped_fp, state_flags, ext_version)`.
//! - Exposes a generic, read/push C ABI (`wg_rand_v1_*`) so external mods (e.g.
//!   `ngp_me3_host.dll`) depend on Guide's interface instead of Guide depending on them.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use eldenring::cs::{
    EquipInventoryData, EquipParamGoods, EquipParamWeapon, GameDataMan, ItemCategory,
    ItemLotParam_map, SoloParamRepository, WorldChrMan,
};
use er_ngp_randomizer::{
    ConversionEngine, LotSlotVal, RandomizerPlayerState, is_ammo_weapon_id, is_spirit_ash_goods,
    normalize_item_id,
};
use fromsoftware_shared::FromStatic;
use serde::Deserialize;

pub const OWNER_ID: &str = "guide-hud";
pub const WG_RAND_ABI_VERSION: u32 = 1;
const MAX_EXT_ENTRIES: usize = 16_384;
const MAX_LOT_MULTS: usize = 4_096;
const TICK_INTERVAL: Duration = Duration::from_millis(400);
const LOAD_RETRY_INTERVAL: Duration = Duration::from_secs(2);

// ---------------------------------------------------------------------------
// Public C ABI (`wg_rand_v1_*`) exported directly by `elden_ground_guide.dll`
// ---------------------------------------------------------------------------

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct WgRandStatusV1 {
    pub abi_version: u32,
    pub active: u8,
    pub enabled: u8,
    pub is_owner: u8,
    pub engine_ready: u8,
    pub ng_cycle: u32,
    pub patched_lots: u32,
    pub enemy_slots: u32,
    pub _reserved: u32,
    pub active_generation: u64,
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct WgRandSlotV1 {
    pub item_id: i32,
    pub category: i32,
    pub quantity: u8,
    pub _pad: [u8; 3],
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct WgRandSlotEntryV1 {
    pub lot: u32,
    pub entry: u8,
    pub quantity: u8,
    pub _pad: [u8; 2],
    pub item_id: i32,
    pub category: i32,
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct WgRandCountEntryV1 {
    pub category: i32,
    pub item_id: i32,
    pub count: u32,
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct WgRandLotMultV1 {
    pub lot: u32,
    pub entry: u8,
    /// `1` = only scale when item is stackable (goods excluding spells/spirit ashes/keys, or ammo).
    pub stackable_only: u8,
    /// `1` = when `(lot, entry)` is not already in `desired_lots`, insert `(flag, item_id, category, base_qty * mult)`.
    pub insert_if_absent: u8,
    pub base_qty: u8,
    pub flag: u32,
    pub item_id: i32,
    pub category: i32,
    /// Quantity multiplier (clamped to `1..=99`; final quantity clamped to `1..=99`).
    pub mult: u32,
}

#[derive(Default)]
struct RandAbiState {
    status: WgRandStatusV1,
    active_slots: HashMap<(u32, u8), LotSlotVal>,
    ext_merges: BTreeMap<String, u32>,
    ext_vault_banked: BTreeMap<String, u32>,
    ext_lot_mults: Vec<WgRandLotMultV1>,
    ext_version: u64,
}

fn abi_state() -> &'static Mutex<RandAbiState> {
    static STATE: OnceLock<Mutex<RandAbiState>> = OnceLock::new();
    STATE.get_or_init(|| {
        Mutex::new(RandAbiState {
            status: WgRandStatusV1 {
                abi_version: WG_RAND_ABI_VERSION,
                ..Default::default()
            },
            ..Default::default()
        })
    })
}

fn normalize_count_entries(items: &[WgRandCountEntryV1]) -> BTreeMap<String, u32> {
    let mut out = BTreeMap::new();
    for it in items {
        if it.count == 0 || it.item_id <= 0 {
            continue;
        }
        let norm_cat = if it.category == 6 { 2 } else { it.category };
        let norm_id = normalize_item_id(norm_cat, it.item_id);
        let key = format!("{norm_cat}:{norm_id}");
        let entry = out.entry(key).or_insert(0u32);
        *entry = entry.saturating_add(it.count);
    }
    out
}

fn normalize_lot_mults(items: &[WgRandLotMultV1]) -> Vec<WgRandLotMultV1> {
    let mut out: Vec<WgRandLotMultV1> = items
        .iter()
        .copied()
        .filter(|m| m.lot > 0 && m.mult > 1 && (m.insert_if_absent == 0 || m.item_id > 0))
        .map(|mut m| {
            m.mult = m.mult.clamp(1, 99);
            m.base_qty = m.base_qty.max(1);
            m
        })
        .collect();
    out.sort_by_key(|m| (m.lot, m.entry, m.flag, m.category, m.item_id, m.mult, m.stackable_only, m.insert_if_absent, m.base_qty));
    out
}

#[inline]
pub fn is_stackable_lot_val(val: LotSlotVal) -> bool {
    match val.category {
        1 => {
            let id = val.item_id;
            let is_spell = (4_000..=7_999).contains(&id) || (2_004_000..=2_007_999).contains(&id);
            let is_spirit = (200_000..=299_999).contains(&id)
                || (600_000..=699_999).contains(&id)
                || (2_200_000..=2_299_999).contains(&id);
            let is_unique_key = (8_001..=9_999).contains(&id) || (100..=189).contains(&id);
            !is_spell && !is_spirit && !is_unique_key
        }
        2 => is_ammo_weapon_id(val.item_id),
        _ => false,
    }
}

fn apply_external_lot_multipliers(
    mults: &[WgRandLotMultV1],
    desired: &mut HashMap<(u32, u8), (u32, LotSlotVal)>,
) {
    for m in mults {
        let mult = m.mult.clamp(1, 99);
        if mult <= 1 {
            continue;
        }
        let key = (m.lot, m.entry);
        if let Some((_flag, slot_val)) = desired.get_mut(&key) {
            if m.stackable_only == 0 || is_stackable_lot_val(*slot_val) {
                let next_q = (slot_val.quantity as u32).max(1).saturating_mul(mult).min(99);
                slot_val.quantity = next_q as u8;
            }
        } else if m.insert_if_absent != 0 {
            let fallback = LotSlotVal {
                item_id: m.item_id,
                category: m.category,
                quantity: m.base_qty.max(1),
            };
            if m.stackable_only == 0 || is_stackable_lot_val(fallback) {
                let next_q = (fallback.quantity as u32).saturating_mul(mult).min(99);
                desired.insert(
                    key,
                    (
                        m.flag,
                        LotSlotVal {
                            quantity: next_q as u8,
                            ..fallback
                        },
                    ),
                );
            }
        }
    }
}

fn publish_abi_status(
    engine_ready: bool,
    is_owner: bool,
    enabled: bool,
    active: bool,
    ng_cycle: u32,
    patched_lots: usize,
    enemy_slots: usize,
    new_active_slots: Option<HashMap<(u32, u8), LotSlotVal>>,
) {
    let Ok(mut st) = abi_state().try_lock() else {
        return;
    };
    if let Some(slots) = new_active_slots {
        st.active_slots = slots;
        st.status.active_generation = st.status.active_generation.wrapping_add(1);
    }
    st.status.abi_version = WG_RAND_ABI_VERSION;
    st.status.engine_ready = engine_ready as u8;
    st.status.is_owner = is_owner as u8;
    st.status.enabled = enabled as u8;
    st.status.active = active as u8;
    st.status.ng_cycle = ng_cycle;
    st.status.patched_lots = patched_lots.min(u32::MAX as usize) as u32;
    st.status.enemy_slots = enemy_slots.min(u32::MAX as usize) as u32;
}

/// Returns the randomizer ABI version (`1`).
#[unsafe(no_mangle)]
pub extern "C" fn wg_rand_v1_abi_version() -> u32 {
    WG_RAND_ABI_VERSION
}

/// Reads current guide randomizer status.
/// Returns `0` on success, `-1` on null pointer, contention, or panic.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn wg_rand_v1_get_status(out: *mut WgRandStatusV1) -> i32 {
    std::panic::catch_unwind(|| {
        if out.is_null() {
            return -1;
        }
        let Ok(st) = abi_state().try_lock() else {
            return -1;
        };
        unsafe { out.write(st.status) };
        0
    })
    .unwrap_or(-1)
}

/// Looks up the active replacement for map lot `(lot, entry)`.
/// Returns `1` if replaced (written to `out`), `0` if untouched, `-1` on error/contention.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn wg_rand_v1_get_active_slot(
    lot: u32,
    entry: u8,
    out: *mut WgRandSlotV1,
) -> i32 {
    std::panic::catch_unwind(|| {
        if out.is_null() {
            return -1;
        }
        let Ok(st) = abi_state().try_lock() else {
            return -1;
        };
        if let Some(slot) = st.active_slots.get(&(lot, entry)).copied() {
            unsafe {
                out.write(WgRandSlotV1 {
                    item_id: slot.item_id,
                    category: slot.category,
                    quantity: slot.quantity,
                    _pad: [0; 3],
                });
            }
            1
        } else {
            0
        }
    })
    .unwrap_or(-1)
}

/// Exports active replaced slots into `out[..cap]`.
/// Returns total active slot count (`>= 0`), or `-1` on error/contention.
/// Pass `out = null, cap = 0` to query total count only.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn wg_rand_v1_export_active_slots(
    out: *mut WgRandSlotEntryV1,
    cap: usize,
) -> i32 {
    std::panic::catch_unwind(|| {
        if cap > 0 && out.is_null() {
            return -1;
        }
        let Ok(st) = abi_state().try_lock() else {
            return -1;
        };
        let total = st.active_slots.len();
        if cap > 0 {
            let mut entries: Vec<_> = st.active_slots.iter().collect();
            entries.sort_by_key(|&(&(lot, entry), _)| (lot, entry));
            for (i, (&(lot, entry), &slot)) in entries.into_iter().take(cap).enumerate() {
                unsafe {
                    out.add(i).write(WgRandSlotEntryV1 {
                        lot,
                        entry,
                        quantity: slot.quantity,
                        _pad: [0; 2],
                        item_id: slot.item_id,
                        category: slot.category,
                    });
                }
            }
        }
        total.min(i32::MAX as usize) as i32
    })
    .unwrap_or(-1)
}

/// Pushes generic external item-count overrides (`merge_pickups` and `vault_banked`).
/// Passing `(null, 0)` clears that map. Returns `0` if changed, `1` if unchanged, `-1` on error.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn wg_rand_v1_set_external_state(
    merges: *const WgRandCountEntryV1,
    merges_len: usize,
    vault_banked: *const WgRandCountEntryV1,
    vault_len: usize,
) -> i32 {
    std::panic::catch_unwind(|| {
        if merges_len > MAX_EXT_ENTRIES || vault_len > MAX_EXT_ENTRIES {
            return -1;
        }
        if (merges_len > 0 && merges.is_null()) || (vault_len > 0 && vault_banked.is_null()) {
            return -1;
        }
        let merge_slice = if merges_len == 0 {
            &[]
        } else {
            unsafe { std::slice::from_raw_parts(merges, merges_len) }
        };
        let vault_slice = if vault_len == 0 {
            &[]
        } else {
            unsafe { std::slice::from_raw_parts(vault_banked, vault_len) }
        };
        let next_merges = normalize_count_entries(merge_slice);
        let next_vault = normalize_count_entries(vault_slice);

        let Ok(mut st) = abi_state().try_lock() else {
            return -1;
        };
        if st.ext_merges == next_merges && st.ext_vault_banked == next_vault {
            return 1;
        }
        st.ext_merges = next_merges;
        st.ext_vault_banked = next_vault;
        st.ext_version = st.ext_version.wrapping_add(1);
        0
    })
    .unwrap_or(-1)
}

/// Pushes generic per-lot quantity multiplier overrides applied before `ItemLotParam_map` patching.
/// Passing `(null, 0)` clears all multipliers. Returns `0` if changed, `1` if unchanged, `-1` on error.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn wg_rand_v1_set_lot_multipliers(
    items: *const WgRandLotMultV1,
    len: usize,
) -> i32 {
    std::panic::catch_unwind(|| {
        if len > MAX_LOT_MULTS || (len > 0 && items.is_null()) {
            return -1;
        }
        let slice = if len == 0 {
            &[]
        } else {
            unsafe { std::slice::from_raw_parts(items, len) }
        };
        let next_mults = normalize_lot_mults(slice);

        let Ok(mut st) = abi_state().try_lock() else {
            return -1;
        };
        if st.ext_lot_mults == next_mults {
            return 1;
        }
        st.ext_lot_mults = next_mults;
        st.ext_version = st.ext_version.wrapping_add(1);
        0
    })
    .unwrap_or(-1)
}

/// Clears all external count overrides and lot multipliers pushed via `wg_rand_v1_set_*`.
/// Returns `0` on success, `-1` on contention/panic.
#[unsafe(no_mangle)]
pub extern "C" fn wg_rand_v1_clear_external_state() -> i32 {
    std::panic::catch_unwind(|| {
        let Ok(mut st) = abi_state().try_lock() else {
            return -1;
        };
        let changed = !st.ext_merges.is_empty()
            || !st.ext_vault_banked.is_empty()
            || !st.ext_lot_mults.is_empty();
        st.ext_merges.clear();
        st.ext_vault_banked.clear();
        st.ext_lot_mults.clear();
        if changed {
            st.ext_version = st.ext_version.wrapping_add(1);
        }
        0
    })
    .unwrap_or(-1)
}

// ---------------------------------------------------------------------------
// Runtime integration inside `elden_ground_guide.dll`
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
struct RandomizerPathConfig {
    #[serde(default)]
    catalog_path: Option<String>,
    #[serde(default)]
    rules_path: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RandomizerPaths {
    pub catalog: PathBuf,
    pub rules: PathBuf,
}

#[derive(Debug, Clone, Default)]
pub struct RandomizerTelemetry {
    pub owner: String,
    pub enabled: bool,
    pub active: bool,
    pub tier: String,
    pub patched_lots: usize,
    pub enemy_slots: usize,
    pub samples: Vec<String>,
    pub error: String,
    pub ng_cycle: Option<u32>,
    pub rules_path: String,
}

pub fn resolve_paths(dll_dir: &Path) -> RandomizerPaths {
    resolve_paths_with(dll_dir, |k| std::env::var(k).ok())
}

fn resolve_paths_with<F>(dll_dir: &Path, get_env: F) -> RandomizerPaths
where
    F: Fn(&str) -> Option<String>,
{
    let env_cat = get_env("ER_NGP_CATALOG_PATH")
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from);
    let env_rules = get_env("ER_NGP_RULES_PATH")
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from);

    let cfg_path = dll_dir.join("ngp-randomizer").join("config.json");
    let cfg = fs::read_to_string(&cfg_path)
        .ok()
        .and_then(|txt| serde_json::from_str::<RandomizerPathConfig>(&txt).ok());
    let cfg_cat = cfg
        .as_ref()
        .and_then(|c| c.catalog_path.as_deref())
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from);
    let cfg_rules = cfg
        .as_ref()
        .and_then(|c| c.rules_path.as_deref())
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from);

    let portable_cat = dll_dir
        .join("ngp-randomizer")
        .join("collectibles-classified.json");
    let portable_rules = dll_dir
        .join("ngp-randomizer")
        .join("conversion-rules.json");

    let dev_base = dll_dir
        .join("..")
        .join("..")
        .join("..")
        .join("ng-plus-collection");
    let dev_cat = dev_base.join("data").join("collectibles-classified.json");
    let dev_rules = dev_base
        .join("devloop")
        .join("rules")
        .join("conversion-rules.json");

    let pick = |candidates: Vec<PathBuf>| -> PathBuf {
        for p in &candidates {
            if p.is_file() {
                return p.clone();
            }
        }
        candidates.into_iter().next().unwrap_or_default()
    };

    let mut cat_candidates = Vec::new();
    if let Some(p) = env_cat {
        cat_candidates.push(p);
    }
    if let Some(p) = cfg_cat {
        cat_candidates.push(p);
    }
    cat_candidates.push(portable_cat);
    cat_candidates.push(dev_cat);

    let mut rules_candidates = Vec::new();
    if let Some(p) = env_rules {
        rules_candidates.push(p);
    }
    if let Some(p) = cfg_rules {
        rules_candidates.push(p);
    }
    rules_candidates.push(portable_rules);
    rules_candidates.push(dev_rules);

    RandomizerPaths {
        catalog: pick(cat_candidates),
        rules: pick(rules_candidates),
    }
}

#[inline]
fn is_gear_or_collectible_key(cat: i32, id: i32) -> bool {
    match cat {
        2 => !(50_000_000..=53_999_999).contains(&id),
        3 | 4 | 5 => true,
        1 => {
            (2_200..=2_207).contains(&id)
                || matches!(
                    id,
                    3_000
                        | 3_040
                        | 3_080
                        | 2_002_010
                        | 2_002_020
                        | 2_002_030
                        | 2_002_150
                        | 2_003_000
                        | 2_003_130
                        | 2_003_140
                )
                || (4_000..=7_999).contains(&id)
                || (2_004_000..=2_007_999).contains(&id)
                || (8_000..=10_099).contains(&id)
                || (2_008_000..=2_010_999).contains(&id)
                || (11_000..=11_999).contains(&id)
                || (2_011_000..=2_011_999).contains(&id)
                || is_spirit_ash_goods(id)
        }
        _ => false,
    }
}

fn owned_fingerprints(owned: &HashMap<(i32, i32), u32>) -> (u64, u64) {
    let mut xor_all = 0u64;
    let mut sum_all = 0u64;
    let mut xor_gear = 0u64;
    let mut sum_gear = 0u64;
    let mut gear_len = 0u64;
    for (&(cat, id), &qty) in owned {
        let mut z = ((cat as u64) << 48) ^ ((id as u32 as u64) << 16) ^ (qty as u64);
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^= z >> 31;
        xor_all ^= z;
        sum_all = sum_all.wrapping_add(z);
        if is_gear_or_collectible_key(cat, id) {
            xor_gear ^= z;
            sum_gear = sum_gear.wrapping_add(z);
            gear_len += 1;
        }
    }
    let full_fp = xor_all
        ^ sum_all.rotate_left(17)
        ^ ((owned.len() as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15));
    let gear_fp = xor_gear
        ^ sum_gear.rotate_left(17)
        ^ (gear_len.wrapping_mul(0x9E37_79B9_7F4A_7C15));
    (full_fp, gear_fp)
}

fn scan_inventory_into(inv: &EquipInventoryData, owned: &mut HashMap<(i32, i32), u32>) {
    for entry in inv.items_data.items() {
        let lot_cat = match entry.item_id.category() {
            ItemCategory::Weapon => 2,
            ItemCategory::Protector => 3,
            ItemCategory::Accessory => 4,
            ItemCategory::Goods => 1,
            ItemCategory::Gem => 5,
        };
        let base_id = normalize_item_id(lot_cat, entry.item_id.param_id() as i32);
        *owned.entry((lot_cat, base_id)).or_insert(0) += entry.quantity.max(1);
    }
}

fn collect_capped_items(
    owned: &HashMap<(i32, i32), u32>,
    repo: &SoloParamRepository,
) -> (HashSet<(i32, i32)>, u64) {
    let mut set = HashSet::new();
    let mut xor_h = 0u64;
    let mut sum_h = 0u64;
    for (&(cat, id), &qty) in owned {
        if id <= 0 || qty == 0 {
            continue;
        }
        let is_full = match cat {
            1 => repo.get::<EquipParamGoods>(id as u32).is_some_and(|g| {
                let cap = (g.max_num() as u32).saturating_add(g.max_repository_num() as u32);
                cap > 0 && qty >= cap
            }),
            2 if is_ammo_weapon_id(id) => repo.get::<EquipParamWeapon>(id as u32).is_some_and(|w| {
                let cap = match w.wep_type() {
                    83 | 86 => 630u32,
                    _ => 699u32,
                };
                qty >= cap
            }),
            _ => false,
        };
        if is_full && set.insert((cat, id)) {
            let mut z = ((cat as u64) << 48) ^ (id as u32 as u64);
            z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            z ^= z >> 31;
            xor_h ^= z;
            sum_h = sum_h.wrapping_add(z);
        }
    }
    let fp = xor_h
        ^ sum_h.rotate_left(17)
        ^ ((set.len() as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15));
    (set, fp)
}

fn snapshot_active_slots(
    conv: &ConversionEngine,
    ext_mults: &[WgRandLotMultV1],
) -> HashMap<(u32, u8), LotSlotVal> {
    let mut map = HashMap::with_capacity(conv.active_count());
    for e in &conv.entries {
        if let Some(val) = conv.active_slot(e.lot, e.entry) {
            map.insert((e.lot, e.entry), val);
        }
    }
    for m in ext_mults {
        if let Some(val) = conv.active_slot(m.lot, m.entry) {
            map.insert((m.lot, m.entry), val);
        }
    }
    map
}

pub struct NgpRandomizerRuntime {
    root: PathBuf,
    paths: RandomizerPaths,
    engine: Option<ConversionEngine>,
    last_tick: Instant,
    last_load_attempt: Instant,
    yield_logged: bool,
    last_pre_conv_ng: Option<u32>,
    last_conv_sig: Option<(u32, u64, u64, u64, u64)>,
    last_capped_scan_fp: Option<u64>,
    cached_capped_items: HashSet<(i32, i32)>,
    cached_capped_fp: u64,
    owned_buf: HashMap<(i32, i32), u32>,
    cached_samples: Vec<String>,
    telemetry: RandomizerTelemetry,
}

impl NgpRandomizerRuntime {
    pub fn new(root: PathBuf) -> Self {
        let paths = resolve_paths(&root);
        let mut rt = Self {
            telemetry: RandomizerTelemetry {
                rules_path: paths.rules.display().to_string(),
                ..Default::default()
            },
            root,
            paths,
            engine: None,
            last_tick: Instant::now() - TICK_INTERVAL,
            last_load_attempt: Instant::now() - LOAD_RETRY_INTERVAL,
            yield_logged: false,
            last_pre_conv_ng: None,
            last_conv_sig: None,
            last_capped_scan_fp: None,
            cached_capped_items: HashSet::new(),
            cached_capped_fp: 0,
            owned_buf: HashMap::with_capacity(1024),
            cached_samples: Vec::new(),
        };
        rt.try_load_engine();
        rt
    }

    fn try_load_engine(&mut self) {
        self.last_load_attempt = Instant::now();
        self.paths = resolve_paths(&self.root);
        self.telemetry.rules_path = self.paths.rules.display().to_string();
        match ConversionEngine::load(&self.paths.catalog, &self.paths.rules) {
            Ok(engine) => {
                super::log(
                    &self.root,
                    &format!(
                        "ngp_randomizer loaded: entries={} owner='{}' enabled={} rand_enabled={} rules={}",
                        engine.entries.len(),
                        engine.rules.host_owner.trim(),
                        engine.rules.enabled,
                        engine.rules.randomizer.enabled,
                        self.paths.rules.display()
                    ),
                );
                self.engine = Some(engine);
                self.telemetry.error.clear();
                self.refresh_telemetry(None, None);
            }
            Err(err) => {
                if self.telemetry.error != err {
                    super::log(&self.root, &format!("ngp_randomizer load error: {err}"));
                }
                self.telemetry.error = err;
                publish_abi_status(false, false, false, false, 0, 0, 0, Some(HashMap::new()));
            }
        }
    }

    fn refresh_telemetry(
        &mut self,
        ng_cycle: Option<u32>,
        new_active_slots: Option<HashMap<(u32, u8), LotSlotVal>>,
    ) {
        self.telemetry.ng_cycle = ng_cycle;
        self.telemetry.rules_path = self.paths.rules.display().to_string();
        let Some(conv) = self.engine.as_ref() else {
            self.telemetry.active = false;
            self.telemetry.patched_lots = 0;
            self.telemetry.enemy_slots = 0;
            self.telemetry.samples.clear();
            publish_abi_status(false, false, false, false, ng_cycle.unwrap_or(0), 0, 0, new_active_slots);
            return;
        };
        let raw_owner = conv.rules.host_owner.trim();
        self.telemetry.owner = if raw_owner.is_empty() {
            er_ngp_randomizer::DEFAULT_HOST_OWNER.to_string()
        } else {
            raw_owner.to_string()
        };
        let is_owner = conv.is_owned_by(OWNER_ID);
        self.telemetry.enabled = conv.rules.enabled && conv.rules.randomizer.enabled;
        let ng = ng_cycle.unwrap_or(0);
        self.telemetry.active = is_owner && conv.is_randomizer_active(ng);
        self.telemetry.tier = conv
            .ladder_tier_for(ng)
            .map(|t| t.label.clone())
            .unwrap_or_default();
        self.telemetry.patched_lots = conv.active_count();
        self.telemetry.enemy_slots = conv.enemy_patched_slots;
        self.telemetry.samples = self.cached_samples.clone();
        self.telemetry.error = conv.last_error.clone().unwrap_or_default();

        publish_abi_status(
            true,
            is_owner,
            self.telemetry.enabled,
            self.telemetry.active,
            ng,
            self.telemetry.patched_lots,
            self.telemetry.enemy_slots,
            new_active_slots,
        );
    }

    pub fn telemetry(&self) -> RandomizerTelemetry {
        self.telemetry.clone()
    }

    pub fn set_panic_error(&mut self, msg: String) {
        self.telemetry.error = msg;
        self.telemetry.active = false;
        publish_abi_status(
            self.engine.is_some(),
            false,
            self.telemetry.enabled,
            false,
            self.telemetry.ng_cycle.unwrap_or(0),
            0,
            0,
            None,
        );
    }

    /// Invoked from `ChrIns_PostPhysics` via `frame()`. Internally throttled to ~400ms.
    pub fn tick(&mut self) {
        if self.last_tick.elapsed() < TICK_INTERVAL {
            return;
        }
        self.last_tick = Instant::now();

        if self.engine.is_none() {
            if self.last_load_attempt.elapsed() >= LOAD_RETRY_INTERVAL {
                self.try_load_engine();
            }
            return;
        }

        let conv = self.engine.as_mut().expect("engine checked");
        let conv_reloaded = conv.poll_files(&self.paths.catalog, &self.paths.rules);

        let Ok(gdm) = (unsafe { GameDataMan::instance() }) else {
            self.refresh_telemetry(None, None);
            return;
        };
        let ng_cycle = gdm.ng_lvl;

        // Hard single-writer guard: zero mutations and NO restore_all_count when not owned.
        if !conv.is_owned_by(OWNER_ID) {
            if !self.yield_logged || conv_reloaded {
                self.yield_logged = true;
                super::log(
                    &self.root,
                    &format!(
                        "ngp_randomizer YIELDED to owner='{}' (zero ItemLotParam mutations)",
                        conv.rules.host_owner.trim()
                    ),
                );
            }
            let cleared = self.last_conv_sig.is_some() || self.last_pre_conv_ng.is_some();
            self.last_pre_conv_ng = None;
            self.last_conv_sig = None;
            self.cached_samples.clear();
            self.refresh_telemetry(Some(ng_cycle), if cleared { Some(HashMap::new()) } else { None });
            return;
        }
        if self.yield_logged {
            self.yield_logged = false;
            super::log(
                &self.root,
                "ngp_randomizer ACQUIRED ownership='guide-hud'",
            );
        }

        let Ok(repo_ptr) = SoloParamRepository::instance_ptr() else {
            self.refresh_telemetry(Some(ng_cycle), None);
            return;
        };

        let player_opt = WorldChrMan::instance_ptr()
            .ok()
            .and_then(|wp| unsafe { (*wp).main_player.as_ref() });

        // Scenario A: loading screen / title / no player yet.
        let Some(player_ptr) = player_opt else {
            self.last_conv_sig = None;
            let mut published_slots = None;
            if !conv.rules.enabled || ng_cycle < conv.rules.min_ng_cycle {
                let restored = conv.restore_all_count(|lot_id| unsafe {
                    (*repo_ptr).get_mut::<ItemLotParam_map>(lot_id)
                });
                if restored > 0 {
                    super::log(
                        &self.root,
                        &format!(
                            "ngp_randomizer RESTORE_ALL (pre-player): ng={ng_cycle} min_ng={} enabled={} restored={restored}",
                            conv.rules.min_ng_cycle, conv.rules.enabled
                        ),
                    );
                    published_slots = Some(HashMap::new());
                }
                self.last_pre_conv_ng = None;
                self.cached_samples.clear();
            } else if conv_reloaded || self.last_pre_conv_ng != Some(ng_cycle) {
                let empty_owned = HashMap::new();
                let empty_merges = BTreeMap::new();
                let pre_lots = conv.compute_desired(ng_cycle, &empty_owned, &empty_merges);
                for ((lot, entry), (expected_flag, val)) in pre_lots {
                    if let Some(row) = unsafe { (*repo_ptr).get_mut::<ItemLotParam_map>(lot) } {
                        if row.get_item_flag_id() == expected_flag {
                            conv.ensure_patched_single(lot, entry, val, row);
                        }
                    }
                }
                self.last_pre_conv_ng = Some(ng_cycle);
                published_slots = Some(snapshot_active_slots(conv, &[]));
            }
            self.refresh_telemetry(Some(ng_cycle), published_slots);
            return;
        };

        // Scenario B: in-game (player + pgd + repo ready).
        self.last_pre_conv_ng = None;
        let pgd = unsafe { player_ptr.player_game_data.as_ref() };

        self.owned_buf.clear();
        scan_inventory_into(&pgd.equipment.equip_inventory_data, &mut self.owned_buf);
        if let Some(storage) = pgd.storage.as_ref() {
            scan_inventory_into(storage.as_ref(), &mut self.owned_buf);
        }
        let (owned_fp, gear_fp) = owned_fingerprints(&self.owned_buf);

        let min_base_stat = [
            pgd.vigor,
            pgd.mind,
            pgd.endurance,
            pgd.strength,
            pgd.dexterity,
            pgd.intelligence,
            pgd.faith,
            pgd.arcane,
        ]
        .into_iter()
        .min()
        .unwrap_or(0);

        if self.last_capped_scan_fp != Some(owned_fp) {
            let (capped_set, capped_fp) =
                collect_capped_items(&self.owned_buf, unsafe { &*repo_ptr });
            self.cached_capped_items = capped_set;
            self.cached_capped_fp = capped_fp;
            self.last_capped_scan_fp = Some(owned_fp);
        }

        // Snapshot external state pushed by companion mods (zero dependency from Guide -> Mod).
        let (ext_version, ext_merges, ext_vault, ext_mults) = match abi_state().try_lock() {
            Ok(st) => (
                st.ext_version,
                st.ext_merges.clone(),
                st.ext_vault_banked.clone(),
                st.ext_lot_mults.clone(),
            ),
            Err(_) => {
                self.refresh_telemetry(Some(ng_cycle), None);
                return;
            }
        };

        let rune_cap_reached = conv.rules.randomizer.high_rune_reduce_min_stat > 0
            && min_base_stat >= conv.rules.randomizer.high_rune_reduce_min_stat;
        let rune_arc_low = self.owned_buf.get(&(1, 190)).copied().unwrap_or(0)
            < conv.rules.randomizer.rune_arc_low_threshold;
        let state_flags = (rune_cap_reached as u64) | ((rune_arc_low as u64) << 1);
        let conv_sig = (ng_cycle, gear_fp, self.cached_capped_fp, state_flags, ext_version);

        let mut published_slots = None;
        if conv_reloaded || self.last_conv_sig != Some(conv_sig) {
            if !conv.rules.enabled || ng_cycle < conv.rules.min_ng_cycle {
                let restored = conv.restore_all_count(|lot_id| unsafe {
                    (*repo_ptr).get_mut::<ItemLotParam_map>(lot_id)
                });
                if restored > 0 || conv_reloaded {
                    super::log(
                        &self.root,
                        &format!(
                            "ngp_randomizer RESTORE_ALL: ng={ng_cycle} min_ng={} enabled={} restored={restored}",
                            conv.rules.min_ng_cycle, conv.rules.enabled
                        ),
                    );
                }
                self.cached_samples.clear();
                published_slots = Some(HashMap::new());
            } else {
                let mut desired_lots = conv.compute_desired_with_state(
                    ng_cycle,
                    &self.owned_buf,
                    &ext_merges,
                    RandomizerPlayerState {
                        vault_banked: if ext_vault.is_empty() {
                            None
                        } else {
                            Some(&ext_vault)
                        },
                        min_base_stat,
                        capped_items: Some(&self.cached_capped_items),
                    },
                );
                if !ext_mults.is_empty() {
                    apply_external_lot_multipliers(&ext_mults, &mut desired_lots);
                }
                let t_apply = Instant::now();
                let report = conv.apply_to_repo_report(desired_lots, |lot_id| unsafe {
                    (*repo_ptr).get_mut::<ItemLotParam_map>(lot_id)
                });
                let apply_ms = t_apply.elapsed().as_secs_f64() * 1000.0;
                if conv_reloaded
                    || report.applied > 0
                    || report.restored > 0
                    || report.skipped_flag_total > 0
                    || report.skipped_missing_total > 0
                {
                    super::log(
                        &self.root,
                        &format!(
                            "ngp_randomizer APPLY: reloaded={conv_reloaded} ng={ng_cycle} rand_en={} applied={} restored={} active={} ext_v={ext_version} ms={apply_ms:.2} skip_flag={} skip_missing={} err={:?}",
                            conv.rules.randomizer.enabled,
                            report.applied,
                            report.restored,
                            conv.active_count(),
                            report.skipped_flag_total,
                            report.skipped_missing_total,
                            conv.last_error
                        ),
                    );
                }
                self.cached_samples = if conv.is_randomizer_active(ng_cycle) {
                    conv.randomizer_samples(8)
                } else {
                    Vec::new()
                };
                published_slots = Some(snapshot_active_slots(conv, &ext_mults));
            }
            if let Some(msg) = conv.sync_enemy_drops_to_repo(ng_cycle, unsafe { &mut *repo_ptr }) {
                super::log(&self.root, &format!("ngp_randomizer {msg}"));
            }
            self.last_conv_sig = Some(conv_sig);
        }

        self.refresh_telemetry(Some(ng_cycle), published_slots);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_lock() -> std::sync::MutexGuard<'static, ()> {
        static TEST_MUTEX: OnceLock<Mutex<()>> = OnceLock::new();
        TEST_MUTEX.get_or_init(|| Mutex::new(())).lock().unwrap_or_else(|e| e.into_inner())
    }

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "wg-ngp-rand-test-{}-{}",
            name,
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn resolve_paths_prefers_env_then_config_then_portable_then_dev() {
        let dir = temp_dir("paths");
        let cfg_dir = dir.join("ngp-randomizer");
        fs::create_dir_all(&cfg_dir).unwrap();
        let cfg_cat = dir.join("custom-cat.json");
        let cfg_rules = dir.join("custom-rules.json");
        fs::write(&cfg_cat, "{}").unwrap();
        fs::write(&cfg_rules, "{}").unwrap();
        fs::write(
            cfg_dir.join("config.json"),
            format!(
                r#"{{"catalogPath":"{}","rulesPath":"{}"}}"#,
                cfg_cat.display().to_string().replace('\\', "\\\\"),
                cfg_rules.display().to_string().replace('\\', "\\\\")
            ),
        )
        .unwrap();

        let env_rules = dir.join("env-rules.json");
        fs::write(&env_rules, "{}").unwrap();

        let resolved = resolve_paths_with(&dir, |k| {
            if k == "ER_NGP_RULES_PATH" {
                Some(env_rules.display().to_string())
            } else {
                None
            }
        });
        assert_eq!(resolved.catalog, cfg_cat);
        assert_eq!(resolved.rules, env_rules);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn gear_fingerprint_ignores_ammo_but_tracks_weapons() {
        let mut a = HashMap::new();
        a.insert((2, 100000), 1u32);
        let (_, gear_a) = owned_fingerprints(&a);

        let mut b = a.clone();
        b.insert((2, 50_000_000), 99u32);
        let (full_b, gear_b) = owned_fingerprints(&b);
        let (full_a, _) = owned_fingerprints(&a);
        assert_eq!(gear_a, gear_b, "ammo churn must not invalidate gear_fp");
        assert_ne!(full_a, full_b, "ammo churn must still change full_fp");
    }

    #[test]
    fn default_owner_yields_to_ngp_me3_host() {
        let dir = temp_dir("owner");
        let cat = dir.join("cat.json");
        let rules = dir.join("rules.json");
        fs::write(&cat, r#"{"entries":[]}"#).unwrap();
        fs::write(
            &rules,
            r#"{"enabled":true,"minNgCycle":1,"maxCycleForScaling":7,"keep":{},"mergeSubclasses":[],"targetBySubclass":{},"tieredRuneUpgrade":false,"enemyDropUpgrade":false,"tieredMaterialUpgrade":{},"baseTier":{},"ladders":{},"randomizer":{"enabled":false,"minNgCycle":2,"valueLadder":[]}}"#,
        )
        .unwrap();
        let engine = ConversionEngine::load(&cat, &rules).expect("load minimal rules");
        assert!(engine.is_owned_by("ngp-me3-host"));
        assert!(!engine.is_owned_by(OWNER_ID));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn min_ng_cycle_zero_enables_randomizer_on_first_playthrough() {
        let dir = temp_dir("ng0-on");
        let cat = dir.join("cat.json");
        let rules = dir.join("rules.json");
        fs::write(&cat, r#"{"entries":[]}"#).unwrap();
        fs::write(
            &rules,
            r#"{"enabled":true,"hostOwner":"guide-hud","minNgCycle":0,"maxCycleForScaling":7,"keep":{},"mergeSubclasses":[],"targetBySubclass":{},"tieredRuneUpgrade":true,"enemyDropUpgrade":true,"tieredMaterialUpgrade":{"smithingStone":true,"somberStone":true,"graveGlovewort":true,"ghostGlovewort":true},"baseTier":{},"ladders":{},"randomizer":{"enabled":true,"minNgCycle":0,"valueLadder":[{"minCycle":0,"label":"NG0-NG+1"}]}}"#,
        )
        .unwrap();
        let engine = ConversionEngine::load(&cat, &rules).expect("load ng0-enabled rules");
        assert!(engine.is_owned_by(OWNER_ID));
        assert!(engine.is_randomizer_active(0));
        assert!(engine.is_randomizer_active(1));
        assert!(engine.is_randomizer_active(2));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn abi_structs_and_roundtrip_work_safely() {
        let _g = test_lock();
        assert_eq!(wg_rand_v1_abi_version(), 1);
        assert_eq!(std::mem::size_of::<WgRandStatusV1>(), 32);
        assert_eq!(std::mem::size_of::<WgRandSlotV1>(), 12);
        assert_eq!(std::mem::size_of::<WgRandSlotEntryV1>(), 16);
        assert_eq!(std::mem::size_of::<WgRandCountEntryV1>(), 12);
        assert_eq!(std::mem::size_of::<WgRandLotMultV1>(), 24);

        assert_eq!(wg_rand_v1_clear_external_state(), 0);
        // Null-pointer safety
        unsafe {
            assert_eq!(wg_rand_v1_get_status(std::ptr::null_mut()), -1);
            assert_eq!(wg_rand_v1_get_active_slot(1, 0, std::ptr::null_mut()), -1);
            assert_eq!(wg_rand_v1_export_active_slots(std::ptr::null_mut(), 4), -1);
            assert_eq!(wg_rand_v1_set_external_state(std::ptr::null(), 1, std::ptr::null(), 0), -1);
            assert_eq!(wg_rand_v1_set_lot_multipliers(std::ptr::null(), 1), -1);
        }

        // External state normalization & change detection
        let merges = [WgRandCountEntryV1 { category: 6, item_id: 100001, count: 2 }];
        let vault = [WgRandCountEntryV1 { category: 1, item_id: 2900, count: 5 }];
        unsafe {
            assert_eq!(wg_rand_v1_set_external_state(merges.as_ptr(), 1, vault.as_ptr(), 1), 0);
            assert_eq!(wg_rand_v1_set_external_state(merges.as_ptr(), 1, vault.as_ptr(), 1), 1);
        }
        let mults = [WgRandLotMultV1 {
            lot: 1000,
            entry: 0,
            stackable_only: 1,
            insert_if_absent: 1,
            base_qty: 2,
            flag: 555,
            item_id: 10100,
            category: 1,
            mult: 3,
        }];
        unsafe {
            assert_eq!(wg_rand_v1_set_lot_multipliers(mults.as_ptr(), 1), 0);
            assert_eq!(wg_rand_v1_set_lot_multipliers(mults.as_ptr(), 1), 1);
        }

        // Publish active slots and query via C ABI
        let mut published = HashMap::new();
        published.insert((1000, 0), LotSlotVal { item_id: 10100, category: 1, quantity: 6 });
        published.insert((2000, 1), LotSlotVal { item_id: 2910, category: 1, quantity: 2 });
        publish_abi_status(true, true, true, true, 2, 2, 12, Some(published));

        let mut st = WgRandStatusV1::default();
        unsafe { assert_eq!(wg_rand_v1_get_status(&mut st), 0); }
        assert_eq!(st.abi_version, 1);
        assert_eq!(st.is_owner, 1);
        assert_eq!(st.active, 1);
        assert_eq!(st.patched_lots, 2);
        assert_eq!(st.enemy_slots, 12);
        assert!(st.active_generation >= 1);

        let mut slot = WgRandSlotV1::default();
        unsafe {
            assert_eq!(wg_rand_v1_get_active_slot(1000, 0, &mut slot), 1);
            assert_eq!(slot.item_id, 10100);
            assert_eq!(slot.quantity, 6);
            assert_eq!(wg_rand_v1_get_active_slot(9999, 0, &mut slot), 0);

            assert_eq!(wg_rand_v1_export_active_slots(std::ptr::null_mut(), 0), 2);
            let mut buf = [WgRandSlotEntryV1::default(); 4];
            assert_eq!(wg_rand_v1_export_active_slots(buf.as_mut_ptr(), 4), 2);
            assert_eq!(buf[0].lot, 1000);
            assert_eq!(buf[1].lot, 2000);
        }
        assert_eq!(wg_rand_v1_clear_external_state(), 0);
    }

    #[test]
    fn stackable_lot_multipliers_scale_stackables_only_and_clamp() {
        assert!(is_stackable_lot_val(LotSlotVal { item_id: 10100, category: 1, quantity: 1 }));
        assert!(is_stackable_lot_val(LotSlotVal { item_id: 50_000_000, category: 2, quantity: 10 }));
        assert!(!is_stackable_lot_val(LotSlotVal { item_id: 4000, category: 1, quantity: 1 })); // spell
        assert!(!is_stackable_lot_val(LotSlotVal { item_id: 200_000, category: 1, quantity: 1 })); // spirit ash
        assert!(!is_stackable_lot_val(LotSlotVal { item_id: 8100, category: 1, quantity: 1 })); // key item
        assert!(!is_stackable_lot_val(LotSlotVal { item_id: 100_000, category: 2, quantity: 1 })); // weapon

        let mut desired = HashMap::new();
        desired.insert((10, 0), (111, LotSlotVal { item_id: 10100, category: 1, quantity: 40 }));
        desired.insert((20, 0), (222, LotSlotVal { item_id: 4000, category: 1, quantity: 1 }));

        let mults = [
            WgRandLotMultV1 { lot: 10, entry: 0, stackable_only: 1, insert_if_absent: 0, base_qty: 1, flag: 111, item_id: 10100, category: 1, mult: 3 },
            WgRandLotMultV1 { lot: 20, entry: 0, stackable_only: 1, insert_if_absent: 0, base_qty: 1, flag: 222, item_id: 4000, category: 1, mult: 5 },
            WgRandLotMultV1 { lot: 30, entry: 0, stackable_only: 1, insert_if_absent: 1, base_qty: 2, flag: 333, item_id: 2905, category: 1, mult: 3 },
            WgRandLotMultV1 { lot: 40, entry: 0, stackable_only: 1, insert_if_absent: 1, base_qty: 1, flag: 444, item_id: 100_000, category: 2, mult: 3 },
        ];
        apply_external_lot_multipliers(&mults, &mut desired);
        assert_eq!(desired.get(&(10, 0)).unwrap().1.quantity, 99, "should clamp at 99");
        assert_eq!(desired.get(&(20, 0)).unwrap().1.quantity, 1, "spells must never scale");
        assert_eq!(desired.get(&(30, 0)).unwrap(), &(333, LotSlotVal { item_id: 2905, category: 1, quantity: 6 }));
        assert!(!desired.contains_key(&(40, 0)), "non-stackable fallback must not be inserted");
    }
}
