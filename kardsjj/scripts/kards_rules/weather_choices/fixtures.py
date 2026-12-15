"""Bind the selector, in-place reference and turn consumer to current programs, never to card IDs."""
from itertools import product

from .. import alignment, analysis, bytecode, catalog_contexts, flow, inventory, more_helpers, outputs, pool_trials, static_evidence
from ..bytecode import require
from ..choice_sources.evaluator import Query
from ..hand_catalog import fixtures as catalog
from ..name_evidence import _scope
from ..selection_contexts import plans, queries
from ..storage import digest

PLAY, ANSWER, START, END = "OnPlayedFromHand", "OnHandTargetSelected", "OnStartOfTurn", "OnEndOfTurn"
CHOOSER, SELECT, SPAWN = "GetChooseSpawnCards", "selectCardToDraw", "SpawnCardInHandBySide"
LIBRARY = dict(var="cardFunction", scope="instance")
ERRORS = catalog.ERRORS


def matches(row):
    return (catalog.matches(row) and START in row.get("entries", {}) and
            {SELECT, SPAWN, "GetCardFromID", "IsSideActive"} <= set(row.get("dependencies", ())))


def classify(program):
    shape = plans.Shape.from_program(program)
    require(shape.effect and not shape.loop and not shape.target and not shape.local and shape.catalog
            and not shape.board and not shape.live and not shape.deck and not shape.preflag
            and set(program["entrypoints"]) == {PLAY, ANSWER, START}
            and set(program["locals"]) == {CHOOSER}
            and program["local_inputs"][CHOOSER] == []
            and program["local_outputs"][CHOOSER] == ["cards", "markAsSeen", "keepOrder"], "unknown_chain")
    steps = program["steps"]
    answer = flow.reachable(steps, program["entrypoints"][ANSWER])
    later = flow.reachable(steps, program["entrypoints"][START])
    hand = flow.reachable(steps, program["entrypoints"][PLAY])
    require([s["op"] for s in hand] == ["call", "jump", "return"] and hand[0] == shape.call
            and [s["op"] for s in answer] == ["call", "set", "jump", "return"]
            and answer[0]["fn"] == "GetCardFromID" and answer[1]["dst_scope"] == "instance"
            and answer[1]["src"] == dict(var=answer[0]["outs"][0]["slot"], scope="local"),
            "unverified_choice_storage")
    key = answer[1]["dst"]
    require([s["op"] for s in later] == ["call", "set", "set", "jumpIfNot", "call", "set", "return"]
            and later[0]["fn"] == "IsSideActive" and later[4]["fn"] == SPAWN
            and later[4]["args"][1] == dict(var="name", scope="instance", ctx=dict(var=key, scope="instance"))
            and later[5]["dst"] == key and later[5]["dst_scope"] == "instance" and later[5]["src"] == {"none": True}
            and later[3]["to"] == later[-1]["i"], "unverified_reference_consumption")
    uses = list(outputs._uses(steps))
    for fn in (SELECT, SPAWN):
        func, = (s for s in steps if s.get("fn") == fn)
        slot, = func["outs"]
        require(uses.count(slot["slot"]) == 1,
                "consumed_action_output")
    query = program["locals"][CHOOSER]
    call, = (s for s in query if s.get("fn") == catalog.ACTIVE)
    require(call["args"][:2] == [dict(bool=True), dict(bool=True)], "incomplete_weather_scope")
    tests = []
    for s in query:
        if s.get("fn") == "getHasGameplayTag":
            arg = s["args"][0]
            label, = arg["array"]
            require(arg["struct"] == "/Script/GameplayTags.GameplayTag" and label["name"].startswith("subtype."),
                    "unconfirmed_tag")
            tests.append(label["name"])
    require(len(set(tests)) == len(tests) == 4, "unknown_tier_count")
    return shape, dict(play=hand[0]["i"], entry=answer[0]["i"], start=later[0]["i"], field=key, labels=tests,
                       spawn=later[4]["i"], selector=call["i"], query_sha256=digest(query))


def targets_for(name, active, facts):
    scenes = active["groups"][name]["cases"]
    offers = {tuple(t["observed"]["names"]) for t in scenes}
    require(offers and all(len(set(names)) == len(names) == 3 for names in offers), "incomplete_tiers")
    selected = set().union(*offers)
    labels = active["labels"]["labels"]
    tag, *levels = facts["labels"]
    for option in offers:
        for key in option:
            require(key in labels[tag] and sum(key in labels[l] for l in levels) == 1
                    and active["tag_fields"][key]["status"] == "same_count", "invalid_weather_candidate")
        require(all(sum(key in labels[l] for key in option) == 1 for l in levels), "wrong_tier_filter")
    return selected


def slot_scope(rows, fields, manifest):
    """Only under the local lexical-order hypothesis, both subtype.* names
    must sort after the card_* asset name. This does not identify either tag.
    """
    details, unknown = {}, []
    for key, record in sorted(fields.items()):
        if record["status"] == "layout_unknown":
            unknown.append(key)
            continue
        if len(record["slots"]) < 2:
            continue
        item = rows[key]
        body = analysis.read_record(item, manifest)
        profile = static_evidence.parse_record(item, body)
        anchors, slots = _scope._layout(body, item, profile, bytecode.decode(body))
        asset = max(anchors)
        require(anchors[asset].startswith("card_") and slots == record["slots"]
                and profile["sha256"] == item["sha256"] == record["sha256"], "changed_tag_bounds")
        details[key] = dict(blueprint=min(anchors), asset=asset, local_slots=slots,
                            after_asset=sum(i > asset for i in slots), sha256=record["sha256"])
    return dict(examined=len(rows), multiple_slots=details, unknown=unknown,
                possible=[k for k, d in details.items() if d["after_asset"] >= 2],
                assumption="within_asset_lexical_order", label_verified=False, partition_verified=False)


def stress(scene, proof, db, scopes, labels, fields, program, facts):
    """Bound the old-label hypothesis independently of its observed output."""
    def ranges(case):
        return [[d["low"], d["high"]] for d in case["draws"]]

    unknown = sorted(proof["unresolved"])
    possible = [n for n in unknown if fields[n]["status"] == "layout_unknown" or len(fields[n]["slots"]) >= 2]
    cleared = {label: set(cards)-set(unknown) for label, cards in labels.items()}
    choices = []
    category, *tiers = facts["labels"]
    # A single installed tag slot cannot simultaneously name a type and a tier.
    for key, label in product(possible, tiers):
        hypothetical = {t: values | ({key} if t in (category, label) else set()) for t, values in cleared.items()}
        trial = Query(program, scene, db, scopes, dict(labels=hypothetical, unknown=set())).evaluate()
        choices.append(dict(id=key, label=label, observed_sha256=digest(trial["observed"]), ranges=ranges(trial),
                            changed=trial["observed"] != proof["observed"]))
    return dict(unresolved=unknown, possible=possible, observations=choices, label_verified=False,
                old_label_sensitive=bool(proof["stress"] and proof["stress"]["changes_output"]),
                ranges=ranges(proof), range_change=any(c["ranges"] != ranges(proof) for c in choices),
                limited_change=any(c["changed"] for c in choices))


def prepare(names, rows, db, seed, helpers, home, manifest):
    rows = {k: dict(r, steam_build=db["build"]) for k, r in rows.items() if k in db["definitions"]}
    index, stamp = alignment.load_index(home)
    ref = static_evidence.load_reference(home)
    require(stamp == more_helpers.IR_DIGEST and ref["pinned"] and db["build"] == inventory._build(manifest),
            "changed_reference")
    alternate, scopes, other, differences = catalog.alternatives(rows, db, manifest)
    programs, profiles, subscriptions, failures, shapes, facts = {}, {}, {}, {}, {}, {}

    def load(key):
        if key in programs:
            return programs[key]
        row = rows[key]
        require(row["compiled"] and row["identity_kind"] == "named" and row["official_status"] == "matched"
                and row["official_id"] == db["definitions"][key]["official_id"], "unknown_card")
        body = analysis.read_record(row, manifest)
        p = static_evidence.compare_record(row, body, ref)
        require(p["id"] == key and row["category"] == "spawnable" and p["stats"]["kind"] == "order"
                and p["reference_match"] and p["reference_pinned"] and p["sha256"] == row["sha256"]
                and all(digest(p[k]) == digest(v) for k, v in row["static"].items())
                and all(db["definitions"][key][k] == v for k, v in p["stats"].items()), "changed_order")
        pg = analysis.recompile(row, manifest, index, row["program_sha256"], helpers=helpers)
        tags = ref["live"][key]["usedTriggers"]
        require(pg["entrypoints"] == row["entries"] and digest(pg) == row["program_sha256"]
                and len(tags) == len(set(tags)) == p["trigger_count"] == len(p["trigger_indices"])
                and set(tags) <= pg["entrypoints"].keys() and not p["suppression_trigger_count"]
                and not ref["live"][key]["suppressionExceptionTriggers"]
                and not any(p[k] for k in ("innate_abilities", "heavy_armor", "target_tax", "cipher", "keywords")),
                "unknown_subscription")
        subscriptions[key] = tags
        programs[key], profiles[key] = pg, p
        return pg

    for name in names:
        try:
            pg = load(name)
            require(rows[name]["cost"] == 0 and subscriptions[name] == [START]
                    and set(profiles[name]["custom_name_indices"]) <= {"119"}, "unknown_hand_observer")
            shapes[name], facts[name] = classify(pg)
        except ERRORS as exc:
            failures[name] = str(exc) if isinstance(exc, ValueError) else "unknown_weather_program"
    checks = []
    if not shapes:
        return dict(trials=[], failures=failures, programs=programs, facets=[], differences=differences)
    sources = {n: programs[n] for n in shapes}
    projected = pool_trials._checked(db)
    for pool, scope in ((db, scopes), (alternate, other)):
        query_items = [dict(e, reserved=pool["definitions"][e["id"]]["reserved"]) for e in projected]
        checks.append(catalog._queries(seed, query_items, rows, pool, scope, sources, home, manifest))
    require(checks[0]["tag_sha256"] == checks[1]["tag_sha256"], "inconsistent_tag_inputs")
    scope_check = slot_scope(rows, checks[0]["tag_fields"], manifest)
    in_scope = set(scope_check["possible"] + scope_check["unknown"])
    basic = next(n for n, r in sorted(rows.items()) if r.get("is_data_only") and r.get("category") == "active"
                 and r["static"]["stats"]["kind"] == "infantry" and not n.endswith("_vet")
                 and not any(r["static"][k] for k in ("trigger_count", "suppression_trigger_count", "custom_name_indices",
                                                       "keywords", "innate_abilities", "differing_fields")))
    needed = {basic}
    trials = []
    for n, shape in shapes.items():
        try:
            selected = targets_for(n, checks[0], facts[n])
            require(selected == targets_for(n, checks[1], facts[n]), "different_projection")
            require(selected <= in_scope, "contradicted_tag_order")
            for key in sorted(selected):
                load(key)
                require(not profiles[key]["custom_name_indices"] and set(subscriptions[key]) <=
                        {END, "OnAfterOtherCardAttacks"}, "unknown_continuation")
            scene = dict(id=n, owner=1, faction="Britain", seed=seed, mode="normal")
            proof = plans.group_scene(checks[0]["groups"][n], scene)
            facts[n].update(dependencies=sorted(selected), uncertainty=stress(
                proof["scene"], proof, db, scopes, checks[0]["labels"]["labels"], checks[0]["tag_fields"],
                programs[n], facts[n]))
            risk = facts[n]["uncertainty"]
            risk["possible_if_ordered"] = sorted(in_scope.intersection(risk["possible"]))
            risk["slot_scope_sha256"] = digest(scope_check)
            needed.update({n} | selected)
            trials.extend(cases(n, seed, basic))
        except ERRORS as exc:
            failures[n] = str(exc) if isinstance(exc, ValueError) else "unknown_selection"
    entries, lookups, ir, issues = catalog_contexts._projection(db, rows, programs, needed)
    for e in entries:
        k = e["id"]
        e["observers"] = subscriptions[k] if k in ir else []
    require(not issues[basic] and all(set(issues[k]) <= {"unknown_trigger_registration", "unknown_custom_name"}
            and k in ir and k in lookups for k in needed if k != basic), "incomplete_projection")
    second = [dict(e, reserved=alternate["definitions"][e["id"]]["reserved"]) for e in entries]
    replays = []
    for pool, scope, ev in zip((db, alternate), (scopes, other), checks, strict=True):
        replay = queries.Replay(dict(pool, selection_profiles=lookups), programs, ev, ev["labels"])
        replay.scopes = scope
        replays.append(replay)
    return dict(trials=trials, failures=failures, programs=programs, facets=checks, differences=differences,
                subscriptions=subscriptions, ir=ir, entries=entries, alternate=second, witness=basic,
                replays=replays, shapes=shapes, facts=facts, issues=issues, slot_scope=scope_check)


def cases(key, seed, basic):
    for owner in (1, 2):
        markers = [dict(id=100*team+i, name=basic, owner=team, location=team, slot=i)
                   for team in (owner, 3-owner) for i in range(2)]
        base = dict(id=key, owner=owner, faction="Britain", other="Japan", seed=seed, markers=markers,
                    credits=0, flag=None, target=None, local=False, mode="normal")
        for first, second in product(range(3), repeat=2):
            yield dict(base, picks=[first, second])
        yield dict(base, mode="decline", picks=[-1, -1])
        yield dict(base, mode="full", picks=[0, 1], markers=markers + [
            dict(id=333+i, name=basic, owner=owner, location=owner+2, slot=i) for i in range(8)])


def arms(scene):
    yield dict(scene, variant="native")
    if scene["mode"] == "decline":
        return
    yield dict(scene, variant="skip_all")
    if scene["mode"] == "full":
        return
    yield dict(scene, variant="skip_last")
    yield dict(scene, variant="skip_turn")
    yield dict(scene, variant="single", picks=scene["picks"][-1:])
