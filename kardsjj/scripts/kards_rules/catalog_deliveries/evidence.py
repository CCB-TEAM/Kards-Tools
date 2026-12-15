"""Pair both sides after replaying pass, response, capacity and tag controls."""
from ..bytecode import require
from ..selection_contexts.queries import equal, flags
from ..storage import digest
from . import fixtures as fx, replay


LIMITS = dict(eligible=False, live_verified=False, effect_verified=False, output_verified=False,
              label_verified=False, pool_membership_verified=False, future_events_verified=False, counterOnly=False)


def _scene(trial):
    return dict(trial, name=trial["id"], event=fx.PLAY)


def _stamp(sample):
    return digest([sample[k] for k in ("scene", "target", "experiment", "settlement")])


def _basis(sample):
    sides = []
    for source in ("official", "client"):
        values = {}
        for arm, r in sample["settlement"][source].items():
            queries = [{k: v for k, v in q.items() if k != "isolated_trace_sha256"} for q in r["choices"]]
            cards = [{k: v for k, v in c.items() if k not in ("location", "final_location")} for c in r["selected"]]
            values[arm] = [queries, cards, r["gaps"], r["payment"], r["flags"], r["variables"], r["queued"],
                           r["altered"], r["steps"], r["programs"], r["hq"], r["trace_sha256"]]
        sides.append(values)
    return digest([sample["target"], sample["scene"]["mode"], sample["scene"]["picks"], sides])


def changes(official, client):
    def menu(r):
        return [[x["name"] for x in q["offered"]] for q in r["choices"]]

    def picked(r):
        return [c["name"] for c in r["selected"]]

    def pool(r):
        return [q["candidate_sha256"] for q in r["choices"]]

    a, b = official["native"], client["native"]
    return dict(reserve_affects_pool=pool(a) != pool(b), reserve_affects_offers=menu(a) != menu(b),
                reserve_affects_hand=picked(a) != picked(b),
                tags=[dict(changed_pool=pool(h["native"]) != pool(h["altered"]),
                           changed_offers=menu(h["native"]) != menu(h["altered"]),
                           changed_hand=picked(h["native"]) != picked(h["altered"]),
                           altered_lookups=len(h["altered"]["altered"])) for h in (official, client)
                      if "altered" in h])


def assess(scene, outcomes, data, helpers):
    name = scene["id"]
    meta = data["predicates"][name]
    target = dict(event=fx.PLAY, source=31, entry=meta["entry"], callback=meta["callback"], selector=fx.SELECT,
                  program_sha256=digest(data["programs"][name]), predicate=meta)
    rows = dict(scene=_scene(scene), target=target, issues=[], checked=False, accepted=False, grade="red",
                negative_verified=False, transition_observed=False, settlement={}, experiment=[], **LIMITS)
    try:
        hashes = [{k: digest(r) for k, r in group.items()} for group in outcomes]
        rows["experiment"] = hashes
        require(len(hashes) == 4 and hashes[0] == hashes[1] and hashes[2] == hashes[3], "changed_repeated_run")
        official, client = [replay.receipts(scene, outcomes[j*2], data, j, helpers) for j in (0, 1)]
        detail = changes(official, client)
        issues = sorted({s for h in (official, client) for result in h.values()
                         for gaps in result["gaps"].values() for s in gaps})
        normal = scene["mode"] == "normal"
        rows.update(issues=issues, checked=not issues and normal, negative_verified=not issues and not normal,
                    transition_observed=normal, settlement=dict(official=official, client=client, differences=detail))
        rows["record_sha256"] = _stamp(rows)
    except fx.ERRORS as exc:
        rows["issues"] = [str(exc) or "invalid_catalog_receipt"]
    return rows


def _part(scene, meta, variant, part, mode, hashes):
    full, denied = scene["mode"] == "last_slot", scene["mode"] == "insufficient"
    muted, declined = variant == "muted", variant == "decline"
    changed = variant == "altered"
    repeat = bool(meta["flag"]) and not muted and not declined and (scene["mode"] == "normal" or full)
    indices = [] if declined else scene["picks"][:1] if muted else scene["picks"]
    options = meta[("altered_" if changed else "")+mode][:1 if muted or declined else len(indices)]
    queries, selected = part["choices"], part["selected"]
    payment = dict(cost=meta["cost"], paid=0 if denied else meta["cost"], available=scene["credits"],
                   remaining=scene["credits"] if denied else 0)
    equal(part["payment"], payment, "wrong_delivery_price")
    require(part["played"] is not denied and len(selected) == len(indices) and part["raw_sha256"] == hashes[variant]
            and not part["gaps"] and part["assignments"] == len(options)+int(full)
            and part["pending"] is bool(declined and meta["wait"])
            and (part["before_sha256"] == part["after_sha256"]) is denied
            and (part["steps"] > 0) is not denied and (part["programs"] > 0) is not denied
            and (changed or not part["altered"]), "unexpected_receipt")
    require(len(queries) == len(options), "missing_offer")
    for query, names in zip(queries, options, strict=True):
        equal(query["offered"], [dict(id=0, name=n) for n in names], "wrong_menu")
        require(query["count"] >= 3 and not query["marked"] and not query["null_list"]
                and len(names) == len(set(names)) == 3 and query["steps"] > 0 and len(query["pc_sha256"]) == 64
                and set(query["unconfirmed_tags"]) <= set(meta["unknown"])
                and len(query["isolated_trace_sha256"]) == 64, "incomplete_selector_trace")
    for i, (card, pos) in enumerate(zip(selected, indices, strict=True)):
        require(card["original_id"] == 0 and card["created_id"] == 7001+i and card["index"] == pos
                and 0 <= pos < 3 and card["name"] == options[i][pos] and card["slot"] == (8 if full else i)
                and card["location"] == card["final_location"] == scene["owner"]+2
                and card["base_cost"] == card["final_cost"] and card["base_operation"] == card["final_operation"]
                and card["callback"] is bool(meta["flag"]), "unbound_received_card")
    equal(part["flags"], flags(meta["flag"]) if repeat else [], "wrong_reply_flag")
    equal(part["queued"], [[31] if i == 0 and repeat else [] for i in range(len(indices))], "wrong_repeat")
    if repeat:
        patch, = part["patches"]
        require(part["typed_sha256"] == hashes["altered_typed" if changed else "typed"]
                and patch["fn"] == "JSON_SetBool" and patch["basis"] == "typed_counter_readback"
                and patch["param"] == 3, "invalid_flag_readback")
    else:
        require(not part.get("patches"), "unplanned_patch")
    require(bool(part["hq"]) is (meta["family"] == "hq" and not denied)
            and all(v == [31] for v in part["hq"].values()), "unbound_hq_giver")


def _verify(sample):
    result, scene, target = sample["settlement"], sample["scene"], sample["target"]
    checks = sample["experiment"]
    normal = scene["mode"] == "normal"
    meta = target["predicate"]
    require(sample["record_sha256"] == _stamp(sample) and not sample["issues"] and sample["checked"] is normal
            and sample["negative_verified"] is not normal and sample["transition_observed"] is normal
            and all(sample[k] is v for k, v in LIMITS.items()) and meta["label_verified"] is False
            and target["event"] == scene["event"] == fx.PLAY and target["source"] == 31
            and target["entry"] == meta["entry"] and target["callback"] == meta["callback"]
            and target["selector"] == fx.SELECT and scene["id"] == scene["name"] and scene["owner"] in (1, 2)
            and len(checks) == 4 and checks[0] == checks[1] and checks[2] == checks[3], "wrong_delivery_origin")
    variants = set(dict(fx.arms(scene, meta)))
    for i, source in enumerate(("official", "client")):
        arms, hashes = result[source], checks[2*i]
        require(set(hashes) == variants and set(arms) == variants - {"typed", "altered_typed"},
                "missing_dispatch_contrast")
        native = arms["native"]
        for tag, part in arms.items():
            _part(scene, meta, tag, part, source, hashes)
            require(part["before_sha256"] == native["before_sha256"], "different_start")
            if tag in ("decline", "muted"):
                require(part["menu_sha256"] == native["menu_sha256"]
                        and part["after_sha256"] != native["after_sha256"] and part["choices"] == native["choices"][:1],
                        "different_selection_boundary")
        if "muted" in arms:
            equal(arms["muted"]["selected"], native["selected"][:1], "wrong_muted_receipt")
    equal(result["differences"], changes(result["official"], result["client"]), "lost_menu_sensitivity")


def pair(group):
    rows = group["samples"]
    group.update(accepted=False, accepted_count=0, checked_count=sum(r["checked"] for r in rows), issues=[],
                 counterOnly=False)
    for sample in rows:
        sample.update(accepted=False, grade="red")
        sample.pop("mirror_sha256", None)
    if not rows:
        return
    try:
        matrix = {}
        name = group["name"]
        tests = [_scene(t) for t in fx.cases(name, group["predicate"], group["seed"], group["basic"])]
        require(group["status"] == "sampled" and digest([s["scene"] for s in rows]) ==
                group["cases_sha256"] == digest(tests), "missing_delivery_controls")
        for r in rows:
            matrix.setdefault((r["scene"]["mode"], tuple(r["scene"]["picks"])), []).append(r)
        accepted = []
        for pair in matrix.values():
            a, b = pair
            if any(s["issues"] for s in pair):
                # A gap in a specific chosen child invalidates this pair, not
                # an otherwise complete replay selecting another instance.
                require(all(s["scene"]["mode"] == "normal" for s in pair), "unsafe_capacity_or_play_boundary")
                continue
            for s in pair:
                _verify(s)
                require(s["target"]["predicate"] == group["predicate"] and
                        s["target"]["program_sha256"] == group["program_sha256"], "stale_delivery_program")
            basis = _basis(a)
            require(basis == _basis(b), "different_side_results")
            if a["checked"]:
                accepted.extend((s, basis) for s in pair)
        for sample, basis in accepted:
            sample.update(accepted=True, grade="yellow", mirror_sha256=basis)
        group.update(accepted=bool(accepted), accepted_count=len(accepted))
    except fx.ERRORS as exc:
        group["issues"] = [str(exc) or "incomplete_delivery_proof"]


def validate(sample, row):
    scene, target = sample["scene"], sample["target"]
    require(fx.matches(row) and target["program_sha256"] == row["program_sha256"] and row["id"] == scene["name"]
            and target["entry"] == row["entries"][fx.PLAY] and target["callback"] == row["entries"].get(fx.ANSWER)
            and target["predicate"]["cost"] == row["cost"] == scene["credits"]
            and target["predicate"]["wait"] is row["static"]["wait_for_hand_target"]
            and sample["checked"] and sample["accepted"] and sample["grade"] == "yellow"
            and sample["mirror_sha256"] == _basis(sample), "wrong_delivery_card")
    _verify(sample)
