"""Bind a selection to one account, role and deck revision. Never post a caller-supplied deck ID."""
from collections import Counter
from hashlib import sha256
import json
import random
import re

from .. import collection
from ..lobby import FACTIONS, NATIONS
from ..record import require

LABELS = {"ranked":"排位", "casual":"随机（休闲）", "classic":"经典", "code":"战斗代码"}
FACTION = {name.lower():i for i,name in enumerate(FACTIONS[1:6],1)}


def options(account, player, faction, decks):
    require(faction in FACTION and isinstance(decks,list), "无法核对国家或卡组")
    entries = [d for d in decks if isinstance(d,dict)]
    counts = Counter(str(d.get("id")) for d in entries)
    result = []
    for d in entries:
        if str(d.get("main_faction","")).lower()!=faction:
            continue
        number = str(d.get("id",""))
        name = str(d.get("name") or ("卡组 #"+number))[:96]
        item = dict(name=name, issue="", reserve=0, ally="", key="")
        try:
            require(re.fullmatch(r"[1-9]\d{0,18}",number) and counts[number]==1, "卡组编号无效或重复")
            require(not any(d.get(k) is False for k in ("valid","is_valid","playable","is_playable"))
                    and not any(d.get(k) for k in ("deleted","deleted_at","missing_cards","is_incomplete")),
                    "卡组不可用或缺卡")
            data = collection.decode(d.get("deck_code"))
            require(data["main"]==FACTION[faction], "主国与卡组内容不一致")
            cards = collection.catalog()["cards"]
            reserve = sum(n for k,n in data["cards"].items() if cards[k]["reserve"])
            tag = json.dumps([account,player,number,collection.encode(**data)],separators=(",",":"))
            item.update(id=int(number),key=sha256(tag.encode()).hexdigest(), reserve=reserve, ally=NATIONS[data["ally"]])
        except ValueError as exc:
            item["issue"] = str(exc) if d.get("deck_code") else "未取得完整卡组码"
        result.append(item)
    return result


def validate(key, plan, previous):
    if plan.get("resume") is True:
        mode = previous.get("queue")
        picks = previous.get("picks")
        require(plan.get("queue",mode)==mode,"继续任务不能更换对战模式或战斗代码房类型")
    else:
        mode = plan.get("queue")
        groups = plan.get("picks")
        picks = groups.get(key) if isinstance(groups,dict) else None
    require(mode in ("ranked","casual","code"), "请重新选择对战模式")
    require(isinstance(picks,list) and picks and
            all(isinstance(p,str) and re.fullmatch("[0-9a-f]{64}",p) for p in picks)
            and len(picks)==len(set(picks)), "请为每个账号选择有效卡组")
    code = plan.get("battleCode","")
    if mode=="code":
        require(isinstance(code,str) and re.fullmatch("[a-zA-Z0-9]{4,}",code),
                "战斗代码至少 4 位，只能包含英文字母和数字")
    else:
        require(code=="","公开匹配不能携带战斗代码")
    return mode, list(picks), code


def choose(row, decks, code):
    allowed = set(row["picks"])
    pool = [d for d in decks if d["key"] in allowed and not d["issue"]]
    require(pool,"已选卡组均失效或已变更，请重新选牌")
    choice = random.choice(pool)
    mode = row["queue"]
    if mode=="code":
        require(code,"请重新输入战斗代码")
        flag = "battle_code:"+code
    else:
        if choice["reserve"]:
            mode = "classic"
        flag = {"ranked":"", "casual":"unranked", "classic":"classic"}[mode]
    return choice, mode, flag+" validate_turn_switches:1 ", len(allowed)-len(pool)


def reported_mode(snapshot):
    # "battle" alone doesn't distinguish a public queue from a code room.
    match = (snapshot or {}).get("match") or {}
    return {"classic":"classic","unranked":"casual","ranked":"ranked"}.get(match.get("match_type"))


async def load_options(manager, account, faction):
    from kards_tools.kards_api import run_with_session
    vault = manager.load_vault()
    user = next((a for a in vault.accounts if a.id==account),None)
    require(user and faction in FACTION, "所选账号或国家已失效")
    async def fetch(jwt, profile):
        decks = await manager.fetch_decks(jwt,profile.player_id,vault.settings)
        return options(account,profile.player_id,faction,decks)
    try:
        return await run_with_session(user.device_id,user.device_password,vault.settings,fetch)
    except Exception:
        raise ValueError("读取卡组失败，请核对该账号的登录状态后重试") from None
