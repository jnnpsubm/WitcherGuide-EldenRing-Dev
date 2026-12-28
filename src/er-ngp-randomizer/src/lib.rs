//! 拾取时替换与三周目+智能随机引擎：
//! 读取 `data/collectibles-classified.json` 与 `devloop/rules/conversion-rules.json`（支持 400ms 热重载），
//! 根据当前周目数、背包持有数与合并强化账本，计算每个地图 ItemLot 应修改的物品字段；
//! - NG0（1周目）：零改动，全部还原；
//! - NG+1（2周目）：沿用确定性卢恩/锻造石/铃兰升阶与重复防具换卢恩；
//! - NG+2+（3周目起，可热更配置）：启用智能随机寻宝，剔除重复衣服/头盔/铃珠/普通杂物，
//!   将未满 +5 的可精炼装备（武器/护符/战灰/法术/骨灰）、顶阶古龙岩/大朵铃兰、高阶卢恩与稀有消耗品
//!   按周目价值阶梯动态填入地图拾取点；
//! - 绝不修改 `getItemFlagId`，100% 保护任务道具/钥匙/容器/成长道具/未收集图鉴，且记录所有原值随时可完整还原。

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::Path;
use std::time::{Duration, Instant, SystemTime};

use eldenring::cs::{ItemLotParam_enemy, SoloParamRepository};
use eldenring::param::ITEMLOT_PARAM_ST;
use serde::Deserialize;

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogFile {
    pub entries: Vec<CatalogEntry>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogEntry {
    pub lot: u32,
    pub flag: u32,
    pub entry: u8,
    pub item_id: i32,
    pub category: i32,
    pub zh: String,
    pub quantity: u8,
    pub class: String,
    pub subclass: String,
    #[serde(default)]
    pub dlc: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RareConsumableSpec {
    pub item_id: i32,
    #[serde(default)]
    pub name: String,
    #[serde(default = "one")]
    pub tier: u32,
    /// 若显式设置 minQty，则直接按 minQty..=maxQty 批量掉落（适用于飞刀/重力石/精灵石等投掷弹药包）
    #[serde(default)]
    pub min_qty: Option<u8>,
    #[serde(default = "two_u8")]
    pub max_qty: u8,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GearSubpoolWeights {
    #[serde(default = "sub_w_weapons")]
    pub weapons: u32,
    #[serde(default = "sub_w_shields")]
    pub shields: u32,
    #[serde(default = "sub_w_talismans")]
    pub talismans: u32,
    #[serde(default = "sub_w_ashes")]
    pub spirit_ashes: u32,
    #[serde(default = "sub_w_arts")]
    pub arts_and_spells: u32,
}

impl Default for GearSubpoolWeights {
    fn default() -> Self {
        Self {
            weapons: sub_w_weapons(),
            shields: sub_w_shields(),
            talismans: sub_w_talismans(),
            spirit_ashes: sub_w_ashes(),
            arts_and_spells: sub_w_arts(),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ShortageThresholds {
    #[serde(default = "short_shields")]
    pub shields: u32,
    #[serde(default = "short_ashes")]
    pub spirit_ashes: u32,
    #[serde(default = "short_talismans")]
    pub talismans: u32,
    #[serde(default = "short_weapons")]
    pub weapons: u32,
    #[serde(default = "short_arts")]
    pub arts_and_spells: u32,
    #[serde(default = "short_armor_emergency")]
    pub armor_emergency_shields_plus_armor: u32,
}

impl Default for ShortageThresholds {
    fn default() -> Self {
        Self {
            shields: short_shields(),
            spirit_ashes: short_ashes(),
            talismans: short_talismans(),
            weapons: short_weapons(),
            arts_and_spells: short_arts(),
            armor_emergency_shields_plus_armor: short_armor_emergency(),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ValueLadderTier {
    pub min_cycle: u32,
    #[serde(default)]
    pub label: String,
    #[serde(default = "w45")]
    pub weight_refineable_gear: u32,
    #[serde(default = "w20")]
    pub weight_top_material: u32,
    #[serde(default = "w20")]
    pub weight_high_rune: u32,
    #[serde(default = "w15")]
    pub weight_rare_consumable: u32,
    #[serde(default = "pct35")]
    pub top_stone_pct: u32,
    #[serde(default = "pct50")]
    pub rune_min_pct: u32,
    #[serde(default = "pct80")]
    pub rune_max_pct: u32,
    #[serde(default = "one_u8")]
    pub material_qty: u8,
    #[serde(default = "one_u8")]
    pub consumable_qty_min: u8,
    #[serde(default = "two_u8")]
    pub consumable_qty_max: u8,
    #[serde(default = "two")]
    pub precious_qty_mult: u32,
    #[serde(default = "one")]
    pub rare_min_tier: u32,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RandomizerConfig {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default = "two")]
    pub min_ng_cycle: u32,
    #[serde(default = "default_seed")]
    pub seed_salt: u64,
    #[serde(default = "five")]
    pub max_refine_per_item: u32,
    /// 军火库补货底线：即使历史合并精炼已满 +10，只要真实多余副本数（背包+木箱+虚空仓-1）低于该值，仍重新入池补给
    #[serde(default = "three")]
    pub arsenal_restock_floor: u32,
    /// 水桶号软上限门槛：角色 8 项基础属性全部 >= 该值（默认 60）后才降低高阶卢恩权重，正常升级期保持原权重
    #[serde(default = "stat60")]
    pub high_rune_reduce_min_stat: u32,
    /// 达成全属性软上限后的高阶卢恩目标权重（差额自动转入装备/古龙岩铃兰/稀有消耗品补给）
    #[serde(default = "four")]
    pub high_rune_weight_after_cap: u32,
    /// 卢恩弯弧（190）库存低于该阈值时，在稀有消耗品池自动提权补货（服务远程反弹消耗）
    #[serde(default = "fifteen")]
    pub rune_arc_low_threshold: u32,
    /// 卢恩弯弧低库存时的附加抽签权重
    #[serde(default = "four")]
    pub rune_arc_low_bonus_weight: u32,
    /// 装备子池基础权重（武器/盾牌/护符/骨灰/战灰法术）
    #[serde(default)]
    pub gear_subpool_weights: GearSubpoolWeights,
    /// 军火库各品类多余副本低水位阈值（低于阈值触发动态补短板提权）
    #[serde(default)]
    pub shortage_thresholds: ShortageThresholds,
    /// 触发低库存短板时的子池权重倍率（默认 2x，限制 1..=4）
    #[serde(default = "two")]
    pub shortage_boost_multiplier: u32,
    /// 仅当多余盾牌+多余防具总和跌破应急阈值时启用的防具应急补给权重（平时严格为 0，绝不污染背包）
    #[serde(default = "twelve")]
    pub armor_emergency_weight: u32,
    #[serde(default = "pct35")]
    pub owned_refine_bias_pct: u32,
    #[serde(default = "w45")]
    pub material_randomize_pct: u32,
    #[serde(default = "yes")]
    pub randomize_owned_merge_lots: bool,
    /// 保留法环原生传说级（rarity=3，金色品级：如艾珀莉亚/暗月大剑/古兰桑克斯的雷电/仿身泪滴/黑刀狄希/龙徽大盾护符/彗星亚兹勒等）地图固定点位，不改成随机
    #[serde(default = "yes")]
    pub preserve_legendary_lots: bool,
    /// 保留全部骨灰（`spiritAsh`）地图与支线固定点位原物不替换（玩家反馈骨灰直接保原物既保留支线仪式感，也稳定补给骨灰精炼与轮换池）
    #[serde(default = "yes")]
    pub preserve_spirit_ash_lots: bool,
    /// 额外保留不改为随机的自定义装备/法术/护符/骨灰/战灰基 ID 白名单（热更生效，可直接填任意 rarity=2 心头好名器）
    #[serde(default)]
    pub preserve_item_ids: Vec<i32>,
    #[serde(default = "yes")]
    pub randomize_safe_generic_consumables: bool,
    #[serde(default = "yes")]
    pub upgrade_precious_consumables: bool,
    #[serde(default)]
    pub precious_consumable_ids: Vec<i32>,
    #[serde(default)]
    pub rare_consumable_pool: Vec<RareConsumableSpec>,
    #[serde(default)]
    pub top_material_ids: Vec<i32>,
    #[serde(default)]
    pub high_material_ids: Vec<i32>,
    #[serde(default)]
    pub value_ladder: Vec<ValueLadderTier>,
}

impl Default for RandomizerConfig {
    fn default() -> Self {
        Self {
            enabled: false,
            min_ng_cycle: 2,
            seed_salt: 20261206,
            max_refine_per_item: 5,
            arsenal_restock_floor: three(),
            high_rune_reduce_min_stat: stat60(),
            high_rune_weight_after_cap: four(),
            rune_arc_low_threshold: fifteen(),
            rune_arc_low_bonus_weight: four(),
            gear_subpool_weights: GearSubpoolWeights::default(),
            shortage_thresholds: ShortageThresholds::default(),
            shortage_boost_multiplier: two(),
            armor_emergency_weight: twelve(),
            owned_refine_bias_pct: 35,
            material_randomize_pct: 45,
            randomize_owned_merge_lots: true,
            preserve_legendary_lots: true,
            preserve_spirit_ash_lots: true,
            preserve_item_ids: Vec::new(),
            randomize_safe_generic_consumables: true,
            upgrade_precious_consumables: true,
            precious_consumable_ids: Vec::new(),
            rare_consumable_pool: Vec::new(),
            top_material_ids: Vec::new(),
            high_material_ids: Vec::new(),
            value_ladder: Vec::new(),
        }
    }
}

/// 默认 `ItemLotParam_map` / `ItemLotParam_enemy` 单写入宿主标识；
/// 切换为 `"guide-hud"` 后 `ngp_me3_host.dll` 会完全让出写入权（零改动、不调用 `restore_all`），由向导 DLL 独占接管。
pub const DEFAULT_HOST_OWNER: &str = "ngp-me3-host";

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ConversionRules {
    #[serde(default = "yes")]
    pub enabled: bool,
    /// 单写入宿主标识（默认 `"ngp-me3-host"`；接入向导 HUD 后改为 `"guide-hud"` 即可让原宿主无损让出写入权）
    #[serde(default = "default_host_owner")]
    pub host_owner: String,
    #[serde(default = "one")]
    pub min_ng_cycle: u32,
    #[serde(default = "seven")]
    pub max_cycle_for_scaling: u32,
    pub keep: BTreeMap<String, u32>,
    #[serde(default)]
    pub merge_subclasses: Vec<String>,
    pub target_by_subclass: BTreeMap<String, String>,
    #[serde(default = "yes")]
    pub tiered_rune_upgrade: bool,
    /// 多周目怪物掉落（`ItemLotParam_enemy`）品质随周目阶梯升阶：普通/失色锻造石、墓地/灵依铃兰与黄金/幽影地卢恩随周目递进，
    /// 严格封顶在普通锻造石【8】/失色【9】/铃兰【9】（绝不把无限刷小怪升成古龙岩或大朵铃兰），NG0 或关闭时 100% 还原。
    #[serde(default = "yes")]
    pub enemy_drop_upgrade: bool,
    #[serde(default)]
    pub tiered_material_upgrade: BTreeMap<String, bool>,
    pub base_tier: BTreeMap<String, u32>,
    pub ladders: BTreeMap<String, Vec<i32>>,
    #[serde(default)]
    pub randomizer: RandomizerConfig,
}

fn yes() -> bool { true }
fn default_host_owner() -> String { DEFAULT_HOST_OWNER.to_string() }
fn one() -> u32 { 1 }
fn two() -> u32 { 2 }
fn three() -> u32 { 3 }
fn four() -> u32 { 4 }
fn five() -> u32 { 5 }
fn seven() -> u32 { 7 }
fn twelve() -> u32 { 12 }
fn fifteen() -> u32 { 15 }
fn stat60() -> u32 { 60 }
fn sub_w_weapons() -> u32 { 32 }
fn sub_w_shields() -> u32 { 16 }
fn sub_w_talismans() -> u32 { 18 }
fn sub_w_ashes() -> u32 { 20 }
fn sub_w_arts() -> u32 { 14 }
fn short_shields() -> u32 { 20 }
fn short_ashes() -> u32 { 25 }
fn short_talismans() -> u32 { 15 }
fn short_weapons() -> u32 { 30 }
fn short_arts() -> u32 { 20 }
fn short_armor_emergency() -> u32 { 15 }
fn one_u8() -> u8 { 1 }
fn two_u8() -> u8 { 2 }
fn w45() -> u32 { 45 }
fn w20() -> u32 { 20 }
fn w15() -> u32 { 15 }
fn pct35() -> u32 { 35 }
fn pct50() -> u32 { 50 }
fn pct80() -> u32 { 80 }
fn default_seed() -> u64 { 20261206 }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LotSlotVal {
    pub item_id: i32,
    pub category: i32,
    pub quantity: u8,
}

#[derive(Debug, Clone)]
pub struct RefinePoolEntry {
    pub category: i32,
    pub item_id: i32,
    #[allow(dead_code)]
    pub subclass: String,
    #[allow(dead_code)]
    pub name: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Stamp {
    modified: SystemTime,
    len: u64,
}

fn stamp(path: &Path) -> Option<Stamp> {
    let m = std::fs::metadata(path).ok()?;
    Some(Stamp { modified: m.modified().ok()?, len: m.len() })
}

#[inline]
fn splitmix64(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = x;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

#[inline]
fn slot_hash(seed_salt: u64, ng_cycle: u32, lot: u32, entry: u8, tag: u64) -> u64 {
    let mut h = splitmix64(seed_salt ^ tag);
    h = splitmix64(h ^ ((ng_cycle as u64).wrapping_mul(0x517C_C1B7_2722_0A95)));
    h = splitmix64(h ^ (((lot as u64) << 8) | (entry as u64)));
    h
}

/// 供周目随机引擎联动军火库真实状态与角色属性软上限的实时快照。
#[derive(Debug, Clone, Copy, Default)]
pub struct RandomizerPlayerState<'a> {
    /// 虚空军火库已收纳副本数 (`"{cat}:{base_id}" -> count`)，与背包+木箱求和构成真实军火余量
    pub vault_banked: Option<&'a BTreeMap<String, u32>>,
    /// 角色 8 项基础属性（生命~感应）的最小值；全属性 >= 60 才视为水桶号达成软上限
    pub min_base_stat: u32,
    /// 当前物理持有量（随身背包 + 赐福木箱）已达引擎硬上限的 `(cat, item_id)` 集合：
    /// 一旦某道具已满、引擎拒拾，自动跳过并无缝重抽未满的随机道具。
    pub capped_items: Option<&'a HashSet<(i32, i32)>>,
}

#[inline]
fn is_item_capped(cat: i32, item_id: i32, capped: Option<&HashSet<(i32, i32)>>) -> bool {
    capped.is_some_and(|set| set.contains(&(cat, item_id)))
}

/// 判定该目录槽位在最终产出物达到物理持有上限（背包+木箱已满、引擎拒拾）时，
/// 是否允许自动替换为未满的随机道具：
/// - 仅对可堆叠消耗品/卢恩/强化素材/箭矢弹药生效，100% 保护一切法术/骨灰/钥匙/任务道具/壶瓶容器/灵药露滴/成长物/制作笔记。
pub fn is_safe_full_cap_replaceable(
    e: &CatalogEntry,
    eff_cat: i32,
    eff_id: i32,
    was_converted: bool,
) -> bool {
    let eff_is_stackable_consumable = match eff_cat {
        1 => {
            !is_spirit_ash_goods(eff_id)
                && !matches!(
                    eff_id,
                    250..=299
                        | 4_000..=7_999
                        | 8_184
                        | 8_186
                        | 8_500..=9_999
                        | 10_010
                        | 10_020
                        | 11_000..=11_999
                        | 2_004_000..=2_008_032
                        | 2_008_034..=2_011_999
                        | 20_010_010
                        | 20_010_020
                )
        }
        2 => is_ammo_weapon_id(eff_id),
        _ => false,
    };
    if !eff_is_stackable_consumable {
        return false;
    }
    if was_converted {
        return true;
    }
    match e.class.as_str() {
        "tiered_rune" | "tiered_material" => true,
        "consumable" => {
            (e.subclass == "ammo" && e.category == 2)
                || (e.subclass == "consumable" && e.category == 1)
        }
        _ => false,
    }
}

#[derive(Debug, Clone, Copy, Default)]
struct SurplusSummary {
    weapons: u32,
    shields: u32,
    talismans: u32,
    spirit_ashes: u32,
    arts_and_spells: u32,
    armors: u32,
    has_any_defense_gear: bool,
}

#[derive(Debug, Default)]
pub struct ApplyReport {
    pub applied: usize,
    pub restored: usize,
    pub skipped_flag_total: usize,
    pub skipped_flag_mismatch: Vec<(u32, u8, u32, u32)>,
    pub skipped_missing_total: usize,
    pub skipped_missing_row: Vec<(u32, u8)>,
}

pub struct ConversionEngine {
    pub entries: Vec<CatalogEntry>,
    pub rules: ConversionRules,
    pub merge_set: HashSet<String>,
    precious_set: HashSet<i32>,
    preserve_item_set: HashSet<i32>,
    /// 已排序去重的可精炼随机装备池（武器/盾牌/护符/战灰/法术/骨灰；严格不含防具/铃珠/垃圾）
    pub refine_pool: Vec<RefinePoolEntry>,
    /// 按品类拆分的 5 个军火子池，用于按配比与实时短板动态补货
    pool_weapons: Vec<RefinePoolEntry>,
    pool_shields: Vec<RefinePoolEntry>,
    pool_talismans: Vec<RefinePoolEntry>,
    pool_spirit_ashes: Vec<RefinePoolEntry>,
    pool_arts_spells: Vec<RefinePoolEntry>,
    /// 独立防具应急补给池（cat=3；仅当多余盾牌+防具总和跌破应急阈值时按需补给已有防具，绝不混入常规池）
    armor_restock_pool: Vec<RefinePoolEntry>,
    /// (lot_category, base_item_id) -> 物品中文名（用于状态面板日志）
    item_names: HashMap<(i32, i32), String>,
    /// (lot_category, base_item_id) -> subclass（用于随机拾取后的合并强化归因）
    item_subclasses: HashMap<(i32, i32), String>,
    rules_stamp: Option<Stamp>,
    rules_pending: Option<(Stamp, Instant)>,
    catalog_stamp: Option<Stamp>,
    catalog_pending: Option<(Stamp, Instant)>,
    /// 首次改动前备份的原版字段，确保随时 100% 还原
    originals: HashMap<(u32, u8), LotSlotVal>,
    /// 当前内存中已应用的替换
    active: HashMap<(u32, u8), LotSlotVal>,
    /// 多周目怪物掉落表（`ItemLotParam_enemy`）首次改动前备份，用于切周目重算或回 NG0 时 100% 还原
    enemy_originals: HashMap<(u32, u8), LotSlotVal>,
    enemy_applied_sig: Option<(u32, bool)>,
    pub enemy_patched_slots: usize,
    pub last_error: Option<String>,
}

struct PrecomputedSubpool<'a> {
    entries: &'a [RefinePoolEntry],
    only_owned_ok: Vec<bool>,
    any_only_owned: bool,
    prefer_owned_ok: Vec<bool>,
    any_prefer_owned: bool,
    elig_ok: Vec<bool>,
    any_elig: bool,
}

struct PrecomputedGearPools<'a> {
    has_any_owned: bool,
    weapons: PrecomputedSubpool<'a>,
    shields: PrecomputedSubpool<'a>,
    talismans: PrecomputedSubpool<'a>,
    spirit_ashes: PrecomputedSubpool<'a>,
    arts_spells: PrecomputedSubpool<'a>,
    armor_restock: PrecomputedSubpool<'a>,
    refine_all: PrecomputedSubpool<'a>,
}

struct PrecomputedTierCache<'a> {
    tier: &'a ValueLadderTier,
    top_mat_avail: Vec<i32>,
    high_mat_avail: Vec<i32>,
    golden_in_range: Vec<i32>,
    golden_all: Vec<i32>,
    shadow_in_range: Vec<i32>,
    shadow_all: Vec<i32>,
    rare_active: Vec<&'a RareConsumableSpec>,
    rare_weights: Vec<u32>,
    rare_total_w: u32,
}

impl ConversionEngine {
    pub fn load(catalog_path: &Path, rules_path: &Path) -> Result<Self, String> {
        let entries = Self::parse_catalog(catalog_path)?;
        let rules = Self::parse_rules(rules_path)?;
        let mut eng = Self {
            entries,
            rules,
            merge_set: HashSet::new(),
            precious_set: HashSet::new(),
            preserve_item_set: HashSet::new(),
            refine_pool: Vec::new(),
            pool_weapons: Vec::new(),
            pool_shields: Vec::new(),
            pool_talismans: Vec::new(),
            pool_spirit_ashes: Vec::new(),
            pool_arts_spells: Vec::new(),
            armor_restock_pool: Vec::new(),
            item_names: HashMap::new(),
            item_subclasses: HashMap::new(),
            rules_stamp: stamp(rules_path),
            rules_pending: None,
            catalog_stamp: stamp(catalog_path),
            catalog_pending: None,
            originals: HashMap::new(),
            active: HashMap::new(),
            enemy_originals: HashMap::new(),
            enemy_applied_sig: None,
            enemy_patched_slots: 0,
            last_error: None,
        };
        eng.rebuild_indices();
        Ok(eng)
    }

    fn rebuild_indices(&mut self) {
        self.merge_set = self.rules.merge_subclasses.iter().cloned().collect();
        self.precious_set = self.rules.randomizer.precious_consumable_ids.iter().copied().collect();
        self.preserve_item_set = self
            .rules
            .randomizer
            .preserve_item_ids
            .iter()
            .copied()
            .map(|id| if id >= 1_000_000 { (id / 100) * 100 } else { id })
            .collect();
        self.item_names.clear();
        self.item_subclasses.clear();

        let mut pool_map: BTreeMap<(i32, i32), RefinePoolEntry> = BTreeMap::new();
        let mut armor_map: BTreeMap<(i32, i32), RefinePoolEntry> = BTreeMap::new();
        for e in &self.entries {
            let lookup_cat = if e.category == 6 { 2 } else { e.category };
            let base_id = normalize_item_id(lookup_cat, e.item_id);
            self.item_names
                .entry((lookup_cat, base_id))
                .or_insert_with(|| e.zh.clone());
            self.item_subclasses
                .entry((lookup_cat, base_id))
                .or_insert_with(|| e.subclass.clone());

            // 单独收集防具目录供极端低库存应急补给（与常规 refine_pool 严格隔离）
            if e.category == 3 && matches!(e.subclass.as_str(), "armor" | "alterableArmor") {
                armor_map.entry((3, base_id)).or_insert_with(|| RefinePoolEntry {
                    category: 3,
                    item_id: base_id,
                    subclass: e.subclass.clone(),
                    name: e.zh.clone(),
                });
                continue;
            }

            // 严格构建可精炼随机装备池：仅允许武器/盾牌(2)/护符(4)/战灰(5)/法术与骨灰(1)，
            // 严禁任何防具(cat=3)、customWeapon(cat=6)、箭矢(50M..54M)、铃珠/泥颅/关键道具。
            if !self.merge_set.contains(&e.subclass) {
                continue;
            }
            if !matches!(e.category, 1 | 2 | 4 | 5) {
                continue;
            }
            if e.category == 2 && is_ammo_weapon_id(base_id) {
                continue;
            }
            if matches!(e.subclass.as_str(), "armor" | "alterableArmor" | "bellBearing" | "voiceSkull" | "reusableTool" | "torrentCosmetic") {
                continue;
            }
            pool_map.entry((e.category, base_id)).or_insert_with(|| RefinePoolEntry {
                category: e.category,
                item_id: base_id,
                subclass: e.subclass.clone(),
                name: e.zh.clone(),
            });
        }
        for spec in &self.rules.randomizer.rare_consumable_pool {
            if !spec.name.is_empty() {
                self.item_names
                    .entry((1, spec.item_id))
                    .or_insert_with(|| spec.name.clone());
            }
        }
        self.refine_pool = pool_map.into_values().collect();
        self.armor_restock_pool = armor_map.into_values().collect();
        self.pool_weapons.clear();
        self.pool_shields.clear();
        self.pool_talismans.clear();
        self.pool_spirit_ashes.clear();
        self.pool_arts_spells.clear();
        for item in &self.refine_pool {
            match item.category {
                2 if is_shield_weapon_id(item.item_id) => self.pool_shields.push(item.clone()),
                2 => self.pool_weapons.push(item.clone()),
                4 => self.pool_talismans.push(item.clone()),
                1 if item.subclass == "spiritAsh" || is_spirit_ash_goods(item.item_id) => {
                    self.pool_spirit_ashes.push(item.clone());
                }
                5 | 1 => self.pool_arts_spells.push(item.clone()),
                _ => {}
            }
        }
    }

    fn parse_catalog(path: &Path) -> Result<Vec<CatalogEntry>, String> {
        let cat_text = std::fs::read_to_string(path)
            .map_err(|e| format!("读取分类词典失败 {}: {e}", path.display()))?;
        let cat: CatalogFile = serde_json::from_str(&cat_text)
            .map_err(|e| format!("解析分类词典失败: {e}"))?;
        Ok(cat.entries)
    }

    fn parse_rules(path: &Path) -> Result<ConversionRules, String> {
        let text = std::fs::read_to_string(path)
            .map_err(|e| format!("读取替换规则失败 {}: {e}", path.display()))?;
        let r: ConversionRules = serde_json::from_str(&text)
            .map_err(|e| format!("解析替换规则失败: {e}"))?;
        if r.max_cycle_for_scaling == 0 {
            return Err("maxCycleForScaling 不能为 0".into());
        }
        if r.randomizer.enabled && r.randomizer.value_ladder.is_empty() {
            return Err("randomizer.enabled=true 时 valueLadder 不能为空".into());
        }
        Ok(r)
    }

    /// 轮询规则文件与分类词典变化（去抖 400ms）；坏文件拒收并保留旧数据。
    pub fn poll_files(&mut self, catalog_path: &Path, rules_path: &Path) -> bool {
        let mut reloaded = false;
        if let Some(cur) = stamp(rules_path) {
            if Some(cur) != self.rules_stamp {
                match self.rules_pending {
                    Some((p, since)) if p == cur && since.elapsed() >= Duration::from_millis(400) => {
                        self.rules_pending = None;
                        self.rules_stamp = Some(cur);
                        match Self::parse_rules(rules_path) {
                            Ok(new_rules) => {
                                self.rules = new_rules;
                                self.rebuild_indices();
                                self.last_error = None;
                                reloaded = true;
                            }
                            Err(e) => self.last_error = Some(e),
                        }
                    }
                    Some((p, _)) if p == cur => {}
                    _ => self.rules_pending = Some((cur, Instant::now())),
                }
            } else {
                self.rules_pending = None;
            }
        }
        if let Some(cur) = stamp(catalog_path) {
            if Some(cur) != self.catalog_stamp {
                match self.catalog_pending {
                    Some((p, since)) if p == cur && since.elapsed() >= Duration::from_millis(400) => {
                        self.catalog_pending = None;
                        self.catalog_stamp = Some(cur);
                        match Self::parse_catalog(catalog_path) {
                            Ok(new_entries) => {
                                self.entries = new_entries;
                                self.rebuild_indices();
                                self.last_error = None;
                                reloaded = true;
                            }
                            Err(e) => self.last_error = Some(e),
                        }
                    }
                    Some((p, _)) if p == cur => {}
                    _ => self.catalog_pending = Some((cur, Instant::now())),
                }
            } else {
                self.catalog_pending = None;
            }
        }
        reloaded
    }

    pub fn active_count(&self) -> usize {
        self.active.len()
    }

    pub fn active_slot(&self, lot: u32, entry: u8) -> Option<LotSlotVal> {
        self.active.get(&(lot, entry)).copied()
    }

    pub fn is_merge_subclass(&self, sub: &str) -> bool {
        self.merge_set.contains(sub)
    }

    pub fn subclass_for_item(&self, lot_cat: i32, base_id: i32) -> Option<&str> {
        self.item_subclasses.get(&(lot_cat, base_id)).map(String::as_str)
    }

    pub fn item_name(&self, lot_cat: i32, base_id: i32) -> String {
        self.item_names
            .get(&(lot_cat, base_id))
            .cloned()
            .unwrap_or_else(|| format!("cat{lot_cat}:{base_id}"))
    }

    /// 剧情支线刚需且会被 NPC 收走/校验的特殊非钥匙装备（永不随机、永不转卢恩）：
    /// - 孪生套装 4 件（`3:600000` 孪生头盔 / `3:600100` 孪生铠甲 / `3:600200` 孪生臂甲 / `3:600300` 孪生腿甲）：
    ///   交予希芙拉导水桥「D的弟弟」推进死眠少女菲雅支线并获取动作「内在律法」与「紧密孪生剑」，
    ///   交付时会从背包消耗整套 4 件，必须在任意周目固定点位（圆桌 D 尸体 / D 弟弟遗物）保留原物（工单 20261213-235455-e435b9）。
    #[inline]
    pub fn is_quest_required_equipment(lot_cat: i32, base_id: i32) -> bool {
        lot_cat == 3 && matches!(base_id, 600_000 | 600_100 | 600_200 | 600_300)
    }

    pub fn is_preserved_from_randomizer(&self, lot_cat: i32, base_id: i32) -> bool {
        if Self::is_quest_required_equipment(lot_cat, base_id) {
            return true;
        }
        if self.rules.randomizer.preserve_legendary_lots && is_legendary_item(lot_cat, base_id) {
            return true;
        }
        if self.rules.randomizer.preserve_spirit_ash_lots
            && lot_cat == 1
            && (is_spirit_ash_goods(base_id)
                || self.subclass_for_item(1, base_id) == Some("spiritAsh"))
        {
            return true;
        }
        let norm_custom = if base_id >= 1_000_000 {
            (base_id / 100) * 100
        } else {
            base_id
        };
        self.preserve_item_set.contains(&base_id) || self.preserve_item_set.contains(&norm_custom)
    }

    pub fn is_randomizer_active(&self, ng_cycle: u32) -> bool {
        self.rules.enabled
            && self.rules.randomizer.enabled
            && ng_cycle >= self.rules.randomizer.min_ng_cycle
            && self.ladder_tier_for(ng_cycle).is_some()
    }

    /// 校验当前 `conversion-rules.json` 的单写入宿主标识是否匹配 `caller`（空字符串视为默认 `"ngp-me3-host"`）。
    /// 用于从 `ngp_me3_host.dll` 向 `elden_ground_guide.dll` 平滑交接，防止双宿主同时写同一张 `ItemLotParam` 表。
    #[inline]
    pub fn is_owned_by(&self, caller: &str) -> bool {
        let raw = self.rules.host_owner.trim();
        let effective = if raw.is_empty() {
            DEFAULT_HOST_OWNER
        } else {
            raw
        };
        effective.eq_ignore_ascii_case(caller.trim())
    }

    /// 判定当前宿主是否同时满足「规则已启用 + 拥有单写入权」。
    #[inline]
    pub fn is_active_for_owner(&self, caller: &str) -> bool {
        self.rules.enabled && self.is_owned_by(caller)
    }

    pub fn ladder_tier_for(&self, ng_cycle: u32) -> Option<&ValueLadderTier> {
        self.rules
            .randomizer
            .value_ladder
            .iter()
            .filter(|t| t.min_cycle <= ng_cycle)
            .max_by_key(|t| t.min_cycle)
    }

    /// 供 live-status.json 展示随机替换前后示例（例如 `黄金卢恩【１】 -> 名刀月隐`）。
    pub fn randomizer_samples(&self, limit: usize) -> Vec<String> {
        let mut out = Vec::new();
        for e in &self.entries {
            if out.len() >= limit {
                break;
            }
            if let Some(val) = self.active.get(&(e.lot, e.entry)) {
                let norm_new = normalize_item_id(val.category, val.item_id);
                let norm_old = normalize_item_id(if e.category == 6 { 2 } else { e.category }, e.item_id);
                if val.category != e.category || norm_new != norm_old {
                    let new_name = self.item_name(val.category, norm_new);
                    out.push(format!(
                        "{}: {} -> {} x{} (cat={}/id={}/flag={})",
                        e.lot, e.zh, new_name, val.quantity, val.category, val.item_id, e.flag
                    ));
                }
            }
        }
        out
    }

    fn scaled_tier(&self, base: u32, ng_cycle: u32, top: u32) -> u32 {
        let max_c = self.rules.max_cycle_for_scaling;
        let n = ng_cycle.min(max_c);
        if base >= top {
            return top;
        }
        let delta = ((top - base) * n + max_c - 1) / max_c; // ceil((top - base) * n / max_c)
        (base + delta).min(top)
    }

    fn upgrade_tiered(&self, e: &CatalogEntry, ng_cycle: u32) -> Option<i32> {
        let keys: Vec<&str> = if e.class == "tiered_rune" {
            if !self.rules.tiered_rune_upgrade {
                return None;
            }
            vec!["goldenRune", "heroRune", "shadowRealmRune"]
        } else {
            self.rules
                .tiered_material_upgrade
                .iter()
                .filter_map(|(k, &on)| if on { Some(k.as_str()) } else { None })
                .collect()
        };
        for k in keys {
            if let Some(lad) = self.rules.ladders.get(k) {
                if let Some(pos) = lad.iter().position(|&id| id == e.item_id) {
                    let cur = (pos + 1) as u32;
                    let next = self.scaled_tier(cur, ng_cycle, lad.len() as u32);
                    if next != cur {
                        return lad.get((next - 1) as usize).copied();
                    }
                }
            }
        }
        None
    }

    fn target_goods(&self, e: &CatalogEntry, ng_cycle: u32) -> Option<i32> {
        let base = self.rules.base_tier.get(&e.subclass).copied().unwrap_or(3);
        let t13 = self.scaled_tier(base, ng_cycle, 13);
        let mut key = self
            .rules
            .target_by_subclass
            .get(&e.subclass)
            .or_else(|| self.rules.target_by_subclass.get("default"))
            .map(String::as_str)
            .unwrap_or("goldenRune");
        if key == "goldenRune" && e.dlc {
            key = "shadowRealmRune";
        }
        let lad = self.rules.ladders.get(key)?;
        if lad.is_empty() {
            return None;
        }
        let k = ((t13 * lad.len() as u32 + 12) / 13).clamp(1, lad.len() as u32);
        lad.get((k - 1) as usize).copied()
    }

    /// 汇总背包 + 木箱 + 虚空军火库的真实持有份数。
    #[inline]
    fn total_real_copies(
        cat: i32,
        base_id: i32,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
    ) -> u32 {
        owned
            .get(&(cat, base_id))
            .copied()
            .unwrap_or(0)
            .saturating_add(vault_counts.get(&(cat, base_id)).copied().unwrap_or(0))
    }

    fn parse_vault_counts(vault_banked: Option<&BTreeMap<String, u32>>) -> HashMap<(i32, i32), u32> {
        let mut out = HashMap::new();
        let Some(map) = vault_banked else {
            return out;
        };
        for (k, &v) in map {
            if v == 0 {
                continue;
            }
            if let Some((cs, ids)) = k.split_once(':') {
                if let (Ok(cat), Ok(id)) = (cs.parse::<i32>(), ids.parse::<i32>()) {
                    let norm_cat = if cat == 6 { 2 } else { cat };
                    let norm_id = normalize_item_id(norm_cat, id);
                    *out.entry((norm_cat, norm_id)).or_insert(0) += v;
                }
            }
        }
        out
    }

    fn compute_surplus_summary(
        &self,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
    ) -> SurplusSummary {
        let mut s = SurplusSummary::default();
        let mut seen: HashSet<(i32, i32)> = HashSet::with_capacity(owned.len() + vault_counts.len());
        for &(cat, base_id) in owned.keys().chain(vault_counts.keys()) {
            if !seen.insert((cat, base_id)) {
                continue;
            }
            let total = Self::total_real_copies(cat, base_id, owned, vault_counts);
            if total == 0 {
                continue;
            }
            let extra = total.saturating_sub(1);
            match cat {
                2 if !is_ammo_weapon_id(base_id) => {
                    if is_shield_weapon_id(base_id) {
                        s.has_any_defense_gear = true;
                        s.shields = s.shields.saturating_add(extra);
                    } else {
                        s.weapons = s.weapons.saturating_add(extra);
                    }
                }
                3 => {
                    s.has_any_defense_gear = true;
                    s.armors = s.armors.saturating_add(extra);
                }
                4 => {
                    s.talismans = s.talismans.saturating_add(extra);
                }
                5 => {
                    s.arts_and_spells = s.arts_and_spells.saturating_add(extra);
                }
                1 => {
                    if is_spirit_ash_goods(base_id)
                        || self.subclass_for_item(1, base_id) == Some("spiritAsh")
                    {
                        s.spirit_ashes = s.spirit_ashes.saturating_add(extra);
                    } else if self.subclass_for_item(1, base_id) == Some("spell") {
                        s.arts_and_spells = s.arts_and_spells.saturating_add(extra);
                    }
                }
                _ => {}
            }
        }
        s
    }

    fn parse_key_counts(map: &BTreeMap<String, u32>) -> HashMap<(i32, i32), u32> {
        let mut out = HashMap::with_capacity(map.len());
        for (k, &cnt) in map {
            if cnt == 0 {
                continue;
            }
            if let Some((c_str, id_str)) = k.split_once(':') {
                if let (Ok(c), Ok(id)) = (c_str.parse::<i32>(), id_str.parse::<i32>()) {
                    let e = out.entry((c, id)).or_insert(0u32);
                    *e = (*e).saturating_add(cnt);
                }
            }
        }
        out
    }

    /// 预计算单子池的资格布尔表（每次 `compute_desired_with_state` 仅建表 1 次，
    /// 将 4,928 × 1,000 次 `format! + BTreeMap` 查找的 550ms 卡顿压缩至 <1ms，且哈希步进输出 100% 位级等价！）。
    fn build_precomputed_subpool<'a>(
        entries: &'a [RefinePoolEntry],
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        merge_counts: &HashMap<(i32, i32), u32>,
        max_ref: u32,
        restock_floor: u32,
    ) -> PrecomputedSubpool<'a> {
        let n = entries.len();
        let mut only_owned_ok = Vec::with_capacity(n);
        let mut prefer_owned_ok = Vec::with_capacity(n);
        let mut elig_ok = Vec::with_capacity(n);
        let mut any_only_owned = false;
        let mut any_prefer_owned = false;
        let mut any_elig = false;
        let floor_min1 = restock_floor.max(1);
        for cand in entries {
            let have = Self::total_real_copies(cand.category, cand.item_id, owned, vault_counts);
            let real_surplus = have.saturating_sub(1);
            let ledger_extra = merge_counts
                .get(&(cand.category, cand.item_id))
                .copied()
                .unwrap_or(0);
            let eligible =
                real_surplus < restock_floor || real_surplus.max(ledger_extra) < max_ref;
            let oo = have >= 1 && real_surplus < floor_min1;
            let po = have >= 1 && eligible;
            any_only_owned |= oo;
            any_prefer_owned |= po;
            any_elig |= eligible;
            only_owned_ok.push(oo);
            prefer_owned_ok.push(po);
            elig_ok.push(eligible);
        }
        PrecomputedSubpool {
            entries,
            only_owned_ok,
            any_only_owned,
            prefer_owned_ok,
            any_prefer_owned,
            elig_ok,
            any_elig,
        }
    }

    fn build_precomputed_tier_cache<'a>(
        &'a self,
        tier: &'a ValueLadderTier,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        capped: Option<&HashSet<(i32, i32)>>,
    ) -> PrecomputedTierCache<'a> {
        let cfg = &self.rules.randomizer;
        let top_mat_avail: Vec<i32> = cfg
            .top_material_ids
            .iter()
            .copied()
            .filter(|&id| !is_item_capped(1, id, capped))
            .collect();
        let high_mat_avail: Vec<i32> = cfg
            .high_material_ids
            .iter()
            .copied()
            .filter(|&id| !is_item_capped(1, id, capped))
            .collect();

        let build_rune_lists = |key: &str| -> (Vec<i32>, Vec<i32>) {
            let Some(lad) = self.rules.ladders.get(key) else {
                return (Vec::new(), Vec::new());
            };
            if lad.is_empty() {
                return (Vec::new(), Vec::new());
            }
            let n = lad.len();
            let lo = (((n - 1) as u32 * tier.rune_min_pct.min(100)) / 100) as usize;
            let hi = ((((n - 1) as u32 * tier.rune_max_pct.min(100)) + 99) / 100)
                .min((n - 1) as u32) as usize;
            let (lo, hi) = if lo <= hi { (lo, hi) } else { (hi, lo) };
            let in_range: Vec<i32> = lad[lo..=hi]
                .iter()
                .copied()
                .filter(|&id| !is_item_capped(1, id, capped))
                .collect();
            let all: Vec<i32> = lad
                .iter()
                .copied()
                .filter(|&id| !is_item_capped(1, id, capped))
                .collect();
            (in_range, all)
        };
        let (golden_in_range, golden_all) = build_rune_lists("goldenRune");
        let (shadow_in_range, shadow_all) = build_rune_lists("shadowRealmRune");

        let owns_marika_blessing =
            Self::total_real_copies(1, 2_000_900, owned, vault_counts) >= 1;
        let rune_arc_low = Self::total_real_copies(1, 190, owned, vault_counts)
            < cfg.rune_arc_low_threshold;
        let eligible = |s: &&RareConsumableSpec| {
            !(owns_marika_blessing && s.item_id == 2_000_900)
                && !is_item_capped(1, s.item_id, capped)
        };
        let filtered: Vec<&RareConsumableSpec> = cfg
            .rare_consumable_pool
            .iter()
            .filter(|s| s.tier >= tier.rare_min_tier && eligible(s))
            .collect();
        let rare_active: Vec<&RareConsumableSpec> = if !filtered.is_empty() {
            filtered
        } else {
            cfg.rare_consumable_pool.iter().filter(eligible).collect()
        };
        let mut rare_weights = Vec::with_capacity(rare_active.len());
        let mut rare_total_w = 0u32;
        for s in &rare_active {
            let w = 1 + if s.item_id == 190 && rune_arc_low {
                cfg.rune_arc_low_bonus_weight
            } else {
                0
            };
            rare_weights.push(w);
            rare_total_w = rare_total_w.saturating_add(w);
        }

        PrecomputedTierCache {
            tier,
            top_mat_avail,
            high_mat_avail,
            golden_in_range,
            golden_all,
            shadow_in_range,
            shadow_all,
            rare_active,
            rare_weights,
            rare_total_w,
        }
    }

    #[inline]
    fn pick_from_precomputed_subpool(
        sp: &PrecomputedSubpool<'_>,
        h_pick: u64,
        prefer_owned: bool,
        only_owned: bool,
    ) -> Option<LotSlotVal> {
        let len = sp.entries.len();
        if len == 0 {
            return None;
        }
        if only_owned && !sp.any_only_owned {
            return None;
        }
        if !only_owned && !sp.any_elig {
            return None;
        }
        let start = (h_pick as usize) % len;
        let stride = {
            let mut s = ((h_pick >> 16) as usize % len).max(1);
            if gcd(s, len) != 1 {
                s = 1;
            }
            s
        };
        if only_owned {
            for step in 0..len {
                let idx = (start + step * stride) % len;
                if sp.only_owned_ok[idx] {
                    let cand = &sp.entries[idx];
                    return Some(LotSlotVal {
                        item_id: cand.item_id,
                        category: cand.category,
                        quantity: 1,
                    });
                }
            }
            return None;
        }
        if prefer_owned && sp.any_prefer_owned {
            for step in 0..len {
                let idx = (start + step * stride) % len;
                if sp.prefer_owned_ok[idx] {
                    let cand = &sp.entries[idx];
                    return Some(LotSlotVal {
                        item_id: cand.item_id,
                        category: cand.category,
                        quantity: 1,
                    });
                }
            }
        }
        for step in 0..len {
            let idx = (start + step * stride) % len;
            if sp.elig_ok[idx] {
                let cand = &sp.entries[idx];
                return Some(LotSlotVal {
                    item_id: cand.item_id,
                    category: cand.category,
                    quantity: 1,
                });
            }
        }
        None
    }

    fn roll_refineable_gear_fast(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        pools: &PrecomputedGearPools<'_>,
        surplus: SurplusSummary,
    ) -> Option<LotSlotVal> {
        if pools.refine_all.entries.is_empty() {
            return None;
        }
        let cfg = &self.rules.randomizer;
        let h_sub = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0x50B_007);
        let h_pick = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xA11CE_001);
        let h_bias = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xB1A5_002);
        let prefer_owned = pools.has_any_owned && ((h_bias % 100) as u32) < cfg.owned_refine_bias_pct;

        let boost = cfg.shortage_boost_multiplier.clamp(1, 4);
        let sw = &cfg.gear_subpool_weights;
        let thr = &cfg.shortage_thresholds;

        let w_wep = if pools.weapons.entries.is_empty() {
            0
        } else if surplus.weapons < thr.weapons {
            sw.weapons.saturating_mul(boost)
        } else {
            sw.weapons
        };
        let w_shd = if pools.shields.entries.is_empty() {
            0
        } else if surplus.shields < thr.shields {
            sw.shields.saturating_mul(boost)
        } else {
            sw.shields
        };
        let w_tal = if pools.talismans.entries.is_empty() {
            0
        } else if surplus.talismans < thr.talismans {
            sw.talismans.saturating_mul(boost)
        } else {
            sw.talismans
        };
        let w_ash = if pools.spirit_ashes.entries.is_empty() {
            0
        } else if surplus.spirit_ashes < thr.spirit_ashes {
            sw.spirit_ashes.saturating_mul(boost)
        } else {
            sw.spirit_ashes
        };
        let w_art = if pools.arts_spells.entries.is_empty() {
            0
        } else if surplus.arts_and_spells < thr.arts_and_spells {
            sw.arts_and_spells.saturating_mul(boost)
        } else {
            sw.arts_and_spells
        };
        let w_arm = if surplus.has_any_defense_gear
            && surplus.shields.saturating_add(surplus.armors)
                < thr.armor_emergency_shields_plus_armor
            && !pools.armor_restock.entries.is_empty()
        {
            cfg.armor_emergency_weight
        } else {
            0
        };

        let sub_total = w_wep + w_shd + w_tal + w_ash + w_art + w_arm;
        if sub_total > 0 {
            let r = (h_sub % (sub_total as u64)) as u32;
            let (chosen_pool, only_owned) = if r < w_wep {
                (&pools.weapons, false)
            } else if r < w_wep + w_shd {
                (&pools.shields, false)
            } else if r < w_wep + w_shd + w_tal {
                (&pools.talismans, false)
            } else if r < w_wep + w_shd + w_tal + w_ash {
                (&pools.spirit_ashes, false)
            } else if r < w_wep + w_shd + w_tal + w_ash + w_art {
                (&pools.arts_spells, false)
            } else {
                (&pools.armor_restock, true)
            };
            if let Some(v) =
                Self::pick_from_precomputed_subpool(chosen_pool, h_pick, prefer_owned, only_owned)
            {
                return Some(v);
            }
        }
        Self::pick_from_precomputed_subpool(&pools.refine_all, h_pick, prefer_owned, false)
    }

    #[inline]
    fn roll_top_material_fast(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tc: &PrecomputedTierCache<'_>,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        let cfg = &self.rules.randomizer;
        let h = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0x5704E_003 ^ salt_mix);
        let use_top = !cfg.top_material_ids.is_empty()
            && (((h % 100) as u32) < tc.tier.top_stone_pct || cfg.high_material_ids.is_empty());
        let (primary, secondary) = if use_top {
            (&tc.top_mat_avail[..], &tc.high_mat_avail[..])
        } else {
            (&tc.high_mat_avail[..], &tc.top_mat_avail[..])
        };
        let avail = if !primary.is_empty() { primary } else { secondary };
        if avail.is_empty() {
            return None;
        }
        let idx = ((h >> 12) as usize) % avail.len();
        Some(LotSlotVal {
            item_id: avail[idx],
            category: 1,
            quantity: tc.tier.material_qty.clamp(1, 5),
        })
    }

    #[inline]
    fn roll_high_rune_fast(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tc: &PrecomputedTierCache<'_>,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        let (in_range, all) = if e.dlc {
            (&tc.shadow_in_range[..], &tc.shadow_all[..])
        } else {
            (&tc.golden_in_range[..], &tc.golden_all[..])
        };
        let avail = if !in_range.is_empty() { in_range } else { all };
        if avail.is_empty() {
            return None;
        }
        let h = slot_hash(
            self.rules.randomizer.seed_salt,
            ng_cycle,
            e.lot,
            e.entry,
            0x204E_004 ^ salt_mix,
        );
        let idx = (h as usize) % avail.len();
        Some(LotSlotVal {
            item_id: avail[idx],
            category: 1,
            quantity: 1,
        })
    }

    #[inline]
    fn roll_rare_consumable_fast(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tc: &PrecomputedTierCache<'_>,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        if tc.rare_active.is_empty() {
            return None;
        }
        let cfg = &self.rules.randomizer;
        let h = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xC045_005 ^ salt_mix);
        let mut pick = (h % (tc.rare_total_w.max(1) as u64)) as u32;
        let mut spec = tc.rare_active[0];
        for (i, cand) in tc.rare_active.iter().enumerate() {
            let w = tc.rare_weights[i];
            if pick < w {
                spec = cand;
                break;
            }
            pick -= w;
        }
        let qty = if let Some(spec_min) = spec.min_qty {
            let qmin = spec_min.max(1);
            let qmax = spec.max_qty.max(qmin);
            qmin + (((h >> 16) as u8) % (qmax - qmin + 1))
        } else {
            let qmin = tc.tier.consumable_qty_min.max(1);
            let qmax = tc.tier.consumable_qty_max.max(qmin);
            let raw_qty = qmin + (((h >> 16) as u8) % (qmax - qmin + 1));
            raw_qty.min(spec.max_qty.max(1)).max(1)
        };
        Some(LotSlotVal {
            item_id: spec.item_id,
            category: 1,
            quantity: qty,
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn roll_random_reward_fast(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tc: &PrecomputedTierCache<'_>,
        pools: &PrecomputedGearPools<'_>,
        surplus: SurplusSummary,
        min_base_stat: u32,
        force_gear_boost: bool,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        let cfg = &self.rules.randomizer;
        let tier = tc.tier;
        let mut w_gear = if force_gear_boost {
            tier.weight_refineable_gear.saturating_add(25)
        } else {
            tier.weight_refineable_gear
        };
        let mut w_mat = tier.weight_top_material;
        let mut w_rune = tier.weight_high_rune;
        let mut w_cons = tier.weight_rare_consumable;

        if cfg.high_rune_reduce_min_stat > 0
            && min_base_stat >= cfg.high_rune_reduce_min_stat
            && w_rune > cfg.high_rune_weight_after_cap
        {
            let saved = w_rune - cfg.high_rune_weight_after_cap;
            w_rune = cfg.high_rune_weight_after_cap;
            let to_gear = saved / 2;
            let to_mat = saved / 4;
            let to_cons = saved.saturating_sub(to_gear + to_mat);
            w_gear = w_gear.saturating_add(to_gear);
            w_mat = w_mat.saturating_add(to_mat);
            w_cons = w_cons.saturating_add(to_cons);
        }

        let total = w_gear + w_mat + w_rune + w_cons;
        if total == 0 {
            return None;
        }
        let h = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xB0C4_000 ^ salt_mix);
        let roll = (h % (total as u64)) as u32;
        if roll < w_gear {
            if let Some(v) = self.roll_refineable_gear_fast(e, ng_cycle, pools, surplus) {
                return Some(v);
            }
            return self
                .roll_top_material_fast(e, ng_cycle, tc, salt_mix)
                .or_else(|| self.roll_rare_consumable_fast(e, ng_cycle, tc, salt_mix))
                .or_else(|| self.roll_high_rune_fast(e, ng_cycle, tc, salt_mix));
        }
        if roll < w_gear + w_mat {
            return self
                .roll_top_material_fast(e, ng_cycle, tc, salt_mix)
                .or_else(|| self.roll_rare_consumable_fast(e, ng_cycle, tc, salt_mix))
                .or_else(|| self.roll_high_rune_fast(e, ng_cycle, tc, salt_mix))
                .or_else(|| self.roll_refineable_gear_fast(e, ng_cycle, pools, surplus));
        }
        if roll < w_gear + w_mat + w_rune {
            return self
                .roll_high_rune_fast(e, ng_cycle, tc, salt_mix)
                .or_else(|| self.roll_top_material_fast(e, ng_cycle, tc, salt_mix))
                .or_else(|| self.roll_rare_consumable_fast(e, ng_cycle, tc, salt_mix))
                .or_else(|| self.roll_refineable_gear_fast(e, ng_cycle, pools, surplus));
        }
        self.roll_rare_consumable_fast(e, ng_cycle, tc, salt_mix)
            .or_else(|| self.roll_top_material_fast(e, ng_cycle, tc, salt_mix))
            .or_else(|| self.roll_high_rune_fast(e, ng_cycle, tc, salt_mix))
            .or_else(|| self.roll_refineable_gear_fast(e, ng_cycle, pools, surplus))
    }

    fn roll_uncapped_shared_template_fast(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tc: Option<&PrecomputedTierCache<'_>>,
        capped: Option<&HashSet<(i32, i32)>>,
    ) -> Option<LotSlotVal> {
        let ladder_keys: &[&str] = if e.class == "tiered_rune" {
            &["goldenRune", "heroRune", "shadowRealmRune"]
        } else {
            &["smithingStone", "somberStone", "graveGlovewort", "ghostGlovewort"]
        };
        for &k in ladder_keys {
            if let Some(lad) = self.rules.ladders.get(k) {
                if lad.contains(&e.item_id) {
                    if let Some(&id) = lad.iter().rev().find(|&&id| !is_item_capped(1, id, capped)) {
                        return Some(LotSlotVal {
                            item_id: id,
                            category: 1,
                            quantity: e.quantity.max(1),
                        });
                    }
                }
            }
        }
        let tc = tc?;
        self.roll_rare_consumable_fast(e, ng_cycle, tc, 0xF011_000)
            .or_else(|| self.roll_top_material_fast(e, ng_cycle, tc, 0xF011_000))
            .or_else(|| self.roll_high_rune_fast(e, ng_cycle, tc, 0xF011_000))
    }

    #[allow(dead_code)]
    fn current_refine_level(
        &self,
        cat: i32,
        base_id: i32,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        merge_pickups: &BTreeMap<String, u32>,
    ) -> u32 {
        let inv_extra = Self::total_real_copies(cat, base_id, owned, vault_counts).saturating_sub(1);
        let ledger_extra = merge_pickups
            .get(&format!("{cat}:{base_id}"))
            .copied()
            .unwrap_or(0);
        inv_extra.max(ledger_extra)
    }

    /// 军火库补货判定：未满精炼上限，或真实多余副本（背包+木箱+虚空仓-1）低于补货底线时均允许刷出。
    #[allow(dead_code)]
    #[inline]
    fn is_gear_eligible(
        &self,
        cat: i32,
        base_id: i32,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        merge_pickups: &BTreeMap<String, u32>,
        max_ref: u32,
        restock_floor: u32,
    ) -> bool {
        let real_surplus =
            Self::total_real_copies(cat, base_id, owned, vault_counts).saturating_sub(1);
        if real_surplus < restock_floor {
            return true;
        }
        self.current_refine_level(cat, base_id, owned, vault_counts, merge_pickups) < max_ref
    }

    #[allow(dead_code)]
    fn pick_from_subpool(
        &self,
        pool: &[RefinePoolEntry],
        h_pick: u64,
        prefer_owned: bool,
        only_owned: bool,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        merge_pickups: &BTreeMap<String, u32>,
        max_ref: u32,
        restock_floor: u32,
    ) -> Option<LotSlotVal> {
        let len = pool.len();
        if len == 0 {
            return None;
        }
        let start = (h_pick as usize) % len;
        let stride = {
            let mut s = ((h_pick >> 16) as usize % len).max(1);
            if gcd(s, len) != 1 {
                s = 1;
            }
            s
        };

        if prefer_owned || only_owned {
            for step in 0..len {
                let cand = &pool[(start + step * stride) % len];
                let have = Self::total_real_copies(cand.category, cand.item_id, owned, vault_counts);
                let real_surplus = have.saturating_sub(1);
                let ok = if only_owned {
                    have >= 1 && real_surplus < restock_floor.max(1)
                } else {
                    have >= 1
                        && self.is_gear_eligible(
                            cand.category,
                            cand.item_id,
                            owned,
                            vault_counts,
                            merge_pickups,
                            max_ref,
                            restock_floor,
                        )
                };
                if ok {
                    return Some(LotSlotVal {
                        item_id: cand.item_id,
                        category: cand.category,
                        quantity: 1,
                    });
                }
            }
            if only_owned {
                return None;
            }
        }

        for step in 0..len {
            let cand = &pool[(start + step * stride) % len];
            if self.is_gear_eligible(
                cand.category,
                cand.item_id,
                owned,
                vault_counts,
                merge_pickups,
                max_ref,
                restock_floor,
            ) {
                return Some(LotSlotVal {
                    item_id: cand.item_id,
                    category: cand.category,
                    quantity: 1,
                });
            }
        }
        None
    }

    #[allow(dead_code)]
    fn roll_refineable_gear(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        merge_pickups: &BTreeMap<String, u32>,
        surplus: SurplusSummary,
    ) -> Option<LotSlotVal> {
        if self.refine_pool.is_empty() {
            return None;
        }
        let cfg = &self.rules.randomizer;
        let max_ref = cfg.max_refine_per_item.max(1);
        let restock_floor = cfg.arsenal_restock_floor;
        let h_sub = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0x50B_007);
        let h_pick = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xA11CE_001);
        let h_bias = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xB1A5_002);
        let has_any_owned = !owned.is_empty() || !vault_counts.is_empty();
        let prefer_owned = has_any_owned && ((h_bias % 100) as u32) < cfg.owned_refine_bias_pct;

        let boost = cfg.shortage_boost_multiplier.clamp(1, 4);
        let sw = &cfg.gear_subpool_weights;
        let thr = &cfg.shortage_thresholds;

        let w_wep = if self.pool_weapons.is_empty() {
            0
        } else if surplus.weapons < thr.weapons {
            sw.weapons.saturating_mul(boost)
        } else {
            sw.weapons
        };
        let w_shd = if self.pool_shields.is_empty() {
            0
        } else if surplus.shields < thr.shields {
            sw.shields.saturating_mul(boost)
        } else {
            sw.shields
        };
        let w_tal = if self.pool_talismans.is_empty() {
            0
        } else if surplus.talismans < thr.talismans {
            sw.talismans.saturating_mul(boost)
        } else {
            sw.talismans
        };
        let w_ash = if self.pool_spirit_ashes.is_empty() {
            0
        } else if surplus.spirit_ashes < thr.spirit_ashes {
            sw.spirit_ashes.saturating_mul(boost)
        } else {
            sw.spirit_ashes
        };
        let w_art = if self.pool_arts_spells.is_empty() {
            0
        } else if surplus.arts_and_spells < thr.arts_and_spells {
            sw.arts_and_spells.saturating_mul(boost)
        } else {
            sw.arts_and_spells
        };
        // 防具应急补给：仅当玩家已拥有防具/盾牌且多余盾+多余防具总和跌破应急水位时按需补发已有防具，绝不污染常规跑图
        let w_arm = if surplus.has_any_defense_gear
            && surplus.shields.saturating_add(surplus.armors)
                < thr.armor_emergency_shields_plus_armor
            && !self.armor_restock_pool.is_empty()
        {
            cfg.armor_emergency_weight
        } else {
            0
        };

        let sub_total = w_wep + w_shd + w_tal + w_ash + w_art + w_arm;
        if sub_total > 0 {
            let r = (h_sub % (sub_total as u64)) as u32;
            let (chosen_pool, only_owned) = if r < w_wep {
                (&self.pool_weapons[..], false)
            } else if r < w_wep + w_shd {
                (&self.pool_shields[..], false)
            } else if r < w_wep + w_shd + w_tal {
                (&self.pool_talismans[..], false)
            } else if r < w_wep + w_shd + w_tal + w_ash {
                (&self.pool_spirit_ashes[..], false)
            } else if r < w_wep + w_shd + w_tal + w_ash + w_art {
                (&self.pool_arts_spells[..], false)
            } else {
                (&self.armor_restock_pool[..], true)
            };
            if let Some(v) = self.pick_from_subpool(
                chosen_pool,
                h_pick,
                prefer_owned,
                only_owned,
                owned,
                vault_counts,
                merge_pickups,
                max_ref,
                restock_floor,
            ) {
                return Some(v);
            }
        }

        // 若命中的子池全部已满精炼且库存充足，回退到全装备池检索
        self.pick_from_subpool(
            &self.refine_pool,
            h_pick,
            prefer_owned,
            false,
            owned,
            vault_counts,
            merge_pickups,
            max_ref,
            restock_floor,
        )
    }

    #[allow(dead_code)]
    fn roll_top_material(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tier: &ValueLadderTier,
        capped: Option<&HashSet<(i32, i32)>>,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        let cfg = &self.rules.randomizer;
        let h = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0x5704E_003 ^ salt_mix);
        let use_top = !cfg.top_material_ids.is_empty()
            && (((h % 100) as u32) < tier.top_stone_pct || cfg.high_material_ids.is_empty());
        let (primary, secondary) = if use_top {
            (&cfg.top_material_ids, &cfg.high_material_ids)
        } else {
            (&cfg.high_material_ids, &cfg.top_material_ids)
        };
        let avail_primary: Vec<i32> = primary
            .iter()
            .copied()
            .filter(|&id| !is_item_capped(1, id, capped))
            .collect();
        let avail = if !avail_primary.is_empty() {
            avail_primary
        } else {
            secondary
                .iter()
                .copied()
                .filter(|&id| !is_item_capped(1, id, capped))
                .collect()
        };
        if avail.is_empty() {
            return None;
        }
        let idx = ((h >> 12) as usize) % avail.len();
        Some(LotSlotVal {
            item_id: avail[idx],
            category: 1,
            quantity: tier.material_qty.clamp(1, 5),
        })
    }

    #[allow(dead_code)]
    fn roll_high_rune(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tier: &ValueLadderTier,
        capped: Option<&HashSet<(i32, i32)>>,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        let key = if e.dlc { "shadowRealmRune" } else { "goldenRune" };
        let lad = self.rules.ladders.get(key)?;
        if lad.is_empty() {
            return None;
        }
        let n = lad.len();
        let lo = (((n - 1) as u32 * tier.rune_min_pct.min(100)) / 100) as usize;
        let hi = ((((n - 1) as u32 * tier.rune_max_pct.min(100)) + 99) / 100)
            .min((n - 1) as u32) as usize;
        let (lo, hi) = if lo <= hi { (lo, hi) } else { (hi, lo) };
        let h = slot_hash(
            self.rules.randomizer.seed_salt,
            ng_cycle,
            e.lot,
            e.entry,
            0x204E_004 ^ salt_mix,
        );
        let in_range: Vec<i32> = lad[lo..=hi]
            .iter()
            .copied()
            .filter(|&id| !is_item_capped(1, id, capped))
            .collect();
        let avail = if !in_range.is_empty() {
            in_range
        } else {
            lad.iter()
                .copied()
                .filter(|&id| !is_item_capped(1, id, capped))
                .collect()
        };
        if avail.is_empty() {
            return None;
        }
        let idx = (h as usize) % avail.len();
        Some(LotSlotVal {
            item_id: avail[idx],
            category: 1,
            quantity: 1,
        })
    }

    #[allow(dead_code)]
    fn roll_rare_consumable(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tier: &ValueLadderTier,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        capped: Option<&HashSet<(i32, i32)>>,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        let cfg = &self.rules.randomizer;
        if cfg.rare_consumable_pool.is_empty() {
            return None;
        }
        // 玛莉卡的赐福(2000900)携带上限为 1，已持有时自动避开；同时自动避开任意已达背包+木箱硬上限的消耗品
        let owns_marika_blessing =
            Self::total_real_copies(1, 2_000_900, owned, vault_counts) >= 1;
        let rune_arc_low = Self::total_real_copies(1, 190, owned, vault_counts)
            < cfg.rune_arc_low_threshold;
        let eligible = |s: &&RareConsumableSpec| {
            !(owns_marika_blessing && s.item_id == 2_000_900)
                && !is_item_capped(1, s.item_id, capped)
        };
        let filtered: Vec<&RareConsumableSpec> = cfg
            .rare_consumable_pool
            .iter()
            .filter(|s| s.tier >= tier.rare_min_tier && eligible(s))
            .collect();
        let fallback: Vec<&RareConsumableSpec> = cfg
            .rare_consumable_pool
            .iter()
            .filter(eligible)
            .collect();
        let active_list: Vec<&RareConsumableSpec> = if !filtered.is_empty() {
            filtered
        } else if !fallback.is_empty() {
            fallback
        } else {
            return None;
        };
        let h = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xC045_005 ^ salt_mix);
        let weight_of = |s: &RareConsumableSpec| -> u32 {
            1 + if s.item_id == 190 && rune_arc_low {
                cfg.rune_arc_low_bonus_weight
            } else {
                0
            }
        };
        let total_w: u32 = active_list.iter().map(|s| weight_of(s)).sum();
        let mut pick = (h % (total_w.max(1) as u64)) as u32;
        let mut spec = active_list[0];
        for cand in &active_list {
            let w = weight_of(cand);
            if pick < w {
                spec = cand;
                break;
            }
            pick -= w;
        }
        let qty = if let Some(spec_min) = spec.min_qty {
            let qmin = spec_min.max(1);
            let qmax = spec.max_qty.max(qmin);
            qmin + (((h >> 16) as u8) % (qmax - qmin + 1))
        } else {
            let qmin = tier.consumable_qty_min.max(1);
            let qmax = tier.consumable_qty_max.max(qmin);
            let raw_qty = qmin + (((h >> 16) as u8) % (qmax - qmin + 1));
            raw_qty.min(spec.max_qty.max(1)).max(1)
        };
        Some(LotSlotVal {
            item_id: spec.item_id,
            category: 1,
            quantity: qty,
        })
    }

    #[allow(dead_code)]
    #[allow(clippy::too_many_arguments)]
    fn roll_random_reward(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tier: &ValueLadderTier,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        merge_pickups: &BTreeMap<String, u32>,
        surplus: SurplusSummary,
        min_base_stat: u32,
        force_gear_boost: bool,
        capped: Option<&HashSet<(i32, i32)>>,
        salt_mix: u64,
    ) -> Option<LotSlotVal> {
        let cfg = &self.rules.randomizer;
        let mut w_gear = if force_gear_boost {
            tier.weight_refineable_gear.saturating_add(25)
        } else {
            tier.weight_refineable_gear
        };
        let mut w_mat = tier.weight_top_material;
        let mut w_rune = tier.weight_high_rune;
        let mut w_cons = tier.weight_rare_consumable;

        // 仅在「水桶号全部 8 项基础属性 >= 60」达成软上限后降低卢恩权重，
        // 并将省出的权重自动转入装备(50%) / 古龙岩铃兰(25%) / 稀有消耗品与投掷弹药(25%)。
        if cfg.high_rune_reduce_min_stat > 0
            && min_base_stat >= cfg.high_rune_reduce_min_stat
            && w_rune > cfg.high_rune_weight_after_cap
        {
            let saved = w_rune - cfg.high_rune_weight_after_cap;
            w_rune = cfg.high_rune_weight_after_cap;
            let to_gear = saved / 2;
            let to_mat = saved / 4;
            let to_cons = saved.saturating_sub(to_gear + to_mat);
            w_gear = w_gear.saturating_add(to_gear);
            w_mat = w_mat.saturating_add(to_mat);
            w_cons = w_cons.saturating_add(to_cons);
        }

        let total = w_gear + w_mat + w_rune + w_cons;
        if total == 0 {
            return None;
        }
        let h = slot_hash(cfg.seed_salt, ng_cycle, e.lot, e.entry, 0xB0C4_000 ^ salt_mix);
        let roll = (h % (total as u64)) as u32;
        if roll < w_gear {
            if let Some(v) =
                self.roll_refineable_gear(e, ng_cycle, owned, vault_counts, merge_pickups, surplus)
            {
                return Some(v);
            }
            return self
                .roll_top_material(e, ng_cycle, tier, capped, salt_mix)
                .or_else(|| self.roll_rare_consumable(e, ng_cycle, tier, owned, vault_counts, capped, salt_mix))
                .or_else(|| self.roll_high_rune(e, ng_cycle, tier, capped, salt_mix));
        }
        if roll < w_gear + w_mat {
            return self
                .roll_top_material(e, ng_cycle, tier, capped, salt_mix)
                .or_else(|| self.roll_rare_consumable(e, ng_cycle, tier, owned, vault_counts, capped, salt_mix))
                .or_else(|| self.roll_high_rune(e, ng_cycle, tier, capped, salt_mix))
                .or_else(|| self.roll_refineable_gear(e, ng_cycle, owned, vault_counts, merge_pickups, surplus));
        }
        if roll < w_gear + w_mat + w_rune {
            return self
                .roll_high_rune(e, ng_cycle, tier, capped, salt_mix)
                .or_else(|| self.roll_top_material(e, ng_cycle, tier, capped, salt_mix))
                .or_else(|| self.roll_rare_consumable(e, ng_cycle, tier, owned, vault_counts, capped, salt_mix))
                .or_else(|| self.roll_refineable_gear(e, ng_cycle, owned, vault_counts, merge_pickups, surplus));
        }
        self.roll_rare_consumable(e, ng_cycle, tier, owned, vault_counts, capped, salt_mix)
            .or_else(|| self.roll_top_material(e, ng_cycle, tier, capped, salt_mix))
            .or_else(|| self.roll_high_rune(e, ng_cycle, tier, capped, salt_mix))
            .or_else(|| self.roll_refineable_gear(e, ng_cycle, owned, vault_counts, merge_pickups, surplus))
    }

    /// 针对 `flag == 0` 的共享模板槽位（墙矿/发光骷髅头），当原阶梯目标已满时优先在同阶梯找未满替代品，
    /// 若整条阶梯皆满则降级到未满随机消耗品/顶级素材/高阶卢恩。
    #[allow(dead_code)]
    fn roll_uncapped_shared_template(
        &self,
        e: &CatalogEntry,
        ng_cycle: u32,
        tier: Option<&ValueLadderTier>,
        owned: &HashMap<(i32, i32), u32>,
        vault_counts: &HashMap<(i32, i32), u32>,
        capped: Option<&HashSet<(i32, i32)>>,
    ) -> Option<LotSlotVal> {
        let ladder_keys: Vec<&str> = if e.class == "tiered_rune" {
            vec!["goldenRune", "heroRune", "shadowRealmRune"]
        } else {
            vec!["smithingStone", "somberStone", "graveGlovewort", "ghostGlovewort"]
        };
        for k in ladder_keys {
            if let Some(lad) = self.rules.ladders.get(k) {
                if lad.contains(&e.item_id) {
                    if let Some(&id) = lad.iter().rev().find(|&&id| !is_item_capped(1, id, capped)) {
                        return Some(LotSlotVal {
                            item_id: id,
                            category: 1,
                            quantity: e.quantity.max(1),
                        });
                    }
                }
            }
        }
        let fallback_tier = tier.or_else(|| self.rules.randomizer.value_ladder.first())?;
        self.roll_rare_consumable(e, ng_cycle, fallback_tier, owned, vault_counts, capped, 0xF011_000)
            .or_else(|| self.roll_top_material(e, ng_cycle, fallback_tier, capped, 0xF011_000))
            .or_else(|| self.roll_high_rune(e, ng_cycle, fallback_tier, capped, 0xF011_000))
    }

    fn upgrade_precious_consumable(
        &self,
        e: &CatalogEntry,
        tier: &ValueLadderTier,
        ng_cycle: u32,
    ) -> Option<LotSlotVal> {
        // 玛莉卡的赐福（携带上限 1）保持数量 1，避免拾取溢出
        if e.item_id == 2_000_900 {
            return None;
        }
        // 星光碎片（1290）专职脱战领悟星光魔法：随周目显著放大数量（NG+1 ×2 / NG+2 ×4 / NG+3 ×6 / NG+4 ×8 / NG+5+ ×10，单点上限 10 颗）
        if e.item_id == 1_290 {
            let mult: u32 = match ng_cycle {
                0 => 1,
                1 => 2,
                2 => 4,
                3 => 6,
                4 => 8,
                _ => 10,
            };
            let base_q = e.quantity.max(1) as u32;
            let new_q = base_q.saturating_mul(mult).min(10) as u8;
            if new_q <= e.quantity.max(1) {
                return None;
            }
            return Some(LotSlotVal {
                item_id: e.item_id,
                category: e.category,
                quantity: new_q,
            });
        }
        let cap: u8 = match e.item_id {
            8185 | 2_008_033 | 10070 => 3, // 泪滴幼体 / 失力战灰
            10060 => 4,                    // 龙心脏
            _ => 5,
        };
        let base_q = e.quantity.max(1) as u32;
        let new_q = base_q.saturating_mul(tier.precious_qty_mult.max(1)).min(cap as u32) as u8;
        if new_q <= e.quantity.max(1) {
            return None;
        }
        Some(LotSlotVal {
            item_id: e.item_id,
            category: e.category,
            quantity: new_q,
        })
    }

    /// 计算当前应替换的 (lot, entry) → LotSlotVal。NG0 或关闭时返回空表（自动触发还原）。
    #[allow(dead_code)]
    pub fn compute_desired(
        &self,
        ng_cycle: u32,
        owned: &HashMap<(i32, i32), u32>,
        merge_pickups: &BTreeMap<String, u32>,
    ) -> HashMap<(u32, u8), (u32, LotSlotVal)> {
        self.compute_desired_with_state(
            ng_cycle,
            owned,
            merge_pickups,
            RandomizerPlayerState::default(),
        )
    }

    /// 联动虚空军火库库存与角色属性软上限计算当前应替换的 (lot, entry) → LotSlotVal。
    pub fn compute_desired_with_state(
        &self,
        ng_cycle: u32,
        owned: &HashMap<(i32, i32), u32>,
        merge_pickups: &BTreeMap<String, u32>,
        player_state: RandomizerPlayerState<'_>,
    ) -> HashMap<(u32, u8), (u32, LotSlotVal)> {
        let mut out = HashMap::with_capacity(self.entries.len());
        if !self.rules.enabled || ng_cycle < self.rules.min_ng_cycle {
            return out;
        }
        let rand_tier = if self.is_randomizer_active(ng_cycle) {
            self.ladder_tier_for(ng_cycle)
        } else {
            None
        };
        let rcfg = &self.rules.randomizer;
        let vault_counts = Self::parse_vault_counts(player_state.vault_banked);
        let merge_counts = Self::parse_key_counts(merge_pickups);
        let surplus = self.compute_surplus_summary(owned, &vault_counts);
        let min_stat = player_state.min_base_stat;
        let capped = player_state.capped_items;

        let max_ref = rcfg.max_refine_per_item.max(1);
        let restock_floor = rcfg.arsenal_restock_floor;
        let pools = PrecomputedGearPools {
            has_any_owned: !owned.is_empty() || !vault_counts.is_empty(),
            weapons: Self::build_precomputed_subpool(
                &self.pool_weapons,
                owned,
                &vault_counts,
                &merge_counts,
                max_ref,
                restock_floor,
            ),
            shields: Self::build_precomputed_subpool(
                &self.pool_shields,
                owned,
                &vault_counts,
                &merge_counts,
                max_ref,
                restock_floor,
            ),
            talismans: Self::build_precomputed_subpool(
                &self.pool_talismans,
                owned,
                &vault_counts,
                &merge_counts,
                max_ref,
                restock_floor,
            ),
            spirit_ashes: Self::build_precomputed_subpool(
                &self.pool_spirit_ashes,
                owned,
                &vault_counts,
                &merge_counts,
                max_ref,
                restock_floor,
            ),
            arts_spells: Self::build_precomputed_subpool(
                &self.pool_arts_spells,
                owned,
                &vault_counts,
                &merge_counts,
                max_ref,
                restock_floor,
            ),
            armor_restock: Self::build_precomputed_subpool(
                &self.armor_restock_pool,
                owned,
                &vault_counts,
                &merge_counts,
                max_ref,
                restock_floor,
            ),
            refine_all: Self::build_precomputed_subpool(
                &self.refine_pool,
                owned,
                &vault_counts,
                &merge_counts,
                max_ref,
                restock_floor,
            ),
        };
        let rand_tc = rand_tier.map(|t| self.build_precomputed_tier_cache(t, owned, &vault_counts, capped));
        let fallback_tc = if rand_tc.is_none() {
            rcfg.value_ladder
                .first()
                .map(|t| self.build_precomputed_tier_cache(t, owned, &vault_counts, capped))
        } else {
            None
        };

        for e in &self.entries {
            if e.entry >= 8 {
                continue;
            }
            match e.class.as_str() {
                "tiered_rune" => {
                    // flag == 0 为全图共享/可无限刷新的模板掉落（如发光骷髅头 99010010），保持确定性高阶卢恩升阶，不进随机武器/消耗品池
                    if e.flag != 0 {
                        if let Some(tc) = rand_tc.as_ref() {
                            if let Some(val) = self.roll_random_reward_fast(
                                e,
                                ng_cycle,
                                tc,
                                &pools,
                                surplus,
                                min_stat,
                                false,
                                0,
                            ) {
                                out.insert((e.lot, e.entry), (e.flag, val));
                                continue;
                            }
                        }
                    }
                    if let Some(tid) = self.upgrade_tiered(e, ng_cycle) {
                        out.insert(
                            (e.lot, e.entry),
                            (e.flag, LotSlotVal { item_id: tid, category: 1, quantity: e.quantity.max(1) }),
                        );
                    }
                }
                "tiered_material" => {
                    // flag == 0 为矿洞墙矿/墓地墙铃兰共享模板（998600..999390），保持确定性周目升阶+数量强化，避免全矿洞都掉同一把随机武器
                    if e.flag != 0 {
                        if let Some(tc) = rand_tc.as_ref() {
                            let h = slot_hash(rcfg.seed_salt, ng_cycle, e.lot, e.entry, 0x3A7_006);
                            if ((h % 100) as u32) < rcfg.material_randomize_pct {
                                if let Some(val) = self.roll_random_reward_fast(
                                    e,
                                    ng_cycle,
                                    tc,
                                    &pools,
                                    surplus,
                                    min_stat,
                                    false,
                                    0,
                                ) {
                                    out.insert((e.lot, e.entry), (e.flag, val));
                                    continue;
                                }
                            }
                        }
                    }
                    if let Some(tid) = self.upgrade_tiered(e, ng_cycle) {
                        let qty = if let Some(tier) = rand_tier {
                            e.quantity.max(1).max(tier.material_qty.min(3))
                        } else {
                            e.quantity.max(1)
                        };
                        out.insert(
                            (e.lot, e.entry),
                            (e.flag, LotSlotVal { item_id: tid, category: 1, quantity: qty }),
                        );
                    }
                }
                "single" | "cap2" | "alterable" => {
                    let lookup_cat = if e.category == 6 { 2 } else { e.category };
                    let lookup_id = normalize_item_id(lookup_cat, e.item_id);
                    let have = Self::total_real_copies(lookup_cat, lookup_id, owned, &vault_counts);

                    if self.merge_set.contains(&e.subclass) {
                        if let Some(tc) = rand_tc.as_ref() {
                            if rcfg.randomize_owned_merge_lots
                                && have >= 1
                                && !self.is_preserved_from_randomizer(lookup_cat, lookup_id)
                            {
                                if let Some(val) = self.roll_random_reward_fast(
                                    e,
                                    ng_cycle,
                                    tc,
                                    &pools,
                                    surplus,
                                    min_stat,
                                    true,
                                    0,
                                ) {
                                    out.insert((e.lot, e.entry), (e.flag, val));
                                }
                            }
                        }
                        continue;
                    }

                    if self.is_preserved_from_randomizer(lookup_cat, lookup_id) {
                        continue;
                    }

                    let limit = self.rules.keep.get(&e.class).copied().unwrap_or(1);
                    if have >= limit {
                        if let Some(tc) = rand_tc.as_ref() {
                            if let Some(val) = self.roll_random_reward_fast(
                                e,
                                ng_cycle,
                                tc,
                                &pools,
                                surplus,
                                min_stat,
                                false,
                                0,
                            ) {
                                out.insert((e.lot, e.entry), (e.flag, val));
                                continue;
                            }
                        }
                        if let Some(tid) = self.target_goods(e, ng_cycle) {
                            out.insert(
                                (e.lot, e.entry),
                                (e.flag, LotSlotVal { item_id: tid, category: 1, quantity: 1 }),
                            );
                        }
                    }
                }
                "consumable" => {
                    if let Some(tc) = rand_tc.as_ref() {
                        if matches!(e.item_id, 2_000_900 | 3_360 | 3_361) {
                            let have = Self::total_real_copies(1, e.item_id, owned, &vault_counts);
                            if have >= 1 {
                                if let Some(val) = self
                                    .roll_rare_consumable_fast(e, ng_cycle, tc, 0)
                                    .or_else(|| {
                                        self.roll_random_reward_fast(
                                            e,
                                            ng_cycle,
                                            tc,
                                            &pools,
                                            surplus,
                                            min_stat,
                                            false,
                                            0xF011_001,
                                        )
                                    })
                                {
                                    out.insert((e.lot, e.entry), (e.flag, val));
                                }
                            }
                            continue;
                        }
                        if rcfg.upgrade_precious_consumables && self.precious_set.contains(&e.item_id) {
                            if let Some(val) = self.upgrade_precious_consumable(e, tc.tier, ng_cycle) {
                                out.insert((e.lot, e.entry), (e.flag, val));
                            }
                            continue;
                        }
                        if rcfg.randomize_safe_generic_consumables && is_safe_generic_consumable(e) {
                            if let Some(val) = self.roll_random_reward_fast(
                                e,
                                ng_cycle,
                                tc,
                                &pools,
                                surplus,
                                min_stat,
                                false,
                                0,
                            ) {
                                out.insert((e.lot, e.entry), (e.flag, val));
                            }
                        }
                    }
                }
                "key" => {
                    if is_painting_goods(e.category, e.item_id)
                        || is_carryover_lore_note_goods(e.category, e.item_id)
                    {
                        let have = Self::total_real_copies(1, e.item_id, owned, &vault_counts);
                        if have >= 1 {
                            if let Some(tc) = rand_tc.as_ref() {
                                if let Some(val) = self.roll_random_reward_fast(
                                    e,
                                    ng_cycle,
                                    tc,
                                    &pools,
                                    surplus,
                                    min_stat,
                                    false,
                                    0,
                                ) {
                                    out.insert((e.lot, e.entry), (e.flag, val));
                                    continue;
                                }
                            }
                            if let Some(tid) = self.target_goods(e, ng_cycle) {
                                out.insert(
                                    (e.lot, e.entry),
                                    (e.flag, LotSlotVal { item_id: tid, category: 1, quantity: 1 }),
                                );
                            }
                        }
                    }
                }
                _ => {} // vanish / growth（黄金种子/圣杯露滴/幽影树碎片/灵灰）绝不替换
            }
        }

        // Pass 2 满上限防拒拾兜底：凡当前背包+木箱已达硬上限（引擎会报「无法持有更多」拒绝拾取）
        // 且属于安全可替换的消耗品/卢恩/强化素材/弹药点位，自动重抽替换为未满的随机道具（绝不改拾取旗标）。
        if capped.is_some_and(|set| !set.is_empty()) {
            let eff_fallback_tc = rand_tc.as_ref().or(fallback_tc.as_ref());
            for e in &self.entries {
                if e.entry >= 8 {
                    continue;
                }
                let (eff_cat, eff_id, was_converted) = match out.get(&(e.lot, e.entry)) {
                    Some((_, v)) => {
                        let c = if v.category == 6 { 2 } else { v.category };
                        (c, normalize_item_id(c, v.item_id), true)
                    }
                    None => {
                        let c = if e.category == 6 { 2 } else { e.category };
                        (c, normalize_item_id(c, e.item_id), false)
                    }
                };
                if !is_item_capped(eff_cat, eff_id, capped)
                    || !is_safe_full_cap_replaceable(e, eff_cat, eff_id, was_converted)
                {
                    continue;
                }
                let replacement = if e.flag == 0 {
                    self.roll_uncapped_shared_template_fast(
                        e,
                        ng_cycle,
                        eff_fallback_tc,
                        capped,
                    )
                } else if let Some(tc) = eff_fallback_tc {
                    self.roll_random_reward_fast(
                        e,
                        ng_cycle,
                        tc,
                        &pools,
                        surplus,
                        min_stat,
                        false,
                        0xF011_000,
                    )
                } else {
                    None
                };
                if let Some(val) = replacement {
                    out.insert((e.lot, e.entry), (e.flag, val));
                }
            }
        }
        out
    }

    /// 将差量写入内存中的 ItemLotParam_map，绝不改动 getItemFlagId。
    #[allow(dead_code)]
    pub fn apply_to_repo<F>(&mut self, desired: HashMap<(u32, u8), (u32, LotSlotVal)>, get_row: F)
    where
        F: FnMut(u32) -> Option<&'static mut ITEMLOT_PARAM_ST>,
    {
        let _ = self.apply_to_repo_report(desired, get_row);
    }

    /// 将差量写入内存中的 ItemLotParam_map，并返回应用/跳过统计供定点诊断日志使用（绝不改动 getItemFlagId）。
    pub fn apply_to_repo_report<F>(
        &mut self,
        desired: HashMap<(u32, u8), (u32, LotSlotVal)>,
        mut get_row: F,
    ) -> ApplyReport
    where
        F: FnMut(u32) -> Option<&'static mut ITEMLOT_PARAM_ST>,
    {
        let mut report = ApplyReport::default();
        // 1. 还原不再需要替换的条目
        let to_restore: Vec<(u32, u8)> = self
            .active
            .keys()
            .filter(|k| !desired.contains_key(k))
            .copied()
            .collect();
        for key in to_restore {
            if let (Some(orig), Some(row)) = (self.originals.get(&key).copied(), get_row(key.0)) {
                write_slot(row, key.1, orig);
                report.restored += 1;
            }
            self.active.remove(&key);
        }

        // 2. 应用新增或数值变化的替换（先核对 get_item_flag_id 一致，绝不改旗标）
        for (key, (expected_flag, val)) in desired {
            if self.active.get(&key) == Some(&val) {
                continue;
            }
            let Some(row) = get_row(key.0) else {
                if report.skipped_missing_row.len() < 16 {
                    report.skipped_missing_row.push(key);
                }
                report.skipped_missing_total += 1;
                continue;
            };
            let actual_flag = row.get_item_flag_id();
            if actual_flag != expected_flag {
                if report.skipped_flag_mismatch.len() < 16 {
                    report
                        .skipped_flag_mismatch
                        .push((key.0, key.1, expected_flag, actual_flag));
                }
                report.skipped_flag_total += 1;
                continue; // 旗标不匹配，拒绝修改
            }
            self.originals.entry(key).or_insert_with(|| read_slot(row, key.1));
            write_slot(row, key.1, val);
            self.active.insert(key, val);
            report.applied += 1;
        }
        report
    }

    /// 读条期单条安全写入（仅增量，不撤回已有替换；首次改动前照常备份原版字段）。
    pub fn ensure_patched_single(&mut self, lot: u32, entry: u8, val: LotSlotVal, row: &mut ITEMLOT_PARAM_ST) {
        let key = (lot, entry);
        if self.active.get(&key) == Some(&val) {
            return;
        }
        self.originals.entry(key).or_insert_with(|| read_slot(row, entry));
        write_slot(row, entry, val);
        self.active.insert(key, val);
    }

    /// 恢复全部改动过的掉落表到原版。
    #[allow(dead_code)]
    pub fn restore_all<F>(&mut self, get_row: F)
    where
        F: FnMut(u32) -> Option<&'static mut ITEMLOT_PARAM_ST>,
    {
        let _ = self.restore_all_count(get_row);
    }

    /// 恢复全部改动过的掉落表到原版，并返回实际还原的槽位数。
    pub fn restore_all_count<F>(&mut self, mut get_row: F) -> usize
    where
        F: FnMut(u32) -> Option<&'static mut ITEMLOT_PARAM_ST>,
    {
        let mut restored = 0usize;
        let keys: Vec<(u32, u8)> = self.active.keys().copied().collect();
        for key in keys {
            if let (Some(orig), Some(row)) = (self.originals.get(&key).copied(), get_row(key.0)) {
                write_slot(row, key.1, orig);
                restored += 1;
            }
            self.active.remove(&key);
        }
        restored
    }

    /// 计算单个怪物掉落槽位（`ItemLotParam_enemy`）在多周目下的品质升阶结果。
    /// - 仅对 `category == 1` 的普通/失色锻造石、墓地/灵依铃兰与黄金/幽影地卢恩升阶，绝不触碰任何装备/护符/钥匙/任务道具；
    /// - 严格封顶在普通锻造石【8】(`10107`)、失色【9】(`10200`)、墓地铃兰【9】(`10908`)、灵依铃兰【9】(`10918`)、
    ///   无名英雄卢恩(`2002959`)，绝不让无限刷小怪产出古龙岩/大朵铃兰/玛莉卡的卢恩；
    /// - `NG+3..=NG+4` 锻造石/铃兰掉落数量 ×2、`NG+5+` ×3（上限 5）。
    pub fn upgrade_enemy_drop_slot(&self, orig: LotSlotVal, ng_cycle: u32) -> Option<LotSlotVal> {
        if !self.rules.enabled
            || !self.rules.enemy_drop_upgrade
            || ng_cycle < self.rules.min_ng_cycle
            || orig.category != 1
            || orig.item_id <= 0
        {
            return None;
        }
        const STD_STONES: &[i32] = &[
            10_100, 10_101, 10_102, 10_103, 10_104, 10_105, 10_106, 10_107,
        ];
        const SOMBER_STONES: &[i32] = &[
            10_160, 10_161, 10_162, 10_163, 10_164, 10_165, 10_166, 10_167, 10_200,
        ];
        const GRAVE_WORTS: &[i32] = &[
            10_900, 10_901, 10_902, 10_903, 10_904, 10_905, 10_906, 10_907, 10_908,
        ];
        const GHOST_WORTS: &[i32] = &[
            10_910, 10_911, 10_912, 10_913, 10_914, 10_915, 10_916, 10_917, 10_918,
        ];
        const GOLDEN_RUNES: &[i32] = &[
            2900, 2901, 2902, 2903, 2904, 2905, 2906, 2907, 2908, 2909,
            2910, 2911, 2912, 2913, 2914, 2915, 2916, 2917, 2918, 2919,
        ];
        const SHADOW_RUNES: &[i32] = &[
            2_002_951, 2_002_952, 2_002_953, 2_002_954, 2_002_955,
            2_002_956, 2_002_957, 2_002_958, 2_002_950, 2_002_959,
        ];

        let (ladder, is_material): (&[i32], bool) = if STD_STONES.contains(&orig.item_id) {
            (STD_STONES, true)
        } else if SOMBER_STONES.contains(&orig.item_id) {
            (SOMBER_STONES, true)
        } else if GRAVE_WORTS.contains(&orig.item_id) {
            (GRAVE_WORTS, true)
        } else if GHOST_WORTS.contains(&orig.item_id) {
            (GHOST_WORTS, true)
        } else if GOLDEN_RUNES.contains(&orig.item_id) {
            (GOLDEN_RUNES, false)
        } else if SHADOW_RUNES.contains(&orig.item_id) {
            (SHADOW_RUNES, false)
        } else {
            return None;
        };

        let pos = ladder.iter().position(|&id| id == orig.item_id)?;
        let cur = (pos + 1) as u32;
        let next = self.scaled_tier(cur, ng_cycle, ladder.len() as u32);
        let new_id = ladder[(next - 1) as usize];
        let base_qty = orig.quantity.max(1);
        let qty_mult: u8 = if !is_material {
            1
        } else if ng_cycle >= 5 {
            3
        } else if ng_cycle >= 3 {
            2
        } else {
            1
        };
        let new_qty = base_qty.saturating_mul(qty_mult).min(5).max(base_qty);
        if new_id == orig.item_id && new_qty == orig.quantity {
            return None;
        }
        Some(LotSlotVal {
            item_id: new_id,
            category: 1,
            quantity: new_qty,
        })
    }

    /// 同步全表 `ItemLotParam_enemy`（5,135 行）的多周目怪物掉落品质升阶；
    /// 仅在周目切换或热重载规则变化时扫描一次，平时 0 开销；退回 NG0 或关闭时 100% 还原。
    pub fn sync_enemy_drops_to_repo(
        &mut self,
        ng_cycle: u32,
        repo: &mut SoloParamRepository,
    ) -> Option<String> {
        let want_active = self.rules.enabled
            && self.rules.enemy_drop_upgrade
            && ng_cycle >= self.rules.min_ng_cycle;
        let sig = (if want_active { ng_cycle } else { 0 }, want_active);
        if self.enemy_applied_sig == Some(sig) {
            return None;
        }

        if !want_active {
            if !self.enemy_originals.is_empty() {
                let mut restored = 0usize;
                for (&(lot_id, entry), &orig) in &self.enemy_originals {
                    if let Some(row) = repo.get_mut::<ItemLotParam_enemy>(lot_id) {
                        write_slot(row, entry, orig);
                        restored += 1;
                    }
                }
                self.enemy_patched_slots = 0;
                self.enemy_applied_sig = Some(sig);
                return Some(format!(
                    "enemy_drop_upgrade RESTORED to vanilla ({restored} ItemLotParam_enemy slots)"
                ));
            }
            self.enemy_patched_slots = 0;
            self.enemy_applied_sig = Some(sig);
            return None;
        }

        // 先收集需要写入的新值（从原版备份读取基准，杜绝跨周目二次叠加升阶）
        let mut updates: Vec<(u32, u8, LotSlotVal, LotSlotVal)> = Vec::new();
        for (lot_id, row) in repo.rows::<ItemLotParam_enemy>() {
            for entry in 0..8u8 {
                let key = (lot_id, entry);
                let orig = self
                    .enemy_originals
                    .get(&key)
                    .copied()
                    .unwrap_or_else(|| read_slot(row, entry));
                if let Some(new_val) = self.upgrade_enemy_drop_slot(orig, ng_cycle) {
                    updates.push((lot_id, entry, orig, new_val));
                }
            }
        }
        let mut applied = 0usize;
        for (lot_id, entry, orig, new_val) in updates {
            let key = (lot_id, entry);
            self.enemy_originals.entry(key).or_insert(orig);
            if let Some(row) = repo.get_mut::<ItemLotParam_enemy>(lot_id) {
                write_slot(row, entry, new_val);
                applied += 1;
            }
        }
        self.enemy_patched_slots = applied;
        self.enemy_applied_sig = Some(sig);
        Some(format!(
            "enemy_drop_upgrade NG+{ng_cycle} ACTIVE: upgraded={applied} ItemLotParam_enemy slots (smithing/somber/glovewort/runes)"
        ))
    }
}

fn gcd(mut a: usize, mut b: usize) -> usize {
    while b != 0 {
        let t = a % b;
        a = b;
        b = t;
    }
    a
}

/// 箭矢/弩箭/大箭属于 category=2 的 50M..54M 段，不属于可精炼武器。
pub fn is_ammo_weapon_id(item_id: i32) -> bool {
    (50_000_000..=53_999_999).contains(&item_id)
}

/// 盾牌（小盾 30M / 中盾 31M / 大盾 32M + DLC 黑夜盾 21550000），经 regulation.bin 全量核验零误判。
pub fn is_shield_weapon_id(base_id: i32) -> bool {
    (30_000_000..=32_999_999).contains(&base_id) || base_id == 21_550_000
}

/// 严格白名单：仅允许把普通消耗品/常见采集素材/普通箭矢纳入随机池；
/// 100% 保护石剑钥匙(8000)、死根(2090)、星星泪滴(2130)、灵药圣杯瓶(251)、壶/瓶(9500/9510)、
/// 支线道具(纯净金针/义手/纯血骑士勋章/米凯拉的针/休里耶秘药/母亲啊等)与所有可复用道具。
pub fn is_safe_generic_consumable(e: &CatalogEntry) -> bool {
    if e.class != "consumable" {
        return false;
    }
    if e.subclass == "ammo" && e.category == 2 {
        return true;
    }
    if e.subclass != "consumable" || e.category != 1 {
        return false;
    }
    let id = e.item_id;
    matches!(
        id,
        150
            | 10000
            | 400..=999
            | 1100..=1189
            | 1210..=1239
            | 1241..=1289
            | 1300..=1799
            | 2020..=2039
            | 15000..=15999
            | 20600..=20999
            | 2015000..=2015999
            | 2020000..=2020034
            | 2020036..=2020099
    )
}

/// 法环原生传说级（EquipParam*.rarity == 3，金色品级）装备/法术/护符/骨灰：
/// 覆盖本体与 DLC 全量传说神器（含艾珀莉亚 10500000、古铁陨石大剑 4500000、光明剑/黑暗剑、
/// 暗月大剑、夜与火之剑、古兰桑克斯的雷电、仿身泪滴、黑刀狄希、龙徽大盾护符、彗星亚兹勒等）。
pub fn is_legendary_item(lot_category: i32, base_id: i32) -> bool {
    match lot_category {
        2 => {
            let norm = (base_id / 100) * 100;
            matches!(
                norm,
                1_010_000   // 黑刀
                | 2_140_000 // 夜与火之剑
                | 2_550_000 // 光明剑
                | 2_560_000 // 黑暗剑
                | 3_090_000 // 暗月大剑
                | 3_100_000 // 神躯化剑
                | 3_140_000 // 亵渎圣剑
                | 3_150_000 // 玛雷家行刑剑
                | 3_170_000 // 黄金律法大剑
                | 3_500_000 // 融泥大剑 / DLC 传说大剑
                | 3_510_000 // 惩罚大剑
                | 4_020_000 // 玛利喀斯的黑剑
                | 4_050_000 // 碎星大剑
                | 4_070_000 // 狩猎神祇大剑
                | 4_080_000 // 遗迹大剑
                | 4_100_000 // 剑骸大剑
                | 4_500_000 // 古铁陨石大剑
                | 4_530_000 // 拉塔恩的大剑（王）
                | 4_550_000 // 拉塔恩的大剑（光）
                | 6_040_000 // 龙王岩剑
                | 7_100_000 // 日蚀钩剑
                | 8_100_000 // 蒙葛特咒剑
                | 8_500_000 // 融泥大刀
                | 9_020_000 // 玛莲妮亚的义手刀
                | 10_500_000 // 艾珀莉亚
                | 11_150_000 // 玛莉卡的石锤
                | 12_200_000 // 吞世权杖
                | 13_030_000 // 弃置恶兆幼子头颅 / 弃置星辰
                | 15_040_000 // 葛瑞克的王斧
                | 15_110_000 // 葛孚雷的王斧
                | 16_090_000 // 古兰桑克斯的雷电
                | 17_010_000 // 蒙格温圣矛
                | 17_500_000 // 穿刺者矛
                | 18_510_000 // 花蕾圣女长柄刀
                | 20_060_000 // 巨人红发鞭
                | 21_060_000 // 接肢飞龙
                | 23_050_000 // 碎星大锤 / 暗黑弃子 / 巨锤
                | 23_510_000 // 向日葵大头
                | 23_520_000 // 凝望指头
                | 33_090_000 // 卡利亚权杖
                | 33_510_000 // 母亲的杖
                | 42_000_000 // 狮子大弓
                | 67_520_000 // 双月骑士剑
            )
        }
        4 => matches!(
            base_id,
            1042   // 黄金树的恩惠＋２
            | 1051 // 拉达冈的糜烂烙印
            | 1140 // 诺克史黛拉之月
            | 1221 // 玛莉卡的糜烂烙印
            | 3060 // 古王护符
            | 3070 // 拉达冈的肖像
            | 3090 // 葛孚雷的肖像
            | 4003 // 龙徽大盾护符
            | 6110 // 亚历山大的碎片
        ),
        1 => {
            if is_spirit_ash_goods(base_id) {
                let ash_base = (base_id / 100) * 100;
                matches!(
                    ash_base,
                    200_000     // “黑刀”狄希
                    | 207_000   // 仿身泪滴的骨灰
                    | 223_000   // “尊腐骑士”芬雷
                    | 256_000   // “古龙骑士”克里斯托福
                    | 257_000   // “红狮子骑士”奥加
                    | 258_000   // “无头骑士”露缇尔
                    | 2_212_000 // “锻造魔像”泰乌尔
                    | 2_213_000 // “神鸟战士”奥尼斯
                    | 2_215_000 // “古龙”芙柔桑克斯
                )
            } else {
                matches!(
                    base_id,
                    4200      // 彗星亚兹勒
                    | 4210    // 创星雨
                    | 4220    // 毁灭流星
                    | 4360    // 蕾娜菈的满月
                    | 4361    // 菈妮的暗月
                    | 4830    // 迸发灵火 / 追忆魔法
                    | 5040    // 熔炉百相之角 / 传说祷告
                    | 6110    // 恶神火焰
                    | 6120    // 猩红艾奥尼亚
                    | 6310    // 兰斯桑克斯的刀 / 追忆祷告
                    | 6720    // 艾尔登流星
                    | 6941    // 桂奥尔的咆哮
                    | 7050    // 黑剑
                    | 7090    // 普拉顿桑克斯的凋亡
                    | 7240    // 追忆祷告
                    | 7530    // 追忆祷告
                    | 2_004_320
                    | 2_004_700
                    | 2_006_200
                    | 2_006_670 // 小黄金树
                    | 2_006_680
                    | 2_006_700
                    | 2_007_000
                    | 2_007_010
                    | 2_007_200
                    | 2_007_300
                    | 2_007_730 // 神兽龙卷风
                    | 2_007_820
                )
            }
        }
        _ => false,
    }
}

/// 10 张可重复触发「已满」的绘画（本体 7 张 8200..=8206 + DLC 3 张 2008200..=2008202）。
pub fn is_painting_goods(lot_category: i32, item_id: i32) -> bool {
    lot_category == 1 && ((8200..=8206).contains(&item_id) || (2_008_200..=2_008_202).contains(&item_id))
}

/// 2 份 `EquipParamGoods` 中 `IsRemoveItemforGameClear = 0`（通关不清空）、持有上限 1/1、
/// 且纯世界观提示零任务依赖的 DLC 情报纸条：
/// - `2008025` 燃炉工匠的笔记
/// - `2008032` 被丢弃的日记
/// 其余 DLC 信件/地图均在过周目时清空（`IsRemoveItemforGameClear = 1`）或涉及支线进度，绝不纳入。
pub fn is_carryover_lore_note_goods(lot_category: i32, item_id: i32) -> bool {
    lot_category == 1 && matches!(item_id, 2_008_025 | 2_008_032)
}

/// 武器（category=2）抹去 +0..+25 强化尾数（mod 100），让 +10 月隐与 +0 掉落正确匹配。
pub fn is_spirit_ash_goods(item_id: i32) -> bool {
    (200_000..=299_999).contains(&item_id) || (2_200_000..=2_299_999).contains(&item_id)
}

pub fn normalize_item_id(lot_category: i32, item_id: i32) -> i32 {
    if lot_category == 2 && item_id >= 100 {
        item_id - (item_id % 100)
    } else if lot_category == 1 && is_spirit_ash_goods(item_id) {
        item_id - (item_id % 100)
    } else {
        item_id
    }
}

fn read_slot(r: &ITEMLOT_PARAM_ST, idx: u8) -> LotSlotVal {
    match idx {
        0 => LotSlotVal { item_id: r.lot_item_id01(), category: r.lot_item_category01(), quantity: r.lot_item_num01() },
        1 => LotSlotVal { item_id: r.lot_item_id02(), category: r.lot_item_category02(), quantity: r.lot_item_num02() },
        2 => LotSlotVal { item_id: r.lot_item_id03(), category: r.lot_item_category03(), quantity: r.lot_item_num03() },
        3 => LotSlotVal { item_id: r.lot_item_id04(), category: r.lot_item_category04(), quantity: r.lot_item_num04() },
        4 => LotSlotVal { item_id: r.lot_item_id05(), category: r.lot_item_category05(), quantity: r.lot_item_num05() },
        5 => LotSlotVal { item_id: r.lot_item_id06(), category: r.lot_item_category06(), quantity: r.lot_item_num06() },
        6 => LotSlotVal { item_id: r.lot_item_id07(), category: r.lot_item_category07(), quantity: r.lot_item_num07() },
        _ => LotSlotVal { item_id: r.lot_item_id08(), category: r.lot_item_category08(), quantity: r.lot_item_num08() },
    }
}

fn write_slot(r: &mut ITEMLOT_PARAM_ST, idx: u8, v: LotSlotVal) {
    match idx {
        0 => { r.set_lot_item_id01(v.item_id); r.set_lot_item_category01(v.category); r.set_lot_item_num01(v.quantity); }
        1 => { r.set_lot_item_id02(v.item_id); r.set_lot_item_category02(v.category); r.set_lot_item_num02(v.quantity); }
        2 => { r.set_lot_item_id03(v.item_id); r.set_lot_item_category03(v.category); r.set_lot_item_num03(v.quantity); }
        3 => { r.set_lot_item_id04(v.item_id); r.set_lot_item_category04(v.category); r.set_lot_item_num04(v.quantity); }
        4 => { r.set_lot_item_id05(v.item_id); r.set_lot_item_category05(v.category); r.set_lot_item_num05(v.quantity); }
        5 => { r.set_lot_item_id06(v.item_id); r.set_lot_item_category06(v.category); r.set_lot_item_num06(v.quantity); }
        6 => { r.set_lot_item_id07(v.item_id); r.set_lot_item_category07(v.category); r.set_lot_item_num07(v.quantity); }
        _ => { r.set_lot_item_id08(v.item_id); r.set_lot_item_category08(v.category); r.set_lot_item_num08(v.quantity); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn load_real() -> ConversionEngine {
        let base = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        ConversionEngine::load(
            &base.join("data/collectibles-classified.json"),
            &base.join("devloop/rules/conversion-rules.json"),
        )
        .expect("加载真实分类词典与 v4 替换规则")
    }

    fn full_owned(eng: &ConversionEngine) -> HashMap<(i32, i32), u32> {
        let mut owned = HashMap::new();
        for e in &eng.entries {
            if e.class != "vanish" {
                let c = if e.category == 6 { 2 } else { e.category };
                *owned.entry((c, normalize_item_id(c, e.item_id))).or_insert(0) += 1;
            }
        }
        owned
    }

    #[test]
    fn ng0_produces_zero_patches() {
        let eng = load_real();
        assert!(!eng.is_randomizer_active(0));
        assert!(eng.compute_desired(0, &HashMap::new(), &BTreeMap::new()).is_empty());
    }

    #[test]
    fn ng1_stays_deterministic_v3_and_never_replaces_merged_or_key() {
        let eng = load_real();
        assert!(!eng.is_randomizer_active(1), "二周目(ngCycle=1)不应激活三周目随机模式");
        let owned = full_owned(&eng);
        let desired = eng.compute_desired(1, &owned, &BTreeMap::new());
        // 原 v3 1,833 条确定性升级 - 20 条孪生套装保护位 + 2 条跨周目纯情报纸条 + 1 条 DLC 唤声泥颅“喟叹” + 9 条非消耗变形/工具 = 1,825 条
        assert_eq!(desired.len(), 1825, "NG+1 保持原 v3 确定性升级并永久保留 20 条孪生套装点位 + 转化 2 条纯情报纸条 + 10 条漏分泥颅/非消耗工具");
        assert_eq!(desired.get(&(80000, 0)).map(|x| x.1.item_id), Some(2907));
        assert_eq!(desired.get(&(998600, 0)).map(|x| x.1.item_id), Some(10102));
        assert_eq!(desired.get(&(998700, 0)).map(|x| x.1.item_id), Some(10162));
        assert_eq!(desired.get(&(999200, 0)).map(|x| x.1.item_id), Some(10902));
        assert_eq!(desired.get(&(999300, 0)).map(|x| x.1.item_id), Some(10912));
        assert_eq!(desired.get(&(99010010, 0)).map(|x| x.1.item_id), Some(2903));
        assert_eq!(desired.get(&(900003100, 0)).map(|x| x.1.item_id), Some(2002953));
    }

    #[test]
    fn ng2_plus_randomizer_excludes_armor_protects_quests_and_scales_value() {
        let eng = load_real();
        assert!(eng.is_randomizer_active(2), "三周目(ngCycle=2)应激活随机模式");
        assert!(eng.refine_pool.len() >= 700, "可精炼装备池应包含 700+ 件，实际={}", eng.refine_pool.len());
        // 验证装备池内绝对不含任何防具/头盔/铃珠/箭矢
        for item in &eng.refine_pool {
            assert_ne!(item.category, 3, "随机池绝不能包含防具: {}", item.name);
            assert!(!is_ammo_weapon_id(item.item_id), "随机池绝不能包含箭矢: {}", item.name);
            assert!(eng.is_merge_subclass(&item.subclass));
        }

        let owned = full_owned(&eng);
        let desired_ng2 = eng.compute_desired(2, &owned, &BTreeMap::new());
        assert!(desired_ng2.len() >= 3000, "三周目随机应覆盖卢恩+重复装备+普通消耗品等 3000+ 点位，实际={}", desired_ng2.len());

        // 1. 统计奖池安全不变量：绝不发防具(cat=3)，非 Goods 数量严格为 1，保护道具一个不碰（含 1240 夏玻利利葡萄）；
        //    石剑钥匙(8000)允许随周目原地增产（×2~×5），但绝不可被替换成其他物品。
        let protected_ids: HashSet<i32> = [
            1240, 8186, 2090, 2130, 251, 9500, 9510, 2080, 2150, 2160, 2190,
            8975, 8976, 8977, 8978, 8979, 8980, 2_002_010, 2_002_020, 2_002_120,
            2_002_130, 2_002_140, 2_009_004,
        ].into_iter().collect();

        let mut gear_hits = 0usize;
        let mut mat_hits = 0usize;
        let mut rune_hits = 0usize;
        let mut cons_hits = 0usize;
        let mut stonesword_boosted = 0usize;
        let top_mats: HashSet<i32> = eng.rules.randomizer.top_material_ids.iter().copied().collect();
        let all_mats: HashSet<i32> = eng
            .rules
            .randomizer
            .top_material_ids
            .iter()
            .chain(eng.rules.randomizer.high_material_ids.iter())
            .copied()
            .collect();
        let all_runes: HashSet<i32> = eng
            .rules
            .ladders
            .get("goldenRune")
            .into_iter()
            .flatten()
            .chain(eng.rules.ladders.get("shadowRealmRune").into_iter().flatten())
            .copied()
            .collect();

        for e in &eng.entries {
            let patched = desired_ng2.get(&(e.lot, e.entry));
            if e.class == "growth" || e.class == "vanish" {
                assert!(patched.is_none(), "成长/消失类道具绝不可被替换: {}", e.zh);
            }
            if e.class == "key"
                && !is_painting_goods(e.category, e.item_id)
                && !is_carryover_lore_note_goods(e.category, e.item_id)
            {
                assert!(patched.is_none(), "关键/剧情道具绝不可被替换: {}", e.zh);
            }
            if e.class == "consumable" && protected_ids.contains(&e.item_id) {
                assert!(patched.is_none(), "受保护特殊/支线消耗品绝不可被替换: {} ({})", e.zh, e.item_id);
            }
            if e.class == "consumable" && e.item_id == 8000 {
                let (_, val) = patched.expect("三周目石剑钥匙应原地增产(×2)");
                assert_eq!(val.item_id, 8000, "石剑钥匙绝不可被替换成其他物品");
                assert_eq!(val.category, 1);
                assert_eq!(val.quantity, 2, "三周目石剑钥匙应为 ×2");
                stonesword_boosted += 1;
            }
            if let Some((_, val)) = patched {
                assert_ne!(val.category, 3, "绝不可随机发防具/衣服/头盔");
                assert!(val.quantity >= 1);
                if val.category != 1 {
                    assert_eq!(val.quantity, 1, "武器/护符/战灰数量必须严格为 1");
                    gear_hits += 1;
                } else if eng.subclass_for_item(1, normalize_item_id(1, val.item_id))
                    .is_some_and(|s| matches!(s, "spell" | "spiritAsh"))
                {
                    assert_eq!(val.quantity, 1, "法术/骨灰数量必须严格为 1");
                    gear_hits += 1;
                } else if all_mats.contains(&val.item_id) {
                    mat_hits += 1;
                } else if all_runes.contains(&val.item_id) {
                    rune_hits += 1;
                } else {
                    cons_hits += 1;
                }
            }
        }
        assert!(gear_hits > 1000, "三周目应产出大量可精炼装备，实际={gear_hits}");
        assert!(mat_hits > 300, "三周目应产出高阶/顶阶强化素材，实际={mat_hits}");
        assert!(rune_hits > 300, "三周目应产出高阶卢恩，实际={rune_hits}");
        assert!(cons_hits > 300, "三周目应产出高价值消耗品，实际={cons_hits}");
        assert_eq!(stonesword_boosted, 54, "全图 54 处石剑钥匙点位应全部原地增产且绝不替换");

        // 2. 未持有的装备/防具(have==0)在三周目依然保留原物，绝不破坏跨周目图鉴补全
        let desired_empty = eng.compute_desired(2, &HashMap::new(), &BTreeMap::new());
        for e in &eng.entries {
            if matches!(e.class.as_str(), "single" | "cap2" | "alterable") {
                assert!(
                    !desired_empty.contains_key(&(e.lot, e.entry)),
                    "未持有物品({})不应被替换，保证补全图鉴",
                    e.zh
                );
            }
        }

        // 1.5 验证 flag == 0 共享模板（墙矿 998600 / 发光骷髅头 99010010）只做确定性升阶，绝不随机成武器或玛莉卡的赐福
        assert_eq!(desired_ng2.get(&(998600, 0)).map(|x| x.1.category), Some(1), "矿洞墙矿绝不能变成武器");
        assert_eq!(desired_ng2.get(&(998600, 0)).map(|x| x.1.item_id), Some(10103), "NG+2 墙矿锻造石1应确定升阶为锻造石4");
        assert_eq!(desired_ng2.get(&(99010010, 0)).map(|x| x.1.item_id), Some(2906), "NG+2 发光骷髅头应确定升阶为高阶黄金卢恩");
        // 1.6 验证已持有玛莉卡的赐福(2000900)时，随机消耗品池自动避开它，避免弹「已满」
        for (k, (_, val)) in &desired_ng2 {
            if val.category == 1 && val.item_id == 2_000_900 {
                panic!("已持有玛莉卡的赐福时不应再随机产出 2000900 (lot={:?})", k);
            }
        }

        // 3. 验证已满 +10 精炼的装备会被自动踢出随机池（以名刀月隐 9060000 为例）
        let mut owned_max_moonveil = owned.clone();
        owned_max_moonveil.insert((2, 9_060_000), 11); // 11 件 => inv_extra = 10 (已满 +10)
        let desired_no_mv = eng.compute_desired(2, &owned_max_moonveil, &BTreeMap::new());
        for (_, (_, val)) in &desired_no_mv {
            assert!(
                !(val.category == 2 && val.item_id == 9_060_000),
                "已满 +10 的名刀月隐不应再被随机抽中"
            );
        }

        // 4. 验证高周目价值阶梯递进（NG+2 vs NG+6：顶阶古龙岩/大朵占比 & 稀有消耗品倍率严格递增）
        let desired_ng6 = eng.compute_desired(6, &owned, &BTreeMap::new());
        let top_mat_ng2 = desired_ng2.values().filter(|(_, v)| v.category == 1 && top_mats.contains(&v.item_id)).count();
        let top_mat_ng6 = desired_ng6.values().filter(|(_, v)| v.category == 1 && top_mats.contains(&v.item_id)).count();
        assert!(
            top_mat_ng6 > top_mat_ng2,
            "七周目(ngCycle=6)顶阶古龙岩/大朵产出({top_mat_ng6})应显著高于三周目({top_mat_ng2})"
        );

        // 稀有消耗品（如卢恩弯弧 190）原位倍增：NG+6 数量 >= NG+2 数量
        let arc_entry = eng.entries.iter().find(|e| e.class == "consumable" && e.item_id == 190).expect("应存在卢恩弯弧点位");
        let arc_q2 = desired_ng2.get(&(arc_entry.lot, arc_entry.entry)).map(|x| x.1.quantity).unwrap_or(1);
        let arc_q6 = desired_ng6.get(&(arc_entry.lot, arc_entry.entry)).map(|x| x.1.quantity).unwrap_or(1);
        assert!(arc_q2 >= 2 && arc_q6 >= arc_q2, "卢恩弯弧数量应随周目递增: ng2={arc_q2}, ng6={arc_q6}");

        // 5. 确定性稳定性：同周目同状态两次计算 100% 一致
        let desired_ng2_again = eng.compute_desired(2, &owned, &BTreeMap::new());
        assert_eq!(desired_ng2, desired_ng2_again);

        println!(
            "NG+2(3周目) 统计: total_patched={}, refine_pool={}, gear={}, mat={}, rune={}, cons={} | NG+6 top_mat={} vs NG+2 top_mat={}",
            desired_ng2.len(),
            eng.refine_pool.len(),
            gear_hits,
            mat_hits,
            rune_hits,
            cons_hits,
            top_mat_ng6,
            top_mat_ng2
        );
        let mut shown = 0usize;
        for e in &eng.entries {
            if shown >= 12 {
                break;
            }
            if matches!(e.class.as_str(), "tiered_rune" | "single" | "consumable") {
                if let Some((_, val)) = desired_ng2.get(&(e.lot, e.entry)) {
                    let norm_new = normalize_item_id(val.category, val.item_id);
                    if val.category != e.category || norm_new != normalize_item_id(e.category, e.item_id) {
                        println!(
                            "  SAMPLE[{}] {} ({}) -> {} x{} (cat={}/id={}/flag={})",
                            e.lot,
                            e.zh,
                            e.subclass,
                            eng.item_name(val.category, norm_new),
                            val.quantity,
                            val.category,
                            val.item_id,
                            e.flag
                        );
                        shown += 1;
                    }
                }
            }
        }
    }

    #[test]
    fn weapon_upgrade_normalization() {
        assert_eq!(normalize_item_id(2, 2560010), 2560000);
        assert_eq!(normalize_item_id(2, 16010007), 16010000);
        assert_eq!(normalize_item_id(1, 207010), 207000); // 仿身泪滴+10 → 基础骨灰ID
        assert_eq!(normalize_item_id(1, 2201007), 2201000); // DLC 骨灰+7 → 基础骨灰ID
        assert_eq!(normalize_item_id(1, 2905), 2905);
        assert!(is_shield_weapon_id(30_510_000)); // 流纹盾
        assert!(is_shield_weapon_id(32_500_000)); // 黑铁大盾
        assert!(is_shield_weapon_id(21_550_000)); // 黑夜盾
        assert!(!is_shield_weapon_id(9_060_000)); // 名刀月隐
        assert!(!is_shield_weapon_id(21_540_000)); // 非盾武器
    }

    #[test]
    fn arsenal_aware_randomizer_features_1_to_5() {
        let eng = load_real();
        let owned = full_owned(&eng);
        let all_runes: HashSet<i32> = eng
            .rules
            .ladders
            .get("goldenRune")
            .into_iter()
            .flatten()
            .chain(eng.rules.ladders.get("shadowRealmRune").into_iter().flatten())
            .copied()
            .collect();

        // 1. 满 +10 精炼但已被军火库烧至低库存（real_surplus < 3）时，重新入池补给；
        //    若虚空仓里已囤 >= 10 份则视为库存充足，不再刷出
        let mut merges = BTreeMap::new();
        merges.insert("2:9060000".to_string(), 10);
        let mut owned_low_mv = owned.clone();
        owned_low_mv.insert((2, 9_060_000), 2); // real_surplus = 1 < 3
        let mut vault_full_mv = BTreeMap::new();
        vault_full_mv.insert("2:9060000".to_string(), 10); // total = 12, real_surplus = 11 >= 3
        assert!(eng.is_gear_eligible(2, 9_060_000, &owned_low_mv, &HashMap::new(), &merges, 10, 3));
        let vc_full = ConversionEngine::parse_vault_counts(Some(&vault_full_mv));
        assert!(!eng.is_gear_eligible(2, 9_060_000, &owned_low_mv, &vc_full, &merges, 10, 3));

        // 2. 水桶号全属性 >= 60 才压低高阶卢恩权重；未达全 60（例如 59）保持原权重
        let d_normal = eng.compute_desired_with_state(
            2,
            &owned,
            &BTreeMap::new(),
            RandomizerPlayerState { vault_banked: None, min_base_stat: 59, capped_items: None },
        );
        let d_bucket = eng.compute_desired_with_state(
            2,
            &owned,
            &BTreeMap::new(),
            RandomizerPlayerState { vault_banked: None, min_base_stat: 60, capped_items: None },
        );
        let runes_normal = d_normal
            .values()
            .filter(|(_, v)| v.category == 1 && all_runes.contains(&v.item_id))
            .count();
        let runes_bucket = d_bucket
            .values()
            .filter(|(_, v)| v.category == 1 && all_runes.contains(&v.item_id))
            .count();
        assert!(
            runes_bucket * 2 < runes_normal,
            "全属性>=60后卢恩产出({runes_bucket})应显著低于未达全60({runes_normal})"
        );

        // 3 & 5. 盾牌/骨灰低库存动态提权 + 极端缺甲应急防具补给
        let mut plenty_shields_vault = BTreeMap::new();
        plenty_shields_vault.insert("2:32090000".to_string(), 40);
        let d_plenty_shd = eng.compute_desired_with_state(
            2,
            &owned,
            &BTreeMap::new(),
            RandomizerPlayerState {
                vault_banked: Some(&plenty_shields_vault),
                min_base_stat: 40,
                capped_items: None,
            },
        );
        let shd_low = d_normal
            .values()
            .filter(|(_, v)| v.category == 2 && is_shield_weapon_id(v.item_id))
            .count();
        let shd_plenty = d_plenty_shd
            .values()
            .filter(|(_, v)| v.category == 2 && is_shield_weapon_id(v.item_id))
            .count();
        assert!(
            shd_low > shd_plenty,
            "盾牌低库存时产出({shd_low})应高于库存充足时({shd_plenty})"
        );

        // 极端缺甲（多余盾+防具=0）时应急补给已有防具
        let mut dry_defense_owned = HashMap::new();
        dry_defense_owned.insert((2, 32_090_000), 1); // 1 面盾（0 多余）
        dry_defense_owned.insert((3, 1_930_000), 1);  // 1 件防具（0 多余）
        for e in &eng.entries {
            if e.category == 3 && matches!(e.subclass.as_str(), "armor" | "alterableArmor") {
                dry_defense_owned.insert((3, e.item_id), 1);
            }
        }
        let d_dry = eng.compute_desired_with_state(
            2,
            &dry_defense_owned,
            &BTreeMap::new(),
            RandomizerPlayerState { vault_banked: None, min_base_stat: 40, capped_items: None },
        );
        let armor_emergency_hits = d_dry.values().filter(|(_, v)| v.category == 3).count();
        assert!(
            armor_emergency_hits > 0,
            "盾牌与防具多余库存全空时应触发应急防具补给"
        );

        // 4. 卢恩弯弧低库存提权 & 投掷弹药批量包产出校验
        let mut rich_arcs = owned.clone();
        rich_arcs.insert((1, 190), 50);
        let mut low_arcs = owned.clone();
        low_arcs.insert((1, 190), 3);
        let d_rich_arc = eng.compute_desired_with_state(
            2,
            &rich_arcs,
            &BTreeMap::new(),
            RandomizerPlayerState { vault_banked: None, min_base_stat: 60, capped_items: None },
        );
        let d_low_arc = eng.compute_desired_with_state(
            2,
            &low_arcs,
            &BTreeMap::new(),
            RandomizerPlayerState { vault_banked: None, min_base_stat: 60, capped_items: None },
        );
        let arc_hits_rich = d_rich_arc
            .values()
            .filter(|(_, v)| v.category == 1 && v.item_id == 190)
            .count();
        let arc_hits_low = d_low_arc
            .values()
            .filter(|(_, v)| v.category == 1 && v.item_id == 190)
            .count();
        assert!(
            arc_hits_low > arc_hits_rich,
            "卢恩弯弧低库存时产出({arc_hits_low})应高于库存充足时({arc_hits_rich})"
        );

        let throw_ids: HashSet<i32> = [1730, 1740, 1750, 1831, 3060, 3070, 2_001_710, 2_003_001, 2_003_180, 2_003_190]
            .into_iter()
            .collect();
        let throw_pack_hits = d_bucket
            .values()
            .filter(|(_, v)| v.category == 1 && throw_ids.contains(&v.item_id) && v.quantity >= 2)
            .count();
        assert!(
            throw_pack_hits > 0,
            "稀有消耗品池应批量产出无容器限制的投掷军火弹药包"
        );
    }

    #[test]
    fn legendary_lots_and_preserve_list_stay_unrandomized() {
        let mut eng = load_real();
        let owned = full_owned(&eng);
        let d_ng2 = eng.compute_desired(2, &owned, &BTreeMap::new());

        // 1. 艾珀莉亚(10500000)、暗月大剑(3090000)、古兰桑克斯的雷电(16090000)、
        //    仿身泪滴(207000)、黑刀狄希(200000)、彗星亚兹勒(4200)、龙徽大盾护符(4003) 等全部传说级点位均不随机
        let mut checked_euporia = false;
        let mut legendary_count = 0usize;
        let mut non_legendary_randomized = 0usize;
        for e in &eng.entries {
            if !eng.merge_set.contains(&e.subclass) {
                continue;
            }
            let cat = if e.category == 6 { 2 } else { e.category };
            let base = normalize_item_id(cat, e.item_id);
            if is_legendary_item(cat, base) {
                legendary_count += 1;
                if base == 10_500_000 {
                    checked_euporia = true;
                }
                assert!(
                    !d_ng2.contains_key(&(e.lot, e.entry)),
                    "传说级神器点位不应被改为随机: {} (lot={}, item={})",
                    e.zh,
                    e.lot,
                    e.item_id
                );
            } else if d_ng2.contains_key(&(e.lot, e.entry)) {
                non_legendary_randomized += 1;
            }
        }
        assert!(checked_euporia, "分类词典应包含艾珀莉亚点位");
        assert!(legendary_count >= 35, "应保护 35+ 处传说级神器点位，实际 {legendary_count}");
        assert!(non_legendary_randomized > 50, "非传说装备应继续正常随机");

        // 2. 自定义白名单 preserve_item_ids 可保护任意 rarity=2 武器（例：名刀月隐 9060000）
        let moonveil_entry = eng
            .entries
            .iter()
            .find(|e| e.category == 2 && normalize_item_id(2, e.item_id) == 9_060_000)
            .cloned()
            .expect("词典应包含名刀月隐");
        assert!(
            d_ng2.contains_key(&(moonveil_entry.lot, moonveil_entry.entry)),
            "未加入白名单时，已持有的名刀月隐默认走随机"
        );
        eng.rules.randomizer.preserve_item_ids.push(9_060_000);
        eng.rebuild_indices();
        let d_custom = eng.compute_desired(2, &owned, &BTreeMap::new());
        assert!(
            !d_custom.contains_key(&(moonveil_entry.lot, moonveil_entry.entry)),
            "加入 preserveItemIds 后，名刀月隐点位应保持原物不随机"
        );

        // 3. preserveSpiritAshLots=true 时，全部骨灰点位（含白金之子勒缇娜等非传说骨灰）均保持原物不替换
        let mut spirit_ash_checked = 0usize;
        for e in &eng.entries {
            if e.subclass == "spiritAsh" {
                spirit_ash_checked += 1;
                assert!(
                    !d_ng2.contains_key(&(e.lot, e.entry)),
                    "骨灰点位不应被随机替换: {} (lot={}, item={})",
                    e.zh,
                    e.lot,
                    e.item_id
                );
            }
        }
        assert!(
            spirit_ash_checked >= 60,
            "应保护 60+ 处骨灰点位原物不替换，实际 {spirit_ash_checked}"
        );

        // 4. 剧情支线刚需装备（孪生套装 600000/600100/600200/600300）即使在满背包的 NG+1 / NG+2 / NG+3 也必须全部保留原物
        let d_ng1 = eng.compute_desired(1, &owned, &BTreeMap::new());
        let d_ng3 = eng.compute_desired(3, &owned, &BTreeMap::new());
        let mut twinned_checked = 0usize;
        for e in &eng.entries {
            if e.category == 3 && matches!(e.item_id, 600_000 | 600_100 | 600_200 | 600_300) {
                twinned_checked += 1;
                assert!(
                    !d_ng1.contains_key(&(e.lot, e.entry))
                        && !d_ng2.contains_key(&(e.lot, e.entry))
                        && !d_ng3.contains_key(&(e.lot, e.entry)),
                    "剧情刚需孪生套装点位绝不能被替换或随机: {} (lot={}, item={})",
                    e.zh,
                    e.lot,
                    e.item_id
                );
            }
        }
        assert!(
            twinned_checked >= 16,
            "词典中全部孪生套装点位应受保护，实际检查={twinned_checked}"
        );
    }

    #[test]
    fn enemy_drop_upgrade_scales_stones_worts_runes_and_caps_below_ancient() {
        let eng = load_real();
        let stone1 = LotSlotVal { item_id: 10_100, category: 1, quantity: 1 }; // 锻造石【1】
        let somber1 = LotSlotVal { item_id: 10_160, category: 1, quantity: 1 }; // 失色锻造石【1】
        let wort1 = LotSlotVal { item_id: 10_900, category: 1, quantity: 1 }; // 墓地铃兰【1】
        let rune1 = LotSlotVal { item_id: 2900, category: 1, quantity: 1 }; // 黄金卢恩【1】
        let ancient_std = LotSlotVal { item_id: 10_140, category: 1, quantity: 1 }; // 古龙岩锻造石
        let sword = LotSlotVal { item_id: 2_000_000, category: 2, quantity: 1 }; // 普通武器

        // NG0 绝不改动
        assert!(eng.upgrade_enemy_drop_slot(stone1, 0).is_none());

        // NG+1 升阶 1 级，数量保持 1
        let s1_ng1 = eng.upgrade_enemy_drop_slot(stone1, 1).expect("NG+1 应升阶锻造石");
        assert_eq!(s1_ng1.item_id, 10_101); // 锻造石【2】
        assert_eq!(s1_ng1.quantity, 1);

        // NG+3（四周末）：锻造石【1】升到【4】且数量 ×2
        let s1_ng3 = eng.upgrade_enemy_drop_slot(stone1, 3).expect("NG+3 应升阶锻造石");
        assert!(s1_ng3.item_id >= 10_103 && s1_ng3.item_id <= 10_107);
        assert_eq!(s1_ng3.quantity, 2);

        // NG+7 封顶在普通锻造石【8】(10107)、失色【9】(10200)、铃兰【9】(10908)，绝不升到古龙岩/大朵铃兰
        let s1_ng7 = eng.upgrade_enemy_drop_slot(stone1, 7).unwrap();
        assert_eq!(s1_ng7.item_id, 10_107);
        assert_eq!(s1_ng7.quantity, 3);
        let smb_ng7 = eng.upgrade_enemy_drop_slot(somber1, 7).unwrap();
        assert_eq!(smb_ng7.item_id, 10_200);
        assert_eq!(smb_ng7.quantity, 3);
        let gw_ng7 = eng.upgrade_enemy_drop_slot(wort1, 7).unwrap();
        assert_eq!(gw_ng7.item_id, 10_908);
        let r_ng3 = eng.upgrade_enemy_drop_slot(rune1, 3).unwrap();
        assert!(r_ng3.item_id > 2905);
        assert_eq!(r_ng3.quantity, 1);

        // 古龙岩本身与怪物装备掉落绝不触碰
        assert!(eng.upgrade_enemy_drop_slot(ancient_std, 7).is_none());
        assert!(eng.upgrade_enemy_drop_slot(sword, 7).is_none());

        // 星光碎片（1290）随周目放大（NG+1 ×2 / NG+2 ×4 / NG+3 ×6 / NG+4 ×8 / NG+5+ ×10，上限 10）
        let shard_entry = CatalogEntry {
            lot: 999_999,
            entry: 0,
            flag: 0,
            item_id: 1_290,
            category: 1,
            zh: "星光碎片".into(),
            quantity: 1,
            class: "consumable".into(),
            subclass: "consumable".into(),
            dlc: false,
        };
        let tier = &eng.rules.randomizer.value_ladder[0];
        assert_eq!(eng.upgrade_precious_consumable(&shard_entry, tier, 1).unwrap().quantity, 2);
        assert_eq!(eng.upgrade_precious_consumable(&shard_entry, tier, 2).unwrap().quantity, 4);
        assert_eq!(eng.upgrade_precious_consumable(&shard_entry, tier, 3).unwrap().quantity, 6);
        assert_eq!(eng.upgrade_precious_consumable(&shard_entry, tier, 4).unwrap().quantity, 8);
        assert_eq!(eng.upgrade_precious_consumable(&shard_entry, tier, 5).unwrap().quantity, 10);
    }

    #[test]
    fn capped_consumables_and_runes_auto_replace_while_protecting_key_items() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("..");
        let eng = ConversionEngine::load(
            &root.join("data/collectibles-classified.json"),
            &root.join("devloop/rules/conversion-rules.json"),
        )
        .expect("load catalog & rules");

        let mut owned: HashMap<(i32, i32), u32> = HashMap::new();
        for e in &eng.entries {
            let cat = if e.category == 6 { 2 } else { e.category };
            let bid = normalize_item_id(cat, e.item_id);
            owned.entry((cat, bid)).or_insert(1);
        }

        // 模拟多个常见消耗品/素材/卢恩达到背包+木箱硬上限：
        // 龙心脏(10060)、腌制黄金鸟爪(1200)、温热石(3310)、黄金卢恩【12】(2911)、王之卢恩(2919)、古龙岩锻造石(10140)
        // 并故意放入受保护的关键/容器/成长道具：灵药圣杯瓶(251)、纯净金针(8975)、龟裂壶(9500)、黄金种子(10010)
        let mut capped: HashSet<(i32, i32)> = HashSet::new();
        for gid in [10_060, 1_200, 3_310, 2_911, 2_919, 10_140, 251, 8_975, 9_500, 10_010] {
            capped.insert((1, gid));
        }

        let desired = eng.compute_desired_with_state(
            3,
            &owned,
            &BTreeMap::new(),
            RandomizerPlayerState {
                vault_banked: None,
                min_base_stat: 99,
                capped_items: Some(&capped),
            },
        );

        // 1. 凡安全可替换点位（消耗品/卢恩/强化素材/已转换点位），其最终产出绝不能落入已满集合
        for e in &eng.entries {
            if e.entry >= 8 {
                continue;
            }
            let (eff_cat, eff_id, was_conv) = match desired.get(&(e.lot, e.entry)) {
                Some((_, v)) => {
                    let c = if v.category == 6 { 2 } else { v.category };
                    (c, normalize_item_id(c, v.item_id), true)
                }
                None => {
                    let c = if e.category == 6 { 2 } else { e.category };
                    (c, normalize_item_id(c, e.item_id), false)
                }
            };
            if is_safe_full_cap_replaceable(e, eff_cat, eff_id, was_conv) {
                assert!(
                    !capped.contains(&(eff_cat, eff_id)),
                    "满上限道具 ({eff_cat},{eff_id}) 不应再出现在可替换槽位 lot={} entry={} class={}",
                    e.lot,
                    e.entry,
                    e.class
                );
            }
        }

        // 2. 原本保留原物的珍稀消耗品（如龙心脏 10060）在满仓时必须已被自动改写成其它未满随机道具
        let dragon_heart_lots: Vec<&CatalogEntry> = eng
            .entries
            .iter()
            .filter(|e| e.category == 1 && e.item_id == 10_060 && e.flag != 0)
            .collect();
        assert!(!dragon_heart_lots.is_empty());
        for dh in dragon_heart_lots {
            let replaced = desired
                .get(&(dh.lot, dh.entry))
                .expect("满仓龙心脏点位应被自动替换为未满随机道具");
            assert_ne!(
                (replaced.1.category, replaced.1.item_id),
                (1, 10_060),
                "满仓龙心脏点位不应仍产出龙心脏"
            );
        }

        // 3. 灵药圣杯瓶(251)/纯净金针(8975)/龟裂壶(9500)/黄金种子(10010) 绝不可被满仓替换逻辑触碰
        for e in &eng.entries {
            if e.category == 1 && matches!(e.item_id, 251 | 8_975 | 9_500 | 10_010) {
                assert!(
                    !desired.contains_key(&(e.lot, e.entry)),
                    "受保护道具 {} (id={}) 绝不可被满仓替换",
                    e.zh,
                    e.item_id
                );
            }
        }
    }

    #[test]
    fn voice_skulls_and_reusable_tools_convert_when_owned_only() {
        let eng = load_real();
        let target_ids = [
            2_200, 2_201, 2_202, 2_203, 2_204, 2_205, 2_206, 2_207, 2_002_150,
            3_000, 3_040, 3_080,
            2_002_010, 2_002_020, 2_002_030, 2_003_000, 2_003_130, 2_003_140,
        ];
        let lots: Vec<&CatalogEntry> = eng
            .entries
            .iter()
            .filter(|e| e.category == 1 && target_ids.contains(&e.item_id))
            .collect();
        assert_eq!(lots.len(), target_ids.len(), "应覆盖全部 9 个唤声泥颅 + 9 个非消耗变形/工具");

        let unowned = eng.compute_desired_with_state(
            4,
            &HashMap::new(),
            &BTreeMap::new(),
            RandomizerPlayerState::default(),
        );
        for e in &lots {
            assert_eq!(e.class, "single", "{} 应分类为 single", e.zh);
            assert!(
                !unowned.contains_key(&(e.lot, e.entry)),
                "未持有 {} 时必须保留原物",
                e.zh
            );
        }

        let mut owned = HashMap::new();
        for id in target_ids {
            owned.insert((1, id), 1);
        }
        let desired = eng.compute_desired_with_state(
            4,
            &owned,
            &BTreeMap::new(),
            RandomizerPlayerState::default(),
        );
        for e in &lots {
            let replaced = desired
                .get(&(e.lot, e.entry))
                .unwrap_or_else(|| panic!("已持有 {} (lot={}) 应被随机替换", e.zh, e.lot));
            assert_ne!((replaced.1.category, replaced.1.item_id), (1, e.item_id));
        }
    }

    #[test]
    fn host_owner_defaults_to_ngp_and_supports_guide_hud_handoff() {
        let mut eng = load_real();
        assert_eq!(eng.rules.host_owner, DEFAULT_HOST_OWNER);
        assert!(eng.is_owned_by("ngp-me3-host"));
        assert!(!eng.is_owned_by("guide-hud"));
        assert!(eng.is_active_for_owner("ngp-me3-host"));
        assert!(!eng.is_active_for_owner("guide-hud"));

        eng.rules.host_owner = "guide-hud".to_string();
        assert!(!eng.is_owned_by("ngp-me3-host"));
        assert!(eng.is_owned_by("guide-hud"));
        assert!(eng.is_owned_by("GUIDE-HUD"));
        assert!(!eng.is_active_for_owner("ngp-me3-host"));
        assert!(eng.is_active_for_owner("guide-hud"));

        eng.rules.host_owner.clear();
        assert!(eng.is_owned_by("ngp-me3-host"));
    }

    #[test]
    fn carryover_lore_notes_convert_when_owned_and_preserve_quest_letters() {
        let eng = load_real();

        let lore_lots: Vec<&CatalogEntry> = eng
            .entries
            .iter()
            .filter(|e| is_carryover_lore_note_goods(e.category, e.item_id))
            .collect();
        assert!(
            lore_lots.iter().any(|e| e.item_id == 2_008_025)
                && lore_lots.iter().any(|e| e.item_id == 2_008_032),
            "目录应包含燃炉工匠的笔记(2008025)与被丢弃的日记(2008032)"
        );

        // 1. 尚未持有时必须完整保留原物
        let empty_owned = HashMap::new();
        let desired_unowned = eng.compute_desired_with_state(
            3,
            &empty_owned,
            &BTreeMap::new(),
            RandomizerPlayerState {
                vault_banked: None,
                min_base_stat: 60,
                capped_items: None,
            },
        );
        for e in &lore_lots {
            assert!(
                !desired_unowned.contains_key(&(e.lot, e.entry)),
                "未持有 {} 时必须保留原物",
                e.zh
            );
        }

        // 2. 已持有时自动转为高价值随机奖励/高阶卢恩；同时任务信件与火种仍 100% 保护绝不替换
        let mut owned = HashMap::new();
        owned.insert((1, 2_008_025), 1);
        owned.insert((1, 2_008_032), 1);
        owned.insert((1, 2_008_029), 1); // 修士的信
        owned.insert((1, 2_008_034), 1); // 蕾妲留下的信
        owned.insert((1, 2_008_021), 1); // 梅瑟莫的火种
        let desired_owned = eng.compute_desired_with_state(
            3,
            &owned,
            &BTreeMap::new(),
            RandomizerPlayerState {
                vault_banked: None,
                min_base_stat: 60,
                capped_items: None,
            },
        );
        for e in &lore_lots {
            let replaced = desired_owned
                .get(&(e.lot, e.entry))
                .expect("已持有的跨周目纯情报纸条应自动转化");
            assert_ne!(
                (replaced.1.category, replaced.1.item_id),
                (1, e.item_id),
                "{} 转化后不应仍为原物",
                e.zh
            );
        }
        for e in &eng.entries {
            if e.category == 1 && matches!(e.item_id, 2_008_029 | 2_008_034 | 2_008_021) {
                assert!(
                    !desired_owned.contains_key(&(e.lot, e.entry)),
                    "支线/关键道具 {} 绝不可被替换",
                    e.zh
                );
            }
        }
    }
}
