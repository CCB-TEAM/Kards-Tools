"""Read-only import of authorized, locally enriched KardsTool records."""

import json
from collections import defaultdict

FORMAT = "kardstool-frames/1"
SIDES = ("left", "right")
START, END, FINAL = "XActionStartOfTurn", "XActionEndOfTurn", "ActionEndMatch"
ALIASES = {
    "XActionPlayCardFromHand": "PC", "XActionMoveCardToLine": "ML",
    "XActionAttackCard": "AC", "XActionHandTargetSelected": "HT",
    "XActionCardToDrawSelected": "CS",
}
ACTIONS = {
    START: ("turn", "回合开始"), END: ("end", "回合结束"), FINAL: ("win", "对局结束"),
    "PC": ("play", "出牌"), "ML": ("move", "移动"), "AC": ("attack", "攻击"),
    "HT": ("choice", "选择手牌目标"), "CS": ("choice", "选择抽牌"),
}
# Only numeric, game-related arguments can leave the source record.
ARGUMENTS = {
    "PC": (("cardID", "0"), ("locationNumber", "1"), ("targetCardID", "2"),
           ("chooseOneIndex", "3"), ("secondTargetCardID", "5")),
    "ML": (("cardID", "0"), ("locationNumber", "1")),
    "AC": (("attackerCardID", "0"), ("defenderCardID", "1")),
    "HT": (("cardID", "0"), ("targetCardID", "1")),
    "CS": (("cardID", "0"), ("selectedValue", "1"), ("isEffect", "3")),
}


class ImportIssue(ValueError):
    """The rejected action never becomes part of the validated prefix."""

    def __init__(self, index, reason, partial=None):
        self.index = index
        self.partial = partial
        where = f"第 {index} 步" if index else "开局"
        super().__init__(f"KardsTool {where}导入中断，{reason}")


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _field(obj, key, kind):
    _check(type(obj) is dict and type(obj.get(key)) is kind,
           f"缺少或无法识别字段 {key}")
    value = obj[key]
    if kind is str:
        _check(value.strip(), f"字段 {key} 为空")
    return value


def _number(obj, key):
    n = _field(obj, key, int)
    _check(n >= 0, f"字段 {key} 不能为负数")
    return n


def _card(row, sides, zone, slot, controller, owner):
    tags = _field(row, "tags", list)
    _check(all(type(t) is str and t.strip() for t in tags), "卡牌状态标签无效")
    kind = _field(row, "kind", str)
    _check(kind in ("unit", "order", "counter"), "卡牌类型无效")
    key = _field(row, "name", str)
    name = _field(row, "display_name", str) if "display_name" in row else key
    return {
        "id": str(_number(row, "card_id")), "key": key, "name": name,
        "side": sides[controller], "owner": sides[owner], "zone": zone, "slot": slot,
        "kind": kind, "cost": _number(row, "kredits"), "op": _number(row, "operationCost"),
        "attack": _field(row, "attack", int), "defense": _field(row, "defense", int),
        "moves": _number(row, "moves"), "attacks": _number(row, "attacks"),
        **{k: _number(row, k) for k in ("effectType", "armor") if k in row},
        "tags": tags.copy(), "armed": _field(row, "armed", bool), "known": _field(row, "known", bool),
    }


def _state(frame, sides, hqs, cards, active, winner, opening=False):
    state = {"turn": _number(frame, "current_turn"), "active": sides[active],
             "winner": sides.get(winner, winner), "cards": cards}
    for s, role in sides.items():
        state[role] = {
            "name": "我方" if role == "my" else "对方",
            "nation": _field(hqs[s], "faction", str),
            "hq": _field(hqs[s], "defense", int) if opening else _field(frame, "hq_" + s, int),
            "credits": _number(frame, "kredits_" + s),
            "limit": _number(frame, "max_kredits_" + s),
        }
        if opening or "hq_slot_" + s in frame:
            state[role]["hqSlot"] = 0 if opening else _number(frame, "hq_slot_" + s)
    return state


def _opening(raw):
    _check(type(raw) is dict and raw.get("format") == FORMAT,
           "需要 kardstool-frames/1 开局与结算快照，摘要日志无法复盘")
    match, data = _field(raw, "match", dict), _field(raw, "starting_data", dict)
    view = _field(raw, "perspective", str)
    first = match.get("start_side") or data.get("starting_side")
    _check(view in SIDES and first in SIDES, "视角或先手无效")
    _check(data.get("starting_side", first) == first, "先手记录冲突")
    sides = {s: "my" if view == s else "enemy" for s in SIDES}
    actors = {_field(match, "player_id_" + s, int): s for s in SIDES}
    _check(len(actors) == 2, "双方玩家编号重复")
    _check(_number(match, "current_turn") == 1, "开局必须从第 1 回合开始")
    _check(match.get("action_side", first) == first and match.get("winner_side") in (None, ""),
           "开局行动方或胜负信息冲突")
    for player, side in actors.items():
        if "player_id_" + side in data:
            _check(_field(data, "player_id_" + side, int) == player, "开局玩家编号不一致")
    hqs, cards, ids = {}, [], set()
    for s in SIDES:
        hq = hqs[s] = _field(data, "location_card_" + s, dict)
        _check(_field(hq, "location", str).lower() == "board_hq" + s
               and _number(hq, "location_number") == 0, "总部位置错误")
        cid = str(_number(hq, "card_id"))
        _check(cid not in ids, "总部或卡牌实例编号重复")
        ids.add(cid)
        hand = _field(data, "starting_hand_" + s, list)
        deck = _field(data, "deck_" + s, list)
        _check(hand and deck, f"{s} 缺少起手牌或牌库")
        for zone, rows in (("hand", hand), ("deck", deck)):
            ordered = sorted(rows, key=lambda r: _number(r, "location_number"))
            offset = ordered[0]["location_number"]
            _check(offset == 0 or (zone == "deck" and offset == len(hand)), "起始牌区序号错误")
            for slot, row in enumerate(ordered):
                _check(_field(row, "location", str).lower() == f"{zone}_{s}"
                       and row["location_number"] == slot + offset, "起始牌区或顺序冲突")
                _check(row.get("side", s) == row.get("originalSide", s) == s, "起始牌归属不一致")
                card = _card(row, sides, zone, slot, s, s)
                _check(card["id"] not in ids, "总部或卡牌实例编号重复")
                ids.add(card["id"])
                cards.append(card)
    initial = _state(match, sides, hqs, cards, first, None, opening=True)
    return initial, sides, actors, hqs


def _snapshot(frame, previous, sides, hqs):
    active = _field(frame, "action_side", str)
    winner = frame.get("winner_side", "")
    _check(active in SIDES and winner in (*SIDES, None, "draw"), "行动方或胜负信息不完整")
    old = {c["id"]: c for c in previous["cards"]}
    seen, cards = set(), []
    slots = defaultdict(list)
    for row in _field(frame, "cards", list):
        s, owner = _field(row, "side", str), _field(row, "originalSide", str)
        _check(s in SIDES and owner in SIDES, "控制方或原归属无效")
        zone = {f"hand_{s}": "hand", f"deck_{s}": "deck", f"board_hq{s}": "support",
                "board_frontline": "front", "discard": "discard", "removed": "removed"
                }.get(_field(row, "location", str).lower())
        _check(zone, "无法识别牌区或控制方不一致")
        slot = _number(row, "location_number")
        card = _card(row, sides, zone, slot, s, owner)
        cid = card["id"]
        _check(cid not in seen and all(cid != str(h["card_id"]) for h in hqs.values()),
               "总部或卡牌实例编号重复")
        _check(cid not in old or card["owner"] == old[cid]["owner"], "原始归属变化")
        slots[s, zone].append(slot)
        seen.add(cid)
        cards.append(card)
    _check(old.keys() <= seen, "结算快照缺失已有实例，移出游戏请保留 removed 记录")
    for positions in slots.values():
        _check(sorted(positions) == list(range(len(positions))), "同一牌区内位置重复或缺失")
    return _state(frame, sides, hqs, cards, active, winner)


def _arguments(kind, data):
    out = {}
    for name, position in ARGUMENTS.get(kind, ()):
        for key in (position, name):
            if key not in data:
                continue
            value = data[key]
            if type(value) is str and value.removeprefix("-").isdecimal():
                value = int(value)
            _check(type(value) is int and value == out.get(name, value), f"动作参数 {name} 冲突或无效")
            out[name] = value
        if position in ("0", "1"):
            _check(name in out, f"动作参数缺少 {name}")
    return out


def _step(action, previous, sides, actors, hqs, awaiting_start):
    kind = _field(action, "action_type", str)
    kind = ALIASES.get(kind, kind)
    _check(kind in ACTIONS, "尚不支持该动作类型")
    _check(kind == FINAL or awaiting_start == (kind == START), "回合开始动作重复或缺失")
    actor = actors.get(_field(action, "player_id", int))
    _check(actor is not None, "无法匹配行动方")
    data = _field(action, "action_data", dict)
    _check(previous["winner"] is None or kind == FINAL, "胜负已定后仍有动作")
    if kind in (START, END):
        _check(data.get("side") == actor and sides[actor] == previous["active"], "回合行动方冲突")
    state = _snapshot(_field(action, "state", dict), previous, sides, hqs)
    _check(state["turn"] == _number(action, "turn_number") == previous["turn"] + (kind == END),
           "动作和结算快照的回合编号冲突")
    _check((state["active"] != previous["active"]) == (kind == END), "行动方切换时机冲突")
    if kind == FINAL:
        _check(state["winner"] is not None and data.get("winner_side") == action["state"]["winner_side"]
               and previous["winner"] in (None, state["winner"]), "终局胜负冲突")
    verb, label = ACTIONS[kind]
    event = {"id": f"e{action['action_id']}", "type": "frame", "side": sides[actor],
             "action": verb, "label": label, "state": state}
    if kind in ARGUMENTS:
        args = event["params"] = _arguments(kind, data)
        field = "attackerCardID" if kind == "AC" else "cardID"
        cid = str(args[field])
        source = next((c for c in previous["cards"] if c["id"] == cid), None)
        _check(source is not None and source["side"] == sides[actor], "找不到行动方的对应卡牌")
        for param in ("defenderCardID", "targetCardID", "secondTargetCardID"):
            target = args.get(param, 0)
            if target > 0:
                _check(any(c["id"] == str(target) for c in previous["cards"]) or
                       any(h["card_id"] == target for h in hqs.values()), "动作目标不在此前局面")
        if kind == "PC":
            _check(source["zone"] == "hand", "出牌前该实例不在手牌中")
            after = next(c for c in state["cards"] if c["id"] == cid)
            if after["zone"] in ("support", "front") and after["kind"] == "unit":
                event.update(action="deploy", label="部署")
            elif source["kind"] == "order":
                event.update(action="order", label="使用指令")
        event["label"] += " " + source["name"]
        event["card"] = cid
    return event


def convert(raw: dict) -> dict:
    """Return an independent tracker record or ImportIssue with the valid prefix."""
    try:
        initial, sides, actors, hqs = _opening(raw)
        actions = _field(raw, "actions", list)
        result = {"version": 1, "title": "KardsTool 离线记录", "source": "kardstool",
                  "build": _field(raw, "build", str), "initial": initial, "events": []}
        if result["build"] == "demo-local":
            result["title"] = "KardsTool 构造记录"
    except ValueError as exc:
        raise ImportIssue(0, str(exc)) from exc
    seen, previous, terminal, awaiting_start = {}, initial, False, True
    for action in actions:
        index = len(seen) + 1
        try:
            aid = _number(action, "action_id")
            # Compare complete records including their post-action state.
            fingerprint = json.dumps(action, sort_keys=True, allow_nan=False)
            if aid in seen:
                _check(seen[aid] == fingerprint, f"动作编号 {aid} 重复且内容冲突")
                continue
            _check(aid == index, f"动作编号不连续，收到 {aid}")
            _check(not terminal, "终局标记之后仍有动作")
            event = _step(action, previous, sides, actors, hqs, awaiting_start)
        except (TypeError, ValueError) as exc:
            raise ImportIssue(index, str(exc), result) from exc
        result["events"].append(event)
        seen[aid] = fingerprint
        previous = event["state"]
        terminal = action["action_type"] == FINAL
        awaiting_start = action["action_type"] == END
    return result
