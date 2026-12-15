"""Read-only, yellow evidence for array traversals and their typed callers."""
from collections import Counter
from pathlib import Path

from .. import (alignment, asset_registry, helper_evidence, inventory, kernel_bridge,
                novel_candidates, result_slots, symbol_evidence)
from ..bytecode import require
from ..entry_extensions import recovery
from . import drawing, elements, probe, project, structure, validation


def _summary(group, cards, declarations, rejected):
    parts = [part for card in cards.values() for part in card["parts"]]
    draws = [p["draw"] for p in parts if "draw" in p]
    return dict(input_cards=len(group), input_official=sum(bool(u.item.get("official_id")) for u in group.values()),
                cards=len(cards), official_cards=sum(card["official"] for card in cards.values()),
                arrays=elements.summary(group, declarations), fragments=len(parts),
                fragment_kinds=dict(Counter(p["element_type"] for p in parts)),
                guarded=sum(p["break_guard"] for p in parts),
                bodies=dict(Counter(p["body"] or "unresolved" for p in parts)),
                trial_status=dict(Counter(p["trial"]["status"] for p in parts)),
                cases=sum(len(p["trial"].get("cases", ())) for p in parts),
                draws=len(draws), closed_events=sum(bool(item["closed_event"]) for item in draws),
                draw_status=dict(Counter(item["trial"]["status"] for item in draws)),
                draw_cases=sum(len(item["trial"].get("cases", ())) for item in draws),
                skipped=dict(rejected))


def _group(group, rules, cursors, declarations, model, held, include_programs, pending, draws):
    cards, rejected = {}, Counter()
    for key, export in group.items():
        parts = []
        rows = validation.observe(export, cursors[key], declarations[key], model, rules.schema.model)
        for _, _, projection, issue in rows:
            if issue:
                rejected[issue] += 1
                continue
            families = list(validation.groups(projection))
            support = [held["families"].get(k, {}) for k in families]
            if any(t.get("wrong") or t.get("cards", 0) < 2 for t in support):
                rejected["insufficient_holdout"] += 1
                continue
            item = projection.report()
            item.update(trial=dict(status="not_run"), component_support=families)
            if projection.body:
                name = projection.kind + "/" + projection.body
                item["same_body_and_type_holdouts"] = held["body_combinations"].get(name, 0)
            if include_programs:
                item["operations"] = list(projection.rows.values())
            if projection.body == "append_item" and projection.kind == "Int":
                try:
                    options = project.options_for(export, rules.schema.model)
                    draw = drawing.connect(export, projection, rules, options)
                except (ValueError, IndexError, TypeError, KeyError) as exc:
                    item["draw_issue"] = str(exc)[:120]
                else:
                    report = item["draw"] = draw.report()
                    if include_programs and draw.entry:
                        report["program"] = draw.entry
                    draws.append((report, projection, draw))
            pending.append((item, projection))
            parts.append(item)
        if parts:
            cards[key] = dict(parts=parts, sha256=export.item["sha256"], official=bool(export.item.get("official_id")),
                              whole_card=False)
    return cards, rejected


def inspect_collections(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None,
                        seed=1, include_programs=False, run_trials=True):
    """Return diagnostics only. A fragment is not a complete event or an enabled rule."""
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
    library = symbol_evidence._library(helper_evidence._read(manifest))
    samples, fresh, changed = novel_candidates._load(data, manifest, refs, helpers)
    require(not samples.keys() & (fresh.keys() | changed.keys()), "training_leak")
    known = {k: v.export for k, v in samples.items()}
    exports = known | fresh | changed
    declarations = {k: elements.inspect(u, manifest) for k, u in exports.items()}
    cursors = {k: list(structure.discover(u)) for k, u in exports.items()}
    labels = {k: list(elements.labels(row, declarations[k])) for k, row in samples.items()}
    held = validation.validate(samples, declarations, labels, cursors, library)
    model = elements.fit(labels)
    rules = recovery.learn(samples, library, proof)
    source = dict(data["source"], reference_sha256=checksum, helper_sha256=helper_evidence.DIGEST)
    result = dict(source=source, validation=held, training_arrays=elements.summary(known, declarations),
                  element_support=model.counts(), seed=seed, grade="yellow", active_cards=0, execution_verified=False,
                  bindings_reusable=False, normal_play_verified=False)
    pending, draws, summaries = [], [], {}
    for label, prefix, group in (("cards", "", fresh), ("changed_cards", "changed_", changed)):
        cards, rejected = _group(group, rules, cursors, declarations, model, held, include_programs, pending, draws)
        result[label] = cards
        summaries[prefix + "summary"] = group, cards, rejected
    if run_trials:
        source["kernel"] = probe.info(home)
        probe.run(pending, home, source["kernel"], seed, draws)
        require(probe.info(home) == source["kernel"], "kernel_changed")
    for prefix, (group, cards, rejected) in summaries.items():
        result[prefix] = _summary(group, cards, declarations, rejected)
    require(asset_registry._source(manifest)[2] == version
            and kernel_bridge._sha(home / "BotData/card-ir.json") == checksum, "source_changed")
    return result
