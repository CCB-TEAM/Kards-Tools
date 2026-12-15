"""Choose turn stimuli from current entry points, registered listeners, calls and predicates."""
from copy import deepcopy

from .. import alignment, analysis, static_evidence, veteran_profiles, veteran_trials
from ..bytecode import require
from ..damage_contexts import fixtures as common
from ..reveal_contexts.declarations import EVENTS as REVEALS
from ..storage import digest
from . import bindings


END, START = EVENTS = ("OnEndOfTurn", "OnStartOfTurn")
ERRORS = common.ERRORS


def candidates(rows, include_prior=False):
    return sorted(n for n, r in rows.items() if r.get("compiled") and r.get("official_id")
                  and set(EVENTS).intersection(r.get("entries", {}))
                  and (include_prior or not (r.get("executable") or common.entries(r)
                       or set(REVEALS).intersection(r.get("entries", {})))))


def _supplement(name, data, db, rows, reference, hints, helpers, manifest, home):
    """Isolate conflicts that are outside the unsuppressed, stat-only turn path."""
    row = dict(rows[name], steam_build=db["build"])
    raw = analysis.read_record(row, manifest)
    profile = static_evidence.compare_record(row, raw, reference)
    require(profile["reference_pinned"] and profile["base_match"] and not profile["custom_name_indices"]
            and profile["id"] == name and profile["sha256"] == row["sha256"]
            and all(digest(profile[k]) == digest(v) for k, v in row["static"].items())
            and all(db["definitions"][name][k] == v for k, v in profile["stats"].items())
            and db["definitions"][name]["keywords"] == profile["keywords"], "unconfirmed_declaration")
    tags = reference["live"][name]["usedTriggers"]
    require(len(set(tags)) == len(tags) == profile["trigger_count"] == len(profile["trigger_indices"])
            and set(tags) <= row["entries"].keys(), "unbound_registration")
    notes = []
    if profile["differing_fields"]:
        require(profile["differing_fields"] == ["keywords"] and set(row["entries"]) == {START}
                and db["unknown"].get(name) == {"keywords": "legacy_difference"}
                and set(profile["keywords"]) <= {"Shock", "Smokescreen"}, "unconfirmed_keywords")
        notes.append("current_keywords_only")
    if profile["suppression_trigger_indices"]:
        require(set(profile["suppression_trigger_indices"]) <= set(profile["trigger_indices"]),
                "unbound_suppression")
        notes.append("suppression_excluded")
    require(notes, "unconfirmed_declaration")
    pg = analysis.recompile(row, manifest, hints, row["program_sha256"], proofs=data["proofs"], helpers=helpers)
    require(pg["entrypoints"] == row["entries"], "different_program")
    definition, = veteran_trials._definitions({name: profile}, {name: pg}, home)
    data["definitions"][name] = dict(definition, observers=tags)
    data["programs"][name] = pg
    data["staged"][name] = deepcopy(pg)
    data["profiles"][name] = profile
    data["tags"][name] = tags
    data["limits"][name] = notes
    del data["failures"][name]


def prepare(names, rows, db, catalog, helpers, manifest, home):
    data = common.prepare(names, rows, db, helpers, manifest, home)
    data["limits"] = {}
    if data["failures"]:
        ref = static_evidence.load_reference(home)
        index = alignment.load_index(home)[0]
        for key in sorted(data["failures"]):
            try:
                _supplement(key, data, db, rows, ref, index, helpers, manifest, home)
            except ERRORS:
                continue
    profile = data["definitions"]["fixture_infantry"]
    data["definitions"]["fixture_odd"] = dict(profile, id="fixture_odd", stats=dict(profile["stats"], cost=3))
    for faction in sorted({v["stats"]["faction"] for v in data["definitions"].values() if v["choice_targets"]}):
        label = "fixture_air_" + faction.lower()
        plane = data["definitions"]["fixture_fighter"]
        data["definitions"][label] = dict(plane, id=label, stats=dict(plane["stats"], faction=faction))
    keys = [n for n in names if n in data["programs"]]
    needs = {n for n in keys if {"MakeVeteran", "IsVeteran"}.intersection(rows[n].get("dependencies", []))}
    witness = None
    if needs or any("OnOtherCardBecomingVeteran" in rows[n]["entries"] for n in keys):
        audit, profiles, _ = veteran_profiles._inspect(list(rows.values()), catalog, manifest, home)
        for n, result in sorted(audit["results"].items()):
            variant = result["variant"]
            if (not result["identity"] or result["legacy_differences"] or result["variant_trigger_count"]
                    or not (rows[variant].get("is_data_only") or rows[variant].get("compiled"))
                    or profiles[variant]["custom_name_indices"] or profiles[variant]["suppression_trigger_count"]):
                continue
            if n in needs:
                data["veterans"][n] = result
            elif not (witness is None and not result["self_event"] and not result["variant_trigger_count"]
                      and not profiles[n]["custom_name_indices"] and not profiles[n]["suppression_trigger_count"]
                      and set(rows[n].get("entries", {})) <= {"OnMoveToFrontline"}
                      and rows[n].get("compiled") and not profiles[n]["trigger_count"]):
                continue
            if n not in data["programs"]:
                row = dict(rows[n], steam_build=db["build"])
                hints = alignment.load_index(home)[0]
                pg = analysis.recompile(row, manifest, hints, row["program_sha256"],
                                        proofs=data["proofs"], helpers=helpers)
                if pg.get("locals"):
                    continue
                data["programs"][n] = pg
                data["staged"][n] = deepcopy(pg)
                witness = n
            for key in (n, variant):
                if rows[key].get("compiled") and key not in data["programs"]:
                    hints = alignment.load_index(home)[0]
                    pg = analysis.recompile(dict(rows[key], steam_build=db["build"]), manifest, hints,
                                            rows[key]["program_sha256"], proofs=data["proofs"], helpers=helpers)
                    data["programs"][key] = pg
                    data["staged"][key] = deepcopy(pg)
                if key not in data["definitions"]:
                    item, = veteran_trials._definitions({key: profiles[key]}, data["programs"], home)
                    data["definitions"][key] = item
                    data["profiles"][key] = profiles[key]
                    data["tags"][key] = []
            data["veterans"][n] = result
        if witness is None:
            witness = next((n for n in sorted(needs & data["veterans"].keys())
                            if not data["veterans"][n]["self_event"]
                            and not data["profiles"][n]["custom_name_indices"]), None)
    data["veteran_witness"] = witness
    data["witnesses"] = {}
    if keys:
        for n, r in sorted(rows.items()):
            if (not r.get("compiled") or not r.get("official_id") or r["kind"] != "infantry"
                    or r.get("local_events") or r["static"]["keywords"] or r["static"]["trigger_count"]
                    or not r["static"]["reference_match"] or r["static"]["custom_name_indices"]
                    or not set(r["entries"]) <= {"OnMoveToFrontline", "OnSurvivedCombat"}):
                continue
            role = "british" if r["static"]["stats"]["faction"] == "Britain" else "infantry"
            if role in data["witnesses"]:
                continue
            actual = common.prepare([n], rows, db, helpers, manifest, home)
            if n in actual["failures"] or actual["programs"][n].get("locals"):
                continue
            for slot in ("programs", "staged", "profiles", "definitions", "tags", "proofs"):
                if n in actual[slot]:
                    data[slot][n] = actual[slot][n]
            data["witnesses"][role] = n
            if len(data["witnesses"]) == 2:
                break
    data["unbound"] = dict(data["staged"])
    data["tag_sites"] = {}
    for name in keys:
        program, sites = bindings.stage_tags(data["staged"][name])
        if sites:
            data["tag_sites"][name] = sites
            data["staged"][name] = program
    return data


def block(pg, event):
    """Conservative reachability, including saved flow destinations."""
    body = pg["steps"]
    positions = {step["i"]: i for i, step in enumerate(body)}
    stack = [pg["entrypoints"][event]]
    seen = set()
    while stack:
        pc = stack.pop()
        if pc in seen or pc not in positions:
            continue
        seen.add(pc)
        idx = positions[pc]
        step = body[idx]
        if type(step.get("to")) is int:
            stack.append(step["to"])
        if idx+1 < len(body) and step["op"] not in ("jump", "return", "popFlow"):
            stack.append(body[idx+1]["i"])
    return [step for step in body if step["i"] in seen]


def _plans(name, event, data):
    pg = data["programs"][name]
    entries = pg["entrypoints"]
    methods = {s.get("fn") for s in block(pg, event)}
    shared = {s.get("fn") for s in pg["steps"]}
    profile = data["profiles"][name]
    order = profile["stats"]["kind"] == "order"
    usual = 1 if event == END else 2
    require(event in data["tags"][name], "missing_registration")

    def one(pack="empty", *, ending=usual, zone="discard" if order else "support", stimulus="ordinary",
            age=1, slots=9, opposing=11, warmup=0, witness=None, tag=None):
        return dict(name=name, event=event, enabled=True, ending=ending, pack=pack, zone=zone,
                    mode="turn", dealer=0, receiver=0, dealing=None, receiving=None, adjacent=0, choice=-1,
                    stimulus=stimulus, amount=age, slots=slots, opposing=opposing, warmup=warmup,
                    witness=witness, tag=tag)

    if "selectTargetFromHand" in methods:
        for i in range(3):
            yield dict(one(), choice=i)
        yield dict(one(ending=3-usual), choice=0)
        return
    yield one()
    yield one(ending=3-usual, age=0 if order else 1)
    if order:
        if "GiveKreditsBySide" in methods:
            yield one(age=3)
            yield one(stimulus="play", zone="hand", warmup=1)
        elif "IsLocatedInHand" in methods:
            yield one("stock", age=0)
        if (event == END and set(("WhichChooseOne", "GiveImmune")) <= shared and "RemoveImmune" in methods
                and profile["choice_targets"] == [True, True]):
            for option in (0, 1):
                yield dict(one("air", stimulus="play_target", zone="hand",
                               witness="fixture_air_"+profile["stats"]["faction"].lower()), choice=option)
    else:
        if "GetAllCardsOnBoard" in methods or "GetCardsOnBoardBySide" in methods:
            yield one("mixed")
            yield one("full")
        if "Covert" in profile["keywords"]:
            yield one("mixed", stimulus="reveal")
        if "MakeVeteran" in methods and name in data["veterans"]:
            yield one(slots=13)
            yield one(slots=12)
        if "IsVeteran" in methods and name in data["veterans"]:
            yield one("mixed", stimulus="veteran")
        if "GetDeckByside" in methods:
            yield one("navy" if "getHasGameplayTag" in methods else "odd")
        if "PlayCardDirectlyFromHand" in methods and "IsLocatedInHand" in methods:
            for pack, slots in (("empty", 7), ("full", 7), ("empty", 6)):
                yield one(pack, zone="hand", ending=2, slots=slots)
        if "JSON_GetBool" in methods and any(f in pg.get("locals", {}) for f in methods):
            yield one("stock")
        if "OnBeforeStartOfTurn" in entries:
            yield one(ending=2, warmup=1)
        if "OnAfterExtraKreditSlotGain" in entries:
            yield one(stimulus="lose")
            yield one(stimulus="extra")
        if "OnOtherCardBecomingVeteran" in entries and data["veteran_witness"]:
            yield one(stimulus="other_veteran", witness=data["veteran_witness"])
        if "OnOtherCardConverted" in entries:
            yield one(stimulus="convert")
        if {"OnOtherCardDestroyed", "OnOtherCardLeaveBoardOrOwner"} & entries.keys():
            yield one(stimulus="destroy", ending=1, warmup=0)
        if "OnOtherCardLeaveBoardOrOwner" in entries:
            yield one(stimulus="return", ending=1)
        if "OnOtherCardPlayedFromHand" in entries and "infantry" in data["witnesses"]:
            witness = data["witnesses"]["infantry"]
            if name in data["veterans"] and "PinUnit" in take_methods(pg, "OnOtherCardPlayedFromHand"):
                yield one(stimulus="veteran_play", ending=2, witness=witness)
                yield one(stimulus="witness", ending=2, witness=witness)
            if "OnBeforeOtherCardPlayedFromHand" in entries and "getHasGameplayTag" in shared:
                for tag in ("subtype.navy", None):
                    yield one(stimulus="witness", witness=witness, tag=tag)
            else:
                in_hand = "IsLocatedInHand" in take_methods(pg, "OnOtherCardPlayedFromHand")
                yield one(stimulus="witness", witness=witness, warmup=usual-1,
                          zone="hand" if in_hand else "support")
                if in_hand and usual == 2:
                    for side in (1, 2):
                        yield one(stimulus="witness", witness=witness, ending=side, zone="hand")
        if "OnPlayedFromHand" in entries and not profile["select_target"]:
            yield one(stimulus="play", zone="hand", warmup=usual-1)
        if "OnAfterAttack" in entries:
            yield one(stimulus="attack", warmup=usual-1)
        if "didPlayBritishInfantryLastTurn" in methods and {"british", "infantry"} <= data["witnesses"].keys():
            yield one(stimulus="witness", witness=data["witnesses"]["british"], warmup=1)
            yield one(stimulus="witness", witness=data["witnesses"]["british"], ending=1)
            for role in ("british", "infantry"):
                yield one(stimulus="witness", witness=data["witnesses"][role], ending=2)


def take_methods(pg, event):
    return {s.get("fn") for s in block(pg, event)}


def plan(names, data):
    result = []
    for name in names:
        if name not in data["programs"]:
            continue
        for event in EVENTS:
            if event not in data["programs"][name]["entrypoints"]:
                continue
            try:
                scenes = list(_plans(name, event, data))
            except ERRORS as exc:
                data["unsupported"].setdefault(name, {})[event] = str(exc) or "unknown_turn_entry"
                continue
            result.extend(dict(scene, owner=owner) for scene in scenes for owner in (1, 2))
    require(len({digest(s) for s in result}) == len(result), "duplicate_turn_scene")
    return result
