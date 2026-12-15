"""Independent parser for an ordered foreach with one conditional append.

Intentionally conservative. Random sampling, tags, caller-provided variables,
nonlinear branches and any unrecognised expression cannot verify a choice.
"""
from .. import inventory, pool as static, static_evidence
from ..storage import digest
from . import ACTIVE, _out


KIND = {"IsOrder": "order", "IsGotcha": "countermeasure", "IsTank": "tank",
        "IsInfantry": "infantry", "IsArtillery": "artillery", "IsBomber": "bomber",
        "IsFighter": "fighter", "IsAirUnit": ["bomber", "fighter"]}
COMP = {"Less_IntInt": ("max", -1), "LessEqual_IntInt": ("max", 0),
        "Greater_IntInt": ("min", 1), "GreaterEqual_IntInt": ("min", 0)}
ARRAY = {"obj": "/Script/Engine.Default__KismetArrayLibrary"}


def _require(value):
    if not value:
        raise ValueError("unrecognised_filter")


def _local(name):
    return {"scope": "local", "var": name}


def _value(expression):
    _require(set(expression) == {"int"} and type(expression["int"]) is int)
    return expression["int"]


def _predicate(steps, item, condition):
    """Propagate only complete expressions; the guard's inputs select the filter."""
    predicates, numeric = {}, {}
    for s in steps:
        if s["op"] == "call":
            slot = _out(s, 0)
            _require(s.get("recv") == _local(item) and slot)
            fn = s["fn"]
            if fn == "getTotalKreditCost":
                numeric[slot] = "cost"
            elif fn == "IsUnit":
                predicates[slot] = {"is_unit": True}
            else:
                predicates[slot] = {"kind": KIND[fn]}
            continue
        _require(s["op"] == "set" and s["dst_scope"] == "local")
        src = s["src"]
        left, right = src["args"]
        fn = src["math"]
        if fn in ("BooleanAND", "BooleanOR"):
            _require(left == _local(left["var"]) and right == _local(right["var"]))
            a, b = predicates[left["var"]], predicates[right["var"]]
            if fn == "BooleanAND":
                _require(not a.keys() & b.keys())
                rule = a | b
            else:
                _require(len(a) == 1 and a.keys() == b.keys())
                field = next(iter(a))
                _require(type(a[field]) is type(b[field]) is str)
                rule = {field: [a[field], b[field]]}
        elif fn == "EqualEqual_ByteByte":
            field = left["var"]
            _require(left == {"scope": "instance", "var": field, "ctx": _local(item)})
            values = {"faction": inventory.FACTIONS, "rarity": static_evidence.RARITIES}[field]
            rule = {field: values[_value(right)]}
        else:
            bound, change = COMP[fn]
            _require(left == _local(left["var"]))
            rule = {numeric[left["var"]]: {bound: _value(right) + change}}
        predicates[s["dst"]] = rule
    _require(condition == _local(condition["var"]))
    return predicates[condition["var"]]


def _foreach(steps, read):
    """Recognise the whole loop, including both Array_Gets, increment and returns."""
    indexes = [s["i"] for s in steps]
    _require(len(indexes) == len(set(indexes)))
    i = indexes.index(read["index"])
    _require(i in (2, 3) and steps[0]["op"] == "pushFlow" and steps[i-1].get("fn") == "IsCardReserved")
    _require(steps[i]["fn"] == ACTIVE and _out(steps[i], 2) == read["slot"])
    pool_ref = steps[i]["args"][2]
    counter, position, length, cond, exit_, move, push, get = steps[i+1:i+9]
    _require(all(s["op"] == "set" and s["dst_scope"] == "local" for s in (counter, position, length, cond, move)))
    _require(counter["src"] == position["src"] == {"int": 0})
    _require(length["src"] == {"call": "Array_Length", "args": [pool_ref], "ctx": ARRAY})
    loop, index = _local(counter["dst"]), _local(position["dst"])
    _require(cond["src"] == {"math": "Less_IntInt", "args": [loop, _local(length["dst"])]})
    _require(exit_["op"] == "jumpIfNot" and exit_["cond"] == _local(cond["dst"]))
    _require(move["dst"] == position["dst"] and move["src"] == loop and push["op"] == "pushFlow")
    guard, = [j for j, s in enumerate(steps) if s["op"] == "popFlowIfNot"]
    _require(guard > i+9)
    again, append, pop = steps[guard+1:guard+4]
    final, = [j for j, s in enumerate(steps) if s.get("dst") == "cards"]
    cards, mark, keep, done, inc, advance, back, end = steps[final:final+8]
    for s in (get, again):
        _require(s["op"] == "call" and s["fn"] == "Array_Get" and s.get("recv") == ARRAY
                 and s["args"][:2] == [pool_ref, index] and _out(s, 2))
    _require(push["to"] == inc["i"] and pop["op"] == "popFlow" and exit_["to"] == steps[guard+4]["i"])
    _require(all(s["op"] == "set" and s["dst_scope"] == "local" for s in (append, cards, mark, keep, inc, advance)))
    dest = cards["src"]
    _require(cards["dst"] == "cards" and dest.get("scope") in ("instance", "local") and dest.get("var"))
    if i == 3:
        _require(steps[1].get("fn") == "Array_Clear" and steps[1]["args"] == [dest])
    _require(append["src"] == {"call": "Array_Add", "args": [dest, _local(_out(again, 2))], "ctx": ARRAY})
    # An explicit named append after the loop can include a spawn-only ID.
    # Preserve both the distinction from the filtered set and the program order.
    fixed = []
    _require(final >= guard+4 and (final-guard-4) % 2 == 0)
    for p in range(guard+4, final, 2):
        get_card, add = steps[p:p+2]
        _require(all(s["op"] == "set" and s["dst_scope"] == "local" for s in (get_card, add)))
        literal, = get_card["src"]["args"]
        _require(get_card["src"]["math"] == "GetStaticCard" and set(literal) == {"name"})
        _require(add["src"] == {"call": "Array_Add", "args": [dest, _local(get_card["dst"])], "ctx": ARRAY})
        fixed.append(literal["name"])
    _require(mark["dst"] == "markAsSeen" and keep["dst"] == "keepOrder")
    _require(type(mark["src"]["bool"]) is bool and type(keep["src"]["bool"]) is bool)
    _require(done["op"] == "jump" and done["to"] == end["i"] == steps[0]["to"])
    _require(inc["src"] == {"math": "Add_IntInt", "args": [loop, {"int": 1}]})
    _require(advance["dst"] == counter["dst"] and advance["src"] == _local(inc["dst"]))
    _require(back["op"] == "jump" and back["to"] == length["i"])
    _require(all(s["op"] == "return" for s in steps[final+7:]))
    names = [read["slot"], _out(steps[i-1], 1), _out(get, 2), dest["var"],
             *(s["dst"] for s in (counter, position, length, cond, append, inc, cards, mark, keep)),
             *(s.get("dst") or _out(s, 0) for s in steps[i+9:guard])]
    _require(all(names) and len(names) == len(set(names)))
    filters = _predicate(steps[i+9:guard], _out(get, 2), steps[guard]["cond"])
    return filters, mark["src"]["bool"], keep["src"]["bool"], fixed


def compare(pool, steps, read, choice):
    try:
        filters, mark, keep, fixed = _foreach(steps, read)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return dict(matched=False, reason="unsupported_predicate")
    if not read["special"]:
        filters["ordinary"] = True
    categories = ["active"] + ["reserved"] * read["reserve"] + ["spawnable"] * read["special"]
    expected = static.query(pool, filters, categories=categories)
    if not expected["ok"]:
        return dict(matched=False, reason="unknown_fields", predicate=filters,
                    unknown=expected["by_field"], issues=expected["issues"])
    if any(not isinstance(name, str) or name not in pool["definitions"] for name in fixed):
        return dict(matched=False, reason="missing_static_append", predicate=filters)
    ids = sorted(expected["ids"]) + fixed
    matched = bool(ids and choice["ids"] == ids and choice["mark"] is mark and choice["keep"] is keep)
    return dict(matched=matched, reason="ordered_match" if matched else "empty_or_different_output",
                predicate=filters, fixed=fixed, count=len(ids), ordered_sha256=digest(ids))
