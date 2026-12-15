"""Repeat actual offline actions and audit local outputs against the consuming calculation."""
from collections import Counter

from .actions import NUMERIC, OPERATIONS, probe_action
from .analysis import recompile
from .bytecode import require
from .histories import compact
from .storage import digest
from .validation import observed, test_updates, unknowns, unresolved_dependencies


def returned_effect(row):
    """A scalar requires an assigned value and a single matching consumption.

    In particular, neither reaching the local routine nor a default zero value
    from an unassigned output is an effect. Multiple broadcasts need separate
    intervals and remain ungraded here.
    """
    op = NUMERIC.get(row.get("event"))
    before, after = row.get("inputAmount"), row.get("settledAmount")
    inputs, outputs = row.get("callbackInputs") or {}, row.get("callbackOutputs") or {}
    if (not op or row.get("isCalculation") is not True or row.get("localEntry") is not True
            or row.get("returnedChange") is not True or row.get("dispatchCount") != 1
            or type(before) is not int or type(after) is not int or before == after or not 1 <= before <= 99
            or type(inputs.get("damage")) is not int or inputs["damage"] != before
            or type(row.get("receiverId")) is not int or type(row.get("dealerId")) is not int
            or not isinstance(inputs.get("toCard"), dict) or inputs["toCard"].get("cardId") != row["receiverId"]
            or inputs.get("fromAttack") is not (row.get("scene") not in ("effect", "fight"))):
        return False
    if op == "own_modifier":
        if row["dealerId"] != 31 or inputs.get("fromFight") is not (row.get("scene") == "fight"):
            return False
        slot = "newDamage"
    else:
        dealer = inputs.get("cardDealingDamage")
        if not isinstance(dealer, dict) or dealer.get("cardId") != row["dealerId"]:
            return False
        if op == "add_modifier":
            if inputs.get("isDefenderDamage") is not False or outputs.get("reRunAtEnd") is not False:
                return False
        elif inputs.get("isRedirected") is not False or type(outputs.get("stopAdding")) is not bool:
            return False
        slot = "damageToAdd"
    value = outputs.get(slot)
    writes = [s for s in row.get("outputAssignments", ()) if s.startswith("set " + slot + " = ")]
    if type(value) is not int or not writes or writes[-1] != f"set {slot} = {value}":
        return False
    target = max(0, value if op == "own_modifier" else before + value)
    return after == (target if op == "after_modifier" else min(99, target))


def _variants(operation):
    options = {
        "own_modifier": ("normal", "hq", "effect", "fight", "low", "high", "tank", "air", "armored"),
        "add_modifier": ("normal", "opponent", "hq", "opponent_hq", "effect", "tank", "air", "armored"),
        "after_modifier": ("normal", "opponent", "hq", "opponent_hq", "effect", "low", "high"),
        "deal": ("normal", "effect", "hq", "tank", "air"),
        "observe_damage": ("normal", "effect", "opponent", "hq", "opponent_hq"),
        "receive_damage": ("normal", "effect"),
        "attack": ("normal", "hq", "support", "tank", "air"),
        "observe_attack": ("normal", "hq", "opponent", "opponent_hq"),
        "draw_other": ("normal", "turn_draw", "opponent", "hand"),
        "pin_pair": ("normal", "receiver"), "unpair": ("normal", "receiver"),
        "observe_move": ("normal", "opponent"), "slot": ("normal", "opponent", "hand"),
        "spawn_other": ("normal", "opponent", "hand"), "discard_other": ("normal", "opponent"),
        "defense_other": ("normal", "opponent"), "cost_other": ("normal", "opponent"),
    }
    return options.get(operation, ("normal",))


def plan(rows, deployments, priority):
    by_id = {r["id"]: r for r in rows}
    profiles = [by_id[k]["static"] for k, d in deployments.items() if d.get("ok")]
    fixtures = {}
    for label, kinds, armor in (("tank", ("tank",), False), ("air", ("fighter", "bomber"), False),
                                 ("armored", ("tank",), True)):
        matches = sorted(p["id"] for p in profiles if p.get("reference_match") and p.get("eligible_for_probe")
                         and p["stats"]["kind"] in kinds and bool(p["heavy_armor"]) == armor)
        if matches:
            fixtures[label] = matches[0]
    jobs = {}
    for event, operation in OPERATIONS.items():
        subjects, upgrades = {}, {}
        for row in rows:
            if event not in row.get("entries", {}) and event not in row.get("local_events", {}):
                continue
            key = row["id"]
            if operation == "veteran":
                partner = by_id.get(key + "_vet", {})
                profile = partner.get("static", {})
                if (not profile.get("reference_match") or profile.get("differing_fields")
                        or partner.get("segments") != 0 or profile.get("trigger_count") != 0
                        or set(profile.get("unknowns", ())) - {"variant_parent", "effect_type"}):
                    continue
                upgrades[key] = partner["id"]
            subjects[key] = row["program_sha256"]
        if not subjects:
            continue
        for variant in _variants(operation):
            if variant in ("tank", "armored", "air") and variant not in fixtures:
                continue
            jobs[f"action/{event}/{variant}"] = dict(event=event, variant=variant, subjects=subjects,
                                                      fixture=fixtures.get(variant), upgrades=upgrades)
    return dict(sorted(jobs.items(), key=lambda t: (-len(t[1]["subjects"].keys() & priority),
                                                      -len(t[1]["subjects"]), t[0])))


def run(payload, items, manifest, index, home, seed, helpers):
    event, variant = payload["event"], payload["variant"]
    require(event in OPERATIONS and variant in _variants(OPERATIONS[event]), "缺少对应的动作条件")
    programs, proofs, outcomes, addresses = {}, {}, {}, {}
    for key, checksum in payload["subjects"].items():
        try:
            program = recompile(items[key], manifest, index, checksum, proofs=proofs, helpers=helpers)
            local = event in program.get("locals", {})
            require(local != (event in program["entrypoints"]), "同名入口缺失或冲突")
            addresses[key] = program["locals"][event][0]["bo"] if local else program["entrypoints"][event]
            programs[key] = program
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            outcomes[key] = dict(name=key, event=event, scene=variant, ok=False,
                                 status="compile_changed", error=str(exc), eligible=False)
    keys = sorted(programs)
    if not keys:
        return outcomes
    upgrades = [payload["upgrades"][k] for k in keys] if payload["upgrades"] else []
    results = [probe_action(keys, programs, home, seed, event=event, variant=variant,
                            fixture=payload["fixture"], upgrades=upgrades) for _ in range(2)]
    for key, base, again in zip(keys, *results, strict=True):
        require(key == base["name"] == again["name"], "动作试验返回卡牌不同")
        same = digest(base) == digest(again)
        expected = (base.get("entry") == addresses[key] and base.get("event") == event
                    and base.get("scene") == variant
                    and base.get("isCalculation") is (event in NUMERIC)
                    and base.get("localEntry") is (event in programs[key].get("locals", {})))
        absent = set(unknowns(base)) | set(unresolved_dependencies(base))
        for call in (*base.get("calls", []), *base.get("guardCalls", [])):
            name = call.partition("(")[0]
            if name in helpers.get("spawn", {}).get("wrappers", {}):
                absent.add(name + "<事件中生成>")
        valid = same and expected and not absent and observed(base, experimental=True)
        result = dict(base, ok=bool(valid), repeatable=same, missing=sorted(absent),
                      baseline_equivalent=expected, observed_sha256=digest(base))
        if not same:
            result.update(status="repeat_mismatch", error="动作重复执行不一致")
        elif base.get("ok") and not valid:
            result.update(status="action_incomplete", error="动作证据不完整，返回值或依赖未确认")
        outcomes[key] = result
    test_updates(outcomes, programs, proofs, home, seed, helpers, action=payload)
    return {k: {**compact(t), "fixture": t.get("fixture"), "upgrade": t.get("upgrade")}
            for k, t in outcomes.items()}


def attach(rows, batches):
    by_id = {c["id"]: c for c in rows}
    found, added, totals, groups = set(), set(), Counter(), {}
    for label, batch in batches.items():
        event, variant = label.split("/")
        counts = Counter(tested=0, entered=0, observed=0, returned=0, fields=0)
        for key, t in batch.items():
            row = by_id[key]
            require(event in OPERATIONS and t["scene"] == variant and t["event"] == event and
                    (event in row.get("entries", {}) or event in row.get("local_events", {})), "动作入口身份不符")
            if set(row.get("static", {}).get("differing_fields", ())) & {
                    "trigger_count", "suppression_trigger_count", "keywords", "innate_abilities"}:
                t.update(ok=False, status="unresolved_declaration", error="静态触发或能力定义已变化")
            counts["tested"] += 1
            counts["entered"] += int(bool(t.get("entryReached")))
            row.setdefault("actions", {})[label] = t
            t["grade"] = "yellow" if t["ok"] else "red"
            if not t["ok"]:
                continue
            require(t.get("repeatable") and t.get("baseline_equivalent") and t.get("entryReached")
                    and t.get("extraChange") and not t.get("missing") and not t.get("choicePending")
                    and (event not in NUMERIC or returned_effect(t)), "动作证据不完整")
            counts["observed"] += 1
            counts["returned"] += int(bool(t.get("returnedChange")))
            counts["fields"] += int(bool(t.get("counterOnly")))
            found.add((key, event))
            if t.get("upgrade"):
                row["assumptions"].append("老兵属性使用同版本已对照的 _vet 形态，配对依据为内核命名约定")
            row.setdefault("observed_actions", []).append(label)
            if event not in row.setdefault("observed_events", []):
                row["observed_events"].append(event)
            if not row["executable"]:
                added.add(key)
                row.update(executable=True, grade="yellow", reason=(
                    "在离线结算中确认回调赋值及最终数值变化，符号仍依赖推断" if event in NUMERIC else
                    "在目标事件内复现状态变化，动作与触发顺序依赖离线内核"))
        groups[label] = dict(counts)
        totals.update(counts)
    return dict(totals, groups=groups, cards=len({k for k, _ in found}), events=len(found), added=len(added))
