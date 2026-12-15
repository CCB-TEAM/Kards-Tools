"""Read-only native operand, receiver and complete-event hypotheses for the offline kernel."""
from collections import Counter
from pathlib import Path

from .. import (alignment, asset_registry, helper_evidence, inventory, kernel_bridge, novel_candidates,
                result_slots, symbol_evidence)
from ..bytecode import require
from ..collection_sources import resolve as sources
from ..entry_collections import elements, structure
from ..entry_conditions import evidence as conditions
from ..entry_extensions import recovery
from . import checks, contracts, evidence, holdout, probe, project, validation


def _candidate(entry, held):
    """Keep the empirical, role-based and paired routes distinct."""
    require(probe.family(entry) and not held["program_errors"], "failed_component_check")
    for row in entry["operands"]:
        if row["evidence"] == "paired":
            continue
        support = held["operations"].get(row["name"], {})
        require(support.get("matched", 0) >= 2 and not support.get("wrong"), "insufficient_operation_check")
        if row["evidence"] in ("field_role", "form", "narrowed"):
            names = held["names"].get(row["evidence"], {}).get(row["name"], {})
            require(names.get("matched", 0) >= 2 and not names.get("wrong"), "insufficient_name_check")
    for _ in entry["normalized_inputs"]:
        names = held["event_formals"].get(entry["name"], {})
        require(names.get("matched", 0) >= 2 and not names.get("wrong"), "insufficient_event_binding_check")


def _group(group, shared, types, declarations, cursors, uses, context, inherited, held, include_programs, pending):
    cards, symbols, blocked = {}, {}, Counter()
    for key, u in group.items():
        sol = validation.solve(u, declarations[key], shared, cursors[key], types, context.rules.schema.model)
        details, fields = validation.predict(u, sol, uses[key], context.profiles, inherited)
        new = [d for d in details.values() if (len(d["baseline"]) > 1 and d["status"] == "inferred")
               or d["form_hypothesis"] or d["field_hypothesis"]]
        if fields or new:
            symbols[key] = dict(sha256=u.item["sha256"], members={str(i): v for i, v in fields.items()},
                                methods=new, execution_verified=False)
        options = list(project.candidates(context, u, sol, details, fields))
        counts = Counter(name for _, name, issue, _ in options if not issue)
        entries = {}
        for method, name, issue, variants in options:
            if issue:
                blocked[issue] += 1
                continue
            try:
                require(counts[name] == 1, "duplicate_event")
                for entry, _, _ in variants:
                    _candidate(entry, held)
                # Validate all event input layouts before adding any programs to a batch.
                probe.prepare([(key, method, *v) for v in variants], 0)
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                blocked[str(exc)[:120]] += 1
                continue
            records = []
            for entry, program, graph in variants:
                entry.update(family=probe.family(entry), trial=dict(status="not_run"))
                if include_programs:
                    entry["program"] = program
                records.append(entry)
                pending.append((key, method, entry, program, graph))
            entries[name] = dict(variants=records, paired=len(records) > 1, winner=None,
                                 operator_comparison=dict(status="not_run"), execution_verified=False)
        if entries:
            cards[key] = dict(entries=entries, sha256=u.item["sha256"],
                              official=bool(u.item.get("official_id")), whole_card=False)
    return cards, symbols, blocked


def _summary(group, cards, symbols, reasons):
    entries = [e for card in cards.values() for e in card["entries"].values()]
    variants = [v for entry in entries for v in entry["variants"]]
    trials = [v["trial"] for v in variants]
    methods = [m for card in symbols.values() for m in card["methods"]]
    return dict(input_cards=len(group), input_official=sum(bool(v.item.get("official_id")) for v in group.values()),
                cards=len(cards), official_cards=sum(c["official"] for c in cards.values()),
                entries=len(entries), single_entries=sum(not e["paired"] for e in entries),
                paired_entries=sum(e["paired"] for e in entries), variants=len(variants),
                variants_by_family=dict(Counter(v["family"] for v in variants)),
                symbol_cards=len(symbols), narrowed=sum(v["status"] == "inferred" for v in methods),
                form_hypotheses=sum(bool(m["form_hypothesis"]) for m in methods),
                field_hypotheses=sum(bool(m["field_hypothesis"]) for m in methods),
                additional_bindings=sum(len(v["normalized_inputs"]) for v in variants),
                external_inputs=sum(len(v["external_inputs"]) for v in variants),
                trial_status=dict(Counter(t["status"] for t in trials)),
                cases=sum(len(t.get("cases", ())) for t in trials),
                original_cases=sum(t.get("original_cases", 0) for t in trials),
                alternate_cases=sum(t.get("alternate_cases", 0) for t in trials),
                unfilled_damage_outputs=sum(t.get("unfilled_damage_outputs", 0) for t in trials),
                different_receiver_effects=sum(t.get("receiver_pairs", {}).get("changed_effect", 0)
                                               for t in trials),
                different_operator_effects=sum(e["operator_comparison"].get("totals", {}).get(
                    "changed_effect", 0) for e in entries),
                tested_edges=sum(t.get("tested_edges", 0) for t in trials),
                total_edges=2*sum(len(v["branches"]) for v in variants), rejected=dict(reasons))


def inspect_operands(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None, seed=1,
                     include_programs=False, run_trials=True):
    """Return isolated offline evidence. No entry becomes active, even if both sides were exercised."""
    require(type(seed) is int and 0 <= seed < 2**64, "invalid_seed")
    home = Path(home).resolve()
    data = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in data:
        data = asset_registry.augment(data, manifest)
    version = asset_registry._source(manifest)[2]
    require(all(data["registry"]["source"].get(k) == v for k, v in version.items()), "client_changed")
    refs, checksum = alignment.load_index(home)
    helpers = helper_evidence.inspect_helpers(manifest)
    slots = result_slots.inspect(manifest)["methods"]
    body = helper_evidence._read(manifest)
    shared = sources.shared_fields(body)
    contracts_checked = contracts.inspect(body)
    library = symbol_evidence._library(body)
    multi = conditions.multi_declaration(body)
    samples, fresh, changed = novel_candidates._load(data, manifest, refs, helpers)
    require(not samples.keys() & (fresh.keys() | changed.keys()) and not fresh.keys() & changed.keys(),
            "training_leak")
    exports = {k: v.export for k, v in samples.items()} | fresh | changed
    declarations = {k: elements.inspect(u, manifest) for k, u in exports.items()}
    labels = {k: list(elements.labels(row, declarations[k])) for k, row in samples.items()}
    cursors = {k: list(structure.discover(u)) for k, u in exports.items()}
    facts = {k: list(conditions.facts(row)) for k, row in samples.items()}
    uses = {k: evidence.inspect(u) for k, u in exports.items()}
    held = holdout.inspect(samples, uses, declarations, labels, cursors, library, shared, facts, slots, multi)
    context = project.Context(recovery.learn(samples, library, slots), conditions.operators(facts), multi,
                              evidence.train(samples, uses), evidence.event_formals(samples))
    inherited, types = evidence.inherited(samples), elements.fit(labels)
    source = dict(data["source"], reference_sha256=checksum, helper_sha256=helper_evidence.DIGEST)
    result = dict(source=source, validation=held, declarations=contracts_checked, seed=seed,
                  active_cards=0, grade="yellow", execution_verified=False, bindings_reusable=False,
                  normal_play_verified=False, direct_event_only=True)
    pending, groups = [], {}
    for prefix, group in (("", fresh), ("changed_", changed)):
        cards, symbols, reasons = _group(group, shared, types, declarations, cursors, uses,
                                        context, inherited, held, include_programs, pending)
        result[prefix+"cards"], result[prefix+"symbols"] = cards, symbols
        groups[prefix] = (group, cards, symbols, reasons)
    if run_trials and pending:
        source["kernel"] = probe.info(home)
        programs, cases, batches, definitions = probe.prepare(pending, seed)
        once, repeat = probe._run(home, source["kernel"], programs, cases, definitions)
        for entry, program, graph, indices in batches:
            observations = [(cases[i], once[i], repeat[i]) for i in indices]
            entry["trial"] = checks.trial(entry, program, graph, observations)
    for prefix, rows in groups.items():
        if run_trials:
            for item in rows[1].values():
                for entry in item["entries"].values():
                    if entry["paired"]:
                        entry["operator_comparison"] = checks.compare_operators(entry["variants"])
        result[prefix+"summary"] = _summary(*rows)
    require(asset_registry._source(manifest)[2] == version
            and kernel_bridge._sha(home / "BotData/card-ir.json") == checksum, "source_changed")
    return result
