"""Compare observed KLink dispatch to a narrowly scoped receiver hypothesis."""
from collections import Counter
import copy

from .. import alignment, kernel_bridge as bridge, receiver_evidence as evidence, static_evidence
from ..bytecode import require
from ..storage import digest
from . import _driver, plans
from .checks import Check, equal


def _native(measured):
    # Native KLink applies the damage, returns null and writes no out value.
    # The common observer reads back HP and fills that otherwise unused slot.
    return dict(measured, effects=[],
                calls=[dict(c, original=None, result=None) if c["fn"] == "DamageCard" else c
                       for c in measured["calls"]],
                stores=[s for s in measured["stores"] if s["fn"] != "DamageCard"])


def _pair(plan, scene, first, second, seed):
    equal(first, second, "replay_changed")
    base, candidate = first["original"], first["explicit_receiver"]
    baseline = Check(plan, scene, base, False).check(seed)
    tested = Check(plan, scene, candidate, True).check(seed)
    if plan["damage"]:
        equal(first["native_original"], _native(base), "native_original_changed")
        equal(first["native_receiver"], _native(candidate), "native_candidate_changed")
    if first["restored"]:
        p = plan["program"]
        require(p["steps"][0]["op"] == "pushFlow"
                and all(entry in p["entrypoints"] and pc == p["steps"][0]["to"] and
                        plans._at(p["steps"], pc)["op"] == "return"
                        for entry, pc in first["restored"].items()), "unbound_dispatch_return")
    equal(candidate["before"], base["before"], "initial_state_changed")
    if not plan["profile"]["select"]:
        for stage in ("guarded", "played_state", "prepared"):
            equal(candidate[stage], base[stage], "change_before_event")
    if baseline["sides"] == tested["sides"]:
        clean = dict(candidate, candidate=False, calls=[dict(c, changed=False) for c in candidate["calls"]])
        equal(clean, base, "untouched_path_changed")
        kind = "same_side" if tested["receivers"] else "skipped"
    elif baseline["played"] != tested["played"] or baseline["damage"] != tested["damage"]:
        kind = "effect"
    elif baseline["active"] != tested["active"]:
        kind = "branch"
    else:
        kind = "guard_only"
    return dict(case=scene["case"], owner=scene["owner"], subject=scene["subject"],
                active=scene["active"], transferred=scene["transfer"], synthetic_marker=scene["grant"],
                result=kind, original=baseline, candidate=tested, sha256=digest(first))


def _checked(plan, receipts):
    cases = receipts
    counts = Counter(c["result"] for c in cases)
    goal = "effect" if plan["damage"] else "branch"
    require({c["owner"] for c in cases if c["result"] == goal} == {1, 2}, "missing_direction")
    profile = plan["profile"]
    limitations = ["receiver_semantics_inferred", "not_live_verified", "untested_other_branches"]
    if plan["damage"]:
        limitations.append("nonlethal_only")
    if profile["select"]:
        limitations.extend(["can_play_checks_any_target", "failed_scan_retains_override", "deck_conversion_excluded"])
    else:
        limitations.append("trigger_names_inferred")
        if not plan["damage"]:
            limitations.extend(["synthetic_grant_when_full", "open_line_pool_and_spawn_not_tested"])
        else:
            limitations.extend(["control_change_via_engine", "active_side_fixture_no_turn_advance"])
    return dict(status="offline_effect" if goal == "effect" else "branch_only", site=plan["site"],
                counts=dict(counts), cases=cases, limitations=limitations, complete=False, live_verified=False)


def _failed(code):
    return dict(status="unavailable", reason=code, cases=[], complete=False, live_verified=False)


def run(programs, cards, receiver_report, *, home=alignment.HOME, seed=937):
    """Consume current, unmodified programs and the full receiver_evidence report.

    The caller may pass all official rows. Only isolated sites are considered.
    Results are case-specific evidence and do not override any kernel or grade.
    """
    rows = evidence._official(cards)
    home = bridge._home(home)
    isolates = receiver_report["isolate"]
    bridge._explicit_names(isolates, seed)
    build = receiver_report["build"]
    results, batches = {}, {}
    identity = None
    if isolates:
        ref = static_evidence.load_reference(home)
        require(ref["pinned"] and receiver_report.get("scope") == "call_shape_only"
                and receiver_report.get("repeat_runs") == 2 and receiver_report.get("label_inferred") is True
                and receiver_report["probe_sha256"] == evidence.audit._driver.signature(home)
                and receiver_report["reference_sha256"] == evidence.REFERENCE_SHA ==
                    bridge._sha(home / "BotData/card-ir.json"), "receiver_evidence_changed")
        for name in sorted(isolates):
            try:
                require(name in rows and name in programs and name not in receiver_report["failed"],
                        "missing_program_or_evidence")
                batches[name] = plans.plan(rows[name], programs[name], isolates[name], ref, build)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                results[name] = _failed(str(exc) if isinstance(exc, ValueError) else "unknown_shape")
    if batches:
        profiles = [p["profile"] for p in batches.values()]
        core = {k: copy.deepcopy(p["program"]) for k, p in batches.items()}
        scenes = [s for p in batches.values() for s in plans.scenes(p)]
        runs, identity = _driver.invoke(home, seed, core, profiles, scenes)
        require(len(runs) == 2 and all(len(r) == len(scenes) for r in runs), "incomplete_batch")
        require(ref["hashes"] == static_evidence.load_reference(home)["hashes"]
                and receiver_report["probe_sha256"] == evidence.audit._driver.signature(home)
                and evidence.REFERENCE_SHA == bridge._sha(home / "BotData/card-ir.json")
                and all(digest(programs[n]) == p["site"]["program_sha256"] for n, p in batches.items()),
                "input_changed")
        offset = 0
        for name, plan in batches.items():
            cases = list(plans.scenes(plan))
            try:
                checked = [_pair(plan, s, runs[0][i], runs[1][i], seed) for i, s in enumerate(cases, offset)]
                results[name] = _checked(plan, checked)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError, StopIteration) as exc:
                results[name] = _failed(str(exc) if isinstance(exc, ValueError) else "incomplete_receipt")
            offset += len(cases)
    counts = Counter(c["result"] for r in results.values() for c in r["cases"])
    summary = dict(isolated=len(isolates), statuses=dict(Counter(v["status"] for v in results.values())),
                   pairs=sum(counts.values()), outcomes=dict(counts), whole_cards_verified=0)
    return dict(summary=summary, results=results, build=build, seed=seed, repeat_runs=2 if identity else 0,
                probe_sha256=identity, receiver_probe_sha256=receiver_report.get("probe_sha256"),
                scope="paired_synthetic_contexts", label_inferred=True, live_verified=False)
