"""Resolve effect families from the current program. Never dispatch on a card's name."""
from collections import Counter

from .. import alignment, flow, inventory, kernel_bridge, more_helpers, outputs, pool, static_evidence, veteran_trials
from ..bytecode import require
from ..draw_contexts.declarations import DRAW_FN, ERRORS, _find, _inspect, check_source
from ..storage import digest

MOVE, WATCH, FRONT, OTHER, CONTROL, BACK = EVENTS = (
    "OnCardLocationMoved", "OnOtherCardLocationMoved", "OnMoveToFrontline",
    "OnOtherCardMoveToFrontline", "OnFrontlineOwnershipChange", "OnOtherCardRetreat")
DIRECT = "PlayCardDirectlyFromHand"
SPAWN = "SpawnNextToCard"
RETREAT = "MakeCardRetreat"
ADVANCE = "MoveUnit"
PLAY = "PlayCard"


def entries(row):
    ordinary = set(row.get("entries", {}))
    local = set(row.get("local_events", {}))
    return (ordinary & set(EVENTS[:-1])) | (local & {BACK})


def _witnesses(rows, stage):
    def find(test):
        return _find(rows, stage, lambda r, p: r.get("is_data_only") and not r["id"].endswith("_vet")
                     and not p["heavy_armor"] and not p["innate_abilities"] and not p["cipher"]
                     and not p["target_tax"] and p["stats"]["operation_cost"] > 0 and test(p["stats"], p["keywords"]),
                     lambda m: not m["code"] and not m["tags"])
    return dict(
        basic=find(lambda s, w: s["kind"] == "infantry" and not w),
        guard=find(lambda s, w: s["kind"] == "infantry" and w == ["Guard"]),
        air=find(lambda s, w: s["kind"] == "fighter" and not w))


def _bind(event, key, m, stage, chosen, row):
    code, profile = m["code"], m["profile"]
    local = event == BACK
    if local:
        entry = code["locals"][event][0]["i"]
        require(entry == row["local_events"][event] and code["local_inputs"][event] == ["cardRetreated"]
                and code["local_outputs"][event] == ["stopAction"], "retreat_signature_unconfirmed")
    else:
        entry = code["entrypoints"][event]
        require(entry == row["entries"][event], "entry_changed")
    scope = flow.scope(code, event)
    require(scope["complete"] and not m["exceptions"] and not profile["custom_name_indices"]
            and not profile["heavy_armor"] and not profile["cipher"]
            and not profile["innate_abilities"], "unverified_entry")
    require(event not in (WATCH, OTHER, CONTROL, BACK) or event in m["tags"], "missing_registration")
    fns = set(scope["functions"])
    require(not fns.intersection({"GetAllActiveStaticCards", "IsCardReserved", "IsExile"}), "unknown_pool")
    require("IsVeteran" not in fns, "veteran_state_required")
    required = {chosen["basic"]}
    child = prior_list = prior_zero = None
    if event in (MOVE, WATCH):
        require(profile["stats"]["kind"] not in ("order", "countermeasure"), "missing_prior_target")
        if "GetAdjacentCards" in fns:
            if "JSON_SetIntArray" in fns and "ChangeAttack" in fns:
                kind = "adjacent_attack"
            elif "EnumCompareFaction" in fns and "ChangeAttack" in fns:
                compare, = (s for body in code["locals"].values() for s in body if s.get("fn") == "EnumCompareFaction")
                faction = inventory.FACTIONS[compare["args"][1]["int"]]
                require(stage(chosen["guard"])["profile"]["stats"]["faction"] == faction
                        and stage(chosen["basic"])["profile"]["stats"]["faction"] != faction,
                        "unmatched_faction_witnesses")
                required.add(chosen["guard"])
                kind = "adjacent_faction"
            elif "GiveSalvage" in fns or "isBuffedByCard" in fns and "ChangeAttack" in fns:
                required.add(chosen["guard"])
                kind = "adjacent_salvage" if "GiveSalvage" in fns else "adjacent_guard"
            else:
                raise ValueError("unsupported_adjacency")
        elif "GetAllCards" in fns and "ChangeAttack" in fns:
            kind = "line_count"
        elif event == MOVE and {"GiveGuard", "GiveAmbush", "RemoveGuard", "RemoveAmbush"} <= fns:
            kind = "support"
        elif event == MOVE and {"EnumCompareCardLocation", "ChangeAttack"} <= fns:
            kind = "advance"
        elif event == MOVE and {"JSON_SetInt", "GetTurnNumber", "IsUnrevealedCovertCard"} <= fns:
            require("Covert" in profile["keywords"], "missing_covert")
            kind = "covert"
        elif event == WATCH and {"getMoveReason", "ChangeAttack", "ChangeDefense"} <= fns:
            kind = "opposing"
        else:
            raise ValueError("unmeasured_movement")
    elif event == FRONT and SPAWN in fns:
        child, = scope["literals"]
        dep = stage(child)
        require(child != key and not dep["tags"] and not dep["exceptions"]
                and not dep["profile"]["keywords"] and not dep["profile"]["custom_name_indices"]
                and not dep["profile"]["innate_abilities"] and dep["code"]
                and MOVE in dep["code"]["entrypoints"]
                and set(dep["code"]["entrypoints"]) <= {MOVE, "OnSuppressed"}
                and _bind(MOVE, child, dep, stage, chosen, {"entries": dep["code"]["entrypoints"]})["kind"]
                == "advance", "nested_movement_unbound")
        required.add(child)
        kind = "next"
    elif event == CONTROL and DIRECT in fns:
        require(not profile["select_target"] and set(code["entrypoints"]) == {CONTROL}
                and not profile["keywords"], "additional_play_callbacks")
        kind = "take"
    elif event == BACK and DRAW_FN in fns and "IsGroundUnit" in fns:
        required.add(chosen["air"])
        kind = "retreat"
    elif event == OTHER and "AddNumberToText" in fns:
        raise ValueError("display_only")
    else:
        raise ValueError("unsupported_entry")
    if kind in ("adjacent_attack", "adjacent_faction"):
        body = flow.reachable(code["steps"], entry)
        suffix = "IntArray" if kind == "adjacent_attack" else "Int"
        getter, setter = ("JSON_" + prefix + suffix for prefix in ("Get", "Set"))
        read, = (x for x in body if x.get("fn") == getter)
        write, = (x for x in body if x.get("fn") == setter)
        require(read["args"][:2] == write["args"][:2] and read["args"][0] == {"self": True}
                and "PersistCustomFields" in fns, "unbound_prior_field")
        field = read["args"][1]["str"]
        if suffix == "IntArray":
            prior_list = field
        else:
            prior_zero = field
    require(all(required), "missing_witness")
    for body in (code["steps"], *code.get("locals", {}).values()):
        uses = Counter(outputs._uses(body))
        for s in body:
            if s.get("fn") not in ("ChangeAttack", "ChangeDefense", "GiveSalvage", "RemoveSalvage", SPAWN, DIRECT,
                                  "JSON_SetInt", "JSON_SetIntArray"):
                continue
            out, = s["outs"]
            require(uses[out["slot"]] == 1 and s["args"][out["param"]] == dict(var=out["slot"], scope="local"),
                    "output_consumed")
    positive_cost = event not in (MOVE, FRONT) or profile["stats"]["operation_cost"] > 0
    return dict(event=event, entry=entry, scope=scope, kind=kind, required=sorted(required), child=child,
                positive_cost=positive_cost,
                prior_list=prior_list, prior_zero=prior_zero, local=local, sha256=digest(code))


def prepare(cards, catalog, helpers, manifest, home, targets, seed):
    meta = check_source(home, manifest, helpers)
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == meta["steam_build"], "incomplete_catalog")
    rows = {r["id"]: r for r in cards}
    index, stamp = alignment.load_index(home)
    ref = static_evidence.load_reference(home)
    require(ref["pinned"] and stamp == more_helpers.IR_DIGEST, "changed_reference")
    candidates, history = {}, {}
    for key in db["definitions"]:
        row = rows[key]
        current = set(row.get("entries", ())) | set(row.get("local_events", ()))
        legacy = set(index.get(key, {}).get("entrypoints", ())) | set(index.get(key, {}).get("locals", ()))
        if current.intersection(EVENTS) and row.get("compiled"):
            relevant = entries(row)
            if relevant:
                candidates[key] = [k for k in EVENTS if k in relevant]
        elif legacy.intersection(EVENTS):
            history[key] = sorted(legacy.intersection(EVENTS))
    if targets is None:
        targets = [n for n in candidates if candidates[n] and not rows[n].get("executable")]
    names = sorted(kernel_bridge._explicit_names(targets, seed))
    require(len(names) == len(set(names)), "duplicate_source")
    models, tested, failed, gaps = {}, {}, {}, {}

    def stage(key):
        if key not in models:
            models[key] = _inspect(key, rows, db, index, ref, manifest, helpers)
        return models[key]

    chosen = _witnesses(rows, stage)
    keep = set()
    for n in names:
        events = {}
        for k in candidates.get(n, []):
            try:
                desc = _bind(k, n, stage(n), stage, chosen, rows[n])
                events[k] = desc
                keep.update(desc["required"])
            except ERRORS as exc:
                gaps.setdefault(n, {})[k] = str(exc) if isinstance(exc, ValueError) else "missing_dependency"
        if events:
            keep.add(n)
            tested[n] = dict(next(iter(events.values())), events=events)
        else:
            failed[n] = next(iter(gaps.get(n, {}).values()), "no_current_entry")
    models = {key: models[key] for key in sorted(keep)}
    profiles = {k: m["profile"] for k, m in models.items()}
    programs = {k: m["code"] for k, m in models.items() if m["code"]}
    definitions = veteran_trials._definitions(profiles, programs, home)
    for item in definitions:
        m = models[item["id"]]
        item.update(observers=m["tags"], suppression=m["exceptions"])
    return dict(source=meta, catalog_sha256=db["catalog_sha256"], available=candidates, history=history,
                tested=tested, failed=failed, models=models, gaps=gaps,
                profiles=profiles, programs=programs, definitions=definitions, witnesses=chosen,
                categories={n: rows[n]["category"] for n in keep})


def cases(desc, profile):
    kind, event = desc["kind"], desc["event"]
    if kind == "retreat":
        return ("normal", "enemy", "air", "off_board", "suppressed", "full_hand")
    if kind == "support":
        return ("retreat", "play", "unfunded_play", "suppressed_retreat")
    options = ["normal", "suppressed", "wrong_side", "moved", "occupied"]
    if desc["positive_cost"]:
        options.append("unfunded")
    if kind.startswith("adjacent_"):
        options.append("different")
    if kind == "adjacent_faction":
        options.append("unchanged")
    if kind in ("opposing", "line_count") and event == WATCH:
        options.append("other_side")
    if kind == "covert":
        options.append("revealed")
    if kind == "take":
        options.extend(("retained", "other_side"))
    if kind in ("advance", "next"):
        options.extend(("second", "full_line"))
    if kind == "advance":
        options.append("new")
    return options


def scenes(prepared):
    w = prepared["witnesses"]
    for key, group in prepared["tested"].items():
        profile = prepared["profiles"][key]
        for event, desc in group["events"].items():
            kind = desc["kind"]
            for case in cases(desc, profile):
                for owner in (1, 2):
                    hostile = ((kind == "opposing") != (case == "other_side")) or case == "enemy"
                    if kind == "adjacent_attack" and event == WATCH and case == "different":
                        hostile = True
                    side = 3-owner if hostile else owner
                    actor = 31 if event in (MOVE, FRONT) else 51
                    play = case.endswith("play")
                    back = kind == "retreat" or case.endswith("retreat")
                    action = PLAY if play else RETREAT if back else ADVANCE
                    adjacent = kind.startswith("adjacent_")
                    ally = w["basic"]
                    if adjacent and kind != "adjacent_attack" and case not in ("different", "occupied"):
                        ally = w["guard"]
                    if case == "unchanged" and actor == 51:
                        ally = w["basic"]
                    if case == "air":
                        ally = w["air"]
                    bodies = []

                    def add(uid, name, team, zone):
                        slot = sum(1 for b in bodies if b["zone"] == zone) + int(zone in (5, 6))
                        bodies.append(dict(id=uid, name=name, owner=team, zone=zone, slot=slot))

                    if kind == "retreat":
                        for j in range(2):
                            add(6+j, w["basic"], owner, owner)
                        if case == "full_hand":
                            for j in range(9):
                                add(100+j, w["basic"], owner, owner+2)
                    zone = owner+4
                    if kind == "take" or case == "off_board" or play:
                        zone = owner+2
                    elif (back and actor == 31) or (adjacent and actor == 51 and case != "occupied" and not hostile):
                        zone = 7
                    if case == "occupied":
                        add(52, w["basic"], 3-side, 7)
                    elif case == "full_line":
                        for j in range(5):
                            add(52+j, w["basic"], side, 7)
                    elif case == "unchanged":
                        add(52, w["guard"], owner, 7)
                        if actor == 31:
                            add(53, w["guard"], owner, owner+4)
                    elif adjacent and actor == 31 and (kind != "adjacent_attack" or case != "different"):
                        add(52, ally, owner, 7)
                    elif case in ("second", "retained"):
                        add(52, w["basic"], side, 7)
                    add(31, key, owner, zone)
                    if actor == 51:
                        add(51, ally, side, 7 if back else side+4)
                    slot = min(4, sum(1 for b in bodies if b["zone"] == 7))
                    yield dict(name=key, event=event, case=case, subject=31, owner=owner,
                               active=3-side if case == "wrong_side" else side,
                               actor=actor, layout=bodies, slot=slot, budget=0 if "unfunded" in case else 12,
                               muted=False, suppressed=case.startswith("suppressed"), opaque=None,
                               parent=key if play else None, already_moved=case=="moved", new_unit=case=="new",
                               revealed=case=="revealed", full=case=="full_hand", action=action,
                               prior_list=desc["prior_list"], prior_zero=desc["prior_zero"],
                               prior_count=int(case=="unchanged"))
