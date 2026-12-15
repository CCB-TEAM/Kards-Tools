"""Additional event contexts. Compare with the very same callback suppressed."""
from collections import Counter

from . import event_contexts as contexts
from .analysis import recompile
from .bytecode import require
from .storage import digest
from .validation import check_receivers


DECLARATION = {"trigger_count", "suppression_trigger_count", "keywords", "innate_abilities"}


def plan(rows, probes, event_batches, priority):
    # Selection depends only on this run. Reusing previous red lists would
    # make an interrupted run unreproducible and lose successful witnesses.
    candidates = {c["id"]: c for c in rows if c.get("compiled") and c.get("official_id")
                  and c.get("kind") not in ("countermeasure", "gotcha")
                  and not probes.get(c["id"], {}).get("ok")}
    jobs = {}
    for event in contexts.EVENTS:
        baseline = event_batches.get(event, {})
        names = sorted((key for key, row in candidates.items() if event in row.get("entries", {})
                        and not baseline.get(key, {}).get("ok")), key=lambda key: (key not in priority, key))
        for base in range(0, len(names), 32):
            subjects = {k: candidates[k]["program_sha256"] for k in names[base:base + 32]}
            jobs[f"contexts/{event}/{base // 32}"] = dict(subjects=subjects, event=event)
    return jobs


def run(payload, items, manifest, index, home, seed, helpers):
    programs, proofs, failures = {}, {}, {}
    for name, expected in payload["subjects"].items():
        try:
            programs[name] = recompile(items[name], manifest, index, expected, proofs=proofs, helpers=helpers)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            failures[name] = str(exc)
    event = payload["event"]
    groups = contexts.observe_contexts(programs, proofs, home, seed, helpers, event=event)
    require(set(groups) == programs.keys(), "新增事件场景的受试记录不完整")
    for name, group in groups.items():
        for sample in group["samples"]:
            check_receivers({name: programs[name]}, {name: sample})
        if any(s.get("receiver_conflicts") for s in group["samples"]):
            count = sum(s["accepted"] for s in group["samples"])
            group.update(accepted=bool(count), accepted_count=count)
    return dict(event=event, driver=contexts.context_info(home)["contexts_sha256"],
                groups=groups, seed=seed, failures=failures)


def _compact(row, drift):
    accepted = row["accepted"]
    if accepted:
        require(row.get("repeatable") is True and row["paired"] is True and row.get("settlement")
                and row.get("grade") == "yellow" and row["eligible"] is False and row.get("control")
                and row["entryReached"] and row.get("extraChange") and not row.get("counterOnly")
                and (row.get("status") == "vm_warning" and (row.get("experiment") or {}).get("matched") is True
                     or row.get("ok") is True and not row.get("missing") and not row.get("warnings")),
                "新增事件缺少独立对照、重跑或输出核对")
    # Keep every full observation in the durable task. The report needs
    # before/after frames only for samples with a change or a discrepancy.
    if accepted or row.get("extraChange") or row.get("receiver_conflicts") or not row.get("repeatable"):
        compact = {k: v for k, v in row.items() if k not in ("control", "windowCards", "settledCards", "setupBefore")}
        if control := row.get("control"):
            compact["control"] = {k: control[k] for k in ("entryReached", "status", "extraChange", "sceneAfter")}
            compact["control"]["sha256"] = digest(control)
    else:
        retained = ("name", "seed", "event", "context", "status", "ok", "entryReached", "extraChange", "paired",
                    "repeatable", "sha256", "missing", "accepted", "grade", "basis", "error", "eligible")
        compact = {k: row[k] for k in retained if k in row}
    if accepted and drift:
        compact.update(accepted=False, grade="red", basis="声明尚未核对，保留对照结果",
                       missing=sorted(set(compact["missing"]) | {"静态/" + k for k in drift}))
    return compact


def attach(rows, batches):
    by_id = {c["id"]: c for c in rows}
    tested, passed, added = set(), set(), set()
    events, failures = {}, {}
    for key, result in sorted(batches.items()):
        event = result["event"]
        require(event in contexts.EVENTS and key.startswith(f"contexts/{event}/"), "事件批次不匹配")
        stat = events.setdefault(event, Counter())
        failures.update(result["failures"])
        for name, group in result["groups"].items():
            card = by_id[name]
            require(event in card.get("entries", {}) and event not in card.get("contexts", {})
                    and group["name"] == name and group["event"] == event and group["seed"] == result["seed"]
                    and group["eligible"] is False and group["ok"] is False,
                    "新增试验来源、入口或范围不一致")
            drift = DECLARATION & set(card.get("static", {}).get("differing_fields", []))
            samples = [_compact(t, drift) for t in group["samples"]]
            scopes = {t["context"] for t in samples}
            require(len(samples) == len(scopes) and all(t["event"] == event and t["name"] == name and
                    t["seed"] == result["seed"] for t in samples), "新增试验的场景身份错误或重复")
            n = sum(t["accepted"] for t in samples)
            if n:
                require(group["repeatable"] and group["sha256"] == group["replay_sha256"]
                        and n == group["accepted_count"], "事件重放摘要不一致")
            record = dict(group, samples=samples, accepted=bool(n), accepted_count=n,
                          added_context=bool(n and not samples[0]["accepted"]), driver=result["driver"])
            if group["reference"]:
                record["reference"] = dict(group["reference"], accepted=samples[0]["accepted"])
            card.setdefault("contexts", {})[event] = record
            tested.add(name)
            stat.update(dict(subjects=1, cases=len(samples), entered=sum(t.get("entryReached") is True for t in samples),
                             paired=sum(t["paired"] for t in samples), verified=n, cards=int(n > 0),
                             exclusions=int(bool(drift))))
            if n:
                passed.add(name)
                if not card.get("executable"):
                    card.update(executable=True, grade="yellow",
                                reason="特定事件局面出现可重复差异，跳过该回调的对照没有出现该差异")
                    added.add(name)
    totals = sum(events.values(), Counter())
    return dict(events={k: dict(v) for k, v in events.items()}, subjects=len(tested), confirmed=len(passed),
                added=sorted(added), cases=totals["cases"], entered=totals["entered"],
                verified=totals["verified"], paired=totals["paired"], failures=failures)
