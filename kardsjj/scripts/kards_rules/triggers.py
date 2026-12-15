"""Real injected stimuli, with event-local windows and separate grades per scope."""
from collections import Counter
from .analysis import recompile
from .bytecode import require
from .derived import ZONES, verify_creation
from .flow import scope
from .experimental.events import EVENTS, probe_events
from .event_scenes import probe_event_scene
from .storage import digest
from .validation import observed, unknowns, test_updates, unresolved_dependencies, check_receivers


def plan(rows, priority):
    scopes = {}
    source = {row["id"]: row for row in rows}
    for event in EVENTS:
        keys = {row["id"]: row["program_sha256"] for row in rows if event in row.get("entries", {})}
        if keys:
            candidates = {key: source[key].get("abi_changes", []) for key in keys
                          if source[key].get("literal_cards") and (source[key].get("abi_changes")
                          or set(ZONES).intersection(source[key].get("dependencies", [])))}
            targets = {k for key in candidates for k in source[key]["literal_cards"] if k in source}
            declarations = {key: source[key]["program_sha256"] for key in sorted(targets)
                            if source[key].get("compiled") and not source[key].get("static", {}).get("differing_fields")}
            static = {key: source[key]["sha256"] for key in sorted(targets) if not source[key].get("segments")
                      and source[key].get("static", {}).get("eligible_for_probe")
                      and source[key]["sha256"] == source[key]["static"]["sha256"]}
            scopes[f"event/{event}"] = dict(event=event, subjects=keys, spawns=candidates,
                                           child_inputs=declarations, child_static=static)
    return dict(sorted(scopes.items(), key=lambda t: (-len(priority & t[1]["subjects"].keys()),
                                                       -len(t[1]["subjects"]), t[0])))


def run(payload, items, manifest, index, home, seed, helpers):
    event = payload["event"]
    history = payload.get("history")
    require(event in EVENTS, "事件类型不支持")
    programs, proofs, outcomes = {}, {}, {}
    for key, checksum in payload["subjects"].items():
        try:
            program = recompile(items[key], manifest, index, checksum, proofs=proofs, helpers=helpers)
            require(event in program["entrypoints"], "本机事件入口变化")
            programs[key] = program
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            outcomes[key] = dict(name=key, event=event, scene=history, ok=False, status="compile_changed",
                                 error=str(exc), eligible=False)
    keys = sorted(programs)
    if not keys:
        return outcomes
    probe = probe_event_scene if history else probe_events
    options = dict(scene=history) if history else {}
    trials = [probe(keys, programs, home=home, seed=seed, event=event, **options) for _ in range(2)]
    for key, baseline, replay in zip(keys, *trials, strict=True):
        require(key == baseline["name"] == replay["name"], "事件记录身份不同")
        repeatable = digest(baseline) == digest(replay)
        entry = programs[key]["entrypoints"][event]
        actual = baseline.get("event") == event and baseline.get("entry") == entry
        missing = set(unresolved_dependencies(baseline))
        for call in (*baseline.get("calls", []), *baseline.get("guardCalls", []), *baseline.get("setupCalls", [])):
            # Event-only trials do not bind the new entry method at a spawn.
            fn = call.partition("(")[0]
            if fn in helpers.get("spawn", {}).get("wrappers", {}):
                missing.add(fn + "<事件中生成>")
        valid = repeatable and not missing and actual and observed(baseline, experimental=True)
        result = dict(baseline, ok=bool(valid), repeatable=repeatable, baseline_equivalent=actual,
                      observed_sha256=digest(baseline), missing=sorted(set(unknowns(baseline)) | missing))
        if not repeatable:
            result.update(status="repeat_mismatch", error="同一种子事件结算不一致")
        elif not valid and baseline.get("ok"):
            result.update(status="event_trace_incomplete", error="事件入口或衍生效果未确认")
        outcomes[key] = result
    test_updates(outcomes, programs, proofs, home, seed, helpers, event=event, history=history)
    if not history and payload.get("spawns") and helpers.get("counter_outputs"):
        _spawn_trials(payload, programs, outcomes, items, manifest, index, home, seed, helpers)
    check_receivers(programs, outcomes)
    return outcomes


def _spawn_trials(payload, programs, outcomes, items, manifest, index, home, seed, helpers):
    """Replay only an actual event that reached a creation call in the first pass."""
    event = payload["event"]
    methods = helpers.get("spawn", {}).get("methods", {})
    wrappers = set(helpers.get("spawn", {}).get("wrappers", {})) | set(ZONES)
    static = {k for k, sha in payload["child_static"].items() if items.get(k, {}).get("sha256") == sha}
    available = set(payload["child_inputs"]) | static
    descs, extra = {}, {}
    for key, abi in payload["spawns"].items():
        row = outcomes[key]
        if (key not in programs or row.get("ok") or not row.get("repeatable") or not row.get("entryReached")
                or row.get("dispatchCount") != 1 or not row.get("stimulusAccepted")):
            continue
        reached = [x.partition("(")[0] for x in row.get("calls", [])]
        if not wrappers.intersection(reached):
            continue
        try:
            projection = scope(programs[key], event)
            refs = set(projection["literals"])
            if not refs or refs - available:
                row["spawn_pending"] = sorted(refs - available)
                row["missing"] = sorted(set(row.get("missing", [])) | set(row["spawn_pending"]))
                continue
            for child in sorted(refs - static - extra.keys()):
                extra[child] = recompile(items[child], manifest, index, payload["child_inputs"][child],
                                         helpers=helpers)
            descs[key] = dict(refs=sorted(refs), abi=abi)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            row["spawn_issue"] = str(exc)
    if not descs:
        return
    def replay(keys):
        refs = {ref for key in keys for ref in descs[key]["refs"]}
        try:
            return [probe_events(keys, {**programs, **extra}, home=home, seed=seed, mode="both", event=event,
                                 dependencies=sorted(refs - static), static_dependencies=sorted(refs & static))
                    for _ in range(2)]
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            if len(keys) > 1:
                middle = len(keys) // 2
                return [x + y for x, y in zip(replay(keys[:middle]), replay(keys[middle:]), strict=True)]
            outcomes[keys[0]]["spawn_issue"] = str(exc)
            return [[None], [None]]
    keys = sorted(descs)
    for key, candidate, again in zip(keys, *replay(keys), strict=True):
        if candidate is None:
            continue
        baseline, desc = outcomes[key], descs[key]
        require(candidate["name"] == again["name"] == key, "触发后生成的来源与预期不符")
        same = digest(candidate) == digest(again)
        prefix = []
        for call in baseline["calls"]:
            prefix.append(call)
            if call.partition("(")[0] in wrappers:
                break
        equal = (candidate.get("calls", [])[:len(prefix)] == prefix and all(
            candidate.get(k) == baseline.get(k) for k in ("before", "event", "entry", "eventSubject",
                                                        "eventArguments", "stimulus", "seed", "guardCalls")))
        if (same and equal and observed(candidate, experimental=True, dependencies=desc["refs"])
                and verify_creation(candidate, desc, methods)):
            evidence = {k: baseline.get(k) for k in ("status", "missing", "observed_sha256")}
            outcomes[key] = dict(candidate, ok=True, repeatable=True, baseline_equivalent=True, derived=True,
                                 declared=desc["refs"], observed_sha256=digest(candidate), initial=evidence,
                                 missing=[], status="derived_event_observed")
        else:
            baseline["spawn_attempt"] = dict(status=candidate.get("status"), repeatable=same, prefix_matched=equal,
                                              missing=unknowns(candidate), digest=digest(candidate))


def attach(rows, batches):
    summary = {}
    by_id = {r["id"]: r for r in rows}
    for event, results in batches.items():
        stats = Counter()
        for key, item in results.items():
            row = by_id[key]
            require(event in row["entries"] and item.get("event") == event, "事件不属于目标卡牌")
            # If this build changed trigger registrations, a historical event
            # subscription is not sufficient evidence of the current one.
            if item.get("ok") and set(row.get("static", {}).get("differing_fields", [])) & {
                    "trigger_count", "suppression_trigger_count", "keywords", "innate_abilities"}:
                item.update(ok=False, status="unresolved_declaration", error="静态触发或能力定义已变化")
            stats["attempted"] += 1
            stats["entered"] += int(bool(item.get("entryReached")))
            stats["observable"] += int(bool(item.get("extraChange")))
            stats["verified"] += int(bool(item.get("ok")))
            stats["derived"] += int(bool(item.get("ok") and item.get("derived")))
            item["grade"] = "yellow" if item.get("ok") else "red"
            row.setdefault("triggers", {})[event] = item
            if item.get("ok"):
                row.setdefault("observed_events", []).append(event)
                if not row["executable"]:
                    row.update(executable=True, grade="yellow", reason="事件分派与局面变化可重复，触发含义仍靠推断")
        summary[event] = dict(stats)
    return summary
