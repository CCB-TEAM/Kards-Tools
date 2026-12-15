"""Replay all choices that the offline engine actually offered, one fresh state each."""
from collections import Counter
from .analysis import recompile
from .bytecode import require
from .choices import probe_choices
from .derived import verify_entry
from .outputs import MUTATORS, check_unknown_returns
from .storage import digest
from .validation import (ARRAY_OUTPUTS, COUNTERS, _damage_evidence, comparable, counter_evidence, observed, unknowns,
                         unresolved_dependencies)


def plan(rows):
    subjects, refs = {}, set()
    eligible = {c["id"]: c for c in rows if c["compiled"] or c.get("static", {}).get("eligible_for_probe")}
    for row in rows:
        key = row["id"]
        fields = row.get("static", {})
        if not row.get("has_hand_entry") or not (fields.get("wait_for_hand_target") or fields.get("choice_targets")):
            continue
        subjects[key] = dict(sha256=row["program_sha256"], refs=row.get("literal_cards", []),
                             abi=row.get("abi_changes", []), binary=bool(fields.get("choice_targets")))
        refs.update(subjects[key]["refs"])
    if not subjects:
        return {}
    deps = {k: eligible[k]["program_sha256"] for k in refs & eligible.keys() if eligible[k]["compiled"]}
    statics = sorted((refs & eligible.keys()) - deps.keys())
    return {"choices": dict(subjects=subjects, extra=deps, static=statics)}


def _observed_input(row):
    return (row.get("choiceVerified") is True and not row.get("choiceIssue")
            and not row.get("continuationPending") and not row.get("choicePending"))


def _queued(row, count):
    calls = [e for e in row.get("evidence", []) if e.get("fn") == "selectTargetFromHand"]
    return count > 0 and len(calls) == count and all(
        type(e.get("value")) is int and e["value"] == 0 and e.get("instigator") == 31
        and e.get("originalNull") is True and type(e.get("queueBefore")) is int
        and e.get("queueAfter") == e["queueBefore"] + 1 for e in calls)


def accept(base, variants, desc, helpers, proofs):
    first = variants[0]
    if not _observed_input(base) or not all(_observed_input(v) for v in variants):
        return False
    if digest(first) != digest(variants[-1]):
        return False
    if not all(observed(v, experimental=True, dependencies=desc["refs"]) and
               comparable(v, include_steps=True) == comparable(base, include_steps=True) for v in variants):
        return False
    missing = set(unknowns(base))
    if not missing <= COUNTERS | MUTATORS | {"DamageCard", "selectTargetFromHand"}:
        return False
    if "JSON_SetString" in missing and not helpers.get("string_output"):
        return False
    if missing & ARRAY_OUTPUTS.keys() and not helpers.get("array_outputs"):
        return False
    if desc["binary"] and (type(first.get("choiceIndex")) is not int or first["choiceIndex"] not in (0, 1)):
        return False
    if missing & MUTATORS:
        if (len(variants) != 3 or not check_unknown_returns(base, first, variants[1], proofs)
                or first.get("mode") != "bool0" or variants[1].get("mode") != "bool1"):
            return False
    warnings = Counter(x["fn"] for x in base.get("outputs", []) if x.get("warning"))
    for variant in variants:
        if "selectTargetFromHand" in missing and (not helpers.get("selection_output")
                or not _queued(variant, warnings["selectTargetFromHand"])):
            return False
        if "DamageCard" in missing and (not helpers.get("damage")
                or not _damage_evidence(variant, warnings["DamageCard"])):
            return False
        if missing & COUNTERS and (not helpers.get("counter_outputs")
                or not counter_evidence(variant, Counter({m: warnings[m] for m in COUNTERS if warnings[m]}))):
            return False
        if any(x.partition("(")[0] in helpers.get("spawn", {}).get("wrappers", {})
               for x in variant.get("calls", [])):
            if not verify_entry(variant, desc, helpers["spawn"]["methods"]):
                return False
    return True


def run(payload, items, manifest, index, home, seed, helpers):
    subjects = payload["subjects"]
    programs, proofs, outcomes, failed = {}, {}, {}, {}
    hashes = {k: desc["sha256"] for k, desc in subjects.items()}
    for key, checksum in {**hashes, **payload["extra"]}.items():
        try:
            programs[key] = recompile(items[key], manifest, index, checksum, helpers=helpers, proofs=proofs)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            failed[key] = str(exc)
    ready = []
    for key, desc in subjects.items():
        invalid = set([key, *desc["refs"]]) & failed.keys()
        if invalid:
            outcomes[key] = dict(paths=[], issue=failed[sorted(invalid)[0]], status="compile_changed")
        else:
            ready.append(key)
    ready.sort()
    if not ready:
        return outcomes
    def probe(keys, mode):
        refs = set().union(*(set(subjects[k]["refs"]) for k in keys))
        deps = sorted(refs & payload["extra"].keys() - failed.keys())
        static = sorted(refs & set(payload["static"]))
        try:
            groups = probe_choices(keys, programs, home=home, seed=seed, mode=mode,
                                   dependencies=deps, static_dependencies=static)
            require([g["name"] for g in groups] == keys, "选择试算返回顺序不符")
            return {g["name"]: g for g in groups}
        except (ValueError, KeyError) as exc:
            if len(keys) < 2:
                return {k: dict(name=k, status="missing_dependency", paths=[], error=str(exc)) for k in keys}
            return {**probe(keys[:len(keys)//2], mode), **probe(keys[len(keys)//2:], mode)}

    baseline = probe(ready, "baseline")
    initial, repeated = probe(ready, "both"), probe(ready, "both")
    altered = [k for k in ready if proofs.get(k) and any(
        MUTATORS.intersection(unknowns(p)) and _observed_input(p) for p in baseline[k]["paths"])]
    alternate = [probe(altered, mode) for mode in ("bool0", "bool1", "bool0")] if altered else []
    for key in ready:
        paths = []
        raw = baseline[key]["paths"]
        required = [initial[key]["paths"], repeated[key]["paths"]]
        issue = initial[key].get("error")
        if any(len(p) != len(raw) for p in required):
            issue = "相同入口的选择路径数量不同"
        else:
            for idx, base in enumerate(raw):
                runs = [p[idx] for p in required]
                if key in altered and MUTATORS.intersection(unknowns(base)) and all(
                        len(batch[key]["paths"]) == len(raw) for batch in alternate):
                    runs = [batch[key]["paths"][idx] for batch in alternate]
                first = runs[0]
                valid = accept(base, runs, subjects[key], helpers, proofs.get(key, []))
                same = digest(first) == digest(runs[-1])
                row = dict(first, ok=bool(valid), repeatable=same, grade="yellow" if valid else "red",
                           missing=[] if valid else sorted(set(unknowns(first)) | set(unknowns(base)) |
                                                          set(unresolved_dependencies(first, subjects[key]["refs"]))),
                           initial_status=base["status"], original_warnings=base.get("warnings", []),
                           initial_sha256=digest(base), result_sha256=digest(first))
                if valid and len(runs) == 3:
                    row["unread"] = proofs[key]
                if not valid and first.get("ok"):
                    row["status"] = "choice_trace_incomplete"
                paths.append(row)
        outcomes[key] = dict(paths=paths, issue=issue, status=initial[key]["status"],
                             stable_inputs=sum(_observed_input(p) and p["repeatable"] for p in paths),
                             observed=sum(p["ok"] for p in paths))
    return outcomes


def attach(cards, outcomes):
    totals = Counter(cards=len(outcomes), paths=0, stable_inputs=0, observed=0, observed_cards=0)
    for row in cards:
        key = row["id"]
        if key not in outcomes:
            continue
        info = row["choices"] = outcomes[key]
        if row.get("trial", {}).get("status") == "unresolved_declaration":
            for path in info["paths"]:
                path.update(ok=False, grade="red", status="unresolved_declaration")
            info["observed"] = 0
        totals["paths"] += len(info["paths"])
        totals["stable_inputs"] += info.get("stable_inputs", 0)
        totals["observed"] += info.get("observed", 0)
        if info.get("observed"):
            totals["observed_cards"] += 1
            if not row["executable"]:
                row.update(executable=True, grade="yellow", reason="至少一条选择路径完成并复现额外效果，其他分支单独列出")
    return dict(totals)
