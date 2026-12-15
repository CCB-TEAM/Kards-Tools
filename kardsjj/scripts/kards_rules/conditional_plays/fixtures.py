"""Choose a comparison axis from reachable instructions. Card text and IDs are not predicates."""
from .. import analysis, flow, static_evidence, veteran_profiles, veteran_trials
from ..bytecode import require
from ..damage_contexts import fixtures as common
from ..targeted_contexts import fixtures as targeted
from .effects import EDGE, LEFT, RIGHT, WRITES

EVENT = "OnPlayedFromHand"
EVENTS = (EVENT,)
FUNCTIONS = (WRITES - {"ShowNotification", "MoveUnitFromSupportToFrontLine", "LoseKreditSlot"})
ERRORS = common.ERRORS


def matches(row):
    calls = row.get("hand_scope", {}).get("functions") or row.get("dependencies", ())
    # A joint enter/play callback needs the separate entry_observers control.
    # This check owns only the predicates that can be varied in this window.
    inputs = {LEFT, RIGHT, "IsFighter", "getHasBlitz", "IsTopDeckNavy", "hasPlayedOrderThisTurn",
              "GetOperationKreditsSpentThisTurn", "getTotalDefense", "GetCardsOnBoardBySide"}
    return (EVENT in row.get("entries", {}) and "OnEnterPlay" not in row["entries"]
            and bool(FUNCTIONS.intersection(calls)) and bool(inputs.intersection(calls))
            and "GetTargetedCard" not in calls and not (row.get("static") or {}).get("select_target"))


def candidates(rows, include_prior=False):
    return sorted(n for n, r in rows.items() if r.get("official_id") and r.get("compiled") and matches(r)
                  and (include_prior or (r.get("grade", "red") == "red" and not r.get("executable"))))


def _roles(rows, db):
    roles = {k: v for k, v in targeted._roles(rows, db).items() if k in ("infantry", "witness", "mover")}
    for n, r in sorted(rows.items()):
        p = r.get("static") or {}
        if (not r.get("compiled") or not r.get("official_id") or not p.get("reference_match")
                or n not in db["definitions"] or db["unknown"].get(n) or r.get("local_events")
                or any(p.get(k) for k in ("trigger_count", "suppression_trigger_count", "custom_name_indices",
                                          "select_target", "choice_targets", "heavy_armor", "target_tax", "cipher"))):
            continue
        d = db["definitions"][n]
        if d["kind"] == "infantry" and "Blitz" in d["keywords"] and set(r["entries"]) == {EVENT}:
            roles.setdefault("blitz", n)
        if d["kind"] == "fighter" and set(d["keywords"]) <= {"Blitz"} and EVENT not in r["entries"]:
            roles.setdefault("fighter", n)
        if (d["kind"] == "order" and not d["keywords"] and 0 < d["cost"] <= 3 and set(r["entries"]) == {EVENT}
                and set(r["dependencies"]) == {"GainKreditSlot"}):
            roles.setdefault("order", n)
    return roles


def _witnesses(names, data, rows, db, catalog, manifest, home):
    literals, links, vanilla = {}, {}, {}
    reference = static_evidence.load_reference(home)
    require(reference["pinned"], "reference_changed")
    promotions = [n for n in names if n in data["programs"] and "MakeVeteran" in rows[n]["dependencies"]]
    if promotions:
        facts, forms, _ = veteran_profiles._inspect(list(rows.values()), catalog, manifest, home)
        for n in promotions:
            rec = facts["results"].get(n)
            if not rec or not rec["identity"] or not rec["makes"] or rec["legacy_differences"]:
                continue
            form = rec["variant"]
            if (form not in data["programs"] and rows[form].get("is_data_only")
                    and not rec["variant_script"] and not rec["variant_trigger_count"]
                    and not forms[form]["custom_name_indices"] and not forms[form]["suppression_trigger_count"]
                    and rec["records_sha256"] == [data["profiles"][n]["sha256"], forms[form]["sha256"]]):
                links[n] = rec
                vanilla[form] = forms[form]
    for n in names:
        for key in sorted(rows[n].get("literal_cards", ())):
            if key not in db["definitions"] or key not in rows or not rows[key].get("is_data_only"):
                continue
            row = dict(rows[key], steam_build=db["build"])
            profile = static_evidence.compare_record(row, analysis.read_record(row, manifest), reference)
            if (row.get("official_id") and profile["sha256"] == row["sha256"] and profile["reference_match"]
                    and profile["stats"]["kind"] == "infantry" and not profile["keywords"]
                    and not profile["trigger_count"] and not profile["custom_name_indices"]
                    and not profile["suppression_trigger_count"] and not profile["innate_abilities"]
                    and all(db["definitions"][key][k] == v for k, v in profile["stats"].items())):
                vanilla[key] = profile
                literals.setdefault(n, key)
    data["profiles"].update(vanilla)
    for item in veteran_trials._definitions(vanilla, {}, home):
        data["definitions"][item["id"]] = item
    data.update(literals=literals, veterans=links)


def axis(pg):
    body = flow.reachable(pg["steps"], pg["entrypoints"][EVENT])
    calls = {s["fn"] for s in body if "fn" in s}
    math = [s["src"] for s in body if "math" in s.get("src", {})]
    require(FUNCTIONS & calls, "no_direct_effect")
    if "getTotalDefense" in calls and "GetLocationCardBySide" in calls:
        thresholds = [arg["int"] for expr in math if expr["math"] in
                      ("Greater_IntInt", "GreaterEqual_IntInt", "LessEqual_IntInt", "Less_IntInt")
                      for arg in expr["args"] if "int" in arg]
        require(len(thresholds) <= 1, "multiple_thresholds")
        return dict(kind="hq_gap" if "GetOppositeSide" in calls else "hq",
                    threshold=thresholds[0] if thresholds else 0)
    if calls & EDGE.keys():
        require(len(calls & EDGE.keys()) == 1, "mixed_edges")
        return dict(kind="left" if LEFT in calls else "right")
    for fn, kind in (("IsTopDeckNavy", "navy"), ("hasPlayedOrderThisTurn", "order"),
                     ("GetOperationKreditsSpentThisTurn", "spent"), ("GetMaxKreditsBySide", "capacity"),
                     ("getHasBlitz", "blitz"), ("IsFighter", "fighter")):
        if fn in calls:
            return dict(kind=kind)
    if "GetCardsOnBoardBySide" in calls:
        if any(s.get("cond", {}).get("var") == "hasMobilize" for s in body):
            return dict(kind="mobilize")
        if any(s["math"] == "EqualEqual_NameName" for s in math):
            return dict(kind="literal")
    raise ValueError("unknown_condition")


def prepare(names, rows, db, catalog, helpers, manifest, home):
    roles = _roles(rows, db)
    data = common.prepare(sorted(set(names) | set(roles.values())), rows, db, helpers, manifest, home, catalog)
    data.update(roles=roles, predicates={})
    _witnesses(names, data, rows, db, catalog, manifest, home)
    for n in names:
        if n in data["failures"]:
            continue
        try:
            predicate = axis(data["programs"][n])
            # One play only. An unused end-turn listener cannot run in this window.
            outside = {"OnEndOfTurn"}
            if predicate["kind"] != "order":
                outside.add("OnOtherCardPlayedFromHand")
            require(set(data["dormant"][n]) <= outside and n not in data["opaque"], "opaque_callback")
            data["predicates"][n] = predicate
        except ERRORS as exc:
            data["failures"][n] = str(exc) or "unknown_condition"
    return data


def _cases(n, data):
    axis = data["predicates"][n]
    roles, stats = data["roles"], data["definitions"][n]["stats"]
    family, cost = axis["kind"], stats["cost"]
    require(0 < cost <= 9, "unsupported_cost")

    def one(uid, role, zone, slot, player=1):
        key = n if role == "source" else data["literals"][n] if role == "literal" else roles[role]
        require(key in data["definitions"] and (uid == 31 or key != n), "unavailable_witness")
        return dict(id=uid, name=key, zone=zone, slot=slot, player=player)

    def scene(label, *, left=0, right=0, others=(), **changes):
        entities = [one(31, "source", "hand", left)]
        if left:
            entities.append(one(60, "infantry", "hand", 0))
        if right:
            entities.append(one(70, "infantry", "hand", 1+left))
        entities.extend(others)
        base = dict(name=n, event=EVENT, enabled=True, pack=label, mode="target", entities=entities, ending=1,
                    zone="hand", choice=-1, stimulus="self", slots=cost, amount=0, dealer=0, receiver=0,
                    dealing=None, receiving=None, adjacent=0, opposing=10, warmup=0, witness=None, tag=None,
                    own_hq=15, enemy_hq=15, prior=0, move=0, mark=False, limit=9, rival=10, prepaid=0, navy=0)
        return dict(base, **changes)

    def board(role, uid=22, player=1, slot=1):
        return one(uid, role, "support", slot, player)

    if family in ("hq", "hq_gap"):
        pivot = axis["threshold"]
        for value in (pivot-1, pivot, pivot+1):
            own = (12 if family == "hq_gap" else 0) + value
            require(0 < own <= 30, "unreachable_threshold")
            yield scene("below" if value < pivot else "above" if value > pivot else "equal", own_hq=own, enemy_hq=12)
        if family == "hq_gap":
            yield scene("opposite", own_hq=11, enemy_hq=18)
    elif family in ("left", "right"):
        kwargs = dict(left=int(family == "right"), right=int(family == "left"))
        yield scene("marked", mark=True, **kwargs)
        yield scene("unmarked", **kwargs)
        yield scene("middle", left=1, right=1, mark=True)
        yield scene("other_edge", left=1-kwargs["left"], right=1-kwargs["right"], mark=True)
    elif family == "navy":
        top = one(22, "infantry", "deck", 0)
        yield scene("tag", others=[top], navy=22)
        yield scene("plain", others=[top])
        yield scene("empty")
    elif family == "order":
        price = data["definitions"][roles["order"]]["stats"]["cost"]
        yield scene("prior_order", others=[one(22, "order", "hand", 1)], prepaid=22, slots=cost+price)
        yield scene("none")
    elif family == "spent":
        fee = data["definitions"][roles["mover"]]["stats"]["operation_cost"]
        yield scene("paid_move", others=[board("mover")], move=22, slots=cost+fee)
        yield scene("stand", others=[board("mover")])
        yield scene("opponent", others=[board("mover", player=2)])
    elif family == "capacity":
        for tag, rival in (("gain", 11), ("lose", 7), ("level", 9)):
            yield scene(tag, rival=rival, others=[board("infantry"), board("infantry", 23, 2)])
    elif family == "fighter":
        for choice in range(2):
            yield scene("choose_" + str(choice), choice=choice, others=[board("fighter")])
            yield scene("wrong_type_" + str(choice), choice=choice, others=[board("infantry")])
    else:
        role = {"blitz": "blitz", "mobilize": "witness", "literal": "literal"}[family]
        side = 2 if family == "blitz" else 1
        yield scene("one", others=[board(role, player=side)])
        yield scene("two", others=[board(role, player=side), board(role, 23, side, 2)])
        yield scene("same_side_plain", others=[board("infantry", player=side)])
        yield scene("opposite_side", others=[board(role, player=3-side)])


def plan(names, data):
    cases = []
    for n in names:
        if n not in data["predicates"]:
            continue
        try:
            positive, *rest = _cases(n, data)
            short = dict(positive, pack="short", slots=positive["slots"]-1)
            cases.extend(dict(case, owner=s) for case in (positive, *rest, short) for s in (1, 2))
        except ERRORS as exc:
            data["failures"][n] = str(exc) or "unavailable_witness"
    return cases
