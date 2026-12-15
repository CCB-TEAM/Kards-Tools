"""Select current same-build witnesses by declaration and event shape, never by card title."""

from .. import exile_fields, flow
from ..bytecode import require
from ..damage_contexts import fixtures as shared
from ..experimental.events import _stimulus
from ..turn_contexts.bindings import stage_tags


PLAYED = "OnOtherCardPlayedFromHand"
ENTER = "OnOtherCardEnterPlay"
BEFORE = "OnBeforeOtherCardPlayedFromHand"
EVENTS = (BEFORE, PLAYED, ENTER)
KINDS = {"infantry", "tank", "fighter", "bomber", "artillery"}


def entries(row):
    return set(EVENTS).intersection(row.get("entries", {}))


def _eligible(row):
    p = row.get("static") or {}
    return (row.get("compiled") and row.get("category") in ("active", "reserved") and row.get("kind") in KINDS
            and 0 < row.get("cost", 0) <= 9 and p and not p["custom_name_indices"]
            and not p["differing_fields"] and not p["select_target"] and not p["cipher"]
            and not p["choice_targets"] and not p["suppression_trigger_count"]
            and not p["innate_abilities"] and not p["has_deployment"] and not p["wait_for_hand_target"]
            and not set((*EVENTS, "OnEnterPlay", "OnPlayedFromHand", "OnCardLocationMoved",
                         "CanPlayFromHand")).intersection((*row["entries"], *row.get("local_events", {}))))


def _features(p):
    stats = p["stats"]
    kind, op = stats["kind"], stats["operation_cost"]
    if p.get("exile_faction"):
        yield "exile_" + kind
        return
    yield kind
    yield "op_" + str(op)
    if kind == "tank" and "Blitz" in p["keywords"]:
        yield "fast_tank"
    if kind in ("infantry", "tank", "artillery"):
        if stats["attack"] > 3 and "Blitz" not in p["keywords"]:
            yield "high_attack"
        if stats["faction"] == "Britain":
            yield "british_ground"
    for word in p["keywords"]:
        if word in ("Shock", "Guard", "Alpine", "Blitz"):
            yield word


def _witnesses(rows):
    buckets = {}
    for n, r in rows.items():
        if not _eligible(r):
            continue
        p = r["static"]
        priority = (r["category"] != "active", p["trigger_count"], len(r.get("local_events", ())), len(p["keywords"]), r["cost"], n)
        for feature in _features(p):
            buckets.setdefault(feature, []).append(priority)
    return {k: [p[-1] for p in sorted(v)[:3]] for k,v in sorted(buckets.items())}


def prepare(names, rows, db, helpers, manifest, home, catalog):
    hosts = exile_fields.audit(list(rows.values()), catalog)
    candidates = _witnesses(rows)
    requested = set(names) | {k for c in candidates.values() for k in c}
    data = shared.prepare(sorted(requested), rows, db, helpers, manifest, home)
    actors = {}
    for feature, keys in candidates.items():
        for key in keys:
            if (key in data["programs"] and key not in data["opaque"] and not data["dormant"][key]
                    and key not in hosts["conflicts"] and _eligible(rows[key])
                    and feature in _features(data["profiles"][key])):
                actors[feature] = key
                break
    data.update(actors=actors, exile=hosts, tag_sites={}, categories={k:r["category"] for k,r in rows.items() if k in data["profiles"]})
    data["definitions"]["fixture_british_order"] = dict(data["definitions"]["fixture_order"],
        id="fixture_british_order", stats=dict(data["definitions"]["fixture_order"]["stats"], faction="Britain"))
    for key, definition in data["definitions"].items():
        if key in data["profiles"] and hosts["status"] in ("matched", "partial") and key not in hosts["conflicts"]:
            require(data["profiles"][key].get("exile_faction") == hosts["hosts"].get(key),
                    "exile_source_changed")
            definition.update(exile_bound=True, exile_nation=hosts["hosts"].get(key))
        elif key.startswith("fixture_"):
            # Read-only action for anonymous stimuli only, never a replacement for a real card.
            marker = _stimulus()
            marker["definition"] = dict(type=definition["stats"]["kind"])
            data["staged"][key] = marker
    for key in names:
        if key not in data["programs"]:
            continue
        data["staged"][key], data["tag_sites"][key] = stage_tags(data["staged"][key])
    return data


def _scope(pg, event):
    return list(flow.reachable(pg["steps"], pg["entrypoints"][event]))


def _plans(name, event, data):
    pg, p = data["staged"][name], data["profiles"][name]
    require(event in data["tags"][name], "missing_trigger_registration")
    require(p["stats"]["kind"] != "countermeasure", "counter_requires_activation")
    steps = _scope(pg, event)
    direct = {s.get("fn") for s in steps}
    linked = [s for k,v in pg.get("locals", {}).items() if k in direct for s in v]
    calls = direct | {s.get("fn") for s in linked}
    literals = {arg["name"] for s in steps if s.get("src", {}).get("math")=="EqualEqual_NameName"
                for arg in s["src"]["args"] if arg.get("name", "").startswith("card_")}
    tags = {s["args"][0]["array"][0]["name"] for s in steps + linked
            if s.get("fn")=="getHasGameplayTag" and s.get("outs") and s["args"][0].get("array")}
    actors = data["actors"]
    zone = ("hand" if "IsLocatedInHand" in calls and "IsLocatedOnBoard" not in calls
            else "discard" if p["stats"]["kind"] in ("order", "countermeasure") else "support")

    def one(witness="infantry", actor=1, *, target=0, actor_id=32, slots=9, prior=0, left=0, right=0,
            tag=None, ally=None, opponent=None, place=zone, budget=None, captured=False, alternate=None):
        key = actors.get(witness, witness)
        require(key != name and key in data["definitions"], "actor_unbound")
        return dict(name=name, event=event, enabled=True, mode="payment", witness=key, zone=place,
                    actor=actor, actor_id=actor_id, slots=slots, budget=slots if budget is None else budget,
                    target=target, tag=tag, left=left, right=right, prior=prior, ally=ally, opponent=opponent,
                    captured=captured, mark_edges="WasLeftMostCardWhenPlayedFromHand" in calls, alternate=alternate)

    if "IsExile" in calls:
        require(data["exile"]["status"] in ("matched", "partial"), "unconfirmed_exile_field")
        for kind in ("infantry", "tank", "bomber"):
            if "exile_"+kind not in actors:
                continue
            for who in (1, 2):
                yield one("exile_"+kind, who)
            yield one(kind)
    elif "WasLeftMostCardWhenPlayedFromHand" in calls:
        for left, right in ((0,0), (1,0), (0,1), (1,1)):
            yield one(left=left, right=right)
        yield one(actor=2)
    elif "IsAirUnit" in calls:
        alternate = next((e for e in EVENTS if e != event and e in data["tags"][name]
                          and "PinUnit" in calls and any(s.get("fn") == "PinUnit" for s in _scope(pg, e))), None)
        for pos in ("front", "support"):
            for who in (1,2):
                yield one("fighter", who, place=pos)
                if alternate and pos == "front":
                    yield one("fighter", who, place=pos, alternate=alternate)
        yield one("infantry", 2, place="front")
    elif "IsTank" in calls and "getHasBlitz" in calls:
        for who in (1,2):
            yield one("fast_tank", who)
        yield one("tank")
    elif "IsGroundUnit" in calls:
        for who in (1,2):
            yield one("high_attack", who)
            yield one("british_ground", who)
        yield one("fighter")
    elif any(x.get("var") == "isSalvaged" and x.get("ctx") for step in steps
             for x in step.get("src", {}).get("args", [])):
        for who in (1,2):
            yield one("infantry", who, captured=True)
        yield one("infantry")
    elif "GainKreditSlot" in calls or "getTotalOperationCost" in calls:
        for op in (2,3,4):
            if "op_"+str(op) in actors:
                for who in (1,2):
                    yield one("op_"+str(op), who)
        yield one("op_3", slots=12)
        if "GainKreditSlot" in calls:
            yield one("op_3", slots=23)
            yield one("op_3", slots=24)
    elif tags:
        for tag in sorted(tags):
            for who in (1,2):
                yield one("fixture_order" if "getHasGameplayTag" in direct else "fixture_tank", who, tag=tag)
            yield one("fixture_order" if "getHasGameplayTag" in direct else "fixture_tank")
    elif "isSecondOrderThisTurn" in calls:
        for prior in (0,1,2):
            yield one("fixture_order", prior=prior)
        yield one("fixture_order", 2, prior=1)
    elif "getHasAlpine" in calls or "getHasGuard" in calls or "getHasShock" in calls:
        for attr in ("Alpine","Guard","Shock"):
            if "getHas"+attr in calls and attr in actors:
                yield one(attr)
                yield one(attr, 2)
        yield one()
    elif any(s.get("src", {}).get("math") == "Greater_IntInt" and {"int":1000} in s["src"]["args"] for s in steps):
        for identifier in (32,1000,1001):
            yield one(actor_id=identifier)
        yield one(actor=2, actor_id=1001)
    elif literals:
        for k in sorted(literals):
            if k == name or k not in data["profiles"]:
                continue
            for who in (1,2):
                if data["profiles"][k]["select_target"]:
                    yield one(k, who, target=51 if who==1 else 11, ally="fixture_infantry", opponent="fixture_infantry")
                else:
                    yield one(k, who)
        yield one("fixture_order")
    elif "getAndDecryptKredit" in calls or "IsOrder" in calls:
        for who in (1,2):
            yield one("fixture_order", who, opponent="fixture_tank")
        if "GetRandomCard" in calls:
            yield one("fixture_british_order", opponent="fixture_tank")
            yield one("fixture_british_order", 2, opponent="fixture_tank")
        yield one("infantry")
    elif "Salvage" in p["keywords"]:
        for who in (1,2):
            yield one("infantry", who, place="salvage")
        yield one()
    else:
        for who in (1,2):
            yield one("infantry", who)
            yield one("op_3", who)
        if "HasBond" not in calls:
            yield one("fixture_order")


def plan(names, rows, data):
    cases = []
    for n in names:
        if n not in data["programs"]:
            continue
        for event in sorted(entries(rows[n])):
            try:
                options = list(_plans(n, event, data))
                pg = data["staged"][n]
                # When two entries use the very same buff helper, either may replace a missing
                # application. Exercise each in isolation as well as the unmodified two-entry action.
                other = {ENTER:BEFORE, BEFORE:ENTER}.get(event)
                if other in data["tags"][n] and other in pg["entrypoints"]:
                    both = {s.get("fn") for s in _scope(pg, event)} & {s.get("fn") for s in _scope(pg, other)}
                    shared_buffs = [fn for fn in both if any(s.get("fn") == "ChangeAttack"
                                    for s in pg.get("locals", {}).get(fn, ()))]
                    if shared_buffs:
                        options.extend([dict(case, alternate=other) for case in options])
                if not options:
                    raise ValueError("no_bound_stimulus")
            except shared.ERRORS as exc:
                data["unsupported"].setdefault(n, {})[event] = str(exc) or "unknown_setup"
                continue
            cases.extend(dict(s, owner=side) for s in options for side in (1,2))
            # Duplicate the first payable stimulus one credit short, including the unmuted observer.
            for first in options:
                price = data["definitions"][first["witness"]]["stats"]["cost"]
                if 0 < price <= first["budget"] and not first["prior"]:
                    cases.extend(dict(first, owner=side, budget=price-1) for side in (1,2))
                    break
    return cases
