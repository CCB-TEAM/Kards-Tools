"""Generate controls from current callback shapes, field checks and literal witnesses."""
from copy import deepcopy

from .. import alignment, analysis, more_helpers, pool_choices, static_evidence, veteran_profiles, veteran_trials
from ..actions.probe import NUMERIC
from ..bytecode import require
from ..storage import digest


OWN, ADD, AFTER = NUMERIC
SELF_AFTER = "OnDealDamageAddDamageAfterCalc"
DEAL, OBSERVE, RECEIVE = "OnCardDealDamage", "OnOtherCardDealDamage", "OnOtherCardReceiveDamage"
CALCULATIONS = (OWN, ADD, AFTER, SELF_AFTER)
EVENTS = (*CALCULATIONS, DEAL, OBSERVE, RECEIVE)
SIGNATURES = {
    OWN: ("toCard damage fromAttack fromFight", "newDamage"),
    ADD: ("cardDealingDamage toCard damage fromAttack isDefenderDamage", "damageToAdd reRunAtEnd"),
    AFTER: ("cardDealingDamage toCard damage fromAttack isRedirected", "damageToAdd stopAdding"),
    SELF_AFTER: ("toCard damage fromAttack isAttacker isRedirected", "damageToAdd"),
    DEAL: ("toCard damage isCombatDamage CounterDamage isRedirected", "qqq"),
}
ERRORS = (KeyError, ValueError, TypeError, IndexError, AttributeError, StopIteration)


def entries(row):
    return set(EVENTS) & (set(row.get("entries") or {}) | set(row.get("local_events") or {}))


def _anonymous():
    for label in ("infantry", "tank", "fighter", "order", "armored", "blitz", "ambush"):
        kind = "infantry" if label in ("ambush", "blitz") else "tank" if label == "armored" else label
        ground = kind != "order"
        stats = dict(kind=kind, faction="Soviet" if label == "armored" else "USA", cost=2,
                     operation_cost=int(ground), attack=3 if ground else 0, defense=9 if ground else 0,
                     rarity="Common", card_set="Basic", range=int(ground))
        yield dict(id="fixture_" + label, stats=stats, heavy_armor=2 if label == "armored" else 0,
                   effect_type=0, cipher=0, target_tax=0,
                   keywords=[label.capitalize()] if label in ("ambush", "blitz") else [],
                   innate_abilities={}, select_target=False, wait_for_hand_target=False, choice_targets=[],
                   observers=[])


def prepare(keys, rows, db, helpers, manifest, home, catalog=None):
    hints, fingerprint = alignment.load_index(home)
    reference = static_evidence.load_reference(home)
    require(fingerprint == more_helpers.IR_DIGEST and reference["pinned"], "damage_reference_changed")
    profiles, programs, proofs, tags, failures, dormant = {}, {}, {}, {}, {}, {}
    opaque = {}

    def stage(name):
        if name in profiles:
            return
        row = dict(rows[name], steam_build=db["build"])
        require(row.get("compiled") and row["official_status"] == "matched" and name in db["definitions"],
                "missing_current_program")
        body = analysis.read_record(row, manifest)
        profile = static_evidence.compare_record(row, body, reference)
        require(profile["id"] == name and profile["reference_pinned"] and profile["sha256"] == row["sha256"]
                and all(digest(profile[k]) == digest(v) for k, v in row["static"].items())
                and all(db["definitions"][name][k] == v for k, v in profile["stats"].items()),
                "source_static_changed")
        pg = analysis.recompile(row, manifest, hints, row["program_sha256"], proofs=proofs, helpers=helpers)
        _, _, issues = pool_choices._profile(db, rows, {name: pg}, name)
        if (name in keys and profile["differing_fields"] == ["defense"]
                and profile["stats"]["defense"] == row.get("defense")):
            issues = [i for i in issues if i != "unconfirmed_static_fields"]
        registered = reference["live"][name]["usedTriggers"]
        require(pg["entrypoints"] == row["entries"] and not profile["suppression_trigger_count"]
                and not profile["suppression_trigger_indices"] and len(set(registered)) == len(registered)
                == profile["trigger_count"] == len(profile["trigger_indices"]), "unbound_registration")
        if name in keys and "unknown_custom_name" in issues:
            slots = set(profile["custom_name_indices"])
            require(slots and slots <= {"119", "120"} and not profile["differing_fields"],
                    "opaque_name_unbound")
            values = {"customName" + str(int(slot)-118): reference["live"][name]["customName" + str(int(slot)-118)]
                      for slot in slots}
            require(all(isinstance(v, str) and v not in ("", "None") for v in values.values()),
                    "opaque_name_unknown")
            opaque[name] = values
            issues = [i for i in issues if i != "unknown_custom_name"]
        require(set(issues) <= {"unknown_trigger_registration"},
                ",".join(sorted(set(issues)-{"unknown_trigger_registration"})))
        declared = pg["entrypoints"].keys() | pg.get("locals", {}).keys()
        tags[name] = sorted(set(registered) & declared)
        dormant[name] = sorted(set(registered) - declared)
        profiles[name] = profile
        programs[name] = pg

    for name in keys:
        try:
            stage(name)
        except ERRORS as exc:
            failures[name] = str(exc) or "invalid_declaration"
    for key in sorted({literal for n in keys if n in profiles for literal in rows[n].get("literal_cards", [])}):
        if key not in rows or not rows[key].get("compiled"):
            continue
        try:
            stage(key)
        except ERRORS:
            continue
    witness = None
    if any("Salvage" in p["keywords"] for p in profiles.values()):
        for name, row in sorted(rows.items()):
            p = row.get("static") or {}
            if not (row.get("compiled") and row.get("category") == "active" and row.get("official_id")
                    and set(row.get("entries", {})) == {"OnMoveToFrontline"} and not p.get("keywords")
                    and not p.get("trigger_count") and not p.get("select_target")
                    and p.get("stats", {}).get("kind") == "infantry" and p["stats"]["defense"] > 1):
                continue
            try:
                stage(name)
            except ERRORS:
                continue
            if not programs[name].get("locals"):
                witness = name
                break
    veterans, missing = {}, {}
    promotions = [n for n in keys if n in programs and any(
        {"IsTopDeckNavy", "IsVeteran"} <= {s.get("fn") for s in steps}
        for steps in programs[n].get("locals", {}).values())]
    if promotions and catalog:
        try:
            verified, variants, _ = veteran_profiles._inspect(list(rows.values()), catalog, manifest, home)
        except ERRORS as exc:
            missing.update({n: str(exc) or "veteran_reference" for n in promotions})
        else:
            for n in promotions:
                try:
                    ref = verified["results"][n]
                    form = ref["variant"]
                    require(ref["identity"] and not ref["legacy_differences"] and ref["makes"]
                            and ref["records_sha256"] == [profiles[n]["sha256"], variants[form]["sha256"]]
                            and rows[form].get("is_data_only") and not ref["variant_script"]
                            and not ref["variant_trigger_count"] and not variants[form]["custom_name_indices"]
                            and not variants[form]["suppression_trigger_count"] and form not in programs,
                            "unconfirmed_promoted_shape")
                    veterans[n] = ref
                    tags[form] = []
                    profiles[form] = variants[form]
                except ERRORS as exc:
                    missing[n] = str(exc) or "veteran_reference"
    definitions = veteran_trials._definitions(profiles, programs, home)
    for item in definitions:
        item["observers"] = tags[item["id"]]
        if item["id"] in opaque:
            values = opaque[item["id"]]
            item.update(label_one=values.get("customName1"), label_two=values.get("customName2"))
    definitions.extend(_anonymous())
    require(len({d["id"] for d in definitions}) == len(definitions), "fixture_collision")
    staged = deepcopy(programs)
    for name, pg in staged.items():
        for steps in [pg["steps"], *pg.get("locals", {}).values()]:
            for a in steps:
                if a.get("fn") != "SpawnCardInHandBySide" or a.get("outs"):
                    continue
                if (len(a["args"]) == 10 and a["args"][9].get("scope") == "local"
                        and a["args"][9].get("var") and helpers["spawn"]["hand_routine"] == 283
                        and helpers["spawn"]["hand_arity"] == 10):
                    a["outs"] = [dict(param=9, slot=a["args"][9]["var"])]
    return dict(profiles=profiles, programs=programs, staged=staged, proofs=proofs, witness=witness, opaque=opaque,
                veterans=veterans, unbound_veterans=missing,
                tags=tags, dormant=dormant, failures=failures,
                definitions={item["id"]: item for item in definitions}, unsupported={})


def signature(pg, fn):
    if fn in SIGNATURES:
        inputs, outputs = SIGNATURES[fn]
        require(pg["local_inputs"][fn] == inputs.split() and pg["local_outputs"][fn] == outputs.split()
                and pg["locals"][fn] and all(i["i"] == i["bo"] for i in pg["locals"][fn]),
                "damage_signature_changed")
        return pg["locals"][fn]
    require(fn in (OBSERVE, RECEIVE) and fn in pg["entrypoints"], "unknown_trigger_signature")
    return pg["steps"]


def _plans(key, event, data):
    pg, profile = data["programs"][key], data["profiles"][key]
    steps = signature(pg, event)
    if event in (ADD, AFTER, OBSERVE, RECEIVE):
        require(event in data["tags"][key], "missing_registration")
    calls = {s["fn"] for s in steps if "fn" in s}
    names = {}
    for step in steps:
        expr = step.get("src", {})
        if expr.get("math") == "EqualEqual_NameName":
            left, right = expr["args"]
            if left.get("var") == "name" and right.get("name"):
                require(right["name"] in data["profiles"], "unbound_named_witness")
                names[left["ctx"]["var"]] = right["name"]
    own = event in (OWN, SELF_AFTER, DEAL)
    order = profile["stats"]["kind"] == "order"

    def one(mode="combat", *, dealer=1, receiver=2, dealing=None, receiving="fixture_infantry",
            zone=None, amount=3, slots=12, adjacent=0, choice=-1):
        return dict(name=key, enabled=True, event=event, mode=mode, witness=None, dealer=dealer, receiver=receiver,
                    dealing=dealing or ("self" if own else "fixture_infantry"), receiving=receiving,
                    zone=zone or ("current" if order else "support"), amount=amount, slots=slots,
                    adjacent=adjacent, choice=choice)

    if event in CALCULATIONS and ("GetReducedDamage" in calls or "GetHQ_DamagedAmountThisTurnBySide" in calls):
        for amount in (3, 4, 7):
            yield one("effect", dealer=1 if own else 2, receiver=1, dealing="self" if own else "fixture_order",
                      receiving="hq", amount=amount)
        yield one("effect", receiving="hq", amount=7)
    elif event in (OWN, SELF_AFTER) and "IsTopDeckNavy" in calls and key in data["veterans"]:
        for zone in ("veteran_navy", "veteran_plain", "base_navy"):
            yield one("effect" if event == OWN else "combat", zone=zone, amount=2)
    elif event == OWN:
        if "HasCustomAbility" in calls and profile["choice_targets"] == [False, False]:
            for i in (0, 1):
                for target in ("fixture_tank", "fixture_fighter"):
                    yield one(receiving=target, choice=i)
        elif "GetMaxKreditsBySide" in calls:
            for slots in (2, 3, 4):
                yield one(slots=slots)
        elif "getHasBlitz" in calls:
            for mode in ("combat", "effect", "fight"):
                yield one(mode, receiving="fixture_blitz")
            yield one()
        else:
            yield one(zone="front_target", receiving="fixture_tank")
            yield one(receiving="fixture_tank")
    elif event == ADD:
        if "cardDealingDamage" in names or "IsOrder" in calls:
            for dealer in (1, 2):
                target = "fixture_armored" if "getTotalHeavyArmor" in calls else "fixture_infantry"
                yield one("effect", dealer=dealer, receiver=3-dealer, receiving=target,
                          dealing=names.get("cardDealingDamage", "fixture_order"))
            yield one("effect", dealer=2, receiver=1)
        elif order:
            for zone in ("current", "support", "old"):
                yield one(zone=zone)
            yield one("effect")
        elif "getHasAmbush" in calls:
            yield one(dealing="fixture_ambush")
            yield one()
            yield one("effect", dealing="fixture_ambush")
        else:
            for amount in (1, 2, 3):
                yield one(dealer=2, receiver=1, receiving="self", amount=amount)
            yield one("effect", dealer=2, receiver=1, receiving="self")
            yield one("counter", dealer=2, receiver=1, receiving="self", amount=2)
            yield one(dealer=2, receiver=1, amount=4)
    elif event == AFTER:
        if "toCard" in names:
            for owner in (1, 2):
                yield one(dealer=3-owner, receiver=owner, receiving=names["toCard"], amount=2)
            yield one(dealer=2, receiver=1)
        elif "GetLocationCardBySide" in calls:
            for damage in (4, 20, 23):
                yield one("effect", dealer=2, receiver=1, receiving="hq", amount=damage, zone="front")
            yield one("effect", dealer=2, receiver=1, receiving="hq", amount=20)
        else:
            for adjacent in (0, 1, 2):
                yield one(dealer=2, receiver=1, receiving="self", adjacent=adjacent)
    elif event == SELF_AFTER:
        yield one("effect")
    elif event == DEAL:
        if "DiscardRandomCardFromHand" in calls or "SpawnCardInHandBySide" in calls and "IsUnit" not in calls:
            for amount in (1, profile["stats"]["defense"]):
                yield one("effect", receiver=1, receiving="self", amount=amount,
                          zone="stock" if "DiscardRandomCardFromHand" in calls else "support")
        elif "ChangeDefense" in calls:
            yield one("effect", receiver=1, receiving="self", amount=1)
            yield one("effect", amount=1)
        else:
            if "Salvage" in profile["keywords"] and data["witness"]:
                yield one(receiving=data["witness"], zone="salvage", amount=1)
            yield one(receiving="fixture_tank", amount=1)
            yield one(amount=2)
            yield one("effect", amount=1)
    elif event == OBSERVE:
        yield one("effect", dealing="fixture_order")
        if order:
            for damage in (3, 10, 13):
                yield one("effect", dealer=2, receiver=1, receiving="hq", zone="hand", amount=damage)
        else:
            yield one(dealer=2, receiver=1, receiving="self", amount=1)
    else:
        yield one("effect", dealer=1, receiver=1, receiving="hq", zone="hand")
        yield one("effect", dealer=2, receiver=1, receiving="hq", zone="hand")
        if order:
            yield one("effect", dealing="self", amount=11)


def plan(names, rows, data):
    scenes = []
    for name in names:
        if name not in data["programs"]:
            continue
        for event in sorted(entries(rows[name])):
            try:
                scenarios = list(_plans(name, event, data))
            except ERRORS as exc:
                data["unsupported"].setdefault(name, {})[event] = str(exc) or "unknown_event"
                continue
            scenes.extend(dict(s, owner=side) for s in scenarios for side in (1, 2))
    return scenes
