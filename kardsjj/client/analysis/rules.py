"""Small, explicit transition model for annotated offline positions only."""

from collections import Counter
from copy import deepcopy
from itertools import permutations

BOARD = ("support", "front")
ROLES = {"ground", "infantry", "tank", "artillery", "fighter", "bomber"}
TAGS = {"guard", "blitz", "pinned", "ambush", "shock", "smokescreen", "fury"}
CARD_FIELDS = {
    "id", "key", "name", "side", "owner", "zone", "slot", "kind", "role", "origin",
    "cost", "op", "attack", "defense", "moves", "attacks", "tags", "known", "armed",
    "armedAt", "armor", "effect",
}


def require(valid, message):
    if not valid:
        raise ValueError(message)


def number(x):
    return type(x) is int and x >= 0


def _check_effect(effect, source, nested=False):
    require(isinstance(effect, dict), "缺少效果参数")
    op = effect.get("type")
    if source == "counter":
        require(op == "cancel" and effect.get("on") in ("order", "deploy", "move", "attack", "any")
                and set(effect) == {"type", "on"}, "反制触发或结算未验证")
    elif op == "choose" and not nested:
        choices = effect.get("choices")
        require(set(effect) == {"type", "choices"} and isinstance(choices, list)
                and 2 <= len(choices) <= 4, "抉择分支不完整")
        for choice in choices:
            _check_effect(choice, source, True)
    elif op == "damage":
        target, amount = effect.get("target"), effect.get("amount")
        require(not set(effect) - {"type", "target", "amount", "count"}
                and target in ("enemy", "unit", "hq")
                and type(effect.get("count", 1)) is int and effect.get("count", 1) in (1, 2)
                and (target != "hq" or effect.get("count", 1) == 1), "伤害目标未验证")
        if isinstance(amount, list):
            require(target == "hq" and 0 < len(amount) <= 32 and all(map(number, amount)),
                    "仅支持列出全部取值的随机总部伤害")
        else:
            require(number(amount), "伤害值未验证")
    elif op in ("credits", "buff", "adjacent"):
        require(set(effect) == {"type", "amount"} and number(effect["amount"])
                and (source == "unit" or op != "adjacent"), "费用或增益效果未验证")
    else:
        raise ValueError("存在尚未验证的触发或指令效果")


def prepare(state, mode):
    """Remove secrets before validation, enumeration, logging and caching."""
    require(mode in ("public", "full"), "未知信息模式")
    require(state.get("analysisReady") is True, "当前记录未核验全部规则，仅可在已标注的构造局分析")
    require(state.get("active") == "my" and state.get("winner") is None, "当前不在我方决策点")
    require(not any(state.get(k) for k in ("pending", "triggers", "unresolved", "gap", "incomplete")), "存在未结算事件或记录缺口")
    require("counts" not in state, "显示视图已省略部分规则，需使用原始记录分析")
    require(set(state) <= {"my", "enemy", "turn", "active", "winner", "cards", "analysisReady",
                           "analysisHandCounts", "frontlineOwner", "incomplete"}, "含有未核验的局面属性")
    require(number(state.get("turn")) and "winner" in state, "回合或胜负记录缺失")
    require(isinstance(state["cards"], list), "缺少卡牌状态")
    hand_counts = state.get("analysisHandCounts")
    hidden, cards = False, []
    for side in ("my", "enemy"):
        count = sum(c["zone"] == "hand" and c["side"] == side for c in state["cards"])
        total = hand_counts.get(side) if isinstance(hand_counts, dict) else None
        if mode == "public" and side == "enemy" and (total is None or number(total) and total > count):
            hidden = True
        else:
            require(number(total) and total == count, "手牌总数缺失或与记录不符")
    for c in state["cards"]:
        if c["zone"] in BOARD and c["side"] == "enemy":
            require(c.get("known") is True, "敌方场上存在未明单位，无法核验可选目标或效果")
        if mode == "public":
            if c["zone"] in ("deck", "discard", "removed"):
                continue
            if c["zone"] == "hand" and c["side"] == "enemy":
                if c.get("known") is not True or c.get("kind") not in ("unit", "order"):
                    hidden = True
                continue
        cards.append(c)
    s = deepcopy({**state, "cards": cards})
    identities, positions, counters = set(), set(), []
    for side in ("my", "enemy"):
        p = s[side]
        require(number(p.get("hq")) and p["hq"] > 0 and number(p.get("credits")), "缺少总部或费用")
        require(set(p) <= {"name", "nation", "hq", "credits", "limit", "hqSlot", "knownDeck"}, "总部效果未验证")
        hq = p.get("hqSlot", 0)
        require(number(hq) and hq <= len(row(s, side, "support")), "总部位置不明确")
        for zone in BOARD:
            group = row(s, side, zone)
            require(len(group) <= (4 if zone=="support" else 5) and [u["slot"] for u in group] == list(range(len(group))),
                    "战场位置冲突或缺失")
    require(not (row(s, "my", "front") and row(s, "enemy", "front")), "双方同时占据前线")
    front = next((c["side"] for c in cards if c["zone"] == "front"), None)
    require(s.get("frontlineOwner", front) == front, "记录的前线控制权不一致")
    for c in cards:
        uid = c["id"]
        require(isinstance(uid, str) and uid and uid != "hq" and uid not in identities,
                "实例编号冲突或缺失")
        identities.add(uid)
        require(c["side"] in ("my", "enemy") and c["zone"] in (*BOARD, "hand", "deck", "discard", "removed")
                and number(c["slot"]), "未知卡牌位置")
        pos = (c["side"], c["zone"], c["slot"])
        require(pos not in positions, "卡牌位置冲突")
        positions.add(pos)
        require(type(c.get("known")) is bool, "缺少公开状态")
        require(type(c.get("armed")) is bool and (not c["armed"] or
                c["kind"] == "counter" and c["zone"] == "hand"), "反制状态不明")
        if c["zone"] not in (*BOARD, "hand"):
            continue
        kind = c["kind"]
        require(set(c) <= CARD_FIELDS and c.get("owner") in ("my", "enemy"), "含有未核验的卡牌属性")
        require(kind in ("unit", "order", "counter") and (kind == "unit" or c["zone"] == "hand")
                and all(isinstance(c.get(k), str) and c[k] for k in ("key", "name")), "未提供完整卡牌身份")
        require(number(c["cost"]), "费用未验证")
        require(isinstance(c.get("tags"), list) and set(c["tags"]) <= (TAGS if kind == "unit" else set()),
                "含有未验证的关键词")
        if kind == "counter":
            if c["armed"]:
                require(c["side"] == "enemy", "己方已预留反制费用，返还规则未验证")
                require("armedAt" not in c or number(c["armedAt"]), "反制生效顺序不明确")
                counters.append(c.get("armedAt"))
                _check_effect(c.get("effect"), kind)
            continue
        if c["side"] == "enemy" and c["zone"] == "hand":
            continue
        if kind == "unit":
            require(c.get("role", "ground") in ROLES and all(number(c[k]) for k in
                    ("op", "attack", "defense", "attacks", "moves")) and c["defense"] > 0
                    and c["attacks"] <= (2 if "fury" in c["tags"] else 1)
                    and c["moves"] <= 1 and number(c.get("armor", 0))
                    and not {"guard", "smokescreen"} <= set(c["tags"]),
                    "单位状态不完整")
        if c.get("effect") is not None or kind == "order":
            _check_effect(c.get("effect"), kind)
    if len(counters) > 1:
        require(all(map(number, counters)) and len(set(counters)) == len(counters), "反制生效顺序不明确")
    return s, hidden


def row(s, side, zone):
    return sorted((c for c in s["cards"] if c["side"] == side and c["zone"] == zone),
                  key=lambda c: c["slot"])


def _position(s, unit):
    """Board slots do not include HQ. hqSlot counts units to its left."""
    if unit is None:
        return s["enemy"].get("hqSlot", 0)
    slot = unit["slot"]
    return slot + (unit["zone"] == "support" and slot >= s["enemy"].get("hqSlot", 0))


def _reachable(s, attacker, target, enemies):
    role = attacker.get("role", "ground")
    zone = target["zone"] if target else "support"
    if attacker["zone"] == zone == "support" and role in ("ground", "infantry", "tank"):
        return False
    if target and "smokescreen" in target["tags"]:
        return False
    if role == "bomber" and (not target or target.get("role") != "fighter"):
        return not any(u["zone"] == zone and u.get("role") == "fighter" for u in enemies)
    if role in ("bomber", "artillery") or (target and "guard" in target["tags"]):
        return True
    return not any("guard" in u["tags"] and u["zone"] == zone
                   and abs(_position(s, u) - _position(s, target)) == 1 for u in enemies)


def _targets(effect, enemies, allies):
    if not effect or effect["type"] in ("adjacent", "credits"):
        yield ()
    elif effect["type"] == "buff":
        yield from ((u["id"],) for u in allies)
    else:
        rule = effect["target"]
        items = (["hq"] if rule != "unit" else []) + ([c["id"] for c in enemies] if rule != "hq" else [])
        yield from permutations(items, effect.get("count", 1))


def actions(s):
    if s.get("winner"):
        return []
    enemies = [c for c in s["cards"] if c["side"] == "enemy" and c["zone"] in BOARD]
    allies = [c for c in s["cards"] if c["side"] == "my" and c["zone"] in BOARD]
    front, support = row(s, "my", "front"), row(s, "my", "support")
    shown = enemies + allies + row(s, "my", "hand")
    counts = Counter(c["name"] for c in shown)
    positions = {"hand": "手牌", "support": "后排", "front": "前线"}
    names = {}
    for c in shown:
        suffix = ""
        if counts[c["name"]] > 1:
            who = "己" if c["side"] == "my" else "敌"
            pos = c["slot"] + 1
            if c["zone"] == "support" and c["slot"] >= s[c["side"]].get("hqSlot", 0):
                pos += 1
            suffix = f"（{who}方{positions[c['zone']]}第 {pos} 位）"
        names[c["id"]] = c["name"] + suffix
    names["hq"] = "敌方总部"
    credits, result = s["my"]["credits"], []
    for c in s["cards"]:
        if c["side"] != "my" or c["zone"] not in (*BOARD, "hand") or c["kind"] == "counter":
            continue
        base = dict(card=c["id"], cost=c["cost"] if c["zone"] == "hand" else c["op"])
        if credits < base["cost"]:
            continue
        if c["zone"] == "hand":
            deploy = c["kind"] == "unit"
            if deploy and len(support) >= 4:
                continue
            effect = c.get("effect")
            branches = effect["choices"] if effect and effect["type"] == "choose" else [effect]
            for i, branch in enumerate(branches):
                for targets in _targets(branch, enemies, allies):
                    for place in range(len(support) + 2 if deploy else 1):
                        a = dict(base, type="deploy" if deploy else "order")
                        label = ("部署 " if deploy else "使用 ") + names[c["id"]]
                        if deploy:
                            # Keep the V1 compact unit index. Two distinct gaps
                            # border HQ and otherwise share the same unit index.
                            hq = s["my"].get("hqSlot", 0)
                            a["slot"] = place - int(place > hq)
                            if place == hq:
                                a["beforeHq"] = True
                            label += f" 至支援线第 {place+1} 位（含总部）"
                        if len(branches) > 1:
                            a["choice"] = i
                            label += f"（选项 {i+1}）"
                        if targets:
                            a.update(zip(("target", "target2"), targets))
                            label += " → " + "、".join(names[t] for t in targets)
                        if branch and isinstance(branch["amount"], list):
                            a["outcomes"] = sorted(set(branch["amount"]))
                        result.append(dict(a, label=label))
            continue
        if "pinned" in c["tags"]:
            continue
        if c["attacks"] and c["attack"]:
            for target in [None, *enemies]:
                if _reachable(s, c, target, enemies):
                    uid = target["id"] if target else "hq"
                    result.append(dict(base, type="attack", target=uid, label=names[c["id"]]+" 攻击 "+names[uid]))
        if c["zone"] == "support" and c["moves"] and len(front) < 5 and not row(s, "enemy", "front"):
            for slot in range(len(front) + 1):
                result.append(dict(base, type="move", slot=slot, label=names[c["id"]]+f" 移至前线第 {slot+1} 位"))
    return sorted(result, key=lambda a: (a.get("target") != "hq", a["type"] == "deploy", a["cost"]))


def _transfer(s, card, zone, slot=None, before_hq=False):
    side, old = card["side"], card["zone"]
    group = row(s, side, zone)
    slot = (group[-1]["slot"] + 1 if group else 0) if slot is None else slot
    if old == "hand":
        s["analysisHandCounts"][side] -= 1
    for other in row(s, side, old):
        if other["slot"] > card["slot"]:
            other["slot"] -= 1
    player = s[side]
    if old == "support" and card["slot"] < player.get("hqSlot", 0):
        player["hqSlot"] -= 1
    if zone == "support" and (slot < player.get("hqSlot", 0) or before_hq):
        player["hqSlot"] = player.get("hqSlot", 0) + 1
    for other in group[slot:]:
        other["slot"] += 1
    card.update(zone=zone, slot=slot, known=True, armed=False)
    if zone == "discard":
        card.update(moves=0, attacks=0)


def _strike(attacker, target):
    kind, defender = attacker.get("role"), target.get("role")
    back = 0 if (kind == "artillery" or defender == "bomber" or
                 kind == "bomber" and defender != "fighter" or "shock" in attacker["tags"]) else target["attack"]
    attacker["defense"] -= max(0, back - attacker.get("armor", 0))
    if not ("ambush" in target["tags"] and kind not in ("artillery", "bomber") and attacker["defense"] <= 0):
        target["defense"] -= max(0, attacker["attack"] - target.get("armor", 0))
    attacker["tags"] = [x for x in attacker["tags"] if x != "shock"]
    target["tags"] = [x for x in target["tags"] if x != "ambush"]


def counter_for(s, kind):
    return min((u for u in s["cards"] if u["armed"] and u["side"] == "enemy"
                and u["effect"]["on"] in ("any", kind)), key=lambda u: u.get("armedAt", 0), default=None)


def advance(state, action, outcome=None):
    """Apply one already enumerated action on a fresh branch."""
    s = deepcopy(state)
    by_id = {u["id"]: u for u in s["cards"]}
    c, kind = by_id[action["card"]], action["type"]
    step = dict(action, before=s["my"]["credits"])
    s["my"]["credits"] -= action["cost"]
    counter = counter_for(s, kind)
    if counter:
        _transfer(s, counter, "discard")
        step["counter"] = counter["id"]
        step["label"] += "（触发 " + counter["name"] + "，行动被抵消）"
    if kind in ("move", "attack"):
        if kind == "move":
            c["moves"] -= 1
            if c.get("role") != "tank":
                c["attacks"] = 0
            if not counter:
                _transfer(s, c, "front", action["slot"])
        else:
            c["attacks"] -= 1
            if c.get("role") != "tank":
                c["moves"] = 0
            if not counter:
                if action["target"] == "hq":
                    s["enemy"]["hq"] -= c["attack"]
                else:
                    _strike(c, by_id[action["target"]])
        c["tags"] = [x for x in c["tags"] if x != "smokescreen"]
    else:
        if counter or kind == "order":
            _transfer(s, c, "discard")
        else:
            _transfer(s, c, "support", action["slot"], action.get("beforeHq",False))
            ready = int("blitz" in c["tags"])
            c.update(moves=ready, attacks=ready * (2 if "fury" in c["tags"] else 1))
        effect = c.get("effect")
        if effect and not counter:
            if "choice" in action:
                effect = effect["choices"][action["choice"]]
            op, amount = effect["type"], effect["amount"]
            if isinstance(amount, list):
                require(number(outcome) and outcome in amount, "需要明确选定一种随机结果，无法自动代选")
                step["outcome"] = amount = outcome
                step["label"] += f"（按 {amount} 点结算）"
            if op == "credits":
                s["my"]["credits"] += amount
            elif op == "adjacent":
                for other in row(s, "my", "support"):
                    if abs(other["slot"] - c["slot"]) == 1 and max(other["slot"], c["slot"]) != s["my"].get("hqSlot", 0):
                        other["attack"] += amount
            elif op == "buff":
                by_id[action["target"]]["attack"] += amount
            elif op == "damage":
                for t in ("target", "target2"):
                    if t in action:
                        if action[t] == "hq":
                            s["enemy"]["hq"] -= amount
                        else:
                            by_id[action[t]]["defense"] -= amount
    for u in s["cards"]:
        if u["zone"] in BOARD and u["defense"] <= 0:
            u["defense"] = 0
            _transfer(s, u, "discard")
    if s["enemy"]["hq"] <= 0:
        s["enemy"]["hq"], s["winner"] = 0, "my"
    if "frontlineOwner" in s:
        s["frontlineOwner"] = next((u["side"] for u in s["cards"] if u["zone"] == "front"), None)
    step.update(after=s["my"]["credits"], hq=s["enemy"]["hq"], myHq=s["my"]["hq"],
                damage=state["enemy"]["hq"] - s["enemy"]["hq"])
    return s, step
