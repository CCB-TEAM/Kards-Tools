"""Pair countermeasure triggers with the same opposing move while unarmed."""
from collections import Counter
from .analysis import recompile
from .bytecode import require
from .reaction_evidence import observe
from .storage import digest
from .validation import unknowns


def plan(rows):
    group = {r["id"]: r["program_sha256"] for r in rows if r.get("compiled")
             and r.get("kind") == "countermeasure"}
    return {"reactions": group} if group else {}


def _toggle(row):
    value = row.get("toggle") or {}
    if not value.get("verified"):
        return False
    cost = value.get("cost")
    return (type(cost) is int and 0 <= cost <= value["initial"] and value["paid"] == cost == value["refund"]
            and value["remaining"] + cost == value["initial"] and value["first"] and value["second"]
            and value["listed"] and value["active"]["activated"] > 0 and value["cancelled"]["activated"] == 0
            and value["active"]["location"] == value["cancelled"]["location"] == 3
            and value["active"]["owner"] == value["cancelled"]["owner"] == 1)


def summarize_group(group, replay):
    same = digest(group) == digest(replay)
    toggle = same and _toggle(group)
    paths = []
    for trial in group["samples"]:
        control = trial.get("control") or {}
        paired = bool(toggle and trial.get("pairedTrigger") and trial.get("matchedControl")
                      and trial.get("spent") and trial.get("triggerCount") == 1
                      and control.get("triggerCount") == 0 and not control.get("spent")
                      and trial.get("beforeDigest") and trial["beforeDigest"] == control.get("beforeDigest"))
        missing = set(unknowns(trial))
        if trial.get("triggerObserved"):
            missing.add("GotchaTriggered")
        for fn in trial.get("externalQueries", []):
            missing.add(fn + "<完整静态卡池>")
        # Keep the evidence of a registered, paid and spent reaction separate
        # from the unknown result consumed by the caller.
        paths.append(dict(trial, ok=False, eligible=False, paired=paired, repeatable=same,
                          missing=sorted(missing), grade="red", output_verified=False))
    return dict(status=group["status"] if same else "repeat_mismatch", repeatable=same,
                toggle=group.get("toggle"), toggled=toggle, samples=paths, sha256=digest(group),
                observed=sum(t["paired"] for t in paths), eligible=False, ok=False,
                unsupported=group.get("unsupportedTriggers", []))


def run(payload, items, manifest, index, home, seed, helpers):
    programs, proofs, result = {}, {}, {}
    for key, checksum in payload.items():
        try:
            programs[key] = recompile(items[key], manifest, index, checksum, helpers=helpers, proofs=proofs)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            result[key] = dict(status="compile_changed", error=str(exc), ok=False, samples=[], observed=0)
    result.update(observe(programs, proofs, home, seed, helpers))
    return result


def attach(rows, batches):
    summary = Counter(tested=0, repeated=0, toggled=0, pairs=0, triggered=0,
                      cards=0, state_diff=0, only_output=0, control_hits=0, accepted=0, effect_cards=0, added=0)
    for card in rows:
        if card["id"] not in batches:
            continue
        result = card["reaction"] = batches[card["id"]]
        summary["tested"] += 1
        summary["repeated"] += int(bool(result.get("repeatable")))
        summary["toggled"] += int(bool(result.get("toggled")))
        summary["cards"] += int(result["observed"] > 0)
        if not card["executable"] and result["observed"]:
            card["reason"] = "已观察激活后的反制触发，回调的返回值尚未核对"
        if set(card.get("static", {}).get("differing_fields", [])) & {
                "keywords", "trigger_count", "suppression_trigger_count", "innate_abilities"}:
            for trial in result["samples"]:
                trial.update(accepted=False, grade="red", basis="反制触发或固有能力声明变化")
            result.update(accepted=False, accepted_count=0)
        if result.get("accepted"):
            accepted = [s for s in result["samples"] if s.get("accepted")]
            require(accepted and len(accepted) == result["accepted_count"]
                    and all(s["paired"] and s["settlement"] and s["experiment"]["matched"]
                            and s["grade"] == "yellow" for s in accepted), "反制对照缺少可核对的试验结果")
            summary["accepted"] += len(accepted)
            summary["effect_cards"] += 1
            if not card["executable"]:
                summary["added"] += 1
                card.update(executable=True, grade="yellow",
                            reason="激活与未激活对照存在可复现差异，未读取的返回值已做双值试验")
                card["assumptions"].append("仅限本次反制结算，返回值本身仍未证实")
        for trial in result["samples"]:
            summary["pairs"] += 1
            summary["triggered"] += int(trial["paired"])
            summary["state_diff"] += int(trial["paired"] and trial["otherStateDiffers"])
            summary["only_output"] += int(trial["paired"] and trial["onlyMissingTriggerOutput"])
            summary["control_hits"] += int(bool(trial["control"].get("triggerCount")))
    return dict(summary)
