"""Whole-card validation of source names, separate from downstream effects."""
from collections import Counter, defaultdict
from types import SimpleNamespace

from .. import symbol_evidence
from ..entry_collections import elements, validation as cursors_validation
from . import contracts, lower, resolve


def revisions(solution):
    """Only count newly unique labels with actual cross-card site support."""
    if solution is None:
        return
    for key, group in solution.choices.items():
        if len(solution.base[key]) > 1 and len(group) == 1 and solution.unique(key, group[0].model.name):
            yield key, group[0].model.name


def validate(samples, declarations, labels, cursors, library, shared):
    positions, names, changes = Counter(), defaultdict(Counter), defaultdict(Counter)
    operations = defaultdict(Counter)
    cards, errors = set(), []
    for fold in range(5):
        train = {k: v for k, v in samples.items() if symbol_evidence._fold(k, 5) != fold}
        model = symbol_evidence._fit({k: (v.export.calls, v.names) for k, v in train.items()}, library)
        types = elements.fit({k: labels[k] for k in train})
        for key in sorted(samples.keys() - train.keys()):
            if not cursors[key]:
                continue
            row = samples[key]
            parts, solution = resolve.fragments(row.export, declarations[key], shared, cursors[key], types, model)
            for symbol, predicted in revisions(solution):
                actual = row.names.methods.get(symbol)
                if not actual:
                    continue
                result = "matched" if actual == predicted else "wrong"
                changes[predicted][result] += 1
                if actual != predicted:
                    errors.append(dict(id=key, fold=fold, kind="additional_symbol", reference=symbol[1],
                                       predicted=predicted, actual=actual))
            for part in parts:
                if part.cursor.owner in row.names.detached:
                    positions["detached"] += 1
                    continue
                try:
                    report = resolve.source(row.export, part, solution)
                except ValueError as exc:
                    positions[str(exc)] += 1
                    continue
                actual = row.names.methods.get((symbol_evidence.DYNAMIC, report["reference"]))
                if not actual:
                    positions["unlabeled"] += 1
                    continue
                cards.add(key)
                positions["considered"] += 1
                positions["added_name"] += int(len(report["base"]) > 1 and report["name"] is not None)
                positions["typed_slots_narrowed"] += int(report["untyped_declarations"] != report["typed_declarations"])
                if actual not in report["base"]:
                    positions["outside_baseline"] += 1
                elif actual not in report["candidates"]:
                    positions["excluded_reference"] += 1
                    errors.append(dict(id=key, fold=fold, kind="excluded_reference", actual=actual,
                                       reference=report["reference"]))
                if report["status"] != "inferred":
                    positions[report["status"]] += 1
                    continue
                result = "matched" if actual == report["name"] else "wrong"
                positions[result] += 1
                names[report["name"]][result] += 1
                if report["sole_typed_routine"]:
                    positions["sole_typed_" + result] += 1
                    names[report["name"]]["sole_typed_" + result] += 1
                if result == "wrong":
                    errors.append(dict(id=key, fold=fold, kind="producer", actual=actual,
                                       predicted=report["name"], reference=report["reference"]))
                if report["name"] not in contracts.ROUTINES:
                    continue
                fn = row.export.routines[part.cursor.owner]
                try:
                    call, _ = lower._produce(row.export, fn, part.cursor, report, report["name"])
                    next_call = lower._next_call(row.export, fn, part.cursor, report["name"], solution)
                except (ValueError, IndexError, KeyError, TypeError):
                    continue
                for pc, ins in [(report["writer_pc"], call)] + ([next_call] if next_call else []):
                    selected = SimpleNamespace(rows={pc: dict(ins, bo=pc, i=pc)})
                    diff = cursors_validation._compare(row, fn, selected)
                    operations[ins["fn"]]["wrong" if diff else "matched"] += 1
                    if diff:
                        errors.append(dict(id=key, fold=fold, kind="operation", owner=fn.index,
                                           pc=pc, name=ins["fn"]))
    return dict(folds=5, training_cards=len(samples), evaluated_cards=len(cards),
                sources=dict(positions), source_names=dict(names), additional_symbols=dict(changes),
                operations=dict(operations), errors=errors, source_identity_verified=False)
