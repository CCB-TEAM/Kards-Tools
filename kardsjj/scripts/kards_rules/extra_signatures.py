"""Build-specific signature evidence. No card implementations or return defaults.

Identify families by typed pins, diagnostic markers and shared data flow. The
output analysis is identical for every family. Anonymous names and execution
remain unverified even when the normal-return write is statically determined.
"""
import json

from . import alignment, helper_evidence as he, inventory, more_helpers
from .bytecode import decode, require, strings, walk


# Marker text identifies a diagnostic or a technical key in the shared
# implementation. Never inspect a card's localized rules text for semantics.
MARKERS = {
    "CustomAbilityAdd": ("string_like num num bool bool bool out:bool", "customAbilityAdd must"),
    "CustomAbilityRemove": ("string_like num num bool out:bool", "Remove custom ability"),
    "GotchaTriggered": ("object num bool bool out:bool", "cancelOrderRemove"),
    "MakeVeteran": ("object out:num", "veteran"),
    "AddNumberToText": ("num string_like byte out:num", "{1}"),
    "RemoveCardFromBoard": ("num num out:bool", "Remove Card from Board"),
    "SetCountdown": ("num num out:bool", "countdown_timer"),
    "PlayCardDirectlyFromHand": ("object bool num out:num num", "PlayCardDirectly"),
    "RemoveBlitz": ("num out:bool num bool", "blitz"),
    "GiveImmune": ("num num out:bool", "GiveImmune"),
    "RemoveImmune": ("num num out:bool bool", "RemoveImmune"),
    "RemovePin": ("object out:num", "pinned"),
    "SuppressMultipleUnits": ("list num out:bool", "cantBeSuppressed"),
}


def _output(fn):
    """Prove a typed literal only if every structural return has a write."""
    require(len(fn.outputs) == 1, "输出数量不同")
    out, = fn.outputs
    target = ("var", out)
    writes, literals, indirect = [], [], []
    for pc, node in fn.steps.items():
        occurrences = sum(part == target for part in walk(node))
        if not occurrences:
            continue
        if occurrences != 1 or node[:2] != ("set", target):
            indirect.append(pc)
            continue
        writes.append(pc)
        if node[2][0] == "const" and type(node[2][1]) in (int, bool):
            value = node[2][1]
            require((type(value) is bool and fn.types[out] == "bool")
                    or (type(value) is int and fn.types[out] == "num"), "常量与输出类型不一致")
            literals.append(value)
    may_skip = he._can_return_without_write(fn, writes)
    fixed = bool(writes and not indirect and len(literals) == len(writes)
                 and len(set(literals)) == 1 and not may_skip)
    return dict(routine=fn.index, signature=he._signature(fn).split(), output_slot=he._pins(fn).index(out),
                output_type=fn.types[out], output_property=out[0], write_pcs=writes, other_access_pcs=indirect,
                literal_writes=list(dict.fromkeys(literals)), structural_unassigned_return=may_skip,
                output_mode="fixed_literal" if fixed else "unknown",
                fixed_value=literals[0] if fixed else None, return_value_verified=False)


def _forwarding(code, found):
    """The single and multi-card deck operations share all but their mode bit."""
    move = he._function(code, "num num num out:num",
                        lambda f: f.steps.get(43, ())[:2] == ("call", 0x45))
    several = he._function(code, "list num num out:num",
                           lambda f: f.steps.get(253, ())[:2] == ("call", 0x45))
    one = move.steps[43]
    many = several.steps[253]
    element = he._instruction(several, 194, "on")[2]
    require(one[:3] == many[:3] and one[3][:3] == [("var", key) for key in move.inputs]
            and len(one[3]) == len(many[3]) == 4 and one[3][1:3] == many[3][1:3]
            and element[3][0] == ("var", several.inputs[0]) and many[3][0] == element[3][-1]
            and he._literal(one[3][-1], False) and he._literal(many[3][-1], True),
            "单张和多张回牌库的参数转发不一致")
    found.update(MoveCardToTopOfOwnersDeck=move, MoveMultipleCardsToTopOfOwnersDeck=several)

    give = he._function(code, "byte num num out:bool")
    forward = he._instruction(give, 0, "call")
    cost = he._function(code, "num out:bool", lambda f: any("pay movement" in s for s in strings(f)))
    payment = he._instruction(cost, 285, "call")
    require(forward[3] == [("var", key) for key in give.inputs] and forward[:3] == payment[:3]
            and len(payment[3]) == 3 and payment[3][0][2] == ("member", give.inputs[0][0]),
            "支付与增加资源的底层引用不一致")
    found["GiveKreditsBySide"] = give

    suppress = he._function(code, "num num out:bool", lambda f: f.steps.get(0, ("",))[0] == "set_array")
    array, multi = suppress.steps[0], he._instruction(suppress, 20, "call")
    require(array[2] == [("var", suppress.inputs[0])] and len(multi[3]) == 3
            and multi[3][:2] == [array[1], ("var", suppress.inputs[1])]
            and multi[3][2][0] == "var" and suppress.types.get(multi[3][2][1]) == "bool"
            and suppress.inputs[1] == found["SuppressMultipleUnits"].inputs[1]
            and multi[3][2][1] not in suppress.outputs, "抑制包装函数未能区分内部与外部输出")
    found["SuppressUnit"] = suppress

    many_damage = he._function(code, "list num num out:list", lambda f: len(f.steps) == 7)
    many_destroy = he._function(code, "list num out:num")
    for fn in (many_damage, many_destroy):
        length = he._instruction(fn, 0, "set")
        test = he._instruction(fn, 59, "set")
        branch = he._instruction(fn, 93, "unless")
        require(length[2][2][3] == [("var", fn.inputs[0])]
                and test[2][3][0] == length[1] and he._literal(test[2][3][1], 0)
                and branch[2] == test[1] and he._instruction(fn, branch[1], "return"),
                "多目标空数组分支无法确认")
    require(he._instruction(many_damage, 107, "call")[3][:3]
            == [("var", many_damage.inputs[i]) for i in (0, 2, 1)]
            and he._instruction(many_destroy, 107, "call")[3]
            == [("var", many_destroy.inputs[i]) for i in (1, 0)], "多目标参数顺序变化")
    found.update(DamageMultipleCards=many_damage, DestroyMultipleCards=many_destroy)


def _keyword_writers(code, found):
    """Distinguish shared keyword updates by key, delta and argument origin."""
    sig = "num num out:num"
    lookup = change = None
    # Two routines have the same GiveShock diagnostic. The common mutation,
    # not the diagnostic, identifies the ability being modified.
    for name, key, pc, lookup_pc, delta in (
            ("GiveShock", "shock", 943, 0, 1), ("GiveBond", "ability.bond", 1073, 0, 1),
            ("GiveSalvage", "salvage", 661, 5, 1), ("RemoveSalvage", "salvage", 662, 5, -1)):
        fn = he._function(code, sig if delta > 0 else sig + " bool", lambda f: key in strings(f))
        read = he._instruction(fn, lookup_pc, "call")
        write = he._instruction(fn, pc, "call")
        lookup, change = lookup or read, change or write
        bind = he._instruction(fn, lookup_pc + 32, "set")
        args = write[3]
        source = (("var", fn.inputs[1]) if delta > 0 else he._instruction(fn, 603, "on")[2][3][-1])
        require(read == lookup and read[3][0] == ("var", fn.inputs[0]) and bind[2] == read[3][1]
                and write[:3] == change[:3] and len(args) == 7 and args[0] == bind[1]
                and he._literal(args[1], delta) and args[2] == source
                and he._literal(args[3], 6) and he._literal(args[4], 8) and he._literal(args[5], key),
                f"{name} 共用关键字调用或来源不一致")
        found[name] = fn

    remove = he._function(code, sig, lambda f: "bond_removed" in strings(f)
                          and "ability.bond" not in strings(f))
    set_flag = he._instruction(remove, 0, "call")[3]
    unset_flag = he._instruction(found["GiveBond"], 823, "call")[3]
    require(he._instruction(remove, 127, "call") == lookup and len(set_flag) == 7
            and set_flag[0] == unset_flag[0] == ("const", "bond_removed")
            and set_flag[1:3] == [("var", key) for key in remove.inputs]
            and all(he._literal(arg, False) for arg in set_flag[3:6])
            and unset_flag[1] == ("on", change[3][0], ("member", remove.inputs[0][0]))
            and unset_flag[2] == set_flag[2] and he._literal(unset_flag[3], True),
            "协力的移除标记与恢复路径不同")
    found["RemoveBond"] = remove

    mobilize = he._function(code, sig, lambda f: any("GiveMobilize must" in s for s in strings(f)))
    guard = he._instruction(mobilize, 140, "unless")
    give = he._instruction(mobilize, 285, "set")
    require(he._instruction(mobilize, 0, "call") == lookup and guard[1:] == (285, give[1])
            and give[1][1] == change[3][0] and he._literal(give[2], True)
            and he._instruction(mobilize, 423, "on")[2][3] == [("var", key) for key in mobilize.inputs],
            "动员的现有能力判断或来源传递不同")
    found["GiveMobilize"] = mobilize


def _fixed_shapes(code, found):
    fight = he._function(code, "object object num out:num")
    damage = he._function(code, "object num num bool bool bool out:bool")
    apply = he._instruction(damage, 251, "call")
    for pc, swap in ((1025, False), (1069, True)):
        call = he._instruction(fight, pc, "call")
        pair = fight.inputs[:2] if swap else fight.inputs[:2][::-1]
        require(call[:3] == apply[:3] and call[3][:2] == [("var", key) for key in pair]
                and len(call[3]) == 6 and he._literal(call[3][5], True), "互斗的双向伤害不匹配")
    found["MakeCardsFight"] = fight
    shuffle = he._function(code, "byte bool num out:bool")
    require(he._instruction(shuffle, 137, "unless")[1:] == (152, he._instruction(shuffle, 86, "set")[1])
            and he._instruction(shuffle, 151, "pop") and he._instruction(shuffle, 279, "push")[1] == 299
            and he._instruction(shuffle, 284, "unless")[1:] == (729, ("var", shuffle.inputs[1]))
            and he._instruction(shuffle, 762, "on")[2][3][0] == ("var", shuffle.inputs[0]),
            "洗牌时空牌库、观察者或通知分支不符")
    found["ShuffleDeckBySide"] = shuffle

    discard = "num num bool bool out:bool"
    deck = he._function(code, discard, lambda f: f.steps.get(139, ("",))[0] == "set")
    hand = he._function(code, discard, lambda f: f.steps.get(757, ("",))[0] == "unless")
    check_a, check_b = deck.steps[139][2], he._instruction(deck, 192, "set")[2]
    require(check_a[:3] == check_b[:3] and check_a[3][0] == check_b[3][0]
            and he._literal(check_a[3][1], 2) and he._literal(check_b[3][1], 1)
            and he._instruction(hand, 245, "unless")[1:] == (1188, ("var", hand.inputs[3]))
            and hand.steps[757][1:] == (1458, ("var", hand.inputs[2]))
            and hand.inputs[2] == shuffle.inputs[1]
            and he._instruction(hand, 1458, "on")[2][3][:2] == [("var", key) for key in hand.inputs[:2]],
            "弃牌来源或通知开关不明确")
    found.update(DiscardCardFromHand=hand, DiscardCardFromDeck=deck)

    forecast = he._function(code, "object out:num", lambda f: f.steps.get(0, ("",))[0] == "set_array")
    draw = he._function(code, "num bool bool out:num")
    choices = forecast.steps[0]
    announce = he._instruction(forecast, 50, "on")
    reference = he._instruction(draw, 1361, "on")
    require(len(choices[2]) == 3 and all(x[0] == "name" for x in choices[2])
            and announce[1] == reference[1] and announce[2][:3] == reference[2][:3]
            and announce[2][3][2] == choices[1], "预报列表或选择接口不符")
    found["Forecast"] = forecast


def _json(code, found):
    writer = more_helpers._writer(code, "string_like", 2)
    found["JSON_SetString"] = code[writer["routine"]]
    clear = he._function(code, "object string_like out:bool")
    exists = he._instruction(clear, 11, "set")
    store = he._instruction(clear, 71, "set")
    remove = he._instruction(clear, 104, "set")
    args = [("on", ("var", clear.inputs[0]), ("member", writer["card_member"])),
            ("var", clear.inputs[1])]
    require(exists[2][3] == remove[2][3] == args and exists[2][2] != remove[2][2]
            and store[2] == exists[1] and he._instruction(clear, 90, "unless")[1:] == (221, store[1])
            and he._instruction(clear, 172, "set")[1:] == (args[0], remove[1])
            and he._instruction(clear, 221, "set")[1:] == (("var", clear.outputs[0]), store[1]),
            "JSON 清除前检查与输出数据流不同")
    found["JSON_Clear"] = clear


def _helpers(code):
    require(code and all(not f.issue for f in code.values()), "共享函数未完全解码")
    found = {name: he._function(code, signature, lambda f: any(marker in s for s in strings(f)))
             for name, (signature, marker) in MARKERS.items()}
    _forwarding(code, found)
    _fixed_shapes(code, found)
    _keyword_writers(code, found)
    _json(code, found)
    require(len({fn.index for fn in found.values()}) == len(found), "不同标签对应同一候选段")
    results = {key: _output(fn) for key, fn in found.items()}
    results["JSON_Clear"].update(output_mode="computed", computation="key_exists_before_clear",
                                  check_pc=11, remove_pc=104)
    results["DiscardCardFromHand"].update(notification_flag_slot=2, bypass_check_flag_slot=3)
    return results


def inspect_extra_signatures(manifest=inventory.STEAM, home=alignment.HOME, *, check_callers=False):
    """Unknown outputs require a separate per-caller proof of non-use."""
    body, source = he.reviewed_export(manifest)
    helpers = _helpers(decode(body))
    result = dict(source=dict(steam_build=source["steam_build"], sha256=source["sha256"]), helpers=helpers,
                  status="inferred", live_verified=False)
    if check_callers:
        result.update(reference_sha256=more_helpers.IR_DIGEST,
                      call_sites=more_helpers._callers(manifest, home, helpers))
        for counts in result["call_sites"].values():
            for field in ("reference_sites", "matched_sites", "typed_outputs", "output_mismatch",
                          "same_pc", "single_use_in_caller", "full_record_sites"):
                counts.setdefault(field, 0)
    return result


if __name__ == "__main__":
    print(json.dumps(inspect_extra_signatures(check_callers=True), ensure_ascii=False, indent=2))
