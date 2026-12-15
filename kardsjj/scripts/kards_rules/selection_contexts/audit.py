"""Record partial progress, not a card grade. Any unmet invariant closes this path."""
from collections import Counter

from ..bytecode import require
from ..storage import digest
from . import effects, receipts
from .queries import equal


def _older(trial, run, previous):
    """Compare only the old exact-cost, empty-board selection at the shared seed."""
    if (not previous or trial["mode"] != "play" or trial["markers"] or trial["owner"] != 1
            or trial["faction"] != "Britain" or len(trial["picks"]) != 1):
        return None
    index = trial["picks"][0]
    hits = [p for p in previous["paths"] if p["index"] == index and p["seed"] == trial["seed"]]
    if not hits:
        return None
    old, = hits
    if not old["pick_matched"]:
        return dict(comparable=False)
    equal(run["last_pick"], old["last_pick"], "prior_pick_disagrees")
    equal([x["name"] for x in run["offers"][0]["options"]], old["offered"], "prior_options_disagree")
    require(digest(run["pools"][0]["cards"]["names"]) == old["candidate_sha256"]
            and digest(run["shuffles"][0]["cards"]["names"]) == old["shuffled_sha256"]
            and run["shuffles"][0]["seed"] == old["shuffled_seed"], "prior_pool_disagrees")
    return dict(comparable=True, settled=old["settled"], issues=old["issues"], trace_sha256=old["trace_sha256"])


def _warnings(run, trial, shape, dependencies, queries):
    warnings = []
    used = {trial["id"]} | {r["name"] for r in trial["markers"]} | {r["name"] for r in run["creations"]}
    unresolved = {name: dependencies[name] for name in sorted(used) if dependencies[name]}
    if unresolved:
        warnings.append("dependent_metadata")
    if any(r["tag_calls"] for r in queries) or shape.board and trial["markers"]:
        warnings.append("tag_label_unverified")
    if shape.effect:
        warnings.extend(["kernel_special_dispatch", "later_turn_not_run"])
    if trial["flag"]:
        warnings.append("initial_flag_assumed")
    if trial["mode"] == "direct_empty":
        warnings.append("direct_call_only")
    if trial["mode"] == "no_target":
        warnings.append("retained_target_override")
    if run["missing"]:
        warnings.append("unwritten_outputs")
    if any(run[k] for k in ("faults", "unsupported", "unresolved", "diagnostics")):
        warnings.append("partial_dispatch")
    if any(e["method"] == "CustomAbilityAdd" for e in run["events"]):
        warnings.append("ability_duration_unknown")
    if any(e["method"] == "SpawnCardInHandBySide" for e in run["events"]):
        warnings.append("extra_spawn_result_type")
    if any(t["name"] != receipts.REPLY for t in run["triggers"]):
        warnings.append("other_event_entered")
    return warnings, unresolved


def path(trial, shape, replay, first, second, dependencies, previous=None):
    key = trial["id"]
    pg = replay.programs[key]
    result = dict(scene={k: v for k, v in trial.items() if k != "markers"},
                  markers_sha256=digest(trial["markers"]), marker_count=len(trial["markers"]),
                  repeatable=False, payment_matched=False, lists_matched=False, pick_matched=False,
                  created_matched=False, callback_matched=False, delta_matched=False, matched=False,
                  records=[], queries=[], notifications=0, issues=[], warnings=[], eligible=False,
                  execution_verified=False, label_verified=False, clean_path=False)
    try:
        equal(first, second, "repeated_run_changed")
        result.update(repeatable=True, trace_sha256=digest(first), before_sha256=digest(first["before"]),
                      after_sha256=digest(first["after"]), attempted=first["attempted"], played=first["played"],
                      can=first["can"], local=first["local"], writes=first["assignments"], missing=first["missing"],
                      diagnostics={k: first[k] for k in ("faults", "unsupported", "unresolved", "diagnostics")
                                   if first[k]}, steps=first["steps"])
        state = receipts.initial(trial, first, replay.pool)
        payment, moves = receipts.play(trial, first, replay.pool, state)
        result.update(payment_matched=True, payment=payment)
        queries = replay.audit(trial, shape, first, state)
        result.update(lists_matched=True, queries=queries)
        records = receipts.selected(trial, shape, first, replay.pool, queries, state)
        result.update(records=records, pick_matched=bool(records), created_matched=bool(records))
        note = effects.predict(trial, shape, first, replay.pool, pg, queries, records, state, moves)
        callbacks = receipts.callbacks(trial, shape, pg, first, records, state)
        result.update(effects=note, callback_matched=bool(records), notifications=callbacks)
        equal(state, first["after"], "final_state_mismatch")
        result.update(delta_matched=True)
        warnings, unresolved = _warnings(first, trial, shape, dependencies, queries)
        result.update(warnings=warnings, dependencies=unresolved, previous=_older(trial, first, previous))
        result.update(matched=True, clean_path=bool(records) and not warnings)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, StopIteration) as exc:
        result["issues"].append(str(exc)[:96] if type(exc) is ValueError else "unbound_observation")
    return result


def totals(groups):
    paths = [p for g in groups.values() for p in g["paths"]]
    valid = [p for p in paths if p["matched"]]
    played = [p for p in valid if p["played"]]
    chosen = [p for p in valid if p["pick_matched"]]
    records = [r for p in chosen for r in p["records"]]
    queries = [q for p in valid for q in p["queries"]]
    keys = lambda rows: {p["scene"]["id"] for p in rows}
    static = {k for k, g in groups.items() if g["catalog"]}
    tagged = keys(p for p in chosen if "tag_label_unverified" in p["warnings"])
    return dict(subjects=len(groups), catalog_subjects=len(static), cases=len(paths), matched=len(valid),
                played=len(played), chosen_paths=len(chosen), chosen_subjects=len(keys(chosen)),
                catalog_chosen=len(static & keys(chosen)), skipped_subjects=sorted(groups.keys() - keys(chosen)),
                queries=len(queries), query_steps=sum(q["steps"] for q in queries),
                unchanged_paths=sum(q["isolated_pc_same"] for q in queries),
                repeated_arrays=sum(bool(q["cached_arrays"]) for q in queries),
                static_cost_reads=sum(q["costs"] for q in queries), static_reads=sum(len(q["template_reads"]) for q in queries),
                picks=len(records), handoffs=len(records), replies=sum(p["notifications"] for p in chosen),
                hand_created=sum(r["location"] in (3, 4) for r in records),
                effect_created=sum(r["location"] == 8 for r in records),
                tag_subjects=len(tagged), tag_calls=sum(sum(q["tag_calls"].values()) for q in queries),
                old_matches=sum(bool((p["previous"] or {}).get("comparable")) for p in chosen),
                old_matched_subjects=len(keys(p for p in chosen if (p["previous"] or {}).get("comparable"))),
                repeated_choices=sum(len(p["records"]) == 2 for p in chosen),
                direct_empty=sum(p["scene"]["mode"] == "direct_empty" for p in valid),
                blocked_empty=sum(p["scene"]["mode"] == "empty_guard" for p in valid),
                payment_denied=sum(p["scene"]["mode"] == "insufficient" for p in valid),
                capacity_denied=sum(p["scene"]["mode"] == "last_slot" for p in valid),
                duplicates_redirected=sum(bool(p["effects"].get("hand", {}).get("duplicate")) for p in chosen),
                balance_controls=sum(p["scene"]["mode"] == "balance" for p in played),
                post_pick_cost_changes=sum(r["base_cost"] != r["final_cost"] for r in records),
                post_pick_operation_changes=sum(r["base_operation"] != r["final_operation"] for r in records),
                clean_paths=sum(p["clean_path"] for p in chosen),
                issues=dict(Counter(msg for p in paths for msg in p["issues"])),
                warnings=dict(Counter(msg for p in valid for msg in p["warnings"])), activated=0)


def check_control(groups):
    """At minimum, retain both sides and all physically available answer positions."""
    for key, group in groups.items():
        paths = group["paths"]
        seen = set()
        repeats = {}
        for p in paths:
            scene = p["scene"]
            require(scene["id"] == key and p["eligible"] is p["execution_verified"] is p["label_verified"] is False,
                    "unverified_scope_promoted")
            token = digest(scene)
            require(token not in seen, "duplicate_fixture")
            seen.add(token)
            if scene["picks"] and scene["mode"] != "last_slot" and scene["mode"] not in ("balance", "populated_deck"):
                axis = (scene["owner"], scene["faction"], scene["mode"], len(scene["picks"]))
                repeats.setdefault(axis, set()).add(tuple(scene["picks"]))
            if p["matched"]:
                require(p["repeatable"] and p["payment_matched"] and p["delta_matched"] and p["lists_matched"]
                        and p["trace_sha256"] and p["before_sha256"] and p["after_sha256"] and not p["issues"]
                        and len(p["queries"]) == len(scene["picks"]) + int(scene["mode"] == "direct_empty")
                        and len(p["records"]) == len(scene["picks"])
                        and p["created_matched"] is p["pick_matched"] is p["callback_matched"] is bool(p["records"])
                        and (not p["clean_path"] or (p["records"] and not p["warnings"])), "partial_path_promoted")
                for record, q, index in zip(p["records"], p["queries"], scene["picks"]):
                    equal(q["offered"][index], dict(name=record["name"], id=record["original_id"]),
                          "changed_pick")
                    require(record["index"] == index and record["created_id"] > 0 and q["steps"] > 0,
                            "unbound_receipt")
        require({p["scene"]["owner"] for p in paths} == {1, 2}
                and all(len(values) == 3 ** axis[-1] for axis, values in repeats.items()),
                "missing_answer_combination")
