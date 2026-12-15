"""A declaration-based selector family with independently checked conditional menus."""
from itertools import product

from .. import alignment, analysis, bytecode, catalog_contexts, flow, inventory, more_helpers, outputs, pool_trials
from .. import static_evidence
from ..bytecode import require
from ..choice_sources.evaluator import Query
from ..hand_catalog import fixtures as catalog
from ..name_evidence import _scope
from ..selection_contexts import plans, queries
from ..storage import digest

PLAY, ANSWER = "OnPlayedFromHand", "OnHandTargetSelected"
SELECT, ACTIVE, CHOOSE = "selectCardToDraw", "GetAllActiveStaticCards", "GetChooseSpawnCards"
DEVELOP, CUSTOM = "ability.develop", "CustomAbilityAdd"
ERRORS = catalog.ERRORS


def matches(row):
    methods = set(row.get("dependencies", ()))
    return (PLAY in row.get("entries", {}) and {SELECT, ACTIVE} <= methods and
            not {"SpawnCardInHandBySide", "MoveCardToTopOfOwnersDeck", "ChangeOperationCost"}.intersection(methods))


def classify(pg):
    shape = plans.Shape.from_program(pg)
    require(shape.call and shape.catalog and not any((shape.effect, shape.preflag, shape.local, shape.target,
            shape.live, shape.deck, shape.remaining, shape.faction)) and set(pg["locals"]) == {CHOOSE},
            "complex_order")
    play = flow.reachable(pg["steps"], pg["entrypoints"][PLAY])
    functions = [s["fn"] for s in play if s.get("fn")]
    require(play[0] == shape.call and functions in ([SELECT], [SELECT, "GetLocationCardBySide", CUSTOM])
            and bool(shape.loop) is (ANSWER in pg["entrypoints"]), "unknown_delivery_chain")
    uses = list(outputs._uses(pg["steps"]))
    for step in pg["steps"]:
        if step.get("fn") in (SELECT, "JSON_SetBool", CUSTOM):
            slot, = step["outs"]
            require(uses.count(slot["slot"]) == 1, "consumed_reply")
    query = pg["locals"][CHOOSE]
    tests = [s["args"][0]["array"][0]["name"] for s in query if s.get("fn") == "getHasGameplayTag"]
    require(len(tests) <= 1 and (not tests or tests[0].startswith("subtype."))
            and not any(s.get("fn") == "RandomIntFromRangeWithStream" for s in query), "unknown_catalog_filter")
    family = "board" if shape.board else "repeat" if shape.loop else "hq" if CUSTOM in functions else "single"
    return shape, dict(entry=shape.call["i"], callback=pg["entrypoints"].get(ANSWER),
                       family=family, board=shape.board, flag=shape.loop,
                       label=tests[0] if tests else None, query_sha256=digest(query))


def subjects(cards):
    return {r["id"] for r in cards if r.get("official_id") and r.get("compiled") and r.get("grade") == "red"
            and not r.get("executable") and matches(r)}


def _bounds(rows, metadata, manifest):
    result = {}
    for name, field in metadata.items():
        if field["status"] in ("same_count", "empty"):
            continue
        if field["status"] == "layout_unknown":
            result[name] = None
            continue
        item = rows[name]
        body = analysis.read_record(item, manifest)
        profile = static_evidence.parse_record(item, body)
        anchors, slots = _scope._layout(body, item, profile, bytecode.decode(body))
        asset = max(anchors)
        require(anchors[asset].startswith("card_") and slots == field["slots"]
                and profile["sha256"] == item["sha256"] == field["sha256"], "unbound_tag_order")
        result[name] = dict(asset=asset, slots=slots, possible=any(i > asset for i in slots),
                            sha256=field["sha256"])
    return result


def _replay(pool, profiles, programs, ev, scopes):
    replay = queries.Replay(dict(pool, selection_profiles=profiles), programs, ev, ev["labels"])
    replay.scopes = scopes
    return replay


def _alternative(key, label, extra, ev, program, pool, scope):
    # This reference path is Python-only. The engine runs the changed
    # template predicate separately during PlayCard, never on live objects.
    labels = dict(ev["labels"]["labels"])
    labels[label] = labels[label] | set(extra)
    hypothesis = dict(labels=labels, unknown=ev["labels"]["unknown"])
    modified = []
    for base in ev["groups"][key]["cases"]:
        case = base["scene"]
        calculated = Query(program, case, pool, scope, hypothesis).evaluate()
        calculated.update(null_list=calculated["output"]["names"] is None,
                          scene=case, trace_sha256=digest(["python_alternate", calculated, case]))
        modified.append(calculated)
    return dict(groups={key: dict(cases=modified)}, labels=hypothesis)


def _offered(group, scene, repeat):
    first = plans.group_scene(group, scene)
    initial, end, _ = plans.ordered(first)
    options = [initial[:3]]
    if repeat:
        later = plans.group_scene(group, scene, True)
        second, _, _ = plans.ordered(dict(later, end=end))
        options.append(second[:3])
    require(all(len(cards) == len({key for key, _ in cards}) == 3 and all(v == 0 for _, v in cards)
                for cards in options), "unbound_offer_identity")
    return [[name for name, _ in cards] for cards in options]


def cases(name, meta, seed, basic):
    control = meta.get("boundary_index", 0)
    for owner in (1, 2):
        markers = []
        if meta["board"]:
            markers.append(dict(id=56, name=meta["witness"], owner=owner, location=owner+4, slot=1))
        base = dict(id=name, owner=owner, faction="Britain", other="Japan", seed=seed, markers=markers,
                    credits=meta["cost"], flag=None, target=None, local=False, hand=False)
        for picks in product(range(3), repeat=2 if meta["flag"] else 1):
            yield dict(base, mode="normal", picks=list(picks))
        yield dict(base, mode="insufficient", picks=[], credits=meta["cost"]-1)
        if meta["flag"]:
            full = [dict(id=333+i, name=basic, owner=owner, location=owner+2, slot=i) for i in range(8)]
            yield dict(base, mode="last_slot", picks=[control], markers=markers + full)
        if meta["board"]:
            yield dict(base, mode="bare", picks=[control], markers=[])
            yield dict(base, mode="other_side", picks=[control], markers=[
                dict(m, owner=3-owner, location=7-owner) for m in markers])
            yield dict(base, mode="other_tag", picks=[control], markers=[dict(m, name=basic) for m in markers])


def arms(scene, meta):
    base = dict(scene, variant="original", enabled=True, label=None, extra=[])
    yield "native", base
    if scene["mode"] != "normal":
        if scene["mode"] == "last_slot":
            yield "typed", dict(base, variant="low")
        return
    yield "decline", dict(base, picks=[-1])
    if meta["flag"]:
        yield "muted", dict(base, enabled=False, picks=scene["picks"][:1])
        yield "typed", dict(base, variant="low")
    if meta["extra"] and not any(scene["picks"]):
        altered = dict(base, label=meta["label"], extra=meta["extra"])
        yield "altered", altered
        if meta["flag"]:
            yield "altered_typed", dict(altered, variant="low")


def _observers(key, pg, fields, legacy):
    if not fields["trigger_count"] and not fields["suppression_trigger_count"]:
        return []
    match = legacy.get(key)
    if not match or not pg:
        return None
    events = match["usedTriggers"]
    if not (len(events) == len(set(events)) == fields["trigger_count"] == len(fields["trigger_indices"])
            and set(events) <= pg["entrypoints"].keys() and not fields["suppression_trigger_count"]
            and not match["suppressionExceptionTriggers"]):
        return None
    return events


def prepare(names, rows, db, seed, helpers, home, manifest):
    rows = {n: dict(r, steam_build=db["build"]) for n, r in rows.items() if n in db["definitions"]}
    index, stamp = alignment.load_index(home)
    ref = static_evidence.load_reference(home)
    require(stamp == more_helpers.IR_DIGEST and ref["pinned"] and db["build"] == inventory._build(manifest),
            "unconfirmed_kernel")
    other, scope, alt, differences = catalog.alternatives(rows, db, manifest)
    programs, signatures, shapes, predicates, failures = {}, {}, {}, {}, {}

    def load(n):
        item = rows[n]
        fields = static_evidence.compare_record(item, analysis.read_record(item, manifest), ref)
        require(item["official_status"] == "matched" and item["identity_kind"] == "named"
                and fields["id"] == n and fields["sha256"] == item["sha256"]
                and all(digest(fields[k]) == digest(v) for k, v in item["static"].items()), "stale_profile")
        if item["compiled"]:
            pg = analysis.recompile(item, manifest, index, item["program_sha256"], helpers=helpers, proofs=signatures)
            require(digest(pg) == item["program_sha256"] and pg["entrypoints"] == item["entries"], "stale_program")
            programs[n] = pg

    for key in names:
        try:
            load(key)
            r = rows[key]
            require(0 < r["cost"] <= 12 and r["static"]["stats"]["kind"] == "order", "unpriced_source")
            shape, facts = classify(programs[key])
            facts.update(cost=r["cost"], wait=r["static"]["wait_for_hand_target"])
            predicates[key], shapes[key] = facts, shape
        except ERRORS as exc:
            failures[key] = str(exc) or "invalid_delivery_source"
    if not shapes:
        return dict(trials=[], programs=programs, predicates=predicates, failures=failures, differences=differences)
    basic = next(n for n, r in sorted(rows.items()) if r.get("is_data_only") and r["category"] == "active"
                 and r["static"]["stats"]["kind"] == "infantry" and not n.endswith("_vet")
                 and not any(r["static"][k] for k in ("trigger_count", "suppression_trigger_count", "custom_name_indices",
                                                       "keywords", "innate_abilities", "differing_fields")))
    projected = pool_trials._checked(db)
    pools, groups, trials, needed, altered = [(db, scope), (other, alt)], [], [], {basic}, [{}, {}]
    subjects = {n: programs[n] for n in shapes}
    for pool, scopes in pools:
        entries = [dict(e, reserved=pool["definitions"][e["id"]]["reserved"]) for e in projected]
        groups.append(catalog._queries(seed, entries, rows, pool, scopes, subjects, home, manifest))
    require(groups[0]["tag_sha256"] == groups[1]["tag_sha256"], "changed_runtime_tags")
    bounds = _bounds(rows, groups[0]["tag_fields"], manifest)
    labels = groups[0]["labels"]["labels"]
    for key, shape in shapes.items():
        try:
            facts = predicates[key]
            require(key in labels[DEVELOP] and groups[0]["tag_fields"][key]["status"] == "same_count",
                    "missing_completion")
            if shape.board:
                facts["witness"] = next(n for n in sorted(labels[shape.board]) if n in rows and
                    n not in bounds and rows[n]["compiled"] and rows[n]["category"] == "active"
                    and db["definitions"][n]["is_unit"] and not rows[n]["static"]["trigger_count"])
                needed.add(facts["witness"])
            unknown = sorted({k for g in groups for case in g["groups"][key]["cases"] for k in case["unresolved"]})
            extra = [n for n in unknown if (bounds[n] is None or bounds[n]["possible"])
                     and n not in labels[facts["label"]]]
            facts.update(unknown=unknown, extra=extra, label_verified=False)
            exemplar = next(cases(key, facts, seed, basic))
            for side, (pool, scopes) in enumerate(pools):
                baseline = groups[side]
                menus = _offered(baseline["groups"][key], exemplar, bool(shape.loop))
                needed.update(k for menu in menus for k in menu)
                facts[("official", "client")[side]] = menus
                if extra:
                    model = _alternative(key, facts["label"], extra, baseline, programs[key], pool, scopes)
                    altered[side][key] = model
                    changed = _offered(model["groups"][key], exemplar, bool(shape.loop))
                    facts[("altered_official", "altered_client")[side]] = changed
                    needed.update(k for menu in changed for k in menu)
            needed.add(key)
        except ERRORS as exc:
            failures[key] = str(exc) or "invalid_delivery_fixture"
    failed = set()
    for n in sorted(needed-programs.keys()):
        try:
            load(n)
        except ERRORS:
            failed.add(n)
    entries, profiles, ir, issues = catalog_contexts._projection(db, rows, programs, needed)
    registrations = {}
    for e in entries:
        n = e["id"]
        e["observers"] = []
        if n not in needed:
            continue
        if n in failed:
            issues[n].append("stale_delivery_dependency")
        registered = _observers(n, programs.get(n), rows[n]["static"], ref["live"])
        if registered is not None:
            e["observers"] = registrations[n] = registered
            if "unknown_trigger_registration" in issues[n]:
                issues[n].remove("unknown_trigger_registration")
    require(not issues[basic], "invalid_hand_marker")
    for name, meta in predicates.items():
        if name in failures:
            continue
        # Only the capacity and board controls use this index. Always retain
        # all three real choices (and all nine ordered pairs) with their gaps.
        candidates = zip(meta["official"][0], meta["client"][0], strict=True)
        meta["boundary_index"] = next((i for i, (a, b) in enumerate(candidates) if not issues[a] and not issues[b]), 0)
        trials.extend(cases(name, meta, seed, basic))
    second = [dict(e, reserved=other["definitions"][e["id"]]["reserved"]) for e in entries]
    replays = []
    for i, (pool, scopes) in enumerate(pools):
        engine = {None: _replay(pool, profiles, programs, groups[i], scopes)}
        for key, ev in altered[i].items():
            engine[key] = _replay(pool, profiles, programs, ev, scopes)
        replays.append(engine)
    return dict(trials=trials, programs=programs, predicates=predicates, failures=failures, differences=differences,
                shapes=shapes, entries=entries, alternate=second, ir=ir, issues=issues, registrations=registrations,
                facets=groups, replays=replays, basic=basic, signatures=signatures, bounds=bounds)
