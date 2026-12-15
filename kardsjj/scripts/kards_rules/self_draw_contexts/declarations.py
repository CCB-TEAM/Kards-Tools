"""Find self-on-arrival programs and affected deck-top observers in current, matched exports."""
from collections import Counter

from .. import alignment, flow, kernel_bridge, more_helpers, outputs, pool, static_evidence, veteran_trials
from ..bytecode import require
from ..draw_contexts import declarations as hand
from ..draw_contexts.declarations import CREATE, ERRORS, PLAYED, _find, _inspect, check_source
from ..storage import digest

DRAW = "OnCardDrawnFromDeck"
SPAWN = "OnCardSpawnedInHand"
DECK = "OnAfterDeckChanged"
BLOCK = "BlockCardFromBeingPlayedFromHand"
EVENTS = (DRAW, SPAWN, DECK)
ADD, REMOVE = "AddCustomGameplayTag", "RemoveCustomGameplayTag"
TAG = "subtype.navy"
COPY = "suppressionException"


def _witnesses(rows, stage):
    # Active real units span both sides of the operation-cost threshold and the threshold itself.
    def unit(amount):
        return _find(rows, stage, lambda r, p: r.get("is_data_only") and not r["id"].endswith("_vet")
                     and p["stats"]["operation_cost"] == amount and not p["heavy_armor"]
                     and 0 < p["stats"]["cost"] <= 12 and not p["innate_abilities"]
                     and set(p["keywords"]) <= {"Blitz"},
                     lambda m: not m["tags"] and not m["code"])
    return {str(i): unit(i) for i in (2, 3, 4)}


def _bind(event, m, witnesses, prior):
    p = m["code"]
    entry = p["entrypoints"][event]
    scope = flow.scope(p, event)
    methods = set(scope["functions"])
    require(scope["complete"] and not m["exceptions"], "incomplete_entry")
    steps = flow.reachable(p["steps"], entry)
    tag, copy, required = None, None, []
    if event == DECK:
        require(event in m["tags"] and {ADD, REMOVE, "GetDeckByside"} <= methods, "unknown_deck_callback")
        tag = TAG
        for fn in (ADD, REMOVE):
            s, = (s for s in steps if s.get("fn") == fn)
            require(s["args"][0] == dict(struct="/Script/GameplayTags.GameplayTag", array=[dict(name=tag)])
                    and s["args"][1] == dict(var="affectedCardID", scope="instance"), "unverified_tag")
        require(m["profile"]["stats"]["kind"] in ("infantry", "order"), "unsupported_deck_observer")
        kind, required = "tag", list(witnesses.values())
    elif "ChangeKreditCost" in methods:
        require({"GetAllUnitsOnBoard", "getTotalOperationCost", "IsLocatedInHand", "isBuffedByCard"}
                <= methods and not m["profile"]["select_target"], "unknown_cost_condition")
        kind, required = "cost", list(witnesses.values())
    elif "GetCardsPlayedFromHandThisTurn" in methods:
        require(PLAYED in m["tags"] and BLOCK in p["locals"] and not p["local_inputs"][BLOCK]
                and p["local_outputs"][BLOCK] == ["blocked", "reason", "reasonParam1", "reasonParam2"]
                and {"IsSameSideUnit", "GetCardFromID", "IsLocatedInHand"} <= methods, "unknown_play_guard")
        kind, required = "guard", [prior]
    elif event in (SPAWN, CREATE) and {"JSON_SetBool", "JSON_GetBool", "GetAllCards", "PersistCustomFields"} <= methods:
        require(CREATE in m["tags"] and SPAWN in p["entrypoints"] and CREATE in p["entrypoints"]
                and all(s["args"][1] == dict(str=COPY) for s in steps if s.get("fn") in ("JSON_SetBool", "JSON_GetBool")),
                "unknown_copy_guard")
        kind, copy = "copy", COPY
    else:
        raise ValueError("unsupported_arrival_conditions")
    require(all(required), "missing_matched_witness")
    for body in (p["steps"], *p.get("locals", {}).values()):
        uses = Counter(outputs._uses(body))
        for s in body:
            if s.get("fn") not in (ADD, REMOVE, "ChangeKreditCost", "JSON_SetInt", "JSON_SetBool"):
                continue
            output, = s["outs"]
            require(output["param"] == len(s["args"])-1 and uses[output["slot"]] == 1
                    and s["args"][-1] == dict(var=output["slot"], scope="local"), "output_consumed")
    return dict(event=event, entry=entry, scope=scope, kind=kind, tag=tag, copy_key=copy,
                required=required, local=False, sha256=digest(p),
                opaque="customName1" if m["profile"]["custom_name_indices"] else None)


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
        current = set(row.get("entries", ()))
        legacy = set(index.get(key, {}).get("entrypoints", ()))
        if current.intersection(EVENTS) and row.get("compiled"):
            candidates[key] = [k for k in EVENTS if k in current]
            if {CREATE, SPAWN} <= current:
                candidates[key].append(CREATE)
        elif legacy.intersection(EVENTS):
            history[key] = sorted(legacy.intersection(EVENTS))
    if targets is None:
        targets = [n for n in candidates if not rows[n].get("executable")]
    names = sorted(kernel_bridge._explicit_names(targets, seed))
    require(len(names) == len(set(names)), "duplicate_source")
    models, tested, failed, gaps = {}, {}, {}, {}

    def stage(key):
        if key not in models:
            models[key] = _inspect(key, rows, db, index, ref, manifest, helpers)
        return models[key]

    chosen = _witnesses(rows, stage)
    prior = hand._witnesses(rows, stage, helpers)[1].get(hand.DRAW, {}).get("name")
    keep = set()
    for n in names:
        events = {}
        for k in candidates.get(n, []):
            try:
                desc = _bind(k, stage(n), chosen, prior)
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
                profiles=profiles, programs=programs, definitions=definitions, witnesses=chosen, prior=prior,
                categories={n: rows[n]["category"] for n in keep})


def scenes(prepared):
    witnesses = prepared["witnesses"]
    for name, group in prepared["tested"].items():
        for event, desc in group["events"].items():
            kind = desc["kind"]
            unit = prepared["profiles"][name]["stats"]["kind"] != "order"
            labels = {
                "cost": ["threshold", "below", "above", "opponent", "empty", "full"],
                "guard": ["played", "empty", "full"],
                "copy": ["marked", "unmarked", "opponent", "none"],
                "tag": ["single", "twice", "opponent", "full", "unprimed", "hand" if unit else "expired"],
            }[kind]
            if event == DRAW and kind == "cost":
                labels.append("opening")
            for case in labels:
                for side in (1, 2):
                    team = 3-side if case == "opponent" else side
                    witness, parent = None, None
                    zone, entered = 0, -1
                    if kind == "cost" and case != "empty":
                        witness = witnesses[dict(below="2", above="4").get(case, "3")]
                    if kind == "guard" and case != "empty":
                        witness = parent = prepared["prior"]
                    if kind == "copy" and case != "none":
                        witness = name
                    if kind == "tag":
                        zone = side+2 if case == "hand" else side+4 if unit else 8
                        entered = 6 if case == "expired" else -1 if case == "hand" else 8
                    yield dict(name=name, event=event, case=case, owner=side, actor=team if event == DECK else side,
                               active=side, subject={DRAW: 7 if parent else 6, DECK: 31, SPAWN: 9001, CREATE: 9001}[event],
                               zone=zone, entered=entered, team=team, parent=parent, witness=witness,
                               marked=kind == "copy" and case in ("marked", "opponent"), tag=desc["tag"],
                               copy_key=desc["copy_key"], opaque=desc["opaque"], muted=False,
                               count=2 if case == "twice" else 1, opening=case == "opening", full=case == "full",
                               prime=kind == "tag" and case not in ("unprimed", "hand"),
                               deck=list(witnesses.values()) if event == DECK else [])
