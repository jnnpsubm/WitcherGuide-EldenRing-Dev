using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;

/// <summary>
/// R234 (Ticket 20261212-103241-c6692df8): End-of-playthrough unoffered Bell Bearings detector.
/// Checks all 62 official Base Game + Shadow of the Erdtree Bell Bearings across both
/// player keyInventory and storageKeyInventory (Site of Grace chest).
/// Once a Bell Bearing is offered to the Twin Maiden Husks at Roundtable Hold, the game removes it
/// from inventory; therefore 0 held Bell Bearings (with both containers reliably known) = complete.
/// Torn/unknown/unread samples never false-complete.
/// </summary>
static class BellBearingsHeld
{
    public const string Mode = "bell_bearings_offered";
    public const string TargetAll = "all_roundtable_bell_bearings";
    const uint GoodsPrefix = 0x40000000u;
    const uint IdMask = 0x0FFFFFFFu;

    public sealed record BellBearingDef(uint GoodsId, string NameZh, string NameEn);
    public sealed record HeldBellBearing(BellBearingDef Def, int BagQty, int StorageQty);

    // Complete 62 official Bell Bearings offerable at Roundtable Hold Twin Maiden Husks:
    // 52 Base Game (0x22CE..0x2305, skipping unused 8914/8934/8949/8950) + 10 SotE DLC (0x1EA744..0x1EA74D).
    internal static readonly BellBearingDef[] Catalog =
    {
        // Bell Bearing Hunters (4)
        new(8945, "兽骨贩子的铃珠", "Bone Peddler's Bell Bearing"),
        new(8946, "兽肉贩子的铃珠", "Meat Peddler's Bell Bearing"),
        new(8947, "苔药贩子的铃珠", "Medicine Peddler's Bell Bearing"),
        new(8948, "重力贩子的铃珠", "Gravity Stone Peddler's Bell Bearing"),
        // Smithing-Stone Miner's (4)
        new(8951, "锻造石矿工的铃珠【１】", "Smithing-Stone Miner's Bell Bearing [1]"),
        new(8952, "锻造石矿工的铃珠【２】", "Smithing-Stone Miner's Bell Bearing [2]"),
        new(8953, "锻造石矿工的铃珠【３】", "Smithing-Stone Miner's Bell Bearing [3]"),
        new(8954, "锻造石矿工的铃珠【４】", "Smithing-Stone Miner's Bell Bearing [4]"),
        // Somberstone Miner's (5)
        new(8955, "失色石矿工的铃珠【１】", "Somberstone Miner's Bell Bearing [1]"),
        new(8956, "失色石矿工的铃珠【２】", "Somberstone Miner's Bell Bearing [2]"),
        new(8957, "失色石矿工的铃珠【３】", "Somberstone Miner's Bell Bearing [3]"),
        new(8958, "失色石矿工的铃珠【４】", "Somberstone Miner's Bell Bearing [4]"),
        new(8959, "失色石矿工的铃珠【５】", "Somberstone Miner's Bell Bearing [5]"),
        // Glovewort Picker's (3)
        new(8960, "铃兰摘采工的铃珠【１】", "Glovewort Picker's Bell Bearing [1]"),
        new(8961, "铃兰摘采工的铃珠【２】", "Glovewort Picker's Bell Bearing [2]"),
        new(8962, "铃兰摘采工的铃珠【３】", "Glovewort Picker's Bell Bearing [3]"),
        // Ghost-Glovewort Picker's (3)
        new(8963, "灵依摘采工的铃珠【１】", "Ghost-Glovewort Picker's Bell Bearing [1]"),
        new(8964, "灵依摘采工的铃珠【２】", "Ghost-Glovewort Picker's Bell Bearing [2]"),
        new(8965, "灵依摘采工的铃珠【３】", "Ghost-Glovewort Picker's Bell Bearing [3]"),
        // Shadow of the Erdtree DLC Bell Bearings (10)
        new(2008900, "穆尔的铃珠", "Moore's Bell Bearing"),
        new(2008901, "尤弥尔的铃珠", "Ymir's Bell Bearing"),
        new(2008902, "药草贩子的铃珠", "Herbalist's Bell Bearing"),
        new(2008903, "蘑菇贩子的铃珠【１】", "Mushroom-Seller's Bell Bearing [1]"),
        new(2008904, "蘑菇贩子的铃珠【２】", "Mushroom-Seller's Bell Bearing [2]"),
        new(2008905, "树脂贩子的铃珠", "Greasemonger's Bell Bearing"),
        new(2008906, "霉菌贩子的铃珠", "Moldmonger's Bell Bearing"),
        new(2008907, "埃贡的铃珠", "Igon's Bell Bearing"),
        new(2008908, "魔法技师的铃珠", "Spellmachinist's Bell Bearing"),
        new(2008909, "绳索贩子的铃珠", "String-Seller's Bell Bearing"),
        // NPC Bell Bearings (15)
        new(8910, "毕迪的铃珠", "Pidia's Bell Bearing"),
        new(8911, "赛尔维斯的铃珠", "Seluvis's Bell Bearing"),
        new(8912, "帕奇的铃珠", "Patches' Bell Bearing"),
        new(8913, "瑟濂的铃珠", "Sellen's Bell Bearing"),
        new(8915, "Ｄ的铃珠", "D's Bell Bearing"),
        new(8916, "贝纳尔的铃珠", "Bernahl's Bell Bearing"),
        new(8917, "米利耶的铃珠", "Miriel's Bell Bearing"),
        new(8918, "葛托克的铃珠", "Gostoc's Bell Bearing"),
        new(8919, "托普斯的铃珠", "Thops's Bell Bearing"),
        new(8920, "咖列的铃珠", "Kalé's Bell Bearing"),
        new(8940, "伊吉的铃珠", "Iji's Bell Bearing"),
        new(8941, "罗杰尔的铃珠", "Rogier's Bell Bearing"),
        new(8942, "流氓的铃珠", "Blackguard's Bell Bearing"),
        new(8943, "柯林的铃珠", "Corhyn's Bell Bearing"),
        new(8944, "格威的铃珠", "Gowry's Bell Bearing"),
        // Merchant Bell Bearings (18)
        new(8921, "流浪商人的铃珠【１】", "Nomadic Merchant's Bell Bearing [1]"),
        new(8922, "流浪商人的铃珠【２】", "Nomadic Merchant's Bell Bearing [2]"),
        new(8923, "流浪商人的铃珠【３】", "Nomadic Merchant's Bell Bearing [3]"),
        new(8924, "流浪商人的铃珠【４】", "Nomadic Merchant's Bell Bearing [4]"),
        new(8925, "流浪商人的铃珠【５】", "Nomadic Merchant's Bell Bearing [5]"),
        new(8926, "隐居商人的铃珠【１】", "Isolated Merchant's Bell Bearing [1]"),
        new(8927, "隐居商人的铃珠【２】", "Isolated Merchant's Bell Bearing [2]"),
        new(8928, "流浪商人的铃珠【６】", "Nomadic Merchant's Bell Bearing [6]"),
        new(8929, "遁世商人的铃珠【１】", "Hermit Merchant's Bell Bearing [1]"),
        new(8930, "流浪商人的铃珠【７】", "Nomadic Merchant's Bell Bearing [7]"),
        new(8931, "流浪商人的铃珠【８】", "Nomadic Merchant's Bell Bearing [8]"),
        new(8932, "流浪商人的铃珠【９】", "Nomadic Merchant's Bell Bearing [9]"),
        new(8933, "流浪商人的铃珠【１０】", "Nomadic Merchant's Bell Bearing [10]"),
        new(8935, "隐居商人的铃珠【３】", "Isolated Merchant's Bell Bearing [3]"),
        new(8936, "遁世商人的铃珠【２】", "Hermit Merchant's Bell Bearing [2]"),
        new(8937, "见弃商人的铃珠", "Abandoned Merchant's Bell Bearing"),
        new(8938, "遁世商人的铃珠【３】", "Hermit Merchant's Bell Bearing [3]"),
        new(8939, "受囚商人的铃珠", "Imprisoned Merchant's Bell Bearing"),
    };

    static readonly Dictionary<uint, BellBearingDef> ById = Catalog.ToDictionary(c => c.GoodsId);

    static bool TryGoodsId(JsonElement idEl, out uint id)
    {
        id = 0;
        uint raw;
        if (idEl.ValueKind == JsonValueKind.Number)
        {
            if (!idEl.TryGetUInt32(out raw)) return false;
        }
        else if (idEl.ValueKind == JsonValueKind.String)
        {
            if (!uint.TryParse(idEl.GetString(), out raw)) return false;
        }
        else return false;

        if ((raw & 0xF0000000u) == GoodsPrefix) { id = raw & IdMask; return id != 0; }
        if ((raw & 0xF0000000u) == 0u) { id = raw; return id != 0; }
        return false;
    }

    static bool ReadContainer(JsonElement prep, string name, Dictionary<uint, int> counts)
    {
        if (!prep.TryGetProperty(name, out var c) || c.ValueKind != JsonValueKind.Object) return false;
        if (!c.TryGetProperty("known", out var ck) || ck.ValueKind != JsonValueKind.True) return false;
        if (!c.TryGetProperty("items", out var items) || items.ValueKind != JsonValueKind.Array) return false;
        foreach (var item in items.EnumerateArray())
        {
            if (!item.TryGetProperty("id", out var idEl) || !item.TryGetProperty("quantity", out var qEl)) continue;
            if (!TryGoodsId(idEl, out var id) || !ById.ContainsKey(id) || qEl.ValueKind != JsonValueKind.Number) continue;
            var q = qEl.GetInt32();
            if (q < 1 || q > 9999) continue;
            counts[id] = counts.TryGetValue(id, out var prev) ? prev + q : q;
        }
        return true;
    }

    /// <summary>
    /// Returns the list of currently held (unoffered) Bell Bearings, or null if inventory cannot be reliably read.
    /// If ANY container is known and already shows >=1 held Bell Bearing, returns those immediately (never misses).
    /// Only returns empty array (0 held -> complete) when BOTH keyInventory AND storageKeyInventory are known.
    /// </summary>
    public static HeldBellBearing[]? Held(JsonElement sample)
    {
        if (sample.ValueKind != JsonValueKind.Object || !sample.TryGetProperty("preparation", out var prep) || prep.ValueKind != JsonValueKind.Object)
            return null;
        if (!prep.TryGetProperty("known", out var known) || known.ValueKind != JsonValueKind.True)
            return null;

        var bag = new Dictionary<uint, int>();
        var box = new Dictionary<uint, int>();
        var bagOk = ReadContainer(prep, "keyInventory", bag);
        var boxOk = ReadContainer(prep, "storageKeyInventory", box);

        var allIds = bag.Keys.Concat(box.Keys).Distinct().ToArray();
        if (allIds.Length > 0)
        {
            return Catalog
                .Where(c => bag.ContainsKey(c.GoodsId) || box.ContainsKey(c.GoodsId))
                .Select(c => new HeldBellBearing(c, bag.GetValueOrDefault(c.GoodsId), box.GetValueOrDefault(c.GoodsId)))
                .ToArray();
        }
        if (bagOk && boxOk) return Array.Empty<HeldBellBearing>();
        return null;
    }

    public static bool Known(GoalPlan p, JsonElement s) => p.mode == Mode && p.target == TargetAll && Held(s) != null;

    public static bool Matches(GoalPlan p, JsonElement s) => p.mode == Mode && p.target == TargetAll && Held(s) is { Length: 0 };

    public static string FormatDynamicInstruction(JsonElement sample, bool en)
    {
        var held = Held(sample);
        if (held == null)
        {
            return en
                ? "Reading bag and chest key items to check for any unoffered Bell Bearings (62 Base + DLC tracked)..."
                : "正在读取随身与木箱的贵重物品，核对是否还有尚未献给孪生老妪的铃珠（覆盖本体+DLC 共 62 颗）…";
        }
        if (held.Length == 0)
        {
            return en
                ? "All 62 Base + DLC Bell Bearings checked in bag & chest: 0 unoffered remaining. Auto-completing..."
                : "已核对随身与木箱（共 62 颗本体+DLC 铃珠）：当前没有尚未献上的铃珠，即将自动完成。";
        }
        const int maxShown = 6;
        var names = held.Take(maxShown).Select(h =>
        {
            var baseName = en ? h.Def.NameEn : h.Def.NameZh;
            if (h.StorageQty > 0 && h.BagQty == 0)
                return baseName + (en ? " (Chest)" : "（木箱）");
            if (h.StorageQty > 0 && h.BagQty > 0)
                return baseName + (en ? " (Bag+Chest)" : "（随身+木箱）");
            return baseName;
        });
        var joined = string.Join(en ? ", " : "、", names);
        var more = held.Length > maxShown
            ? (en ? $" (+{held.Length - maxShown} more)" : $" 等共 {held.Length} 颗")
            : "";
        return en
            ? $"Unoffered Bell Bearings detected ({held.Length}): {joined}{more}. Warp to Roundtable Hold and offer all of them to the Twin Maiden Husks (withdraw any stored in chest first). Auto-completes once 0 remain."
            : $"检测到尚未献上的铃珠（{held.Length} 颗）：{joined}{more}。请传送至圆桌厅堂（大赐福），向孪生老妪献上全部铃珠（木箱中的请先取出）；全部献上后自动完成。";
    }

    public static void Validate(GuideLibrary library)
    {
        if (Catalog.Length != 62 || Catalog.Select(c => c.GoodsId).Distinct().Count() != 62 || Catalog.Any(c => c.GoodsId == 0 || string.IsNullOrWhiteSpace(c.NameZh) || string.IsNullOrWhiteSpace(c.NameEn)))
            throw new Exception("铃珠清单定义异常");
        foreach (var step in library.modules.SelectMany(m => m.steps).Where(s => s.plan?.mode == Mode))
        {
            if (step.plan!.target != TargetAll)
                throw new Exception("未交铃珠检查目标标识无效：" + step.id);
        }
    }

    public static void Tests()
    {
        if (Catalog.Length != 62 || ById.Count != 62)
            throw new Exception("BellBearingsHeld catalog must have 62 distinct entries");

        var plan = new GoalPlan("核对并献上全部铃珠", Mode, TargetAll, "keyInventory+storageKeyInventory", "test");
        uint Enc(uint id) => GoodsPrefix | id;
        JsonElement MakeSample(bool prepKnown, bool bagKnown, (uint id, int q)[] bagItems, bool boxKnown, (uint id, int q)[] boxItems)
        {
            return JsonSerializer.SerializeToElement(new
            {
                at = DateTimeOffset.UtcNow,
                hp = 1000,
                preparation = new
                {
                    known = prepKnown,
                    keyInventory = new { known = bagKnown, items = bagItems.Select(x => new { id = x.id, quantity = x.q }).ToArray() },
                    storageKeyInventory = new { known = boxKnown, items = boxItems.Select(x => new { id = x.id, quantity = x.q }).ToArray() },
                }
            });
        }

        // 1. Empty bag & chest -> Known=true, Matches=true
        var clean = MakeSample(true, true, Array.Empty<(uint, int)>(), true, Array.Empty<(uint, int)>());
        if (!Known(plan, clean) || !Matches(plan, clean))
            throw new Exception("Empty bag+chest did not match bell_bearings_offered");

        // 2. Non-bell-bearing key item (e.g., cookbook 9422) -> Matches=true
        var unrelated = MakeSample(true, true, new[] { (Enc(9422), 1) }, true, Array.Empty<(uint, int)>());
        if (!Known(plan, unrelated) || !Matches(plan, unrelated))
            throw new Exception("Unrelated key item blocked bell_bearings_offered");

        // 3. Bell Bearing Hunter (Bone Peddler 8945) in bag -> Known=true, Matches=false, listed in instruction
        var heldHunter = MakeSample(true, true, new[] { (Enc(8945), 1) }, true, Array.Empty<(uint, int)>());
        if (!Known(plan, heldHunter) || Matches(plan, heldHunter))
            throw new Exception("Held Bone Peddler Bell Bearing falsely completed");
        if (!FormatDynamicInstruction(heldHunter, false).Contains("兽骨贩子的铃珠") || !FormatDynamicInstruction(heldHunter, true).Contains("Bone Peddler"))
            throw new Exception("Dynamic instruction did not name held Bone Peddler Bell Bearing");

        // 4. DLC Bell Bearing (Moore's 2008900) in storage chest -> Known=true, Matches=false, tagged (木箱)/(Chest)
        var heldDlcBox = MakeSample(true, true, Array.Empty<(uint, int)>(), true, new[] { (Enc(2008900), 1) });
        if (!Known(plan, heldDlcBox) || Matches(plan, heldDlcBox))
            throw new Exception("Stored DLC Bell Bearing falsely completed");
        if (!FormatDynamicInstruction(heldDlcBox, false).Contains("穆尔的铃珠（木箱）") || !FormatDynamicInstruction(heldDlcBox, true).Contains("Moore's Bell Bearing (Chest)"))
            throw new Exception("Dynamic instruction did not tag stored DLC Bell Bearing");

        // 5. Torn / unread chest when bag is empty -> Known=false, Matches=false (never false-complete!)
        var tornBox = MakeSample(true, true, Array.Empty<(uint, int)>(), false, Array.Empty<(uint, int)>());
        if (Known(plan, tornBox) || Matches(plan, tornBox))
            throw new Exception("Unread storage chest with empty bag false-completed");

        // 6. Torn preparation -> Known=false, Matches=false
        var tornPrep = MakeSample(false, false, Array.Empty<(uint, int)>(), false, Array.Empty<(uint, int)>());
        if (Known(plan, tornPrep) || Matches(plan, tornPrep))
            throw new Exception("Torn preparation false-completed");
    }
}
