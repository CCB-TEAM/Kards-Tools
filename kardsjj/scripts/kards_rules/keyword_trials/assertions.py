"""Predictions based on the checked profile and explicit test scene only."""
from copy import deepcopy

from ..bytecode import require
from ..kernel_bridge import INERT

VARIANTS = {
    "Deployment": ("play",), "Readiness": ("new", "previous", "short"),
    "Blitz": ("new", "previous"), "Guard": ("near", "far"),
    "Fury": ("quota", "exhausted"), "Smokescreen": ("defend", "attack"),
    "Ambush": ("lethal", "survivor", "spent"), "Shock": ("unit", "hq"),
    "HeavyArmor": ("minimum", "combat", "effect"), "Alpine": ("alone", "one", "two", "enemy"),
    "Mobilize": ("own", "opponent"), "Salvage": ("enemy", "opponent", "full"),
}


def _initial(scene, profile, row):
    skill, variant, enabled, owner = (scene[k] for k in ("skill", "variant", "enabled", "owner"))
    stats, armor = profile["stats"], profile["heavy_armor"]
    native = sorted([*profile["keywords"], *(["HeavyArmor"] if armor else [])])
    require(row["innate"] == native and row["armor"] == armor, "建卡属性与静态证据不符")
    words = [w for w in native if enabled or w != skill]
    actual = row["before"]
    source = actual["source"]
    deploy = skill == "Deployment"
    frontline = skill == "Shock" and variant == "hq"
    enemy_turn = skill in ("Guard", "Ambush", "HeavyArmor") or variant in ("defend", "opponent")
    active = 3 - owner if enemy_turn else owner
    credits = stats["operation_cost"] - 1 if variant == "short" else 12
    require(actual["active"] == active and actual["credits"] == credits and actual["actions"] == 0,
            "局面行动方、资源或初始记录不符")
    expected = dict(id=31, name=scene["name"], owner=owner, attack=stats["attack"], defense=stats["defense"],
                    maxDefense=stats["defense"], operation=stats["operation_cost"], cost=stats["cost"],
                    armor=armor if enabled or skill != "HeavyArmor" else 0, words=words,
                    at=7 if frontline else owner + (2 if deploy else 4), slot=0 if deploy or frontline else 1,
                    enteredPlayOnTurn=-1 if deploy else (7 if variant == "new" else 6))
    require(all(source[k] == value for k, value in expected.items()), "目标实例的词条开关或基础属性不符")
    require(source["hasBeenAttackedThisTurn"] is (variant == "spent"), "伏击前置次数不符")
    return words


def _deployment(scene, profile, row):
    before, after = row["before"], row["after"]
    require(row["allowed"] is True and row["decisions"] == [True] and row["effects"] == ["ZActionPlayCardFromHand"],
            "正常出牌路径没有发生")
    require([c["id"] for c in before["hand"]] == [31] and not after["hand"]
            and after["credits"] == 12 - profile["stats"]["cost"] and after["source"]["slot"] == 1
            and after["source"]["at"] == scene["owner"] + 4 and after["source"]["enteredPlayOnTurn"] == 7,
            "出牌费用、位置或入场回合不符")
    require(row["unresolved"] == {"<card:" + scene["name"] + ">": 1}, "缺少程序的原始提示消失或出现其他调用")


def _auxiliary(scene, row):
    skill, variant, active = (scene[k] for k in ("skill", "variant", "enabled"))
    before, after = row["before"], row["after"]
    require(not row["decisions"] and not row["unresolved"] and before["credits"] == after["credits"],
            "基础回调包含额外操作、未实现调用或扣费")
    if skill == "Salvage":
        gain = int(active and variant == "enemy")
        hand = after["hand"]
        require(len(before["hand"]) == (9 if variant == "full" else 0)
                and after["target"]["at"] == 8 and after["target"]["id"] == 51
                and len(hand) == len(before["hand"]) + gain and hand[:len(before["hand"])] == before["hand"],
                "回收时目标、手牌数量或原有手牌变化不符")
        if gain:
            copy = hand[-1]
            require(copy["name"] == INERT[1] and copy["id"] not in (31, 51) and copy["isSalvaged"] is True
                    and copy["salvagedCardId"] == 51, "回收副本或来源不符")
        return
    if skill == "HeavyArmor":
        require(variant == "effect" and after["source"]["defense"] == before["source"]["defense"] - 2,
                "非战斗伤害不应扣减重甲")
        return
    if skill == "Alpine":
        peers = {"alone": [], "one": [scene["owner"]], "two": [scene["owner"]] * 2,
                 "enemy": [3 - scene["owner"]]}[variant]
        require(before["alpinePeers"] == after["alpinePeers"] == peers, "山地单位的阵营或数量不符")
        amount = peers.count(scene["owner"]) if active else 0
    else:
        require(skill == "Mobilize", "无独立预测的结算机制")
        amount = int(active and variant == "own")
    require(all(after["source"][key] - before["source"][key] == amount for key in ("attack", "defense")),
            "攻防加成与同阵营单位数或回合条件不符")


def _attack(scene, profile, row, words):
    skill, variant, enabled = (scene[k] for k in ("skill", "variant", "enabled"))
    before, after = row["before"], row["after"]
    moving, target = before["mover"], before["target"]
    offensive = skill in ("Readiness", "Blitz", "Fury", "Shock") or variant == "attack"
    require(moving["owner"] == before["active"] and target["owner"] != before["active"]
            and moving["id"] == (31 if offensive else 51), "移动方或目标阵营不符")
    if offensive:
        require(moving == before["source"] and (target["id"] in (1, 41) if variant == "hq" else
                target["id"] == 51 and target["name"] == INERT[1] and target["defense"] == 20
                and target["attack"] == int(skill == "Shock") and target["at"] == 7), "普通操作的测试目标不符")
    else:
        require(moving["name"] == INERT[1] and moving["at"] == 7 and moving["operation"] == 1
                and moving["attack"] == (2 if variant == "combat" else 1)
                and (target["name"] == INERT[1] if skill == "Guard" else target == before["source"]),
                "防守方、对手属性或测试目标不符")
    guarded = skill == "Guard" and variant == "near" and enabled
    hidden = skill == "Smokescreen" and variant == "defend" and enabled
    if skill == "Guard":
        require(target["slot"] == (2 if variant == "near" else 3) and target["at"] == before["source"]["at"],
                "守护测试不是同列预期距离")
    require(row["guarded"] is guarded and row["selfGuarded"] is False, "守护范围或自身保护不符")
    legal = not guarded and not hidden and variant != "short"
    sick = variant == "new" and "Blitz" not in words
    ready = not sick and variant != "exhausted"
    require(row["legal"] is legal and moving["sick"] is sick and moving["ready"] is ready,
            "目标合法性、入场限制或攻击额度不符")
    attempts = 3 if skill == "Fury" else 1
    count = (2 if skill == "Fury" and enabled else 1) if legal and ready else 0
    require(row["decisions"] == [True] * count + [False] * (attempts - count)
            and [bool(message) for message in row["reasons"]] == [False] * count + [True] * (attempts - count),
            "实际攻击序列或拒绝信息不符")
    # These are the kernel's own diagnostics on forced illegal targets.
    # They remain in the returned rows. Any extra key rejects the trial.
    diagnostic = ({"<attack-on-guarded-target>": 1} if guarded else
                  {"<attack-on-smokescreen-target>": 1} if hidden else {})
    require(row["unresolved"] == diagnostic, "拒绝原因不符或出现额外未实现调用")
    if not count:
        require(before == after and not row["effects"], "非法攻击改变局面")
        return
    require(after["credits"] == before["credits"] - count * moving["operation"]
            and row["effects"].count("ZActionAttackCard") == count
            and after["mover"]["attacksThisTurn"] == count, "攻击记录或行动费不符")
    delta = target["defense"] - after["target"]["defense"]
    if offensive:
        require(delta == profile["stats"]["attack"] * count, "目标损失与有效攻击次数不符")
        if skill == "Fury":
            require(after["mover"]["remainingAttacks"] == 0, "额外攻击额度未耗尽")
        if skill == "Smokescreen":
            require("Smokescreen" not in after["source"]["words"], "主动攻击后烟幕仍存在")
        if skill == "Shock":
            loss = int(not enabled and variant == "unit")
            require(before["source"]["defense"] - after["source"]["defense"] == loss
                    and ("Shock" in after["source"]["words"]) == (enabled and variant == "hq"),
                    "冲击的反击伤害或消耗条件不符")
    elif skill == "HeavyArmor":
        base = 1 if variant == "minimum" else 2
        require(moving["attack"] == base and delta == max(0, base - (profile["heavy_armor"] if enabled else 0)),
                "重甲减伤或零点下限不符")
    elif skill == "Ambush":
        first_lethal = enabled and variant == "lethal"
        require(moving["defense"] == profile["stats"]["attack"] + int(variant == "survivor")
                and delta == (0 if first_lethal else 1) and (after["mover"]["at"] == 8) == (variant != "survivor"),
                "伏击的致命反击或重复攻击边界不符")
    else:
        require(delta == 1, "未受保护目标的攻击伤害不符")


def check(scene, profile, row):
    require(row["scene"] == scene and profile["id"] == scene["name"], "关键词试验身份错误")
    require(not row.get("error"), row.get("error"))
    require(not row["faults"] and not row["vmMissing"] and not row["unsupportedOps"] and not row["warnings"]
            and not row["pending"] and not row["calls"], "存在未知调用、指令错误或未决行为")
    skill = scene["skill"]
    require(scene["variant"] in VARIANTS[skill] and scene["owner"] in (1, 2)
            and type(scene["enabled"]) is bool, "未知关键词测试局面")
    words = _initial(scene, profile, row)
    if skill == "Deployment":
        _deployment(scene, profile, row)
    elif skill in ("Salvage", "Alpine", "Mobilize") or scene["variant"] == "effect":
        _auxiliary(scene, row)
    else:
        _attack(scene, profile, row, words)


def _neutral(board, skill):
    """Ignore just the switched-off trait and its immediate derived properties."""
    board = deepcopy(board)
    for role in ("source", "mover", "target"):
        unit = board[role]
        if unit is None or unit["id"] != 31:
            continue
        unit["words"] = [word for word in unit["words"] if word != skill]
        if skill == "HeavyArmor":
            unit.pop("armor")
        if skill == "Fury":
            unit.pop("remainingAttacks")
        if skill in ("Fury", "Blitz"):
            unit.pop("ready")
        if skill == "Blitz":
            unit.pop("sick")
    return board


def _outcome(row):
    after = row["after"]
    return (row["legal"], row["decisions"], after["source"]["attack"], after["source"]["defense"],
            after["hand"], after["credits"], after["hq"])


def check_pairs(skill, profile, rows):
    """All mirror and boundary cases are required; an omitted control cannot pass."""
    paired = skill not in ("Deployment", "Readiness")
    variants = {v for v in VARIANTS[skill] if v != "short" or profile["stats"]["operation_cost"]}
    expected = {(owner, v, enabled) for owner in (1, 2) for v in variants
                for enabled in ((True, False) if paired else (True,))}
    samples = {(r["scene"]["owner"], r["scene"]["variant"], r["scene"]["enabled"]): r for r in rows}
    require(set(samples) == expected and len(rows) == len(samples) and len({r["scene"]["seed"] for r in rows}) == 1
            and all(r["scene"]["skill"] == skill and r["scene"]["name"] == profile["id"] for r in rows),
            "缺少镜像、对照、边界场景或场景重复")
    if not paired:
        return
    changed = {"Blitz": {"new"}, "Guard": {"near"}, "Fury": {"quota"}, "Smokescreen": {"defend"},
               "Ambush": {"lethal"}, "Shock": {"unit"}, "HeavyArmor": {"minimum", "combat"},
               "Alpine": {"one", "two"}, "Mobilize": {"own"}, "Salvage": {"enemy"}}[skill]
    for owner in (1, 2):
        for variant in variants:
            on, off = (samples[owner, variant, enabled] for enabled in (True, False))
            require(_neutral(on["before"], skill) == _neutral(off["before"], skill),
                    "关键词开关改变了无关初始属性")
            require((_outcome(on) != _outcome(off)) == (variant in changed), "关键词差异或反例不成立")
