"""Persist supplementary countermeasure evidence separately from the first paired run."""
from collections import Counter

from . import diagnostics, reaction_contexts, rarity
from .analysis import recompile
from .bytecode import require
from .storage import digest


def plan(rows, reactions, roster, helpers):
    if not (roster.get("complete") and roster.get("catalog_sha256") == rarity.SNAPSHOT and
            helpers.get("source") and helpers.get("counter_outputs")):
        return {}
    selected = {r["id"]: r for r in rows if r.get("official_id") and r.get("compiled")
                and r.get("kind") == "countermeasure" and r["id"] in reactions
                and not reactions[r["id"]].get("accepted") and reactions[r["id"]].get("toggled")}
    if not selected:
        return {}
    desired = {k for r in selected.values() for k in [*r.get("literal_cards", []), *r.get("declared_cards", [])]}
    programs = {r["id"]: r["program_sha256"] for r in rows if r.get("compiled") and r.get("official_id")
                and (r["id"] in selected or r["id"] in desired)}
    # The baseline is included so a resumed worker can bind its result to the
    # original paired measurements without reading the active/latest pointer.
    return {"responses/paired": dict(subjects={k: reactions[k] for k in sorted(selected)},
                                     programs=programs, static_sha256=digest(roster))}


def run(payload, items, catalog, manifest, index, home, seed, helpers, reference):
    roster, raw = diagnostics.roster_for_task(payload, items, catalog, manifest, home, reference)
    rows = {r["id"]: r for r in raw}
    targets = payload["subjects"]
    programs, proofs, failures = {}, {}, {}
    for name, sha in payload["programs"].items():
        rows[name].update(compiled=True, program_sha256=sha)
        if name in targets:
            rows[name]["reaction"] = targets[name]
        try:
            programs[name] = recompile(items[name], manifest, index, sha, helpers=helpers, proofs=proofs)
        except (ValueError, TypeError, IndexError, KeyError) as exc:
            failures[name] = str(exc)
    info = reaction_contexts.context_info(home)
    results = reaction_contexts.observe(programs, proofs, home, seed, helpers, rows=rows, catalog=roster, targets=targets)
    require(results.keys() == targets.keys() and info == reaction_contexts.context_info(home), "反制对照来源或条目变化")
    return dict(results=results, seed=seed, source=info, compile_failed=failures)


def attach(rows, batch):
    if not batch:
        return {}
    totals = Counter(tested=0, pairs=0, repeated=0, triggered=0, accepted=0, effect_cards=0, added=0, control_hits=0)
    results = batch["results"]
    for card in rows:
        key = card["id"]
        if key not in results:
            continue
        group = results[key]
        base = card.get("reaction")
        require(base and not base.get("accepted") and base.get("toggled") and group["name"] == key
                and group["seed"] == batch["seed"] and group["baseline"]["sha256"] == digest(base)
                and group["eligible"] is False and card["kind"] == "countermeasure", "补充反制的对象或原始证据不一致")
        card["response"] = group
        totals["tested"] += 1
        totals["repeated"] += int(group["repeatable"])
        totals["pairs"] += len(group["samples"])
        totals["triggered"] += group["observed"]
        totals["control_hits"] += sum(bool(s.get("control", {}).get("triggerCount")) for s in group["samples"])
        accepted = [s for s in group["samples"] if s.get("accepted")]
        require(len(accepted) == group["accepted_count"] and bool(accepted) == group["accepted"],
                "补充反制结算数量不符")
        if not accepted:
            continue
        require(group["repeatable"] and group["toggled"] and len(group["mode_order"]) == 5
                and not card["static"].get("differing_fields") and card["static"].get("reference_match") is True
                and all(s["paired"] and s["settlement"] and s["experiment"]["matched"]
                        and s["experiment"]["opposite_results_equal"] and not s["control"]["triggerCount"]
                        and s["grade"] == "yellow" and not s["eligible"] for s in accepted),
                "补充反制缺少完整的激活对照或结算依据")
        totals["accepted"] += len(accepted)
        totals["effect_cards"] += 1
        if not card["executable"]:
            totals["added"] += 1
            card.update(executable=True, grade="yellow",
                        reason="补充反制局面通过激活与未激活对照。五次执行核对了回调、返回位置和额外结算")
        card["assumptions"].append("保留首次反制观测的缺项。补测只覆盖已触发的分支，未读取的返回值仍未证实")
    require(totals["tested"] == len(results), "补充反制目标记录缺失")
    return dict(totals, source=batch["source"], compile_failed=batch["compile_failed"])
