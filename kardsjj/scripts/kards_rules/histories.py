"""Additional histories for unresolved event paths. Only measure the callback itself."""
from collections import Counter
from .bytecode import require
from .event_scenes import scenes_for


def plan(rows, batches, priority):
    sources = {r["id"]: r for r in rows if r.get("compiled")}
    tasks = {}
    for event, batch in batches.items():
        for key, old in batch.items():
            if old.get("ok") or key not in sources:
                continue
            # Do not mask interpreter faults by searching unrelated states.
            if old.get("status") not in ("effect_not_observed", "event_not_dispatched", "not_registered",
                                        "no_effect_calls", "vm_warning", "entry_not_reached", "local_diagnostic"):
                continue
            row = sources[key]
            if event not in row["entries"]:
                continue
            program = {"entrypoints": row["entries"], "definition": row.get("scene_definition", {})}
            for scene in scenes_for(event, program):
                label = f"history/{event}/{scene}"
                task = tasks.setdefault(label, dict(event=event, history=scene, subjects={}))
                task["subjects"][key] = row["program_sha256"]
    return dict(sorted(tasks.items(), key=lambda x: (
        -len(x[1]["subjects"].keys() & priority), -len(x[1]["subjects"]), x[0])))


def compact(item):
    # Keep exact before/after, sequence and evidence for all successful paths,
    # any observed changes and every mismatch. No-op attempts retain a trace
    # digest and the prerequisites to reproduce the scenario.
    if item.get("ok") or item.get("extraChange") or item.get("receiver_conflicts") or item.get("status") == "repeat_mismatch":
        return item
    retained = ("name", "seed", "event", "entry", "scene", "entryReached", "dispatchCount", "status", "error",
                "setupAccepted", "setupIssue", "setupEntry", "setupAction", "setupHandProgram", "setupWarnings",
                "stimulus", "stimulusAccepted", "repeatable", "ok", "observed_sha256", "missing", "warnings",
                "extraChange", "unimplemented", "choicePending", "experimental", "eligible", "counterOnly")
    return {k: v for k, v in item.items() if k in retained}


def attach(rows, batches):
    by_id = {r["id"]: r for r in rows}
    stats = {}
    events, newly = set(), set()
    for label, batch in batches.items():
        event, scene = label.split("/")
        counts = Counter(attempted=0, setup=0, entered=0, observed=0, counter_only=0)
        for key, trial in batch.items():
            row = by_id[key]
            require(event in row.get("triggers", {}) and trial.get("event") == event
                    and scene == trial.get("scene"), "追加事件的记录与原入口不符")
            if set(row.get("static", {}).get("differing_fields", [])) & {
                    "trigger_count", "suppression_trigger_count", "keywords", "innate_abilities"}:
                trial.update(ok=False, status="unresolved_declaration", error="静态触发或能力定义已变化")
            trial["grade"] = "yellow" if trial.get("ok") else "red"
            row.setdefault("histories", {})[label] = trial
            counts["attempted"] += 1
            counts["setup"] += int(bool(trial.get("setupAccepted")))
            counts["entered"] += int(bool(trial.get("entryReached")))
            if trial.get("ok"):
                require(trial.get("setupAccepted") and trial.get("repeatable") and trial.get("entryReached")
                        and trial.get("extraChange") and not trial.get("missing"), "追加事件缺少完整验收证据")
                events.add((event, key))
                counts["observed"] += 1
                counts["counter_only"] += int(bool(trial.get("counterOnly")))
                row.setdefault("observed_histories", []).append(label)
                if event not in row.setdefault("observed_events", []):
                    row["observed_events"].append(event)
                if not row.get("executable"):
                    newly.add(key)
                    row.update(executable=True, grade="yellow", reason="改变事件发生前的局面后，在该次触发内复现了效果")
        stats[label] = dict(counts)
    return dict(groups=stats, events=len(events), cards=len({k for _, k in events}), added=len(newly),
                attempts=sum(s["attempted"] for s in stats.values()),
                observed=sum(s["observed"] for s in stats.values()))
