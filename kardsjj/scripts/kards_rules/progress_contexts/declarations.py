"""Bind current event programs, verified veteran pairs and exact stat witnesses."""
from collections import Counter

from .. import alignment, analysis, flow, kernel_bridge, more_helpers, outputs, pool, pool_choices
from .. import static_evidence, veteran_profiles, veteran_trials
from ..bytecode import decode, require
from ..draw_contexts import declarations as draw
from ..draw_contexts.declarations import DRAW_FN, ERRORS, check_source
from ..storage import digest

VETERAN, SLOT, DEFENSE, ATTACK, BEFORE, PREVENT = EVENTS = (
    "OnOtherCardBecomingVeteran", "OnAfterExtraKreditSlotGain", "OnAfterOtherCardGainDefense",
    "OnAfterChangeAttack", "OnBeforeOtherCardGainDefense", "OnBeforeOtherCardGainDefenseAfterAdd")
LOCAL = {
    BEFORE: (["cardGainingDefense", "defenseToAdd"], ["newDefenseToAdd", "stopAction"]),
    PREVENT: (["cardGainingDefense", "defenseGaining"], ["stopAction"]),
}
ACTIONS = {VETERAN: "MakeVeteran", SLOT: "GainKreditSlot", ATTACK: "ChangeAttack",
           DEFENSE: "ChangeDefense", BEFORE: "ChangeDefense", PREVENT: "ChangeDefense"}
TEMP, SPAWN = "AddAttackUntilEndOfTurn", "SpawnCardOnBattlefield"


def entries(row):
    return set(row.get("entries", {})) & (set(EVENTS) - LOCAL.keys()) | set(row.get("local_events", {})) & LOCAL.keys()


def _inspect(key, rows, db, index, ref, manifest, helpers):
    row = rows[key]
    p = row["static"]
    if not p.get("differing_fields") and not p["innate_abilities"]:
        return draw._inspect(key, rows, db, index, ref, manifest, helpers)
    # The previous table can disagree about numeric values. Allow those two
    # fields only when independently present in the current client and catalog.
    row = dict(row, steam_build=db["build"])
    require(row["official_id"] and row["official_status"] == "matched" and row["identity_kind"] == "named"
            and row["compiled"] and key in db["definitions"], "unavailable_subject")
    raw = analysis.read_record(row, manifest)
    current = static_evidence.compare_record(row, raw, ref)
    diffs = set(current["differing_fields"])
    require(current["id"] == key and current["reference_pinned"] and current["sha256"] == row["sha256"]
            and diffs <= {"attack", "defense"} and (current["reference_match"] or diffs)
            and all(digest(current[k]) == digest(v) for k, v in p.items())
            and all(db["definitions"][key][k] == v for k, v in current["stats"].items())
            and db["definitions"][key]["official_id"] == row["official_id"], "unconfirmed_current_definition")
    routines = decode(raw)
    code, names, _ = analysis.compile_current(row, routines, index[key], helpers)
    analysis._apply_profile(code, analysis._profile(row, raw))
    require(digest(code) == row["program_sha256"] and code["entrypoints"] == row["entries"], "program_changed")
    _, _, issues = pool_choices._profile(db, rows, {key: code}, key)
    tags = ref["live"][key]["usedTriggers"]
    require(len(tags) == len(set(tags)) == current["trigger_count"] == len(current["trigger_indices"])
            and set(tags) <= code["entrypoints"].keys()
            and not current["suppression_trigger_count"] and not ref["live"][key]["suppressionExceptionTriggers"]
            and all(not current[k] for k in ("target_tax", "choice_targets", "custom_name_indices",
                                             "heavy_armor", "wait_for_hand_target", "cipher"))
            and current["innate_abilities"] in ({}, {"cantAttack": [0], "cantMove": [0]})
            and set(issues) <= {"unknown_trigger_registration", "unconfirmed_static_fields"}
            and ("unconfirmed_static_fields" in issues) == bool(diffs), "unmeasured_fields")
    return dict(profile=current, code=code, tags=tags, exceptions=[], literals=[], integers={},
                proofs=outputs.unobserved_returns(routines, names, code, helpers))


def _verified_pair(key, stage, audit):
    record = audit["results"].get(key, {})
    require(record.get("identity") and record["legacy_fields_match"] and record["variant"] == key+"_vet",
            "unverified_variant_identity")
    base, vet = stage(key), stage(record["variant"])
    require([m["profile"]["sha256"] for m in (base, vet)] == record["records_sha256"]
            and not vet["code"] and not vet["tags"] and not vet["exceptions"] and not record["self_event"]
            and all(not m["profile"]["heavy_armor"] and not m["profile"]["innate_abilities"] for m in (base, vet))
            and all(base["profile"]["stats"][k] == vet["profile"]["stats"][k]
                    for k in ("kind", "operation_cost", "range", "faction"))
            and all(set(m["profile"]["keywords"]) <= {"Blitz", "Shock", "Ambush"} for m in (base, vet)),
            "incomplete_upgrade_profile")
    return record["variant"]


def _witnesses(rows, stage, audit):
    basic = draw._find(rows, stage, lambda r, p: r.get("is_data_only") and not r["id"].endswith("_vet")
                       and not p["heavy_armor"] and not p["innate_abilities"] and not p["keywords"]
                       and p["stats"]["kind"] == "infantry" and p["stats"]["defense"] >= 4
                       and r["id"] not in audit["results"], lambda m: not m["code"] and not m["tags"])
    selected = None
    for key in sorted(audit["results"]):
        try:
            _verified_pair(key, stage, audit)
            base = stage(key)
            if (not base["tags"] and not base["profile"]["keywords"] and base["profile"]["stats"]["kind"] == "infantry"
                    and set(base["code"]["entrypoints"]) == {"OnMoveToFrontline"}):
                selected = key
                break
        except ERRORS:
            continue
    return dict(basic=basic, base=selected)


def _classify(event, key, fns, literals):
    if event == VETERAN:
        require("IsVeteran" not in fns, "prior_veteran_form_unresolved")
        require(not ({"GiveKreditsBySide", "JSON_GetBool", "JSON_SetBool"} & fns), "prior_trigger_state")
        if DRAW_FN in fns:
            return "draw"
        if "DamageCard" in fns:
            return "damage"
        if {"ChangeAttack", "ChangeDefense"} <= fns:
            return "reward"
    elif event == SLOT:
        if "ChangeKreditCost" in fns:
            return "discount"
        if "MakeVeteran" in fns:
            return "promote"
        if SPAWN in fns and literals == [key]:
            return "copy"
        if {"GetAllUnitsOnBoard", "ChangeAttack", "ChangeDefense"} <= fns:
            return "team"
    elif event == DEFENSE and "IsLocation" in fns:
        if "GetRandomCard" in fns:
            return "heal" if "FullyHealCard" in fns else "retaliation"
        if "ChangeAttack" in fns:
            return "strengthen"
    elif event == ATTACK:
        if TEMP in fns:
            return "temporary"
        if {"GiveBlitz", "RemoveBlitz", "getTotalAttack"} <= fns:
            return "blitz"
    elif event == BEFORE:
        return "amend"
    elif event == PREVENT and "DamageCard" in fns:
        return "reverse"
    raise ValueError("unconfirmed_operation")


def _bind(event, key, m, stage, chosen, row, audit):
    p = m["code"]
    local = event in LOCAL
    if local:
        entry = p["locals"][event][0]["i"]
        require(entry == row["local_events"][event]
                and (p["local_inputs"][event], p["local_outputs"][event]) == LOCAL[event],
                "unbound_defense_interceptor")
    else:
        entry = p["entrypoints"][event]
        require(entry == row["entries"][event], "unknown_entry")
    scope = flow.scope(p, event)
    fns = set(scope["functions"])
    require(scope["complete"] and not m["exceptions"] and not m["profile"]["custom_name_indices"]
            and not m["profile"]["target_tax"] and not m["profile"]["heavy_armor"] and not m["profile"]["cipher"],
            "unknown_observer_dependency")
    require(event in (SLOT, ATTACK) or event in m["tags"], "missing_registration")
    kind = _classify(event, key, fns, scope["literals"])
    require((not scope["literals"] and not m["profile"]["innate_abilities"]) or kind == "copy",
            "unknown_derived_dependency")
    required = {chosen["basic"]}
    base = variant = None
    if event == VETERAN or kind == "promote":
        base = key if kind == "promote" else chosen["base"]
        require(base, "missing_upgrade_target")
        variant = _verified_pair(base, stage, audit)
        required.update((base, variant))
    require(all(required), "missing_witness")
    body = p["locals"][event] if local else p["steps"]
    uses = Counter(outputs._uses(body))
    for stmt in body:
        if stmt.get("fn") in ("ChangeAttack", "ChangeDefense", "ChangeKreditCost", "DamageCard",
                              "RemoveBlitz", "MakeVeteran", SPAWN):
            out, = stmt["outs"]
            require(uses[out["slot"]] == 1 and stmt["args"][out["param"]] == dict(var=out["slot"], scope="local"),
                    "output_consumed")
    return dict(event=event, entry=entry, local=local, kind=kind, scope=scope, sha256=digest(p),
                required=sorted(required), base=base, variant=variant,
                refreshed=sorted(m["profile"].get("differing_fields", [])))


def prepare(cards, catalog, helpers, manifest, home, targets, seed):
    meta = check_source(home, manifest, helpers)
    db = pool.build_pool(cards, catalog, home=home)
    require(db["complete"] and db["build"] == meta["steam_build"], "incomplete_catalog")
    rows = {r["id"]: r for r in cards}
    index, stamp = alignment.load_index(home)
    audit = veteran_profiles.audit(cards, catalog, home=home, manifest=manifest)
    require(audit["build"] == db["build"] and audit["catalog_sha256"] == db["catalog_sha256"]
            and audit["relation"]["matched"], "unbound_catalog_identity")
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

    chosen = _witnesses(rows, stage, audit)
    keep = set()
    for n in names:
        events = {}
        for k in candidates.get(n, []):
            try:
                desc = _bind(k, n, stage(n), stage, chosen, rows[n], audit)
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
    return dict(source=meta, catalog_sha256=db["catalog_sha256"], available=candidates, history=history, pair_sha256=audit["relation"]["fingerprint"],
                tested=tested, failed=failed, models=models, gaps=gaps,
                profiles=profiles, programs=programs, definitions=definitions, witnesses=chosen,
                categories={n: rows[n]["category"] for n in keep})


def variants(desc):
    event, kind = desc["event"], desc["kind"]
    if event == VETERAN:
        more = ["full_hand"] if kind == "draw" else []
        return ["ally", "enemy", "absent", "off_target", "suppressed", "off_board", "quiet_target"] + more
    if event == SLOT:
        more = ["low_gain", "low_zero"] if kind == "promote" else []
        return ["lose", "gain", "enemy", "off_board", "suppressed", "zero", "floor", "cap", "threshold"] + more
    if event in (DEFENSE, BEFORE, PREVENT):
        more = ["healthy", "pool"] if kind == "heal" else ["single", "pool"] if kind == "retaliation" else []
        return ["ally", "enemy", "twice", "unit", "zero", "decrease", "off_board", "suppressed"] + more
    return ["gain", "zero", "decrease", "own", "suppressed"] + (["revoke"] if kind == "blitz" else [])


def scenes(prepared):
    basic = prepared["witnesses"]["basic"]
    for key, group in prepared["tested"].items():
        for event, desc in group["events"].items():
            kind = desc["kind"]
            for case in variants(desc):
                for owner in (1, 2):
                    other = 3-owner
                    opposite = case == "enemy" or (case not in ("ally", "enemy")
                                                  and (kind == "damage" or
                                                       "GetOppositeSide" in desc["scope"]["functions"]))
                    team = other if opposite else owner
                    target, actor, amount = 41 if opposite else 1, 61, 2 if case == "twice" else 1
                    maximum = 5
                    full = case == "full_hand"
                    wounded, bodies = [], []

                    def add(uid, name, side, zone):
                        index = sum(1 for b in bodies if b["zone"] == zone) + int(zone in (5, 6))
                        bodies.append(dict(id=uid, name=name, owner=side, zone=zone, slot=index))

                    add(31, key, owner, owner+2 if case == "off_board" else owner+4)
                    add(61, basic, team, team+4)
                    if event == VETERAN:
                        target, actor, amount = 51, 51, 0
                        add(51, basic if case == "absent" else desc["base"], team,
                            team+2 if case == "off_target" else team+4)
                        if kind == "draw":
                            for j in range(2):
                                add(6+j, basic, owner, owner)
                            if full:
                                for j in range(9):
                                    add(100+j, basic, owner, owner+2)
                    elif event == SLOT:
                        target = actor
                        amount = 1 if case in ("gain", "cap", "low_gain") else -1
                        maximum = {"cap": 24, "floor": 0, "threshold": 6, "low_gain": 3, "low_zero": 4}.get(case, 5)
                        if kind == "team":
                            add(52, basic, other, other+4)
                    elif event in (DEFENSE, BEFORE, PREVENT):
                        if case == "unit":
                            target = actor
                        if kind == "heal" and case != "healthy":
                            wounded = [61]
                        if case in ("pool", "single"):
                            side = other if kind == "retaliation" else owner
                            add(52, basic, side, side+4)
                            if kind == "heal":
                                wounded.append(52)
                            elif case == "pool":
                                add(53, basic, side, side+4)
                    elif event == ATTACK:
                        target = 31
                        if case == "own":
                            actor = 31
                    if case in ("zero", "low_zero"):
                        amount = 0
                    if case in ("decrease", "revoke"):
                        amount = -1
                    yield dict(name=key, event=event, case=case, subject=31, owner=owner, actor=actor, target=target,
                               team=team, active=owner, layout=bodies, muted=False, suppressed=case=="suppressed",
                               opaque=None, parent=None, full=full, action=ACTIONS[event], amount=amount, maximum=maximum,
                               wounded=wounded, prior_blitz=case=="revoke", target_suppressed=case=="quiet_target")
