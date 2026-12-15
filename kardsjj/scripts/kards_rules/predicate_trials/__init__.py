"""Additional full hand actions from recovered conditions, scoped to the tested scene."""
from collections import defaultdict
import json

from .. import kernel_bridge as bridge, validation, revision
from ..analysis import _profile, read_record, recompile
from ..bytecode import require
from ..event_contexts.probe import _profiles
from ..experimental import probe
from ..storage import digest, fingerprint
from . import _driver, scenes, audit, names


def prepare(programs, rows, home):
    home = bridge._home(home)
    info = _driver.info(home)
    data = (home / "BotData/cards.live.json").read_bytes()
    require(fingerprint(data) == info["cards_sha256"], "局面参照在读取期间变化")
    key = home / "KLink.Bot/Effects/GameplayTagTable.cs"
    profiles = _profiles(home, bridge._sha(key), info["cards_sha256"])
    definitions, generated, cases, failures = json.loads(data), {}, {}, {}
    for name, program in programs.items():
        row = rows[name]
        try:
            require(digest(program) == row["program_sha256"] and row["static"]["reference_match"]
                    and row["static"]["reference_pinned"] and row["static"]["sha256"] == row["sha256"]
                    and row["has_hand_entry"] and not row.get("abi_changes"), "unverified_input")
            evidence = row.get("query_checks", {}).get("CanPlayFromHand")
            if ("CanPlayFromHand" in program.get("locals", {}) or row["static"]["select_target"]) and not (
                    evidence and evidence.get("query_verified") and evidence.get("status") == "conditional"):
                continue
            positive = scenes.target_cases(row, program, evidence, generated)
            if row["static"]["select_target"] and not any(s["expected"] is False for s in positive):
                continue
            mixed = scenes.mixed_cases(row, program, generated, profiles)
            if positive or mixed:
                cases[name] = positive + mixed
        except (TypeError, KeyError, ValueError, IndexError) as exc:
            failures[name] = str(exc)
    require(not generated.keys() & (definitions.keys() | programs.keys()), "临时单位与正式卡重名")
    definitions.update(generated)
    return dict(home=home, source=info, cases=cases, definitions=definitions, programs=programs, failures=failures,
                opaque={k: names.slots(rows[k]) for k in cases if names.slots(rows[k])})


def exercise(plan, mode, selection=None):
    cases = plan["cases"]
    if selection is not None:
        cases = {n: [case for case in cases[n] if case["label"] in labels] for n, labels in selection.items() if labels}
    if not cases:
        return {}
    home, source = plan["home"], plan["source"]
    driver = _driver.build(home, source["experiment_sha256"])
    static = {m["name"] for positions in cases.values() for scene in positions for m in scene["markers"]}
    require(all(k.startswith(scenes.PREFIX) for k in static), "测试单位来源不明")
    rows = probe._observe(sorted(cases), plan["programs"], plan["seed"], mode, True, driver,
                          plan["definitions"], [], static, scene=cases)
    output = {}
    require([row["name"] for row in rows] == sorted(cases), "出牌条件重跑卡牌顺序不一致")
    for row in rows:
        name = row["name"]
        series = row.get("variants") or []
        if row["status"] != "predicates_sampled":
            output[name] = {"issue": row.get("error", row["status"])}
            continue
        require(len({s["label"] for s in series}) == len(series) and
                [s["label"] for s in series] == [c["label"] for c in cases[name]] and
                all(s["name"] == name and s["seed"] == plan["seed"] for s in series), "出牌条件重跑顺序不一致")
        for test in series:
            test.update(experimental=True, eligible=False, mode=mode)
        output[name] = {s["label"]: s for s in series}
    active = {n: [s["label"] for s in cases[n]] for n in sorted(cases.keys() & plan["opaque"].keys())}
    if active:
        erased = exercise(names.removed(plan, active), mode, active)
        for n, labels in active.items():
            for label in labels:
                if label in output[n]:
                    names.pair(output[n][label], erased[n].get(label), plan["opaque"][n])
    require(_driver.info(home) == source, "出牌条件试验程序变化")
    return output


STATUSES = {"effect_not_observed", "no_effect_calls", "no_legal_target", "vm_warning", "play_rejected", "local_diagnostic"}
ERRORS = (ValueError, KeyError, TypeError, IndexError)


def _subject(row):
    return dict(program_sha256=row["program_sha256"], static_sha256=digest(row["static"]),
                query_sha256=digest(row.get("query_checks", {}).get("CanPlayFromHand")),
                inferred_defaults=row.get("inferred_defaults"),
                prior_sha256=digest(row["trial"]) if "trial" in row else row["trial_sha256"])


def plan(rows, helpers, build):
    if build != revision.BASE or not helpers.get("source"):
        return {}
    subjects = {}
    for row in rows:
        if not (row.get("official_id") and row["grade"] == "red" and row.get("has_hand_entry")
                and not row.get("abi_changes") and row.get("static", {}).get("reference_match")
                and row.get("trial", {}).get("status") in STATUSES and not row["trial"].get("derived")):
            continue
        source = _subject(row)
        source["query"] = row.get("query_checks", {}).get("CanPlayFromHand")
        subjects[row["id"]] = source
    return {"confirmation/hand": dict(subjects=subjects, build=build)} if subjects else {}


def _repeat(path, replay, scene, row, test):
    require(digest(path) == digest(replay), "repeat_mismatch")
    require(not validation.receiver_hits(test["programs"][row["id"]], path), "unverified_receiver")
    audit.inputs(path, scene, row, test["definitions"], test["seed"])
    if scene["expected"] is False:
        require(audit.rejected(path), "negative_changed")
    elif scene["expected"] is True:
        require(path["target"] == scene["preferred"] and path["canPlay"] and path["played"], "target_disagrees")


def _decide(path, scene, row, modes, reruns, proof, delta):
    trial = dict(path, missing=audit.missing(path), repeatable=True, baseline_equivalent=True)
    if modes:
        variants = [batch[row["id"]][scene["label"]] for batch in reruns]
        require([s["mode"] for s in variants] == list(modes), "wrong_return_replay")
        for variant in variants:
            require(audit.stamp(variant) == audit.stamp(path) and audit.compare(variant, scene, row) == delta
                    and not audit.missing(variant) and (not names.slots(row) or
                    variant.get("name_check", {}).get("matched")), "return_changes_outcome")
        validation.reconsider(trial, variants, proof)
        require(trial.get("experiment", {}).get("matched") and trial["ok"] and not trial["missing"],
                "return_experiment_failed")
    else:
        require(not trial["missing"] and validation.observed(trial, experimental=True), "unverified_trace")
    # Keep enough information for a read-only diff and deterministic reconstruction.
    c = trial["control"]
    baseline = audit.describe(scene, path, None)
    baseline.update({k: trial[k] for k in ("name", "seed", "status", "before", "after", "entry", "target",
                                         "guardCalls", "calls", "steps", "events", "checkedInputs", "missing",
                                         "entryCount", "skipped", "warnings", "dependencies", "localRuns",
                                         "restoredReturns", "played", "canPlay")})
    baseline.update(accepted=True, grade="yellow", repeatable=True, counterOnly=False, scene=scene,
                    delta=delta, control={k: c[k] for k in ("after", "entryCount", "skipped", "status", "events")},
                    control_sha256=digest(c), start_sha256=digest(trial["atStart"]), end_sha256=digest(trial["atEnd"]))
    for k, v in ((baseline, trial), (baseline["control"], c)):
        k["affected"] = [p for p in v["atEnd"] if p["id"] in delta["ids"]]
    if "experiment" in trial:
        baseline["experiment"] = trial["experiment"]
    if "name_check" in path:
        baseline["name_check"] = path["name_check"]
    return baseline


def assess(test, rows, helpers, proofs):
    results, candidates, modes_by_key = {}, {}, defaultdict(lambda: defaultdict(list))
    paths = exercise(test, "baseline")
    repeat = exercise(test, "baseline")
    for name, scenes_for_card in test["cases"].items():
        row = rows[name]
        group = results[name] = dict(name=name, source=_subject(row), eligible=False, live_verified=False,
                                     grade="red", samples=[], accepted=False, accepted_count=0,
                                     inputs_sha256=digest(scenes_for_card))
        failed_guard = False
        for scene in scenes_for_card:
            label, key = scene["label"], (name, scene["label"])
            path = paths[name].get(label, {})
            samples = group["samples"]
            try:
                _repeat(path, repeat[name][label], scene, row, test)
            except ERRORS as exc:
                samples.append(audit.describe(scene, path, str(exc)))
                failed_guard |= scene["expected"] is not None
                continue
            if scene["expected"] is False:
                samples.append(audit.describe(scene, path, None, rejected=True, repeatable=True,
                                              name_check=path.get("name_check")))
                continue
            try:
                delta = audit.compare(path, scene, row)
                missing = audit.missing(path)
                modes = validation.required_modes(dict(path, missing=missing), proofs.get(name), helpers)
                require(not missing or modes, "unverified_dependency")
                candidates[key] = len(samples), path, scene, modes, delta
                if modes:
                    modes_by_key[modes][name].append(label)
                samples.append(None)
            except ERRORS as exc:
                samples.append(audit.describe(scene, path, str(exc)))
        group["guards_equal"] = not failed_guard
    repeats = {key: [exercise(test, mode, selection) for mode in key] for key, selection in modes_by_key.items()}
    for (name, _), (i, path, scene, modes, delta) in candidates.items():
        group = results[name]
        try:
            require(group["guards_equal"], "unverified_targets")
            sample = _decide(path, scene, rows[name], modes, repeats.get(modes), proofs.get(name, []), delta)
            group.update(grade="yellow", accepted=True, accepted_count=group["accepted_count"] + 1)
        except ERRORS as exc:
            sample = audit.describe(scene, path, str(exc))
        group["samples"][i] = sample
    return results


def run(payload, items, manifest, index, home, seed, helpers, reference):
    rows, programs, failures, proofs = {}, {}, {}, {}
    for name, desc in payload["subjects"].items():
        try:
            item = items[name]
            static = _profile(item, read_record(item, manifest), reference)
            require(payload["build"] == revision.BASE == item["steam_build"] and digest(static) == desc["static_sha256"]
                    and digest(desc["query"]) == desc["query_sha256"], "条件出牌的声明或查询结果变化")
            program = recompile(item, manifest, index, desc["program_sha256"], proofs=proofs, helpers=helpers)
            rows[name] = dict(item, program_sha256=desc["program_sha256"], static=static,
                              inferred_defaults=desc["inferred_defaults"], entries=program["entrypoints"],
                              has_hand_entry="OnPlayedFromHand" in program["entrypoints"],
                              query_checks={"CanPlayFromHand": desc["query"]})
            programs[name] = program
        except ERRORS as exc:
            failures[name] = str(exc)
    test = prepare(programs, rows, home)
    test["seed"] = seed
    failures.update(test["failures"])
    # The old observation belongs to the report. Bind it by digest without copying
    # a new version of its evidence into every queued task.
    for name in rows:
        rows[name]["trial_sha256"] = payload["subjects"][name]["prior_sha256"]
    groups = assess(test, rows, helpers, proofs)
    return dict(groups=groups, build=payload["build"], seed=seed, source=test["source"], failures=failures,
                summary=audit.summarize(groups, failures), eligible=False, live_verified=False)


def attach(report, batch):
    if not batch:
        return
    rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
    require(batch["build"] == revision.BASE and batch["eligible"] is batch["live_verified"] is False
            and batch["summary"] == audit.summarize(batch["groups"], batch["failures"]), "条件出牌来源或汇总不一致")
    for name, group in batch["groups"].items():
        row = rows[name]
        require(row["grade"] == "red" and not row["executable"] and _subject(row) == group["source"]
                and group["name"] == name and group["eligible"] is group["live_verified"] is False,
                "条件出牌原始依据不一致")
        passed = [s for s in group["samples"] if s["accepted"]]
        require(bool(passed) == group["accepted"] and len(passed) == group["accepted_count"], "条件出牌计数错误")
        for s in passed:
            require(s["name"] == name and s["seed"] == batch["seed"] and group["guards_equal"]
                    and s["expected"] is not False and s["grade"] == "yellow" and s["eligible"] is False
                    and s["entry"] == row["entries"]["OnPlayedFromHand"] and s["played"] and s["canPlay"]
                    and not s["issue"] and not s["missing"] and s["repeatable"] and not s["counterOnly"]
                    and s["control"]["entryCount"] == s["control"]["skipped"] == s["entryCount"] == 1
                    and s["skipped"] == 0 and (s["delta"]["ids"] or s["delta"]["fields"])
                    and s["scene_sha256"] == digest(s["scene"]) and s["control"]["status"] == "entry_not_reached"
                    and s["control"]["after"]["kredits"] == s["before"]["kredits"] - s["before"]["cost"]
                    and (s["after"] != s["control"]["after"] or s["affected"] != s["control"]["affected"]),
                    "不能将未核对的条件出牌计入黄级")
        row["predicate_tests"] = group
        if passed:
            row.update(grade="yellow", executable=True, counter_only=False,
                       reason="附加条件下正常出牌，重复结算与跳过效果的对照有差异，符号仍依赖推断")
            row["assumptions"].append("只核对所列合成目标和局面。对照保留选目标、费用和普通落位，略过出牌入口")
    report["predicate_tests"] = {k: v for k, v in batch.items() if k != "groups"}
