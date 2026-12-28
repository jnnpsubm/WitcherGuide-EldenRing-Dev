"""Build the official-terminology English translation pack (en.json) for portable WitcherGuide."""
import argparse
import json
import pathlib
import re

CJK_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９＋－×／（）「」『』【】、。，；：！？", "0123456789+-x/()\"\"\"\"[],.,;:!?")

MAP_TITLES_EN = {
    "m10_00_00_00": "Stormveil Castle",
    "m10_01_00_00": "Chapel of Anticipation",
    "m11_00_00_00": "Leyndell, Royal Capital",
    "m11_05_00_00": "Leyndell, Ashen Capital",
    "m11_10_00_00": "Roundtable Hold",
    "m11_70_00_00": "Divine Bridge Colosseum Branch",
    "m11_71_00_00": "Royal Colosseum",
    "m11_72_00_00": "Caelid Colosseum",
    "m12_01_00_00": "Ainsel River, Nokstella & Lake of Rot",
    "m12_02_00_00": "Siofra River & Nokron, Eternal City",
    "m12_03_00_00": "Deeproot Depths",
    "m12_04_00_00": "Astel Boss Arena",
    "m12_05_00_00": "Mohgwyn Palace",
    "m12_07_00_00": "Siofra River Well Depths",
    "m13_00_00_00": "Crumbling Farum Azula",
    "m14_00_00_00": "Academy of Raya Lucaria",
    "m15_00_00_00": "Miquella's Haligtree & Elphael",
    "m16_00_00_00": "Volcano Manor",
    "m18_00_00_00": "Fringefolk Hero's Grave",
    "m19_00_00_00": "Stone Platform (Erdtree Interior)",
    "m20_00_00_00": "Belurat, Tower Settlement",
    "m20_01_00_00": "Enir-Ilim",
    "m21_00_00_00": "Shadow Keep (Main Gate & Church District)",
    "m21_01_00_00": "Shadow Keep (Specimen Storehouse)",
    "m21_02_00_00": "Shadow Keep (West Rampart & Loft)",
    "m22_00_00_00": "Stone Coffin Fissure",
    "m25_00_00_00": "Finger Birthing Grounds",
    "m28_00_00_00": "Midra's Manse",
    "m30_00_00_00": "Tombsward Catacombs",
    "m30_01_00_00": "Impaler's Catacombs",
    "m30_02_00_00": "Stormfoot Catacombs",
    "m30_03_00_00": "Road's End Catacombs",
    "m30_04_00_00": "Murkwater Catacombs",
    "m30_05_00_00": "Black Knife Catacombs",
    "m30_06_00_00": "Cliffbottom Catacombs",
    "m30_07_00_00": "Wyndham Catacombs",
    "m30_08_00_00": "Sainted Hero's Grave",
    "m30_09_00_00": "Gelmir Hero's Grave",
    "m30_10_00_00": "Auriza Hero's Grave",
    "m30_11_00_00": "Deathtouched Catacombs",
    "m30_12_00_00": "Unsightly Catacombs",
    "m30_13_00_00": "Auriza Side Tomb",
    "m30_14_00_00": "Minor Erdtree Catacombs",
    "m30_15_00_00": "Caelid Catacombs",
    "m30_16_00_00": "War-Dead Catacombs",
    "m30_17_00_00": "Giant-Conquering Hero's Grave",
    "m30_18_00_00": "Giants' Mountaintop Catacombs",
    "m30_19_00_00": "Consecrated Snowfield Catacombs",
    "m30_20_00_00": "Hidden Path to the Haligtree",
    "m31_00_00_00": "Murkwater Cave",
    "m31_01_00_00": "Earthbore Cave",
    "m31_02_00_00": "Tombsward Cave",
    "m31_03_00_00": "Groveside Cave",
    "m31_04_00_00": "Stillwater Cave",
    "m31_05_00_00": "Lakeside Crystal Cave",
    "m31_06_00_00": "Academy Crystal Cave",
    "m31_07_00_00": "Seethewater Cave",
    "m31_09_00_00": "Volcano Cave",
    "m31_10_00_00": "Dragonbarrow Cave",
    "m31_11_00_00": "Sellia Hideaway",
    "m31_12_00_00": "Cave of the Forlorn",
    "m31_15_00_00": "Coastal Cave",
    "m31_17_00_00": "Highroad Cave",
    "m31_18_00_00": "Perfumer's Grotto",
    "m31_19_00_00": "Sage's Cave",
    "m31_20_00_00": "Abandoned Cave",
    "m31_21_00_00": "Gaol Cave",
    "m31_22_00_00": "Spiritcaller Cave",
    "m32_00_00_00": "Morne Tunnel",
    "m32_01_00_00": "Limgrave Tunnels",
    "m32_02_00_00": "Raya Lucaria Crystal Tunnel",
    "m32_04_00_00": "Old Altus Tunnel",
    "m32_05_00_00": "Altus Tunnel",
    "m32_07_00_00": "Gael Tunnel",
    "m32_08_00_00": "Sellia Crystal Tunnel",
    "m32_11_00_00": "Yelough Anix Tunnel",
    "m34_10_00_00": "Divine Tower of Limgrave",
    "m34_11_00_00": "Carian Study Hall & Divine Tower of Liurnia",
    "m34_12_00_00": "Sealed Tunnel & Divine Tower of West Altus",
    "m34_13_00_00": "Divine Tower of Caelid",
    "m34_14_00_00": "Divine Tower of East Altus",
    "m34_15_00_00": "Isolated Divine Tower",
    "m35_00_00_00": "Subterranean Shunning-Grounds",
    "m39_20_00_00": "Ruin-Strewn Precipice",
    "m40_00_00_00": "Fog Rift Catacombs",
    "m40_01_00_00": "Scorpion River Catacombs",
    "m40_02_00_00": "Darklight Catacombs",
    "m41_00_00_00": "Belurat Gaol",
    "m41_01_00_00": "Bonny Gaol",
    "m41_02_00_00": "Lamenters' Gaol",
    "m42_00_00_00": "Ruined Forge Lava Intake",
    "m42_02_00_00": "Ruined Forge of Starfall Past",
    "m42_03_00_00": "Taylew's Ruined Forge",
    "m43_00_00_00": "Rivermouth Cave",
    "m43_01_00_00": "Dragon's Pit",
}

REGION_TITLES_EN = {
    "limgrave_west_stormhill": ("Limgrave (West) & Stormhill", "Base World Region"),
    "weeping_peninsula": ("Weeping Peninsula & Castle Morne", "Base World Region"),
    "limgrave_east_mistwood": ("Limgrave (East) & Mistwood", "Base World Region"),
    "liurnia_lakes": ("Liurnia of the Lakes (East / North / West)", "Base World Region"),
    "caria_manor_moonlight": ("Caria Manor, Three Sisters & Moonlight Altar", "Base World Region"),
    "siofra_nokron": ("Siofra River & Nokron, Eternal City", "Base World Region"),
    "caelid_dragonbarrow_redmane": ("Caelid, Greyoll's Dragonbarrow & Redmane Castle", "Base World Region"),
    "ainsel_nokstella_rot": ("Ainsel River, Nokstella & Lake of Rot", "Base World Region"),
    "altus_plateau_south": ("Altus Plateau (Heartland & Ruin-Strewn Precipice)", "Base World Region"),
    "mt_gelmir_outer": ("Mt. Gelmir (Outer Mountain Path)", "Base World Region"),
    "shaded_castle_north_altus": ("The Shaded Castle & North Altus", "Base World Region"),
    "capital_outskirts": ("Capital Outskirts & Sealed Tunnel", "Base World Region"),
    "leyndell_capital_full": ("Leyndell, Royal Capital (incl. Sewers & Ashen Capital)", "Base World Region"),
    "deeproot_depths": ("Deeproot Depths", "Base World Region"),
    "mountaintops_giants": ("Mountaintops of the Giants & Forge of the Giants", "Base World Region"),
    "consecrated_snowfield": ("Consecrated Snowfield", "Base World Region"),
    "mohgwyn_palace": ("Mohgwyn Palace", "Base World Region"),
    "dlc_gravesite_ensis": ("Gravesite Plain, Ellac River & Castle Ensis", "Shadow of the Erdtree Region"),
    "dlc_cerulean_jagged_peak": ("Cerulean Coast & Jagged Peak", "Shadow of the Erdtree Region"),
    "dlc_scadu_altus_hinterland": ("Scadu Altus, Bonny Village, Hinterland & Finger Ruins", "Shadow of the Erdtree Region"),
    "dlc_abyssal_woods": ("Abyssal Woods", "Shadow of the Erdtree Region"),
    "dlc_rauh_ruins": ("Ancient Ruins of Rauh & Rauh Base", "Shadow of the Erdtree Region"),
    "legacy_stormveil": ("Stormveil Castle (incl. Chapel & Divine Tower)", "Legacy Dungeon"),
    "legacy_roundtable": ("Roundtable Hold", "Legacy Dungeon"),
    "legacy_raya_lucaria": ("Academy of Raya Lucaria", "Legacy Dungeon"),
    "legacy_volcano_manor": ("Volcano Manor", "Legacy Dungeon"),
    "legacy_haligtree": ("Miquella's Haligtree & Elphael", "Legacy Dungeon"),
    "legacy_farum_azula": ("Crumbling Farum Azula", "Legacy Dungeon"),
    "legacy_belurat": ("Belurat, Tower Settlement", "Shadow Realm Legacy Dungeon"),
    "legacy_shadow_keep": ("Shadow Keep (All Districts)", "Shadow Realm Legacy Dungeon"),
    "legacy_stone_coffin": ("Stone Coffin Fissure & Finger Birthing Grounds", "Shadow Realm Legacy Dungeon"),
    "legacy_midras_manse": ("Midra's Manse", "Shadow Realm Legacy Dungeon"),
    "legacy_ener_ilim": ("Enir-Ilim", "Shadow Realm Legacy Dungeon"),
    "dungeon_catacombs": ("Base Game Catacombs", "Minor Dungeons"),
    "dungeon_hero_graves": ("Base Game Hero's Graves", "Minor Dungeons"),
    "dungeon_caves": ("Base Game Caves", "Minor Dungeons"),
    "dungeon_tunnels": ("Base Game Tunnels", "Minor Dungeons"),
    "dungeon_divine_towers": ("Divine Towers & Stone Platform", "Minor Dungeons"),
    "dlc_minor_dungeons": ("Shadow Realm Catacombs, Gaols, Caves & Forges", "Shadow Realm Minor Dungeons"),
}

EXTRA_PHRASES = {
    # Guides & choices
    "全剧情与兼容结局｜全收集": "All Quests & Compatible Endings | 100% Collection",
    "二周目+全剧情与全收集｜就近推进·免提前腰灯与强化回访": "NG+ All Quests & 100% Collection | Direct Progression",
    "交界地探索｜结局未定·全收集": "Lands Between Exploration | Open Ending · 100% Collection",
    "兼容结局资格尽量保留，终局由玩家选择": "Preserves ending eligibility where possible; choose your ending at the finale.",
    "逐场所固定拾取、宝箱、强化材料、普通消耗品与保证奖励；随机掉落和可再生采集另列": "Per-area fixed pickups, chests, upgrade materials, consumables, and guaranteed drops; random/farmable drops are listed separately.",
    "大书库门外：帮瑟濂还是帮杰廉": "Outside Grand Library: Side with Sellen or Jerren",
    "帮瑟濂": "Assist Sorceress Sellen",
    "帮杰廉": "Assist Witch-Hunter Jerren",
    # Common NPCs, Bosses & Places
    "史东薇尔城": "Stormveil Castle", "候王礼拜堂": "Chapel of Anticipation",
    "王城罗德尔": "Leyndell, Royal Capital", "灰城罗德尔": "Leyndell, Ashen Capital",
    "灰烬王城": "Ashen Capital", "“灰烬王城”罗德尔": "Leyndell, Ashen Capital",
    "圆桌厅堂": "Roundtable Hold", "安瑟尔河": "Ainsel River",
    "诺克史黛拉": "Nokstella", "腐败湖": "Lake of Rot",
    "希芙拉河": "Siofra River", "诺克隆恩": "Nokron, Eternal City",
    "诺克隆": "Nokron", "永恒之城": "Eternal City",
    "深根底层": "Deeproot Depths", "蒙格温王朝": "Mohgwyn Palace",
    "逐渐崩毁的法姆·亚兹拉": "Crumbling Farum Azula", "法姆·亚兹拉": "Farum Azula",
    "雷亚卢卡利亚魔法学院": "Academy of Raya Lucaria", "魔法学院": "Raya Lucaria Academy",
    "米凯拉的圣树": "Miquella's Haligtree", "艾布雷菲尔": "Elphael, Brace of the Haligtree",
    "火山官邸": "Volcano Manor", "卡利亚城寨": "Caria Manor",
    "宁姆格福": "Limgrave", "风暴山丘": "Stormhill",
    "啜泣半岛": "Weeping Peninsula", "摩恩城": "Castle Morne",
    "雾林": "Mistwood", "湖之利耶尼亚": "Liurnia of the Lakes",
    "利耶尼亚": "Liurnia", "盖利德": "Caelid",
    "桂奥尔龙墓": "Greyoll's Dragonbarrow", "龙墓": "Dragonbarrow",
    "红狮子城": "Redmane Castle", "亚坛高原": "Altus Plateau",
    "亚坛": "Altus", "格密尔火山": "Mt. Gelmir",
    "格密尔": "Gelmir", "日荫城": "The Shaded Castle",
    "王城外围": "Capital Outskirts", "王城下水道": "Subterranean Shunning-Grounds",
    "王城": "Leyndell", "巨人山顶": "Mountaintops of the Giants",
    "化圣雪原": "Consecrated Snowfield", "索尔城": "Castle Sol",
    "“仪典镇”奥缇那": "Ordina, Liturgical Town", "仪典镇": "Ordina",
    "墓地平原": "Gravesite Plain", "艾拉克河": "Ellac River",
    "恩希斯城": "Castle Ensis", "青蓝海岸": "Cerulean Coast",
    "尖刺山": "Jagged Peak", "幽影亚坛": "Scadu Altus",
    "波尼村": "Bonny Village", "谷底深林": "Abyssal Woods",
    "劳弗古遗迹": "Ancient Ruins of Rauh", "塔之镇贝瑞特": "Belurat, Tower Settlement",
    "「塔之镇」贝瑞特": "Belurat, Tower Settlement", "艾尼尔·伊利姆": "Enir-Ilim",
    "幽影城": "Shadow Keep", "物种保藏库": "Specimen Storehouse",
    "保藏库": "Specimen Storehouse", "石棺大裂谷": "Stone Coffin Fissure",
    "米德拉的府邸": "Midra's Manse", "幽影之地": "Realm of Shadow",
    "交界地": "Lands Between", "卡利亚书斋": "Carian Study Hall",
    "神授塔": "Divine Tower", "神授桥": "Divine Bridge",
    "归还塔": "Tower of Return", "四钟楼": "The Four Belfries",
    "三姊妹塔": "Three Sisters", "月光祭坛": "Moonlight Altar",
    "蕾娜魔法师塔": "Renna's Rise", "蕾娜之塔": "Renna's Rise",
    "菈妮魔法师塔": "Ranni's Rise", "赛尔维斯魔法师塔": "Seluvis's Rise",
    "艾雷教堂": "Church of Elleh", "第四玛莉卡教堂": "Fourth Church of Marika",
    "第三玛莉卡教堂": "Third Church of Marika", "龙飨教堂": "Church of Dragon Communion",
    "引导之始": "The First Step", "关卡前方": "Gatefront",
    "献祭大桥": "Bridge of Sacrifice", "圣人桥": "Saintsbridge",
    "水唤村": "Summonwater Village", "穿林大桥": "Forest-Spanning Greatbridge",
    "古遗迹断崖": "Ruin-Strewn Precipice", "洛德大升降机": "Grand Lift of Rold",
    "迪可达斯大升降机": "Grand Lift of Dectus", "导水桥": "Aqueduct",
    "隐居商人的破屋": "Isolated Merchant's Shack", "习战者的破屋": "Warmaster's Shack",
    "画家的破屋": "Artist's Shack", "离教废屋": "Apostate Derelict",
    "祖灵森林": "Ancestral Woods", "地底大道旁": "Underground Roadside",
    "绝路地下墓地": "Road's End Catacombs", "崖底地下墓地": "Cliffbottom Catacombs",
    "亚雷萨副墓地": "Auriza Side Tomb", "亚雷萨英雄墓地": "Auriza Hero's Grave",
    "贤者洞窟": "Sage's Cave", "留水洞窟": "Stillwater Cave",
    "湖旁结晶洞窟": "Lakeside Crystal Cave", "学院结晶洞窟": "Academy Crystal Cave",
    "雷亚卢卡利亚结晶坑道": "Raya Lucaria Crystal Tunnel",
    "盖尔要塞": "Fort Gael", "海德要塞": "Fort Haight",
    # NPCs & Bosses
    "梅琳娜": "Melina", "菈妮": "Ranni", "伊吉": "Iji", "布莱泽": "Blaidd",
    "赛尔维斯": "Seluvis", "毕迪": "Pidia", "罗德莉卡": "Roderika", "罗杰尔": "Rogier",
    "涅斐丽": "Nepheli Loux", "葛托克": "Gatekeeper Gostoc", "葛瑞克": "Godrick",
    "玛尔基特": "Margit", "蕾娜菈": "Rennala", "拉塔恩": "Radahn",
    "拉卡德": "Rykard", "塔妮丝": "Tanith", "菈雅": "Rya", "贝纳尔": "Bernahl",
    "柯林": "Corhyn", "金面具": "Goldmask", "百智爵士": "Sir Gideon Ofnir",
    "百智": "Gideon Ofnir", "米莉森": "Millicent", "格威": "Gowry",
    "菲雅": "Fia", "帕奇": "Patches", "亚历山大": "Alexander",
    "柏克": "Boc", "梵雷": "Varré", "尤拉": "Yura", "海妲": "Hyetta",
    "修古": "Hewg", "咖列": "Kalé", "野兽祭司古兰格": "Gurranq, Beast Clergyman",
    "古兰格": "Gurranq", "D": "D", "瑟濂": "Sellen", "杰廉": "Jerren",
    "亚人女王": "Demi-Human Queen", "黑刀刺客": "Black Knife Assassin",
    "熔炉骑士": "Crucible Knight", "铃珠猎人": "Bell Bearing Hunter",
    "唤声船": "Tibia Mariner", "大树守卫": "Tree Sentinel",
    "黄金树守卫": "Tree Sentinel", "狮子混种": "Leonine Misbegotten",
    "艾丝缇": "Astel", "蒙格": "Mohg", "玛莲妮亚": "Malenia",
    "女武神": "Malenia", "黑剑": "Maliketh", "荷莱·露": "Hoarah Loux",
    "艾尔登之兽": "Elden Beast", "拉达冈": "Radagon",
    "梅瑟莫": "Messmer", "蕾菈娜": "Rellana", "米凯拉": "Miquella",
    # Items & Materials
    "黄金卢恩": "Golden Rune", "幽影之地卢恩": "Shadow Realm Rune",
    "稀人卢恩": "Numen's Rune", "英雄卢恩": "Hero's Rune", "王之卢恩": "Lord's Rune",
    "锻造石": "Smithing Stone", "失色锻造石": "Somber Smithing Stone",
    "古龙岩锻造石": "Ancient Dragon Smithing Stone", "古龙岩失色锻造石": "Somber Ancient Dragon Smithing Stone",
    "墓地铃兰": "Grave Glovewort", "灵依墓地铃兰": "Ghost Glovewort",
    "大朵墓地铃兰": "Great Grave Glovewort", "大朵灵依墓地铃兰": "Great Ghost Glovewort",
    "黄金种子": "Golden Seed", "圣杯滴露": "Sacred Tear",
    "幽影树碎片": "Scadutree Fragment", "灵灰": "Revered Spirit Ash",
    "星光碎片": "Starlight Shard", "卢恩弯弧": "Rune Arc",
    "石剑钥匙": "Stonesword Key", "泪滴幼体": "Larval Tear",
    "携带照明灯": "Lantern", "提灯": "Lantern", "龟裂壶": "Cracked Pot",
    "仪式壶": "Ritual Pot", "调香瓶": "Perfume Bottle",
    "制作笔记": "Cookbook", "死根": "Deathroot", "铃珠": "Bell Bearing",
    "猎犬长牙": "Bloodhound's Fang", "战灰": "Ash of War", "护符": "Talisman",
    "骨灰": "Spirit Ash", "追忆": "Remembrance", "火星蝶": "Smoldering Butterfly",
    "圣甲虫": "Teardrop Scarab", "携带": "Lantern", "赐福": "Site of Grace",
    # Common Terms
    "商人": "Merchant", "流浪商人": "Nomadic Merchant", "遁世商人": "Isolated Merchant",
    "见弃商人": "Abandoned Merchant", "学院桥商人": "Academy Gate Merchant",
    "湖边商人": "Liurnia Merchant", "头目门拉杆": "Boss Door Lever",
    "开启头目门拉杆": "Pull Boss Door Lever", "头目": "Boss", "头目门": "Boss Door",
    "洞内采集": "Dungeon Pickup", "附近收集": "Nearby Pickup",
    "顺路收集": "On-Route Pickup", "沿途收集": "En-Route Pickup",
    "城寨收集": "Manor Pickup", "同层采集": "Same-Floor Pickup",
    "击败敌人": "Defeat Enemy", "击败": "Defeat",
    "途经点亮": "Touch Along Route", "激活赐福": "Activate Site of Grace",
    "开启赐福": "Activate Site of Grace", "点亮": "Light",
    "购买": "Purchase", "交付": "Deliver", "交谈": "Talk to", "对话": "Talk to",
    "传送门": "Waygate", "传送宝箱": "Transporter Chest",
    "升降机": "Lift", "电梯": "Lift", "梯子": "Ladder", "灵魂气流": "Spiritspring",
    "幻影墙": "Illusory Wall", "封印监牢": "Evergaol", "石剑雾门": "Imp Seal",
    "射下气球": "Shoot Down Balloon", "点燃希芙拉河火盆": "Light Siofra Brazier",
    "开启沿途门并接续收集": "Open Gate & Continue", "全追忆": "Remembrance",
    "自由复制任意追忆": "Duplicate Any Remembrance", "可选": "Optional",
    "卢恩": "Runes", "点位": "Spot", "处": "spots",
    # Brand stripping (never emit uploader/site names in English)
    "游民星空攻略推荐": "Recommended Route", "游民星空": "", "紫雨": "",
    "路书17": "Region Guide", "路书36": "Shadow Guide",
}


def strip_brands(text: str) -> str:
    text = text.replace("游民星空攻略推荐", "Recommended Route").replace("｜", " | ")
    text = re.sub(r"(?i)\bgamersky\b|\bziyu\b|游民星空|紫雨", "", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def norm_text(s: str) -> str:
    return strip_brands(s).translate(FULLWIDTH_DIGITS)


def has_cjk(s: str) -> bool:
    return bool(s and CJK_RE.search(s))


def build_glossaries(lab: pathlib.Path):
    def load(rel):
        p = lab / rel
        return json.loads(p.read_bytes()) if p.is_file() else None

    lib = load("data/guides/library.json")
    er_reg = load("data/guides/ernav-regions.json")
    graces_doc = load("data/guides/native-recovery-graces.json")
    handoffs_doc = load("data/guides/travel-handoffs.json")
    doors_doc = load("data/guides/door-operations.json")
    boss_doc = load("data/guides/boss-details.json")
    safety_doc = load("data/guides/route-safety-policy.json")
    map_targets_doc = load("data/guides/map-targets.json")
    nat_items = load("data/guides/native-item-names.json") or []
    fl_list = load("data/flag-labels.json") or []
    il_recs = (load("data/itemlot-detectors.json") or {}).get("records", [])
    sd_recs = (load("data/shop-detectors.json") or {}).get("records", [])
    cat = load("data/detection-catalog.json") or {}

    flag_en = {}
    zh_item_en = {}

    def put_flag_en(fid, name):
        s = (name or "").strip()
        if s and not has_cjk(s):
            s = re.sub(r"\s*\(ShopLineupParam\s+\d+[^)]*\)", "", s).strip()
            flag_en.setdefault(str(fid), s)

    for r in fl_list:
        put_flag_en(r["id"], r.get("name", ""))
    for row in nat_items:
        fl_id = str(row.get("flag", ""))
        names = [it["en"] for it in (row.get("items") or []) if it.get("en") and it["en"] != "[ERROR]" and not has_cjk(it["en"])]
        for it in (row.get("items") or []):
            zh, en = it.get("zh"), it.get("en")
            if zh and en and zh != "[ERROR]" and en != "[ERROR]" and not has_cjk(en):
                zh_item_en.setdefault(zh, en)
                zh_item_en.setdefault(norm_text(zh), en)
        if fl_id and fl_id != "0" and names:
            put_flag_en(fl_id, " / ".join(dict.fromkeys(names)))

    for r in il_recs:
        nm = r.get("name", "")
        if nm and not nm.startswith("ItemLot "):
            put_flag_en(r["id"], nm)
    for r in sd_recs:
        put_flag_en(r["id"], r.get("name", ""))
    for r in cat.get("flags", []):
        put_flag_en(r["id"], r.get("name", ""))

    geo_zh = {}
    for g in cat.get("geometry", []):
        if g.get("id") and g.get("name"):
            geo_zh[g["id"]] = g["name"]

    grace_zh_en = {
        "艾尔登宝座（灰烬王城）": "Elden Throne (Ashen Capital)",
        "黄金树大教堂（灰烬王城）": "Erdtree Sanctuary (Ashen Capital)",
        "王城东边城墙（灰烬王城）": "East Capital Rampart (Ashen Capital)",
        "灰烬王城罗德尔": "Leyndell, Capital of Ash",
        "女王闺阁（灰烬王城）": "Queen's Bedchamber (Ashen Capital)",
        "神授桥（灰烬王城）": "Divine Bridge (Ashen Capital)",
    }
    grace_flag_en = {
        "71120": "Elden Throne (Ashen Capital)",
        "71121": "Erdtree Sanctuary (Ashen Capital)",
        "71122": "East Capital Rampart (Ashen Capital)",
        "71123": "Leyndell, Capital of Ash",
        "71124": "Queen's Bedchamber (Ashen Capital)",
        "71125": "Divine Bridge (Ashen Capital)",
    }
    for r in graces_doc.get("records", []):
        fl_id = str(r["flag"])
        if fl_id in flag_en:
            en = flag_en[fl_id]
            grace_flag_en[fl_id] = en
            grace_zh_en[r["title"]] = en
            grace_zh_en[norm_text(r["title"])] = en

    for m in lib["modules"]:
        for s in m["steps"]:
            if s.get("status") != "ready" or not s.get("plan"):
                continue
            tgt = str(s["plan"].get("target") or "").strip()
            if s["plan"].get("mode") == "flag_true" and tgt in flag_en and ("赐福" in s["title"] or "grace" in s["id"]):
                grace_flag_en.setdefault(tgt, flag_en[tgt])
                match = re.search(r"「([^」]+)」", s["plan"].get("instruction", ""))
                if match:
                    grace_zh_en.setdefault(match.group(1), flag_en[tgt])
                    grace_zh_en.setdefault(norm_text(match.group(1)), flag_en[tgt])

    # Build combined longest-match glossary (normalize keys too so fullwidth/halfwidth punctuation both match)
    raw_glossary = {}
    raw_glossary.update(EXTRA_PHRASES)
    raw_glossary.update(zh_item_en)
    raw_glossary.update(grace_zh_en)
    for k, v in MAP_TITLES_EN.items():
        zh_t = (er_reg.get("mapTitles") or {}).get(k)
        if zh_t:
            raw_glossary[zh_t] = v
    glossary = {}
    for k, v in raw_glossary.items():
        if k:
            glossary[k] = v
            nk = norm_text(k)
            if nk:
                glossary.setdefault(nk, v)

    sorted_keys = sorted((k for k in glossary if k), key=len, reverse=True)
    # Build single compiled regex for fast substitution of known Chinese terms
    pattern = re.compile("|".join(re.escape(k) for k in sorted_keys))

    def subst(text: str) -> str:
        t = norm_text(text)
        def repl(m):
            val = glossary[m.group(0)]
            return f" {val} " if val else " "
        out = pattern.sub(repl, t)
        out = re.sub(r"\s+", " ", out).strip()
        out = re.sub(r"\s+([,.;:!?)\]])", r"\1", out)
        out = re.sub(r"([(\[])\s+", r"\1", out)
        return out

    def clean_english(text: str, fallback: str) -> str:
        s = subst(text)
        # Translate common glue words/connectors if still mixed
        for zh_w, en_w in (
            ("沿路线触碰", "Touch along the route:"),
            ("赐福点亮即可，不要坐下休息（避免刷新敌人），继续前往", "Site of Grace (do not rest to avoid respawning enemies), then continue to"),
            ("经过时触碰", "Touch when passing"),
            ("点亮后可传送、休息", "unlocks fast travel & resting"),
            ("在地图标注处拾取", "Pick up at the marked location:"),
            ("在地图标注处击败标注处的敌人", "Defeat the marked enemy at the marker"),
            ("取得一次性必定掉落：", "for guaranteed drop: "),
            ("在地图标注处找到发光的圣甲虫并击杀，拾取", "Find and defeat the glowing Teardrop Scarab at the marker to obtain "),
            ("圣甲虫会逃跑或隐形，靠近前先收起骑马冲刺。", "Scarabs flee or turn invisible; dismount or close distance carefully."),
            ("标注处的固定尸体/宝箱", "fixed corpse/chest at marker"),
            ("若途中有敌人，先清理再拾取；不在赐福休息刷新敌人。", "Clear nearby enemies first; avoid resting at a Grace."),
            ("已拾取会自动完成。", "Auto-completes once picked up."),
            ("已取得会自动完成。", "Auto-completes once obtained."),
            ("拿到后自动完成。", "Auto-completes once obtained."),
            ("强敌可在强化后再来；击败前不要在附近赐福休息。", "Return after upgrading if tough; do not rest nearby before defeating it."),
            ("从地图传送到", "Fast travel via the map to"),
            ("再按地面箭头前往目标。", "then follow the ground guidance toward the target."),
            ("再按地面箭头走。", "then follow the ground guidance."),
            ("从已确认的交互侧开门。若提示反锁，按箭头绕到可开启侧；开门后自动返回原收集目标。", "Open the door from its interactable side. If locked from this side, follow the arrows around to the other side; returns to your goal once opened."),
            ("先备齐此门所需钥匙，再按交互开门；开门后自动返回原收集目标。不要把到门前当作已经开门。", "Ensure you have the required key, then interact to open the door; returns to your goal afterward."),
            ("敲击或翻滚撞击这面幻影墙；墙消失后沿露出的通道前进。", "Attack or roll into this illusory wall, then follow the revealed passage."),
            ("沿导航前往", "Follow guidance to"),
            ("拉动机关打开通路。完成后再返回头目门；已开启的拉杆会根据游戏标记自动完成。", "and pull the lever to unlock the Boss door. Auto-completes if already pulled."),
        ):
            s = s.replace(zh_w, en_w)
        s = re.sub(r"\s+", " ", s).strip()
        if not has_cjk(s) and s:
            return s
        return fallback

    def step_flag_en(step: dict) -> str:
        plan = step.get("plan") or {}
        tgt = str(plan.get("target") or "").strip()
        mode = plan.get("mode") or ""
        parts = [flag_en[f.strip()] for f in tgt.split(",") if f.strip() in flag_en]
        if parts:
            return " / ".join(dict.fromkeys(parts))
        if mode in ("geometry_true", "all_geometry_true"):
            gname = geo_zh.get(tgt.split(",")[0].strip(), "")
            if gname:
                g_en = subst(gname)
                if not has_cjk(g_en) and g_en:
                    return g_en
        return ""

    def translate_step(step: dict, mod_title_en: str) -> dict:
        sid = step["id"]
        zh_title = step.get("title", "")
        plan = step.get("plan") or {}
        zh_instr = plan.get("instruction", "")
        mode = plan.get("mode", "")
        tgt = str(plan.get("target") or "").strip()
        fl_en = step_flag_en(step)

        # 1. Exact template for Sites of Grace
        if mode == "flag_true" and tgt in grace_flag_en and ("赐福" in zh_title or "grace" in sid or "途经点亮" in zh_title):
            g_en = grace_flag_en[tgt]
            title_en = f"Site of Grace: {g_en}"
            if "不要坐下休息" in zh_instr:
                instr_en = f"Touch the '{g_en}' Site of Grace to unlock fast travel (do not rest to avoid respawning enemies), then continue."
            else:
                instr_en = f"Touch and activate the '{g_en}' Site of Grace."
            out = {"title": title_en, "instruction": instr_en}
            if step.get("collectionVisitTitle"):
                out["collectionVisitTitle"] = clean_english(step["collectionVisitTitle"], mod_title_en)
            return out

        # 2. Exact template for geometry / Smithing Stones / Gloveworts
        if mode in ("geometry_true", "all_geometry_true"):
            item_en = fl_en or subst(zh_title.split("｜")[0])
            if has_cjk(item_en) or not item_en:
                item_en = "Collectible Material"
            spot_m = re.search(r"点位\s*(\d+/\d+)", norm_text(zh_title))
            spot_sfx = f" (Spot {spot_m.group(1)})" if spot_m else ""
            title_en = f"{item_en}{spot_sfx}"
            instr_en = clean_english(
                zh_instr,
                f"Follow guidance in {mod_title_en or 'this area'} to pick up {item_en}{spot_sfx}."
            )
            out = {"title": title_en, "instruction": instr_en}
            if step.get("collectionVisitTitle"):
                out["collectionVisitTitle"] = clean_english(step["collectionVisitTitle"], mod_title_en)
            return out

        # 3. Boss / Lever templates
        if "mechanism." in sid and "boss-lever" in sid:
            area_zh = zh_title.split("｜")[0]
            area_en = subst(area_zh)
            if has_cjk(area_en) or not area_en:
                area_en = mod_title_en or "Dungeon"
            title_en = f"{area_en} | Pull Boss Door Lever"
            instr_en = f"Navigate to the boss door lever in {area_en} and pull it to unlock the boss gate. Auto-completes once opened."
            return {"title": title_en, "instruction": instr_en}

        # 4. General step title & instruction
        t_fallback = fl_en if fl_en else f"{mod_title_en} Objective ({sid})" if mod_title_en else f"Objective ({sid})"
        title_en = clean_english(zh_title, t_fallback)
        # If title is only generic Chinese stripped to nothing, prefer fl_en
        if not title_en or len(title_en) < 2:
            title_en = t_fallback

        if "在地图标注处拾取" in zh_instr and fl_en:
            instr_en = f"Pick up {fl_en} at the marked location (fixed corpse/chest). Clear nearby enemies first; auto-completes once obtained."
        elif "取得一次性必定掉落" in zh_instr and fl_en:
            instr_en = f"Defeat the marked enemy to obtain the guaranteed drop: {fl_en}. Auto-completes once obtained."
        elif "发光的圣甲虫" in zh_instr and fl_en:
            instr_en = f"Find and defeat the glowing Teardrop Scarab at the marker to obtain {fl_en}. Dismount before approaching so it does not flee."
        elif "前往地图青色标注处" in zh_instr and fl_en:
            instr_en = f"Head to the cyan map marker and loot {fl_en} from the fixed corpse/chest. Watch for elevation changes along the path."
        elif "放水后在下层按地面箭头走" in zh_instr:
            item_desc = fl_en or title_en
            instr_en = f"After draining the district, follow ground guidance on the lower level to loot {item_desc}."
        elif "买完限量商品" in zh_instr:
            item_desc = fl_en or title_en
            instr_en = f"Buy out the limited stock of {item_desc} from the merchant. Auto-completes once sold out."
        else:
            if fl_en:
                i_fallback = f"Follow guidance in {mod_title_en or 'current area'} to complete: {fl_en}."
            else:
                i_fallback = f"Follow guidance in {mod_title_en or 'current area'} to complete: {title_en}."
            instr_en = clean_english(zh_instr, i_fallback)

        out = {"title": title_en, "instruction": instr_en}
        if step.get("collectionVisitTitle"):
            out["collectionVisitTitle"] = clean_english(step["collectionVisitTitle"], mod_title_en or title_en)
        return out

    # Assemble en.json
    guides_en = {}
    for g in lib.get("guides", []):
        gid = g["id"]
        guides_en[gid] = {
            "title": EXTRA_PHRASES.get(g["title"], clean_english(g["title"], gid)),
            "ending": EXTRA_PHRASES.get(g["ending"], clean_english(g["ending"], "Compatible endings preserved.")),
            "collection": EXTRA_PHRASES.get(g["collection"], clean_english(g["collection"], "Fixed pickups, chests, upgrade materials, and guaranteed rewards.")),
            "description": clean_english(g["description"], "Full progression & completionist guide."),
        }

    choices_en = {}
    for c in lib.get("choices", []):
        opts_en = {}
        for o in c.get("options", []):
            opts_en[o["id"]] = {
                "title": clean_english(o["title"], o["id"].title()),
                "summary": clean_english(o.get("summary", ""), f"Follow the {o['id']} branch."),
            }
        choices_en[c["id"]] = {
            "title": clean_english(c["title"], c["id"]),
            "warning": clean_english(c.get("warning", ""), "Cannot be changed once committed in-game."),
            "options": opts_en,
        }

    modules_en = {}
    steps_en = {}
    for m in lib.get("modules", []):
        mid = m["id"]
        # Resolve map title context for fallback
        map_hints = [MAP_TITLES_EN[mp] for mp in m.get("maps", []) if mp in MAP_TITLES_EN]
        mod_fb = map_hints[0] if map_hints else mid.replace(".", " / ").title()
        m_title_en = clean_english(m["title"], mod_fb)
        if not m_title_en or len(m_title_en) < 2:
            m_title_en = mod_fb
        raw_note = m.get("coverageNote", "")
        if any(tok in raw_note for tok in ("claude/", "Ticket 202", "ticket ", "bv1", "Claude 202")):
            cov_note_en = f"Guide chapter: {m_title_en}."
        else:
            cov_note_en = clean_english(raw_note, f"Guide chapter: {m_title_en}.")
        modules_en[mid] = {
            "title": m_title_en,
            "coverageNote": cov_note_en,
        }
        for s in m.get("steps", []):
            steps_en[s["id"]] = translate_step(s, m_title_en)

    ernav_regions_en = {
        "mapTitles": {k: MAP_TITLES_EN.get(k, clean_english(v, k)) for k, v in (er_reg.get("mapTitles") or {}).items()},
        "regions": {},
        "regionTitlesByZh": {},
    }
    for k, v in (er_reg.get("mapTitles") or {}).items():
        if v and k in MAP_TITLES_EN:
            ernav_regions_en["regionTitlesByZh"][v] = MAP_TITLES_EN[k]
    for r in er_reg.get("regions", []):
        rid = r["id"]
        t_en, grp_en = REGION_TITLES_EN.get(rid, (clean_english(r["title"], rid), clean_english(r.get("group", ""), "Region")))
        if r.get("title"):
            ernav_regions_en["regionTitlesByZh"][r["title"]] = t_en
        ernav_regions_en["regions"][rid] = {
            "title": t_en,
            "group": grp_en,
            "scopeNote": clean_english(r.get("scopeNote", ""), f"{t_en} (ERNav v2 covered region)."),
        }

    handoffs_en = {}
    for h in (handoffs_doc or {}).get("handoffs", []):
        hid = h.get("id") or (f"goal:{','.join(h.get('goalIds', []))}" if h.get("goalIds") else "")
        if not hid:
            continue
        zh_ins = h.get("instruction", "")
        gm = re.search(r"「([^」]+)」", zh_ins)
        g_name = ""
        if gm:
            g_name = grace_zh_en.get(gm.group(1), "") or clean_english(gm.group(1), "")
        req_flag = str(h.get("requiredOpenFlag") or "")
        if not g_name and req_flag in grace_flag_en:
            g_name = grace_flag_en[req_flag]
        if g_name and not has_cjk(g_name):
            fb = f"Fast travel to the '{g_name}' Site of Grace, then follow the ground guidance toward the target."
        else:
            fb = "Fast travel to the recommended Site of Grace on the map, then follow the ground guidance."
        handoffs_en[hid] = {"instruction": clean_english(zh_ins, fb)}

    doors_en = {}
    for d in (doors_doc or {}).get("operations", []):
        did = d["doorId"]
        zh_ins = d.get("instruction", "")
        if "幻影墙" in zh_ins:
            fb = "Attack or roll into this illusory wall, then proceed through the revealed passage."
        elif "拉杆" in zh_ins or "机关" in zh_ins:
            fb = "Follow guidance to the lever/mechanism and activate it to unlock the door, then continue."
        elif "钥匙" in zh_ins:
            fb = "Make sure you have the required key, then interact to open the door and resume your route."
        elif "反锁" in zh_ins or "另一面" in zh_ins:
            fb = "This door only opens from the other side. Follow the arrows around to the interactable side and open it."
        else:
            fb = "Interact to open this door/passage, then continue toward your objective."
        doors_en[did] = {"instruction": clean_english(zh_ins, fb)}

    bosses_en = {}
    for b in (boss_doc or {}).get("entries", []):
        sid = b["stepId"]
        b_title = steps_en.get(sid, {}).get("title") or clean_english(b["title"], "Boss")
        b_area = clean_english(b.get("area", ""), "Boss Area")
        b_strat = [clean_english(line, "Observe attack patterns, punish openings safely, and avoid greed.") for line in b.get("strategy", [])]
        bosses_en[sid] = {
            "title": b_title,
            "area": b_area,
            "strategy": b_strat,
            "limitations": clean_english(b.get("limitations", ""), "Data derived from local game parameters."),
        }

    safety_en = {}
    for cp in (safety_doc or {}).get("checkpoints", []):
        key = cp.get("id") or cp.get("title") or ""
        if key:
            safety_en[key] = {
                "title": clean_english(cp.get("title", ""), key),
                "warning": clean_english(cp.get("warning", ""), "Irreversible progression checkpoint: review pending pickups before proceeding."),
            }

    map_points_en = {}
    for pt in (map_targets_doc or {}).get("points", []):
        sid = pt.get("stepId", "")
        if sid and sid not in map_points_en:
            if sid in steps_en:
                map_points_en[sid] = steps_en[sid]["title"]
            elif pt.get("flag") in grace_flag_en:
                map_points_en[sid] = grace_flag_en[pt["flag"]]
            elif pt.get("flag") in flag_en:
                map_points_en[sid] = flag_en[pt["flag"]]
            else:
                map_points_en[sid] = clean_english(pt.get("title", ""), sid)

    # Equipment & smithing material names for PreparationAdvisor (e.g., 名刀月隐 -> Moonveil)
    equipment_en = {}
    prep_cat = load("data/preparation-catalog.json") or {}
    for eq in (prep_cat.get("equipment") or {}).values():
        if not isinstance(eq, dict):
            continue
        zh_n = (eq.get("name") or "").strip()
        if zh_n and has_cjk(zh_n) and zh_n not in equipment_en:
            en_n = clean_english(zh_n, "")
            if en_n and not has_cjk(en_n):
                equipment_en[zh_n] = en_n
        for up in (eq.get("upgrades") or ()):
            for mat in (up.get("materials") or ()):
                mz = (mat.get("name") or "").strip()
                if mz and has_cjk(mz) and mz not in equipment_en:
                    me = clean_english(mz, "")
                    if me and not has_cjk(me):
                        equipment_en[mz] = me

    return {
        "schemaVersion": 1,
        "language": "en",
        "guides": guides_en,
        "choices": choices_en,
        "modules": modules_en,
        "steps": steps_en,
        "ernavRegions": ernav_regions_en,
        "graces": grace_flag_en,
        "travelHandoffs": handoffs_en,
        "doorOperations": doors_en,
        "bossDetails": bosses_en,
        "safetyPolicies": safety_en,
        "mapPoints": map_points_en,
        "equipment": equipment_en,
    }, lib


def main():
    here = pathlib.Path(__file__).resolve()
    release_root = here.parents[1]
    ws_root = here.parents[3]
    default_lab = ws_root / "games/elden-ring/outputs/elden-guide-lab"
    default_out = release_root / "dist/app/data/i18n/en.json"

    ap = argparse.ArgumentParser(description="Generate English i18n bundle (en.json) for portable WitcherGuide.")
    ap.add_argument("--lab", type=pathlib.Path, default=default_lab)
    ap.add_argument("--out", type=pathlib.Path, default=default_out)
    args = ap.parse_args()

    bundle, lib = build_glossaries(args.lab)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")

    ready = [s for m in lib["modules"] for s in m["steps"] if s.get("status") == "ready"]
    clean_ready = sum(
        1 for s in ready
        if (en := bundle["steps"].get(s["id"]))
        and en.get("title") and en.get("instruction")
        and not has_cjk(en["title"]) and not has_cjk(en["instruction"])
    )
    pct = (clean_ready / len(ready) * 100.0) if ready else 100.0
    print(f"BUILD_EN_I18N_OK out={args.out} guides={len(bundle['guides'])} modules={len(bundle['modules'])} "
          f"steps={len(bundle['steps'])} ready_clean={clean_ready}/{len(ready)} ({pct:.2f}%) "
          f"graces={len(bundle['graces'])} handoffs={len(bundle['travelHandoffs'])} doors={len(bundle['doorOperations'])}")


if __name__ == "__main__":
    main()
