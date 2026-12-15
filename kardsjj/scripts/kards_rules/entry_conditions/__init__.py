"""Read-only reconstruction and opt-in direct observations of conditional event graphs."""
from collections import Counter
from pathlib import Path

from .. import (alignment, asset_registry, helper_evidence, inventory, kernel_bridge,
                novel_candidates as novel, result_slots, symbol_evidence)
from ..bytecode import require
from ..entry_extensions import literals, recovery
from . import evidence, probe, project, scenes, validation


def _summary(cards, count, rejected):
    entries = [e for c in cards.values() for e in c["entries"].values()]
    observed = [e["trial"] for e in entries if e["trial"]["status"] == "observed"]
    return dict(input_cards=count, cards=len(cards), entries=len(entries),
                families=dict(Counter(e["family"] for e in entries)),
                holdout_support=dict(Counter(e["holdout_support"] for e in entries)),
                trial_status=dict(Counter(e["trial"]["status"] for e in entries)),
                observed_entries=len(observed), direct_cases=sum(len(t["tests"]) for t in observed),
                legacy_controls=sum(len(t["legacy_controls"]) for t in observed),
                tested_edges=sum(t["tested_edges"] for t in observed),
                branches=sum(len(e["branches"]) for e in entries),
                edges=2 * sum(len(e["branches"]) for e in entries),
                positions=sum(len(e["positions"]) for e in entries),
                explicit_extra_inputs=sum(bool(e["external_inputs"]) for e in entries),
                declaration_only=sum(len(e["declaration_only"]) for e in entries),
                caveats=dict(Counter(v for t in observed for v in t["caveats"])),
                skipped_methods=dict(rejected))


def _trials(candidates, index, manifest, home, seed, kernel):
    programs, definitions, cases, ready = {}, {}, [], {}
    for key, (entry, program, graph) in candidates.items():
        try:
            require(not set(entry["destinations"]).intersection(candidates), "unstaged_dependency")
            staged, static = probe.definitions(index, {key, *entry["destinations"]}, manifest)
            options = list(scenes.controls(entry, program, static[key]))
            require(options, "no_controls")
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            entry["trial"] = dict(status="unsupported_controls", issue=str(exc)[:160])
            continue
        programs[key] = program
        definitions.update(staged)
        ready[key] = (entry, program, graph)
        for mode, targets, health, choice, slot in options:
            cases.append(dict(index=len(cases), alias=key, name=entry["name"], targets=targets, health=health,
                              hq_slot=slot, choice=choice, mode=mode, seed=seed))
    if not cases:
        return
    rows, repeats, meta = probe.run(home, programs, definitions, cases)
    require(meta == kernel, "kernel_changed")
    for key, (entry, program, graph) in ready.items():
        try:
            observations = [(case, row, repeat) for case, row, repeat in zip(cases, rows, repeats, strict=True)
                            if case["alias"] == key]
            entry["trial"] = scenes.assess(entry, program, graph, observations)
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            entry["trial"] = dict(status="unconfirmed", issue=str(exc)[:160])


def inspect_conditions(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None, seed=1,
                       include_programs=False, run_trials=True):
    """Keep yellow entry-level diagnostics separate from playable cards and accepted rules."""
    require(type(seed) is int and 0 <= seed < 2**64, "invalid_seed")
    home = Path(home).resolve()
    data = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in data:
        data = asset_registry.augment(data, manifest)
    version = asset_registry._source(manifest)[2]
    require(all(data["registry"]["source"].get(k) == v for k, v in version.items()), "client_changed")
    index = {i["id"]: i for i in data["cards"] if i["status"] == "matched"}
    refs, checksum = alignment.load_index(home)
    helpers = helper_evidence.inspect_helpers(manifest)
    declarations = result_slots.inspect(manifest)["methods"]
    shared = helper_evidence._read(manifest)
    library, multi = symbol_evidence._library(shared), evidence.multi_declaration(shared)
    samples, fresh, changed = novel._load(data, manifest, refs, helpers)
    require(not samples.keys() & (fresh.keys() | changed.keys()), "training_leak")
    names, skipped = literals.catalog({k: row.export for k, row in samples.items()} | fresh | changed,
                                      index, manifest)
    facts = {key: list(evidence.facts(v)) for key, v in samples.items()}
    held = validation.validate(samples, facts, library, declarations, names, multi)
    votes = evidence.operators(facts)
    rules = recovery.learn(samples, library, declarations)
    source = dict(data["source"], helper_sha256=helper_evidence.DIGEST, reference_sha256=checksum)
    if run_trials:
        source["kernel"] = probe.info(home)
    result = dict(source=source, validation=held, rank_diagnostics=dict(literals.compare(names, samples),
                  rejected=skipped), multi_declaration=multi, seed=seed, grade="yellow", active_cards=0,
                  execution_verified=False, bindings_reusable=False, direct_entry_only=True,
                  operator_evidence={k: [dict(label=v, cards=len(ids)) for v, ids in sorted(items.items(),
                                     key=lambda pair: str(pair[0]))] for k, items in votes.votes.items()})
    for label, prefix, group in (("cards", "", fresh), ("changed_cards", "changed_", changed)):
        cards, candidates, rejected = {}, {}, Counter()
        for key, export in group.items():
            eligible = list(project.project(export, rules, votes, multi, names.get(key)))
            counts = Counter(e["name"] for _, issue, e, _, _ in eligible if not issue)
            entries = {}
            for _, issue, entry, program, graph in eligible:
                if issue:
                    rejected[issue] += 1
                    continue
                family = validation.family(entry)
                holdout = held["groups"].get(family, {})
                if counts[entry["name"]] != 1 or holdout.get("wrong"):
                    rejected["duplicate_or_failed_holdout"] += 1
                    continue
                n = holdout.get("selected", 0)
                entry.update(family=family, holdouts=n, trial=dict(status="not_run"),
                             holdout_support="family" if n >= 2 else "single" if n else "no_whole_entry")
                if include_programs:
                    entry["program"] = program
                entries[entry["name"]] = entry
                if len(counts) == 1:
                    candidates[key] = entry, program, graph
                else:
                    entry["trial"] = dict(status="multiple_entries")
            if entries:
                cards[key] = dict(sha256=export.item["sha256"], entries=entries, whole_card=False)
        if run_trials:
            _trials(candidates, index, manifest, home, seed, source["kernel"])
        result[label] = cards
        result[prefix + "summary"] = _summary(cards, len(group), rejected)
    require(asset_registry._source(manifest)[2] == version
            and kernel_bridge._sha(home / "BotData/card-ir.json") == checksum, "source_changed")
    if run_trials:
        require(probe.info(home) == source["kernel"], "kernel_changed")
    return result
