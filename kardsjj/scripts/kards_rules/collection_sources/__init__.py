"""Cross-card evidence for typed collection producers. No production rule registration."""
from collections import Counter
from pathlib import Path

from .. import (alignment, asset_registry, helper_evidence, inventory, kernel_bridge,
                novel_candidates, result_slots, symbol_evidence)
from ..bytecode import require
from ..entry_collections import elements, structure
from ..entry_extensions import recovery
from . import contracts, lower, probe, resolve, validation


def _summary(group, cards, rejected):
    sources = [d for item in cards.values() for d in item["sources"]]
    segments = [d["segment"] for d in sources if "segment" in d]
    pairs = [d for d in sources if "alternatives" in d]
    hypotheses = [p for d in pairs for p in d["alternatives"]]
    comparisons = [c for d in pairs for c in d["comparison"].get("cases", ())]
    return dict(input_cards=len(group), input_official=sum(bool(u.item.get("official_id")) for u in group.values()),
                cards=len(cards), official_cards=sum(v["official"] for v in cards.values()),
                sources=len(sources), status=dict(Counter(d["status"] for d in sources)),
                sole_typed_routine=sum(d["sole_typed_routine"] for d in sources),
                typed_slots_narrowed=sum(d["untyped_declarations"] != d["typed_declarations"] for d in sources),
                names_added=sum(len(d["base"]) > 1 and d["status"] == "inferred" for d in sources),
                segments=len(segments), segment_modes=dict(Counter(p["mode"] for p in segments)),
                trial_status=dict(Counter(p["trial"]["status"] for p in segments)),
                cases=sum(len(p["trial"].get("cases", ())) for p in segments),
                ambiguous_events=len(pairs), paired_variants=len(hypotheses),
                paired_status=dict(Counter(p["trial"]["status"] for p in hypotheses)),
                paired_cases=sum(len(p["trial"].get("cases", ())) for p in hypotheses),
                counterfactual_queries=sum(len(p.get("counterfactual", {}).get("cases", ())) for p in hypotheses),
                different_orders=sum(c["same_targets"] and not c["same_order"] for c in comparisons),
                different_targets=sum(not c["same_targets"] for c in comparisons),
                different_boards=sum(not c["same_board"] for c in comparisons), skipped=dict(rejected))


def _report(plan, pending, include_programs):
    report = plan.report()
    if include_programs:
        report["diagnostic_program"] = plan.program
        if plan.event:
            report["candidate_event"] = plan.event
    pending.append((report, plan))
    return report


def _evidence(held, name):
    match = held["source_names"].get(name, {})
    return not held["errors"] and match.get("matched", 0) >= 2 and not match.get("wrong")


def _group(group, rules, cursors, declarations, model, shared, held, pending, include_programs):
    cards, rejected = {}, Counter()
    for key, u in group.items():
        sources = []
        parts, solution = resolve.fragments(u, declarations[key], shared, cursors[key], model, rules.schema.model)
        for part in parts:
            try:
                d = resolve.source(u, part, solution)
            except ValueError as exc:
                rejected[str(exc)] += 1
                continue
            sources.append(d)
            d["body"] = part.body or None
            try:
                if d["name"] in (contracts.ALL, contracts.NEIGHBORS, contracts.READ):
                    require(_evidence(held, d["name"]), "insufficient_holdout")
                    plan = lower.segment(u, part, d, solution)
                    d["segment"] = _report(plan, pending, include_programs)
                elif part.body == "append_card_id" and set(d["candidates"]) == set(contracts.SIDE):
                    require(all(_evidence(held, name) for name in contracts.SIDE), "insufficient_pair_holdout")
                    plans = lower.alternatives(u, part, d, solution, rules.schema, declarations[key])
                    d["alternatives"] = [_report(plan, pending, include_programs) for plan in plans]
                    d["comparison"] = dict(status="not_run", winner=None)
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                d["issue"] = str(exc)[:120]
                rejected[d["issue"]] += 1
        if sources:
            additional = [dict(opcode=k[0], reference=k[1], name=name,
                               holdout=held["additional_symbols"].get(name, {}), execution_verified=False)
                          for k, name in validation.revisions(solution)]
            cards[key] = dict(sources=sources, additional_symbols=additional, sha256=u.item["sha256"],
                              official=bool(u.item.get("official_id")), whole_card=False, execution_verified=False)
    return cards, rejected


def inspect_sources(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None,
                    seed=1, include_programs=False, run_trials=True):
    """Return inferred sources, unresolved alternatives and repeatable offline observations."""
    require(type(seed) is int and 0 <= seed < 2**64, "invalid_seed")
    home = Path(home).resolve()
    data = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in data:
        data = asset_registry.augment(data, manifest)
    version = asset_registry._source(manifest)[2]
    require(all(data["registry"]["source"].get(k) == v for k, v in version.items()), "client_changed")
    refs, checksum = alignment.load_index(home)
    helpers = helper_evidence.inspect_helpers(manifest)
    proof = result_slots.inspect(manifest)["methods"]
    body = helper_evidence._read(manifest)
    library = symbol_evidence._library(body)
    shared = resolve.shared_fields(body)
    checked = contracts.inspect(body, shared)
    samples, fresh, changed = novel_candidates._load(data, manifest, refs, helpers)
    require(not samples.keys() & (fresh.keys() | changed.keys()) and not fresh.keys() & changed.keys(),
            "training_leak")
    exports = {k: v.export for k, v in samples.items()} | fresh | changed
    declarations = {k: elements.inspect(u, manifest) for k, u in exports.items()}
    cursors = {k: list(structure.discover(u)) for k, u in exports.items()}
    labels = {k: list(elements.labels(row, declarations[k])) for k, row in samples.items()}
    held = validation.validate(samples, declarations, labels, cursors, library, shared)
    model = elements.fit(labels)
    rules = recovery.learn(samples, library, proof)
    source = dict(data["source"], reference_sha256=checksum, helper_sha256=helper_evidence.DIGEST)
    result = dict(source=source, validation=held, declarations=checked, seed=seed, grade="yellow",
                  active_cards=0, execution_verified=False, bindings_reusable=False, normal_play_verified=False)
    pending, summaries = [], {}
    for label, prefix, group in (("cards", "", fresh), ("changed_cards", "changed_", changed)):
        cards, rejected = _group(group, rules, cursors, declarations, model, shared, held, pending, include_programs)
        result[label] = cards
        summaries[prefix + "summary"] = group, cards, rejected
    if run_trials:
        source["kernel"] = probe.info(home)
        probe.run(pending, home, source["kernel"], seed)
        require(probe.info(home) == source["kernel"], "kernel_changed")
    for prefix, (group, cards, rejected) in summaries.items():
        if run_trials:
            for item in cards.values():
                for d in item["sources"]:
                    if "alternatives" in d:
                        d["comparison"] = probe.compare(d["alternatives"])
        result[prefix] = _summary(group, cards, rejected)
    require(asset_registry._source(manifest)[2] == version
            and kernel_bridge._sha(home / "BotData/card-ir.json") == checksum, "source_changed")
    return result
