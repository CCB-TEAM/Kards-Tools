"""Only promote a complete mirrored matrix, never an inferred weather menu."""
from ..bytecode import require
from ..selection_contexts.queries import equal
from ..storage import digest
from . import fixtures as fx, replay


LIMITS = dict(eligible=False, effect_verified=False, output_verified=False, live_verified=False,
              automatic_play_verified=False, label_verified=False, subscription_verified=False,
              explicit_play_from_hand=True, selection_count_verified=False, counterOnly=False)


def _scene(trial):
    return dict(trial, name=trial["id"], event=fx.ANSWER)


def _stamp(sample):
    return digest([sample[k] for k in ("scene", "target", "experiment", "settlement")])


def _basis(sample):
    result = sample["settlement"]
    # The raw isolated trace embeds the absolute side. Compare its replayed
    # program counters, cursor and menu instead, retaining both raw hashes.
    queries = [{k: v for k, v in q.items() if k != "isolated_trace_sha256"} for q in result["choices"]]
    return digest([sample["target"], sample["scene"]["picks"], sample["scene"]["mode"],
                   result["payment"], queries, result["selected"],
                   [[k, v["held"], v["saved"], v["active_turns"], v["pc_sha256"], v["end_guards"],
                     [(d["turn"], d["selected"], d["created"], d["name"], d["slot"], d["received"])
                      for d in v["deliveries"]]] for k, v in sorted(result["arms"].items())]])


def assess(scene, experiments, data):
    key = scene["id"]
    facts = data["facts"][key]
    source = dict(name=key, event=fx.ANSWER, source=31, selector=fx.SELECT, trigger=fx.START,
                  program_sha256=digest(data["programs"][key]),
                  **{k: facts[k] for k in ("play", "entry", "start", "field", "spawn", "query_sha256")})
    sample = dict(scene=_scene(scene), target=source, issues=[], checked=False, negative_verified=False,
                  transition_observed=False, accepted=False, grade="red", settlement={}, experiment=[], **LIMITS)
    try:
        variants = list(fx.arms(scene))
        checks = [[digest(run) for run in batch] for batch in experiments]
        sample["experiment"] = checks
        require(len(checks) == 4 and all(row == checks[0] for row in checks), "different_weather_results")
        results = []
        for side in (0, 1):
            batch = experiments[2*side]
            results.append([replay.verify(t, run, data, side) for t, run in zip(variants, batch, strict=True)])
        equal(*results, "different_weather_projection")
        primary = results[0][0]
        receipts = {r["variant"]: {k: v for k, v in r.items() if k not in ("choices", "selected", "payment")}
                    for r in results[0]}
        for part in results[0]:
            single = part["variant"] == "single"
            equal(part["choices"], primary["choices"][:part["requests"]], "different_control_menu")
            equal(part["payment"], primary["payment"], "different_control_cost")
            selected = primary["selected"]
            if single:
                selected = [dict(selected[-1], created_id=7001)]
            equal(part["selected"], selected, "different_control_pick")
        positive = scene["mode"] == "normal"
        settlement = dict(arms=receipts, payment=primary["payment"], choices=primary["choices"],
                          selected=primary["selected"], scope="explicit_play_from_hand",
                          dependencies=facts["dependencies"], conditional_on_labels=True,
                          uncertainty=facts["uncertainty"], alternate_matched=True)
        sample.update(settlement=settlement, checked=positive, negative_verified=not positive,
                      transition_observed=positive)
        sample["record_sha256"] = _stamp(sample)
    except fx.ERRORS as exc:
        sample["issues"] = [str(exc) or "unverified_weather_context"]
    return sample


def _receipt(scene, picks, catalog, arm, selected, version):
    owner, mode = scene["owner"], scene["mode"]
    skip = version == "skip_all" or mode == "decline"
    single, delayed = version == "single", version == "skip_turn"
    require(arm["variant"] == version and arm["requests"] == (1 if single else 2)
            and arm["steps"] > 0 and arm["programs"] > 0 and arm["end_guards"] >= 0
            and all(len(arm[k+"_sha256"]) == 64 for k in ("raw", "pc", "pins", "windows", "turns")),
            "missing_weather_trace")
    saved = [] if mode == "decline" else ([None, None] if skip else
            ([7001] if single else [7001, 7001 if version == "skip_last" else 7002]))
    equal(arm["saved"], saved, "wrong_reply_winner")
    winner = saved[-1] if saved else None
    equal(arm["held"], [winner]*(4 if delayed else 2)+[None]*(1 if delayed else 3), "stale_weather_reference")
    equal(arm["active_turns"], [11] if delayed else [9, 11], "wrong_trigger_turn")
    turn = 11 if delayed else 9
    full = mode == "full"
    if skip:
        require(not arm["deliveries"], "unselected_delivery")
    else:
        pick = 0 if version == "skip_last" else 1
        cost = selected[pick]["base_cost"]
        equal(arm["deliveries"], [dict(turn=turn, selected=winner, created=turn*1000+1,
              name=catalog[picks[pick]], slot=9 if full else 2 if delayed else 1, zone=8 if full else owner+2,
              cost=cost, received=not full)], "wrong_weather_result")
    slots = [0, 8 if full else 0, 1, 1 if full or skip or delayed else 2]
    draws = []
    for i, slot in enumerate(slots):
        side = 3-owner if i%2 == 0 else owner
        draws.append(dict(turn=i+8, id=100*side + i//2, slot=slot, zone=8 if full and i == 3 else side+2))
    equal(arm["draws"], draws, "wrong_regular_draw")


def _verify(sample):
    scene, result = sample["scene"], sample["settlement"]
    target, checks = sample["target"], sample["experiment"]
    normal = scene["mode"] == "normal"
    require(sample["record_sha256"] == _stamp(sample) and not sample["issues"]
            and sample["negative_verified"] is not normal and sample["checked"] is normal
            and sample["transition_observed"] is normal and all(sample[k] is v for k, v in LIMITS.items())
            and scene["id"] == scene["name"] == target["name"] and target["event"] == scene["event"] == fx.ANSWER
            and target["source"] == 31 and target["trigger"] == fx.START and target["selector"] == fx.SELECT
            and scene["mode"] in ("normal", "decline", "full") and scene["owner"] in (1, 2)
            and result["scope"] == "explicit_play_from_hand" and result["conditional_on_labels"] is True
            and result["alternate_matched"] is True and result["uncertainty"]["label_verified"] is False,
            "invalid_weather_receipt")
    equal(result["payment"], dict(cost=0, paid=0, available=0, remaining=0), "wrong_weather_payment")
    first, cached = result["choices"]
    limit = result["uncertainty"]
    possibilities = limit["observations"]
    bounds = [[d["low"], d["high"]] for d in first["draws"]]
    require(bounds == limit["ranges"] and len(bounds) == 3
            and limit["range_change"] is any(z["ranges"] != bounds for z in possibilities)
            and limit["limited_change"] is any(z["changed"] for z in possibilities)
            and len(possibilities) == len(limit["possible"])*3
            and {z["id"] for z in possibilities} == set(limit["possible"]), "invalid_tag_sensitivity")
    options = [c["name"] for c in first["offered"]]
    require(len(set(options)) == 3 and sorted(options) == result["dependencies"]
            and first["unconfirmed_tags"] == result["uncertainty"]["unresolved"]
            and first["count"] == cached["count"] == 3 and first["offered"] == cached["offered"]
            and first["kept"] is cached["kept"] is True and not first["marked"] and not cached["marked"]
            and first["end_cursor"] == cached["cursor"] == cached["end_cursor"]
            and len(first["isolated_trace_sha256"]) == 64
            and first["isolated_trace_sha256"] == cached["isolated_trace_sha256"]
            and first["end_seed"] == cached["end_seed"] and not cached["draws"] and len(first["draws"]) == 3
            and len(first["template_reads"]) == 1 and not cached["template_reads"]
            and first["template_reads"][0]["special"] and first["template_reads"][0]["reserve"]
            and first["aliases"] == cached["cached_arrays"] == cached["aliases"] and first["aliases"],
            "invalid_weather_menu")
    picks, selected = scene["picks"], result["selected"]
    require(len(picks) == 2 and len(selected) == (0 if scene["mode"] == "decline" else 2), "wrong_request_count")
    for i, row in enumerate(selected):
        require(0 <= picks[i] < 3 and row["name"] == options[picks[i]] and row["index"] == picks[i]
                and row["original_id"] == 0 and row["created_id"] == 7001+i and row["callback"]
                and row["location"] == row["final_location"] == 8 and row["slot"] == 0
                and row["base_cost"] == row["final_cost"] and row["base_operation"] == row["final_operation"],
                "wrong_weather_choice")
    variants = [s["variant"] for s in fx.arms(scene)]
    arms = result["arms"]
    require(set(arms) == set(variants), "missing_turn_control")
    equal(checks, [[arms[v]["raw_sha256"] for v in variants]]*4, "unverified_weather_repeat")
    for version in variants:
        _receipt(scene, picks, options, arms[version], selected, version)
    if "skip_all" in arms:
        require(arms["native"]["turns_sha256"] != arms["skip_all"]["turns_sha256"], "no_turn_difference")


def pair(group):
    rows = group["samples"]
    group.update(accepted=False, accepted_count=0, checked_count=sum(s["checked"] for s in rows), issues=[],
                 counterOnly=False)
    for sample in rows:
        sample.update(accepted=False, grade="red")
        sample.pop("mirror_sha256", None)
    if not rows:
        return
    try:
        name = group["name"]
        expected = [_scene(t) for t in fx.cases(name, group["seed"], group["basic"])]
        require(group["status"] == "sampled" and group["cases_sha256"] == digest(expected)
                and digest([r["scene"] for r in rows]) == digest(expected), "incomplete_weather_matrix")
        pairs = {}
        for r in rows:
            require(not r["issues"], "isolated_weather_context")
            _verify(r)
            require(r["target"]["program_sha256"] == group["program_sha256"]
                    and r["settlement"]["uncertainty"] == group["predicate"]["uncertainty"]
                    and r["settlement"]["dependencies"] == group["predicate"]["dependencies"],
                    "changed_weather_source")
            pairs.setdefault((r["scene"]["mode"], tuple(r["scene"]["picks"])), []).append(r)
        matched = []
        for duo in pairs.values():
            a, b = duo
            basis = _basis(a)
            require(basis == _basis(b), "unmirrored_weather")
            if a["checked"]:
                matched.extend((r, basis) for r in duo)
        for r, basis in matched:
            r.update(accepted=True, grade="yellow", mirror_sha256=basis)
        group.update(accepted=bool(matched), accepted_count=len(matched))
    except fx.ERRORS as exc:
        group["issues"] = [str(exc) or "invalid_weather_matrix"]


def validate(sample, row):
    scene, target = sample["scene"], sample["target"]
    require(fx.matches(row) and row["id"] == scene["name"] and row["cost"] == scene["credits"] == 0
            and target["program_sha256"] == row["program_sha256"] and target["play"] == row["entries"][fx.PLAY]
            and target["entry"] == row["entries"][fx.ANSWER] and target["start"] == row["entries"][fx.START]
            and sample["checked"] and sample["accepted"] and sample["grade"] == "yellow"
            and sample["mirror_sha256"] == _basis(sample), "unverified_weather_origin")
    _verify(sample)
