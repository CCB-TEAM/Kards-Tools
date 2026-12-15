"""Compare selected source sites, without giving the target's symbols to the generator."""
from collections import Counter, defaultdict

from .. import bytecode, novel_candidates, symbol_evidence
from . import elements, project


def _compare(row, fn, predicted):
    if fn.graph:
        original = row.reference["steps"]
    else:
        original = row.reference.get("locals", {}).get(row.names.functions.get(fn.index), [])
    table = {v["bo"]: v for v in original}
    aliases = {}
    for pc in predicted.rows:
        for node in bytecode.walk(fn.steps[pc]):
            if node[0] == "var":
                name = row.names.locals.get((fn.index, node[1]))
            elif node[0] == "member":
                name = row.names.members.get(node[1:])
            else:
                continue
            if name:
                aliases[project._alias(node)] = name

    def rename(node):
        if isinstance(node, list):
            return [rename(v) for v in node]
        if isinstance(node, dict):
            return {k: aliases.get(v, v) if k in ("var", "dst", "slot") else rename(v)
                    for k, v in node.items()}
        return node

    return [pc for pc, op in predicted.rows.items()
            if novel_candidates._digest(rename(op)) != novel_candidates._digest(table.get(pc))]


def groups(p):
    yield "cursor_" + p.kind
    if p.cursor.break_pin:
        yield "break_guard"
    if p.body:
        yield p.body


def observe(export, cursors, declarations, model, symbols):
    options = project.options_for(export, symbols) if cursors else {}
    for fn, pc, cursor, issue in cursors:
        if issue:
            yield fn, pc, None, issue
            continue
        try:
            part = project.project(fn, cursor, declarations, model, options)
        except ValueError as exc:
            yield fn, pc, None, str(exc)
        else:
            yield fn, pc, part, ""


def validate(samples, declarations, labels, cursors, library):
    calls = {k: (v.export.calls, v.names) for k, v in samples.items()}
    types, total, errors, cards = defaultdict(Counter), Counter(), [], set()
    families, support, combinations = defaultdict(Counter), defaultdict(set), Counter()
    for fold in range(5):
        train = {k for k in samples if symbol_evidence._fold(k, 5) != fold}
        typed = elements.fit({k: labels[k] for k in train})
        symbols = symbol_evidence._fit({k: calls[k] for k in sorted(train)}, library)
        for k in sorted(samples.keys() - train):
            row = samples[k]
            for shape, old in labels[k]:
                predicted = typed.resolve(shape)
                status = "unknown" if predicted is None else "matched" if old == predicted else "wrong"
                types[elements.KINDS[shape]][status] += 1
            for fn, pc, projection, issue in observe(row.export, cursors[k], declarations[k], typed, symbols):
                if fn.index in row.names.detached:
                    total["detached"] += 1
                    continue
                if issue:
                    total["abstained"] += 1
                    continue
                cards.add(k)
                diffs = _compare(row, fn, projection)
                total["selected"] += 1
                total["sites"] += len(projection.rows)
                for family in groups(projection):
                    support[family].add(k)
                    families[family]["wrong" if diffs else "matched"] += 1
                if diffs:
                    errors.append(dict(id=k, owner=fn.index, length_pc=pc, fold=fold, differing_sites=diffs))
                elif projection.body:
                    combinations[projection.kind + "/" + projection.body] += 1
    return dict(folds=5, training_cards=len(samples), selected_cards=len(cards), wrong=len(errors),
                errors=errors, families={k: dict(v, cards=len(support[k])) for k, v in families.items()},
                elements={k: dict(v) for k, v in types.items()}, body_combinations=dict(combinations), **total)
