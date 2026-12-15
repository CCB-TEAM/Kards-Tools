"""Independent expectations for the physical move and four named passives."""
from copy import deepcopy

from ..bytecode import require
from ..kernel_bridge import INERT
from ..pool_choices import _shuffle
from ..storage import digest


MODES = {"move": ("previous", "new", "short", "inactive"),
         "lethal": ("survive", "exact"), "excess": ("overflow", "exact"),
         "target_tax": ("enough", "short"), "cipher": ("empty", "short_hand", "seen")}


def cases(record, seed):
    for owner in (1, 2):
        for skill in ("move", *record["mechanisms"]):
            for variant in MODES[skill]:
                if skill == "move" and variant == "short" and not record["profile"]["stats"]["operation_cost"]:
                    continue
                for enabled in ((True,) if skill == "move" else (True, False)):
                    yield dict(name=record["id"], owner=owner, skill=skill, variant=variant, enabled=enabled, seed=seed)


def _board(scene, profile):
    owner, skill, variant, active = (scene[k] for k in ("owner", "skill", "variant", "enabled"))
    enemy = 3 - owner
    stats = profile["stats"]
    cipher = skill == "cipher"
    armor = profile["heavy_armor"]
    words = sorted([*profile["keywords"], *(["HeavyArmor"] if armor else [])])
    source = dict(id=31, name=profile["id"], side=owner, zone=owner + (2 if cipher else 4),
                  slot=0 if cipher else 1, attack=stats["attack"], defense=stats["defense"], cost=stats["cost"],
                  operation=stats["operation_cost"], enteredPlayOnTurn=-1 if cipher else 7 if variant == "new" else 6,
                  hasMovedThisTurn=False, attacksThisTurn=0, armor=armor, words=words)
    board = dict(source=source, target=None, active=enemy if skill == "target_tax" or variant == "inactive" else owner,
                 credits=12, opponent=12, friendlyHq=20, enemyHq=20, front=0, hand=[], seen=[], cursor=0,
                 seed=scene["seed"] & 0xffffffff, tax=profile["target_tax"] if skill != "target_tax" or active else 0,
                 cipher=profile["cipher"] if not cipher or active else 0,
                 activeAbility=active and skill in profile["innate_abilities"], actions=0)
    if skill == "move":
        board["credits"] = stats["operation_cost"] - int(variant == "short")
    elif cipher:
        size = {"empty": 0, "short_hand": 1, "seen": 5}[variant]
        board.update(hand=list(range(51, 51+size)), seen=[51] if variant == "seen" else [])
    else:
        tax = skill == "target_tax"
        if tax:
            board["opponent"] = 1 + profile["target_tax"] - int(variant == "short")
        defense = 20 if tax else stats["attack"] + {"survive": 2, "exact": 0, "overflow": -2}[variant]
        board.update(front=enemy, target=dict(id=51, name=INERT[1], side=enemy, zone=7, slot=0,
                     attack=int(tax), defense=defense, operation=1, cost=3, enteredPlayOnTurn=6,
                     hasMovedThisTurn=False, attacksThisTurn=0, armor=0, words=[]))
    return board


def _predict(scene, before):
    skill, variant, enabled = (scene[k] for k in ("skill", "variant", "enabled"))
    after = deepcopy(before)
    card, target = after["source"], after["target"]
    effects = []
    if skill == "move":
        if variant in ("short", "inactive") or variant == "new" and "Blitz" not in card["words"]:
            return after, effects
        after.update(front=card["side"], credits=0)
        card.update(zone=7, slot=0, hasMovedThisTurn=True)
        effects.append("ZActionMoveCardToNewLocation")
    elif skill == "cipher":
        effects.append("ZActionPlayCardFromHand")
        after["credits"] -= card["cost"]
        card.update(zone=card["side"] + 4, slot=1, enteredPlayOnTurn=7)
        unseen = [i for i in after["hand"] if i not in after["seen"]]
        if enabled and unseen:
            order, state = _shuffle(unseen, after["seed"], False)
            after.update(cursor=len(unseen), seed=state, seen=sorted(after["seen"]+order[:after["cipher"]]))
            effects.append("ZActionCardsSeen")
    elif skill == "target_tax":
        cost = target["operation"] + after["tax"]
        if after["opponent"] < cost:
            return after, effects
        effects.append("ZActionAttackCard")
        after["opponent"] -= cost
        target.update(attacksThisTurn=1, hasMovedThisTurn=True, defense=target["defense"] - card["attack"])
        card["defense"] -= target["attack"]
    else:
        effects.append("ZActionAttackCard")
        after["credits"] -= card["operation"]
        card.update(attacksThisTurn=1, hasMovedThisTurn=True)
        target["defense"] -= card["attack"]
        if skill == "excess" and enabled and target["defense"] < 0:
            after["enemyHq"] += target["defense"]
            target["defense"] = 0
            effects.append("ZActionDamageCard")
        if target["defense"] <= 0 or skill == "lethal" and enabled:
            after["front"] = 0
            target["zone"] = 8
            effects.extend(["ZActionLeaveBoardOrOwner", "ZActionPersistCustomFields",
                            "ZActionDestroyUnit", "ZActionPersistCustomFields"])
    return after, effects


def check(scene, profile, row):
    require(row.get("scene") == scene and scene["name"] == profile["id"] and not row.get("error"),
            "基础操作试验身份或执行异常")
    require(scene["owner"] in (1, 2) and scene["variant"] in MODES[scene["skill"]]
            and type(scene["enabled"]) is bool, "未知局面")
    expected_diagnostics = {"<card:" + scene["name"] + ">": 1} if scene["skill"] == "cipher" else {}
    require(row["unresolved"] == expected_diagnostics and not row["faults"] and not row["programsExecuted"]
            and not row["unimplementedCalls"] and not row["unsupportedOps"] and row["pending"] is False,
            "未识别的触发、程序或等待")
    s = profile["stats"]
    original = dict(effectType=profile["effect_type"], cipher=profile["cipher"], tax=profile["target_tax"],
                    abilities=profile["innate_abilities"], range=s["range"], type=s["kind"],
                    faction=s["faction"], cardSet=s["card_set"], rarity=s["rarity"])
    require(digest(row["original"]) == digest(original), "临时定义丢失属性")
    board = _board(scene, profile)
    require(digest(row["before"]) == digest(board), "角色、费用、固有能力或初始状态不匹配")
    prediction, effects = _predict(scene, board)
    require(row["acted"] is bool(effects) and row["effects"] == effects, "操作或事件顺序不符")
    if effects:
        require(type(row["after"]["actions"]) is int and row["after"]["actions"] > 0, "缺少行动记录")
        prediction["actions"] = row["after"]["actions"]
    require(digest(row["after"]) == digest(prediction), "结算后的费用、位置、目标、总部或随机状态不符")
