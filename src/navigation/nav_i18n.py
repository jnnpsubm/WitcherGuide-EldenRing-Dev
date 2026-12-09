"""Bilingual (zh / en) localization for navigation `operation` prompts.

Priority:
  1. Environment variable `WITCHERGUIDE_LANG` (`zh*` -> 'zh', `en*` -> 'en')
  2. Windows UI language (`GetUserDefaultUILanguage() & 0x3ff == 0x04` -> 'zh', else 'en')
"""
from __future__ import annotations

import ctypes
import json
import os
import pathlib
import re

_NAV_DIR = pathlib.Path(__file__).resolve().parent
_GRACE_ZH_EN_CACHE: dict[str, str] | None = None


def _grace_zh_en() -> dict[str, str]:
    global _GRACE_ZH_EN_CACHE
    if _GRACE_ZH_EN_CACHE is not None:
        return _GRACE_ZH_EN_CACHE
    mapping: dict[str, str] = {
        "艾尔登宝座（灰烬王城）": "Elden Throne (Ashen Capital)",
        "黄金树大教堂（灰烬王城）": "Erdtree Sanctuary (Ashen Capital)",
        "王城东边城墙（灰烬王城）": "East Capital Rampart (Ashen Capital)",
        "灰烬王城罗德尔": "Leyndell, Capital of Ash",
        "女王闺阁（灰烬王城）": "Queen's Bedchamber (Ashen Capital)",
        "神授桥（灰烬王城）": "Divine Bridge (Ashen Capital)",
    }
    try:
        data_dir = _NAV_DIR.parent / "data"
        fl_path = data_dir / "flag-labels.json"
        gr_path = data_dir / "guides" / "native-recovery-graces.json"
        flag_en: dict[str, str] = {}
        if fl_path.is_file():
            for r in json.loads(fl_path.read_text(encoding="utf-8-sig")) or ():
                nm = str(r.get("name") or "").strip()
                if nm and not re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", nm):
                    flag_en.setdefault(str(r.get("id") or ""), nm)
        if gr_path.is_file():
            gr_doc = json.loads(gr_path.read_text(encoding="utf-8-sig")) or {}
            for r in gr_doc.get("records") or ():
                fl_id = str(r.get("flag") or "")
                zh_title = str(r.get("title") or "").strip()
                if zh_title and fl_id in flag_en:
                    en_name = flag_en[fl_id]
                    mapping[zh_title] = en_name
                    if zh_title.endswith("赐福") and len(zh_title) > 2:
                        mapping.setdefault(zh_title[:-2].strip("“”\"' "), en_name)
    except Exception:
        pass
    _GRACE_ZH_EN_CACHE = mapping
    return mapping

_EXACT_EN: dict[str, str] = {
    "请勿从瀑布岩台跳下。先随攻略到青蓝海岸，再经燃炉魔像旁的浅滩往北，在瀑布底射落吊壶。": "Stay on the ledge. Reach the Cerulean Coast, then follow the shallows north past the Furnace Golem. Shoot the hanging pot from below the waterfall.",
    "请勿从瀑布岩台跳下。可传送到「青蓝海岸」赐福，经燃炉魔像旁的浅滩往北。": "Stay on the ledge. You can travel to Cerulean Coast, then follow the shallows north past the Furnace Golem.",
    "这些物品在指岩山丘一侧。继续教区流程，到指岩山丘赐福后再沿山坡收集；此处塔旁气流不能直达。": "These items are on the Fingerstone Hill side. Continue the Church District chapter, then follow the slope from Fingerstone Hill when you reach it.",
    "这些物品在指岩山丘一侧。可传送到「指岩山丘」赐福，沿西南山坡到达营地。": "These items are on the Fingerstone Hill side. You can travel to Fingerstone Hill and follow the slope southwest to the camp.",
    "传送门尚未开放，先完成本步骤之前的剧情。": "Waygate is not yet active; complete the prerequisite story step first.",
    "开门类别或可操作侧配置不一致，停止错误引导；不能把到达门边当作可以开门。": "Door category or operable-side contract mismatch; stopping route guidance.",
    "当前采用较难的窄墙备选通路，请留意脚下并确认落脚位置。": "Using a narrow-ledge alternate path ahead; watch your footing carefully.",
    "前方是头目雾门：准备好后手动穿过雾门，再按当前目标挑战头目；箭头不会代替开门操作。": "Boss fog gate ahead: traverse the mist when ready and challenge the boss.",
    "正在乘坐升降机：到达停靠层后沿地面箭头继续前进。": "Riding the lift: step off at the landing and follow the ground route.",
    "乘坐神授塔升降平台下行返回底层桥廊。": "Ride the Divine Tower lift down to return to the lower bridge gallery.",
    "电梯未在下层停稳：沿箭头到踩踏开关呼叫，等平台到站；不要走入空井。": "Lift is not at the lower landing: step on the call switch and wait—do not walk into the open shaft.",
    "电梯状态暂未确认：箭头停在下层踩踏开关，等状态恢复后再乘坐。": "Lift state unconfirmed: wait at the call switch until the platform settles before boarding.",
    "乘坐神授塔升降平台上行，悬空箭头表示电梯行程；停稳后沿出口箭头前往赐福，再沿楼梯到塔顶双指。不要跳井。": "Ride the Divine Tower lift upward (floating markers show lift travel), then follow the exit route to the Site of Grace and stairs. Do not jump into the shaft.",
    "先完成当前通路的头目目标，再从房间后方乘升降机。": "Defeat the area boss first, then board the lift at the rear of the chamber.",
    "沿箭头到下层开关，召回升降平台并等它停稳；不要进入空井。": "Follow the route to the lower lever/switch to recall the lift and wait until it stops; avoid the open shaft.",
    "沿前方石砌走廊往北直行进入「通往圣树的密道」。": "Walk north along the stone corridor ahead to enter the Hidden Path to the Haligtree.",
    "已偏离避开巨弓的预定通路，先按箭头回到东侧接入点；留意沿途敌人。": "Off the archer-safe corridor: follow the route back to the east entry point and watch for enemies.",
    "当前通路未连接到目标，导航暂停；不要从通路尽头直接下落。": "Current path does not connect to the target; navigation paused—do not drop off the edge.",
    "地面导航已按解包巡逻点完整绘制「前往马车路线 → 马车行进路径直至终点停车处」；沿箭头前进途中遇到马车即可直接拦截开箱，若马车已走远则继续沿线追至终点开启后方宝箱。": "Follow the route onto the carriage patrol road and along its full path to the terminal stop; intercept the carriage en route or open the rear chest at its final stop.",
    "已抵达巡逻马车终点停车处；若马车尚未到达，可沿原导航线迎面拦截或在此稍候开启后方宝箱。": "Arrived at the carriage's terminal stop; wait here or walk back along the route to intercept it and open the rear chest.",
    "升降机已在下层：直接站上平台中央踩点即可启动并解锁（无需拉开关）。": "Lift is at the lower landing: step onto the center pressure plate to activate and unlock it.",
    "升降机当前在上层（直接进入会踏空）：请先拉动入口旁的呼叫开关将平台降下，再站上踩点。": "Lift is at the upper landing (open shaft): pull the call lever first, then step onto the platform.",
    "你当前已在洛德大升降机上层（巨人山顶侧）：站上圆形升降台中央先降回底层，到底层后再在升降台中央切换动作选择「高举秘密符节」，即可进入通往圣树的密道。": "You are already in the Grand Lift of Rold upper hall (Mountaintops side): step onto the central circular platform to ride down to the lower hall, then toggle action and choose 'Hoist secret medallion' to enter the Hidden Path to the Haligtree.",
}

_EN_PREFIXES = (
    "Fast-travel ", "Verified route ", "Examine ", "Follow ", "Insert ",
    "Traverse ", "Riding ", "Ride ", "Lift ", "Defeat ", "Walk ",
    "Off the ", "Waygate ", "Door ", "Using ", "Boss ", "Current ", "Arrived ",
)


def ui_lang() -> str:
    env = os.environ.get("WITCHERGUIDE_LANG", "").strip().lower()
    if env.startswith("zh"):
        return "zh"
    if env.startswith("en"):
        return "en"
    try:
        lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
        if (lang_id & 0x3FF) == 0x04:
            return "zh"
    except Exception:
        return "zh"
    return "en"


def localize_operation(op: str | None, lang: str | None = None) -> str | None:
    if not op or not isinstance(op, str):
        return op
    eff = lang if lang in ("zh", "en") else ui_lang()
    if eff == "zh":
        return op
    if op in _EXACT_EN:
        return _EXACT_EN[op]
    if op.startswith(_EN_PREFIXES) or not re.search(r"[\u4e00-\u9fff]", op):
        return op

    m_part = re.search(r"离目标还有约\s*(\d+)\s*米", op)
    if m_part and "导航只画到已验证通路的尽头" in op:
        return f"Verified route ends here (~{m_part.group(1)} m from target); proceed carefully toward the objective marker."

    m_grace = re.search(r"从地图传送到「([^」]+)」赐福", op)
    if m_grace:
        gname_zh = m_grace.group(1).strip()
        gmap = _grace_zh_en()
        gname_en = gmap.get(gname_zh) or gmap.get(f"{gname_zh}赐福") or ""
        if gname_en and re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", gname_en):
            gname_en = ""
        if not gname_en and not re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", gname_zh):
            gname_en = gname_zh
        extra = ""
        if "洛德符节" in op or "圣树秘密符节" in op:
            extra = " At the Grand Lift of Rold, hoist the medallion on the central platform."
        elif "骑灵马" in op:
            extra = " Summon Torrent and follow the ground route."
        elif "乘升降梯" in op or "升降机" in op:
            extra = " Take the lift and follow the ground route to the target."
        else:
            extra = " Then follow the ground route to the target."
        if gname_en:
            return f'Fast-travel on the map to Site of Grace "{gname_en}".{extra}'
        return f"Fast-travel on the map to the recommended Site of Grace.{extra}"

    m_wg = re.search(r"调查.*传送门", op)
    if m_wg or "传送门" in op:
        if "学院正门" in op or "钥匙" in op:
            return "Examine the magic seal / waygate ahead (requires Academy Glintstone Key) to teleport, then continue along the route."
        return "Examine the waygate ahead to teleport to the destination, then follow the ground route."

    if "石剑钥匙" in op:
        return "Insert Stonesword Key(s) into the imp statue to break the fog seal, then proceed."
    if "拉杆" in op:
        return "Follow the route to pull the lever and open the gate/mechanism ahead."
    if "升降" in op or "电梯" in op:
        return "Follow the route to use the lift/elevator and continue on the destination floor."
    if any(k in op for k in ("推开", "拉开", "打开", "开启", "互动开门")):
        return "Follow the route to the operable side of the door/gate and open it to proceed."
    if "雾门" in op:
        return "Traverse the fog gate ahead when ready."
    if "石棺" in op:
        return "Examine and rest in the stone coffin ahead to travel to the next area."
    return "Follow the route markers and complete the on-site interaction to proceed."


def localize_reply(reply: dict | None, lang: str | None = None) -> dict | None:
    if not isinstance(reply, dict):
        return reply
    op = reply.get("operation")
    if isinstance(op, str) and op:
        reply["operation"] = localize_operation(op, lang=lang)
    gop = reply.get("gateOperation")
    if isinstance(gop, dict):
        ginstr = gop.get("instruction")
        if isinstance(ginstr, str) and ginstr:
            gop["instruction"] = localize_operation(ginstr, lang=lang)
    return reply
