"""Targeted, offline hand selection with a second run omitting just the answer body."""
import json

from .. import kernel_bridge as bridge, revision, passive_events
from ..analysis import _profile, read_record, recompile
from ..bytecode import require
from ..choices import probe as choice
from ..experimental import probe
from ..predicate_trials import names
from ..storage import digest, fingerprint
from . import scenes, _driver, verification


ERRORS = (ValueError, IndexError, KeyError, TypeError)


def prepare(rows, programs, home, seed):
    home = bridge._home(home)
    src = _driver.info(home)
    data = (home / "BotData/cards.live.json").read_bytes()
    require(fingerprint(data) == src["cards_sha256"], "手牌试验参照已变化")
    definitions = json.loads(data)
    cases, fixtures, failures, staged = {}, {}, {}, {}
    for name, program in programs.items():
        try:
            row = rows[name]
            require(not row.get("abi_changes"), "changed_declaration")
            seq = scenes.build(row, program, fixtures)
            d = program["definition"]
            if "selectTargetOnPlayedFromHand" not in d:
                # Only a non-targeted predicate, and always run the local guard
                # separately before asking the engine to play the card.
                check = program.get("locals", {}).get("CanPlayFromHand")
                require(check and not row["static"]["select_target"]
                        and not any(s.get("fn") in ("GetTargetedCard", "WhichChooseOne") for s in check)
                        and not definitions[name].get("selectTargetOnPlayedFromHand"), "ambiguous_board_target")
                d = dict(d, selectTargetOnPlayedFromHand=False)
            require(d["selectTargetOnPlayedFromHand"] == row["static"]["select_target"], "selection_conflict")
            cases[name], staged[name] = seq, dict(program, definition=d)
        except ERRORS as exc:
            failures[name] = str(exc)
    require(not fixtures.keys() & (definitions.keys() | programs.keys()), "手牌局面重名")
    definitions.update(fixtures)
    return dict(home=home, source=src, cases=cases, definitions=definitions, programs=staged,
                failures=failures, seed=seed, opaque={k: names.slots(rows[k]) for k in cases if names.slots(rows[k])})


def exercise(plan, mode):
    cases, home = plan["cases"], plan["home"]
    if not cases:
        return {}
    driver = _driver.build(home, plan["source"]["choice_sha256"])
    static = {m["name"] for seq in cases.values() for sample in seq for m in sample["markers"]}
    rows = probe._observe(sorted(cases), plan["programs"], plan["seed"], mode, True, driver,
                          plan["definitions"], [], static, scene=cases)
    require([r["name"] for r in rows] == sorted(cases), "回复候选顺序变化")
    out = {}
    for row in rows:
        name = row["name"]
        if row["status"] != "paired_offers":
            out[name] = {"issue": row.get("error") or row["status"]}
            continue
        batches = row["comparisons"]
        require([b["label"] for b in batches] == [s["label"] for s in cases[name]], "手牌试验顺序变化")
        out[name] = {}
        for pair in batches:
            arms = []
            for arm in ("active", "idle"):
                group = pair[arm]
                require(group["name"] == name and group["seed"] == plan["seed"], "选牌来源错误")
                group.update({k: row[k] for k in ("mode", "repairDispatch", "definitionSource", "definitionOverrides")})
                choice._audit(group, set(), static)
                for t in group["paths"]:
                    t["label"] = pair["label"]
                arms.append(group["paths"])
            out[name][pair["label"]] = arms
    if plan["opaque"]:
        keys = sorted(plan["opaque"])
        masked = names.removed(plan, keys)
        masked["cases"] = {n: cases[n] for n in keys}
        erased = exercise(masked, mode)
        for n in keys:
            for scene in cases[n]:
                label = scene["label"]
                left, right = out[n].get(label, ()), erased[n].get(label, ())
                for i, seq in enumerate(left):
                    other = right[i] if i < len(right) else []
                    for j, path in enumerate(seq):
                        names.pair(path, other[j] if len(seq) == len(other) else None, plan["opaque"][n])
    require(_driver.info(home) == plan["source"], "手牌试验来源已改变")
    return out


MODES = ("baseline", "baseline", "bool0", "bool1", "bool0")


def _snapshot(row):
    return dict(program_sha256=row["program_sha256"], static_sha256=digest(row["static"]),
                query_sha256=digest(row["query_checks"]), inferred_defaults=row.get("inferred_defaults"))


def plan(cards, helpers, build):
    if build != revision.BASE or not helpers.get("selection_output") or not helpers.get("counter_outputs"):
        return {}
    subjects = {}
    for row in cards:
        if (row.get("official_id") and row.get("grade") == "red" and row.get("has_hand_entry")
                and "OnHandTargetSelected" in row["entries"] and row["static"].get("wait_for_hand_target")
                and row.get("query_checks", {}).get(passive_events.HAND, {}).get("query_verified")):
            subjects[row["id"]] = dict(_snapshot(row), queries=row["query_checks"], changes=row.get("abi_changes"))
    return {"confirmation/replies": dict(build=build, subjects=subjects)} if subjects else {}


def assess(test, rows, proofs, helpers):
    series = [exercise(test, mode) for mode in MODES]
    groups = {}
    for name, cases in test["cases"].items():
        desc = dict(name=name, source=_snapshot(rows[name]), grade="red", eligible=False, accepted=False,
                    samples=[], empty="unknown", cases_sha256=digest(cases), accepted_count=0)
        groups[name] = desc
        for scene in cases:
            label = scene["label"]
            try:
                seq = [out[name][label] for out in series]
                if not scene["offered"]:
                    desc["empty"] = verification.empty_case(test, rows[name], scene, seq)
                    desc["empty_sha256"] = digest(seq)
                    continue
                # Both copies must pass. Do not count a partial set of offered ids.
                batch = [verification.confirm(test, rows[name], scene, i, seq, helpers, proofs.get(name, []))
                         for i in range(len(scene["offered"]))]
                desc["samples"].extend(batch)
            except ERRORS as exc:
                if scene["offered"]:
                    for i in range(len(scene["offered"])):
                        desc["samples"].append(dict(label=label, answerIndex=i, accepted=False, grade="red",
                                                    eligible=False, issue=str(exc), expected_ids=scene["offered"]))
                else:
                    desc["empty_issue"] = str(exc)
        if desc["empty"] == "unknown":
            for sample in desc["samples"]:
                if sample["accepted"]:
                    sample.update(accepted=False, grade="red", issue="empty_hand_not_checked")
        count = sum(t["accepted"] for t in desc["samples"])
        desc.update(accepted=bool(count), accepted_count=count, grade="yellow" if count else "red")
    return groups


def run(payload, items, manifest, index, home, seed, helpers, reference):
    rows, programs, failures, proofs = {}, {}, {}, {}
    for name, desc in payload["subjects"].items():
        try:
            item = items[name]
            static = _profile(item, read_record(item, manifest), reference)
            require(payload["build"] == revision.BASE == item["steam_build"] and digest(static) == desc["static_sha256"]
                    and digest(desc["queries"]) == desc["query_sha256"], "手牌选择依据变动")
            program = recompile(item, manifest, index, desc["program_sha256"], proofs=proofs, helpers=helpers)
            rows[name] = dict(item, program_sha256=desc["program_sha256"], static=static, entries=program["entrypoints"],
                              inferred_defaults=desc["inferred_defaults"], abi_changes=desc["changes"],
                              query_checks=desc["queries"])
            programs[name] = program
        except ERRORS as exc:
            failures[name] = str(exc)
    test = prepare(rows, programs, home, seed)
    failures.update(test["failures"])
    groups = assess(test, rows, proofs, helpers)
    return dict(build=payload["build"], seed=seed, source=test["source"], modes=list(MODES), groups=groups,
                summary=verification.summary(groups), excluded=failures, eligible=False, live_verified=False)


def attach(report, batch):
    if not batch:
        return
    rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
    require(batch["build"] == revision.BASE and batch["summary"] == verification.summary(batch["groups"])
            and batch["eligible"] is batch["live_verified"] is False and tuple(batch["modes"]) == MODES,
            "手牌选择试验口径或来源变化")
    for name, group in batch["groups"].items():
        row = rows[name]
        require(row["grade"] == "red" and not row["executable"] and _snapshot(row) == group["source"]
                and name == group["name"] and not row["abi_changes"] and not group["eligible"], "手牌选择证据不符")
        accepted = [s for s in group["samples"] if s["accepted"]]
        require(bool(accepted) == group["accepted"] and len(accepted) == group["accepted_count"],
                "手牌选择数量有误")
        for sample in accepted:
            expected = sample["expected_ids"]
            twin = [t["hand_id"] for t in accepted if t["label"] == sample["label"]]
            receipt = sample["digests"]
            require(expected and all(type(card_id) is int and card_id > 0 for card_id in expected)
                    and type(sample["answerIndex"]) is int and 0 <= sample["answerIndex"] < len(expected)
                    and len(sample["selectionEvents"]) == 1 and sample["name"] == name and sample["seed"] == batch["seed"]
                    and sample["hand_id"] == sample["lastHandTarget"] == expected[sample["answerIndex"]]
                    == sample["control"]["answer"] == sample["selected"]["id"] == sample["selectionEvents"][0]["chosenId"]
                    and group["empty"] in ("guard_rejected", "zero_ignored") and sample["control"]["skipped"] == 1
                    and expected == twin and len(set(twin)) == len(twin) and expected == [p["id"] for p in sample["offers"]]
                    and sample["selectionEvents"][0]["entry"] == row["entries"]["OnHandTargetSelected"]
                    and sample["selectionEvents"][0]["entryReached"] and not sample["missing"]
                    and len(receipt) == len(MODES) and receipt[0] == receipt[1] and receipt[2] == receipt[4]
                    and sample["grade"] == "yellow" and sample["eligible"] is False and sample["repeatable"]
                    and (sample["after"] != sample["control"]["after"] or sample["affected"] != sample["control"]["affected"]),
                    "手牌选择目标或重放结果无法核对")
        row["hand_replies"] = group
        if not accepted:
            continue
        limited = all(s["counterOnly"] for s in accepted)
        row.update(grade="yellow", executable=True, counter_only=limited, reason=(
            "手牌选择后仅复现内部字段变化，其他效果待核对" if limited else
            "选择手牌后触发了可重复的额外结算，目标选择与实际实例一致，符号仍依赖推断"))
        row["assumptions"].append("只核对合成手牌中实际给出的选项。空列表返回的编号 0 不算有效选择")
    report["hand_replies"] = {k: v for k, v in batch.items() if k != "groups"}
