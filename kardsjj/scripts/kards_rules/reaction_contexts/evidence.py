"""Independent zone, name, output and randomness checks for countermeasure settlements."""
from collections import Counter

from .. import pool_choices
from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..storage import digest
from ..validation import unresolved_dependencies


SOURCE = 31
SPAWN = "SpawnCardOnBattlefield"
CONVERT = "ConvertCard"
RANDOM = {"GetRandomCard", "DiscardRandomCardFromHand"}
READBACK = {SPAWN, CONVERT, *RANDOM, "GetCardFromID", "GetAllCardsOnBoard", "DrawCardsFromDeckBySide"}


def bodies(program):
    return (program.get("steps", ()), *program.get("locals", {}).values())


def literals(program):
    calls = [s for block in bodies(program) for s in block if s.get("fn") in {SPAWN, CONVERT}]
    keys = [s["args"][2].get("name") for s in calls]
    require(all(isinstance(x, str) and x.startswith("card_") for x in keys), "生成目标不是静态已知卡名")
    return sorted(set(keys))


def dependency(name, catalog, rows, programs):
    """Reject unknown attributes, historical programs and unknown trigger subscriptions."""
    profile, ir, issues = pool_choices._profile(catalog, rows, programs, name)
    require(not issues, name + ":" + ",".join(issues))
    record, card = rows[name], catalog["definitions"][name]
    keys = ("kind", "faction", "cost", "attack", "defense", "operation_cost", "card_set", "rarity")
    require(not set(keys).intersection(catalog["unknown"].get(name, {}))
            and not record["static"]["differing_fields"]
            and all(card[k] == record["static"]["stats"][k] for k in keys), "衍生牌基础属性不匹配")
    fields = {**{k: card[k] for k in keys}, **profile, "options": len(profile["targets"]),
              "usedTriggers": [], "suppressionExceptionTriggers": [], "customName1": "None", "customName2": "None"}
    require(not fields["options"] and not fields["wait"] and not fields["select"], "衍生牌存在额外选择")
    return dict(fields=fields, program_sha256=record["program_sha256"] if ir else None,
                source_sha256=record["sha256"], data_only=ir is None)


def _native(row, name):
    return [c for c in row["nativeCalls"] if c["source"] == SOURCE and c["fn"] == name]


def _only(row, name):
    calls = _native(row, name)
    require(len(calls) == 1, name + " 缺失或次数不唯一")
    return calls[0]


def _map(cards):
    indexed = {x["id"]: x for x in cards}
    require(len(indexed) == len(cards) and all(type(i) is int and i > 0 for i in indexed), "实例编号重复或无效")
    return indexed


def readbacks(row, program):
    """Compare native returns, actual VM slots, and trace addresses with the pinned IR."""
    native = [c for c in row["nativeCalls"] if c["source"] == SOURCE and c["fn"] in READBACK]
    reads = [x for x in row["readbacks"] if x["source"] == SOURCE]
    records = [x for x in row["outputs"] if x["fn"] in READBACK]
    # The anonymous opponent also draws in this action. Its exact call is
    # recorded separately by source, never inferred from an address range.
    opponent = [x for x in row["readbacks"] if x["source"] != SOURCE]
    for item in opponent:
        require(item["source"] == 71 and item["fn"] == "DrawCardsFromDeckBySide"
                and item["index"] == 10005 and item["slot"] == "drawn", "未知的第三方输出")
        external = [x for x in records if x["index"] == item["index"] and x["fn"] == item["fn"]]
        require(len(external) == 1 and not external[0]["warning"], "匿名动作输出不唯一")
        records.remove(external[0])
    require(len(reads) == len(native) == len(records), "回读、轨迹和分派数量不同")
    for echo, call, out in zip(reads, native, records, strict=True):
        fn, slot = echo["fn"], echo["slot"]
        matches = [s for block in bodies(program) for s in block if s.get("fn") == fn
                   and s.get("bo") == s.get("i") == echo["index"] and s["op"] == "call"
                   and any(a.get("var") == slot for a in s["args"])]
        require(len(matches) == 1 and echo["index"] in row["steps"] and slot
                and out["index"] == echo["index"] and out["fn"] == call["fn"] == fn
                and out["expectedSlots"] == [slot] and not out["warning"] and out["write"]
                and echo["value"] is not None and digest(echo["value"]) == digest(call["result"]),
                "原始返回与实际蓝图输出槽不匹配")
        method, = matches
        if fn == SPAWN:
            require(method["args"][10].get("var") == slot, "生成编号槽不匹配")
        else:
            require([p["slot"] for p in method["outs"]] == [slot], "输出签名不匹配")
    return reads


def creation(row, program, refs, helpers):
    require(not unresolved_dependencies(row, refs) and not row["missingDependencies"], "存在未确认依赖")
    names = [c["name"] for c in row["created"]]
    require(names == sorted(refs) == row["dependencies"], "依赖清单与实际创建实例不同")
    calls = [x for x in row["nativeCalls"] if x["fn"] in (SPAWN, CONVERT)]
    require(len(calls) == len(names) <= 1, "生成次数或目标不唯一")
    if not names:
        require(not row["requestedSpawns"] and not row["staticDependencies"] and not row["evidence"],
                "存在未结算生成请求或额外干预")
        return {}
    created, = row["created"]
    name, uid = created["name"], created["id"]
    call, = calls
    args = call["inputs"]
    expected = refs[name]
    after = _map(row["finalContext"])
    require(call["source"] == SOURCE and args[2] == name and uid not in _map(row["initialContext"])
            and uid in after and after[uid]["name"] == name and after[uid]["owner"] == created["owner"]
            and digest(created["fields"]) == digest(expected["fields"])
            and row["staticDependencies"] == ([name] if expected["data_only"] else []),
            "依赖身份、来源或静态定义回读不一致")
    if call["fn"] == SPAWN:
        abi = helpers["spawn"]
        desc = abi["wrappers"][SPAWN]
        require(desc["added_bool_slot"] == 11 and desc["output_slot"] == 10
                and abi["methods"] == {"false": 3, "true": 6} and row["requestedSpawns"] == [name]
                and len(args) == 12 and args[0] == 1 and type(args[1]) is bool and args[3] == SOURCE
                and type(args[11]) is bool and call["result"] == uid and created["owner"] == 1
                and created["location"] == (7 if args[1] else 5), "生成声明、入场区域或编号错误")
        method = abi["methods"][str(args[11]).lower()]
        require(row["evidence"] == [dict(fn=SPAWN, flag=args[11], spawner=SOURCE, spawned=uid,
                                         method=method, trace=[])], "入场回调缺失或有附加执行")
        for entry in _native(row, "GetCardFromID"):
            require(entry["inputs"] == [uid, None] and entry["result"] == uid, "按生成编号取卡失败")
    else:
        require(not row["requestedSpawns"] and not row["evidence"] and args == [[71], SOURCE, name, 0, False, None]
                and call["result"] == [uid] and len(call["targets"]) == 1 and created["owner"] == 2,
                "转换源、模板或实际输出不明")
        old, = call["targets"]
        location = 4 if old["location"] == 8 else old["location"]
        zone = "hands" if location == 4 else "decks"
        require(old["id"] == 71 and old["owner"] == 2 and old["location"] in (8, 2)
                and after[71]["location"] == 8 and 71 in row["after"]["discards"][1]
                and created["location"] == after[uid]["location"] == location
                and uid in row["after"][zone][1], "转换区域未闭合")
        method = None
    return dict(instance=uid, name=name, fn=call["fn"], method=method, location=created["location"],
                final_location=after[uid]["location"], profile_sha256=digest(expected))


def _board_filter(program, observed, subject):
    """Use only proven side/unit/defense predicates for the anonymous non-covert board."""
    groups = [b for b in bodies(program) if any(x.get("fn") == "GetRandomCard" for x in b)]
    require(len(groups) == 1, "候选循环作用域不唯一")
    block, = groups
    add, = [s["src"]["args"] for s in block if s.get("src", {}).get("call") == "Array_Add"]
    pick, = [s["args"] for s in block if s.get("fn") == "GetRandomCard"]
    require(add[0] == pick[0] and pick[1] == {"bool": False}, "抽取数组或优先标记不匹配")
    loop = add[1]
    pair = [dict(var="side", scope="instance", ctx=loop), dict(var="side", scope="instance")]
    math = [s["src"] for s in block if s.get("src", {}).get("math")]
    unit = any(s.get("fn") == "IsUnit" and s.get("recv") == loop for s in block)
    if unit and {"math": "EqualEqual_ByteByte", "args": pair} in math:
        return "friendly_units", [c["id"] for c in observed if c["owner"] == 1 and not c["isHq"]]
    compare = [s for s in block if s.get("fn") == "EnumCompareSide" and s["args"][:2] == pair]
    if unit and len(compare) == 1 and {"math": "NotEqual_ByteByte",
                                      "args": [compare[0]["args"][2], {"int": 1}]} in math:
        return "enemy_units", [c["id"] for c in observed if c["owner"] == 2 and not c["isHq"]]
    other, = [s["args"][0] for s in block if s.get("fn") == "GetOppositeSide"]
    defense, = [s["args"][0] for s in block if s.get("fn") == "getTotalDefense" and s.get("recv") == loop]
    different = [dict(var="cardID", scope="instance", ctx=x)
                 for x in (loop, dict(var="cardDealingDamage", scope="local"))]
    require({"math": "NotEqual_IntInt", "args": different} in math
            and {"math": "EqualEqual_ByteByte", "args": [pair[0], other]} in math
            and {"math": "Greater_IntInt", "args": [defense, {"int": 0}]} in math, "候选池条件不能独立复算")
    return "other_living_enemies", [c["id"] for c in observed if c["owner"] == 2
                                     and c["id"] != subject and c["defense"] > 0]


def randomness(row, program):
    calls = [x for x in row["nativeCalls"] if x["fn"] in RANDOM]
    before = row["seedAtAction"], row["cursorAtAction"]
    after = row["seedAfterAction"], row["cursorAfterAction"]
    require(len(calls) == len(row["rolls"]) <= 1, "存在未拆分的多次随机操作")
    if not calls:
        require(before == after, "存在未记录的随机消耗")
        return {}
    call, = calls
    roll, = row["rolls"]
    cards = roll["all"]
    original = _map(row["initialContext"])
    final = _map(row["finalContext"])
    require(list(_map(cards)) == list(original) and all(
        c["owner"] == original[c["id"]]["owner"] and c["isHq"] == (c["id"] in (1, 41)) and not c["covert"]
        for c in cards) and call["source"] == SOURCE and not roll["skipCustomAlways"], "随机输入局面无效")
    chosen = roll["picked"]
    if call["fn"] == "DiscardRandomCardFromHand":
        role = "opposing_hand"
        expected = [c["id"] for c in cards if c["owner"] == 2 and c["location"] == 4]
        require(call["inputs"] == [2, SOURCE, None] and expected
                and sorted(expected) == sorted([*row["control"]["after"]["hands"][1], 71])
                and chosen in row["after"]["discards"][1] and final[chosen]["location"] == 8,
                "随机弃牌候选手牌或弃牌结果不符")
    else:
        board = [c for c in cards if c["location"] in (5, 6, 7)]
        population = _only(row, "GetAllCardsOnBoard")
        require(population["inputs"] == [False, None] and population["result"] == [c["id"] for c in board],
                "随机前的全场快照不同")
        role, expected = _board_filter(program, board, row["windows"][0]["subject"])
        require(call["inputs"] == [expected, False, None], "候选数组或跳过优先权标记不同")
        targets = [x for x in row["nativeCalls"] if x["source"] == SOURCE
                   and x["fn"] in ("DamageCard", "ChangeAttack", "ChangeDefense", "DestroyCard")]
        require(targets and all(x["inputs"][0] == chosen for x in targets), "选中实例与实际受影响实例不同")
        idle = _map(row["control"]["finalContext"])[chosen]
        target = final[chosen]
        for action in targets:
            name, args = action["fn"], action["inputs"]
            if name == "DamageCard":
                old = _map(cards)[chosen]["defense"]
                require(args[2] == SOURCE and args[1] > 0 and target["defense"] == old - args[1]
                        and target["defense"] < idle["defense"], "随机伤害未落在选中实例")
            elif name == "DestroyCard":
                require(args[1] == SOURCE and target["location"] == 8 and idle["location"] in (5, 6, 7),
                        "选中单位没有进入弃牌堆")
            else:
                field = "attack" if name == "ChangeAttack" else "defense"
                require(args[1] == SOURCE and args[3] == 1 and args[2] != 0
                        and target[field] - idle[field] == args[2], "选中单位属性变化不符")
    require(len(expected) >= 2 and roll["inputs"] == roll["selected"] == expected, "候选项、顺序或优先池不同")
    audited = draw(before[0], expected)
    require(before == (roll["seedBefore"], roll["cursorBefore"])
            and after == (roll["seedAfter"], roll["cursorAfter"])
            == (audited["end"], before[1] + len(audited["ranges"]))
            and roll["index"] == audited["index"] and call["result"] == chosen == audited["selected"],
            "随机流位置、候选编号或消耗量不同")
    return dict(fn=call["fn"], role=role, pool=expected, **audited)
