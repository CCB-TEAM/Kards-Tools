"""Convert a single verified account's read-only responses into editor data."""
from datetime import datetime, timezone
from functools import cache
import json
from pathlib import Path
import re

from .record import require

NATIONS = {"Germany":"1","Britain":"2","Japan":"3","Soviet":"4","USA":"5"}


@cache
def reference():
    return json.loads(Path(__file__).with_name("inventory-data.json").read_text("utf8"))


def normalize(raw, catalog):
    meta = reference()
    require(all(isinstance(raw.get(k),list) for k in ("cards","items","equipped")),
            "收藏或表情数据不完整")
    cards, seen = {}, set()
    skipped = wildcards = locations = 0
    for row in raw["cards"]:
        require(isinstance(row,list) and len(row)==3, "收藏条目不完整")
        code,plain,gold = row
        require(isinstance(code,str) and re.fullmatch("[a-zA-Z0-9]{2}",code) and code not in seen
                and all(type(n) is int and 0<=n<=1000000 for n in (plain,gold)), "卡牌编号重复或数量异常")
        seen.add(code)
        if not plain+gold:
            continue
        if code in catalog:
            cards[code] = [plain,gold]
        elif code in meta["wildcard"]:
            wildcards += plain+gold
        elif code in meta["location"]:
            locations += plain+gold
        else:
            skipped += 1

    # Items are entitlements. Even equipped, non-consumable emotes have cnt=0.
    choices = [[] for _ in range(8)]
    ids = set()
    unknown = 0
    for ident in raw["items"]:
        require(isinstance(ident,str) and ident.startswith("emote_"), "表情编号异常")
        if ident in ids:
            continue
        ids.add(ident)
        if ident not in meta["emotes"]:
            unknown += 1
            continue
        slot,text = meta["emotes"][ident]
        choices[slot].append(text)

    equipped = {nation:[""]*8 for nation in NATIONS.values()}
    used = set()
    for row in raw["equipped"]:
        require(isinstance(row,list) and len(row)==3, "表情装备数据不完整")
        faction,slot,ident = row
        require(isinstance(faction,str) and isinstance(slot,str) and isinstance(ident,(str,type(None))),
                "表情装备数据异常")
        if faction not in NATIONS or not re.fullmatch("emote_[1-8]",slot):
            continue
        require((faction,slot) not in used, "表情槽位重复")
        used.add((faction,slot))
        i = int(slot[-1])-1
        entry = meta["emotes"].get(ident)
        if ident in ids and entry and entry[0]==i:
            equipped[NATIONS[faction]][i] = entry[1]

    summary = dict(at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   types=len(cards),plain=sum(x[0] for x in cards.values()),gold=sum(x[1] for x in cards.values()),
                   locations=locations,wildcards=wildcards,unknownCards=skipped,unknownEmotes=unknown,
                   emotes=sum(map(len,choices)),equipped=sum(bool(v) for slots in equipped.values() for v in slots))
    return dict(owned=cards,choices={n:choices for n in equipped},equipped=equipped,summary=summary)
