"""Whole-card evaluation. Shape-based hypotheses do not replace ambiguous symbols."""
from collections import Counter, defaultdict

from .. import symbol_evidence as symbols
from ..entry_collections import elements
from ..collection_sources import resolve
from . import evidence


def solve(export, local, shared, cursors, types, model):
    _, base = resolve.fragments(export, local, shared, cursors, types, model)
    return base or resolve.solve(export, local, shared, model, [])


def predict(export, solution, uses, profiles, inherited):
    props = evidence.fields(export, inherited, solution)
    details = evidence.resolve(export, uses, solution, profiles)
    for tag, item in details.items():
        item["form_hypothesis"] = evidence.hypothesis(item)
        item["field_hypothesis"] = evidence.compare_field(export, tag, item, uses, props, profiles)
    return details, props


def validate(samples, uses, declarations, labels, cursors, library, shared, *, observe=None):
    counts, families, names = Counter(), defaultdict(Counter), defaultdict(lambda: defaultdict(Counter))
    errors, cards = [], set()

    def check(family, actual, proposed, ref):
        state = "matched" if actual == proposed else "wrong"
        families[family][state] += 1
        names[family][proposed][state] += 1
        if state == "wrong":
            errors.append(dict(id=key, reference=list(ref), fold=fold, source=family,
                               proposed=proposed, actual=actual))

    for fold in range(5):
        train = {k: v for k, v in samples.items() if symbols._fold(k, 5) != fold}
        profiles = evidence.train(train, uses)
        inherited = evidence.inherited(train)
        types = elements.fit({k: labels[k] for k in train})
        if observe:
            model, callback = observe(train, profiles)
        else:
            model = symbols._fit({k: (v.export.calls, v.names) for k, v in train.items()}, library)
        for key in sorted(samples.keys()-train.keys()):
            row = samples[key]
            base = solve(row.export, declarations[key], shared, cursors[key], types, model)
            details, props = predict(row.export, base, uses[key], profiles, inherited)
            for index, name in props.items():
                actual = row.names.members.get((index,))
                if actual:
                    check("field", actual, name["name"], (index,))
            for tag, item in details.items():
                actual = row.names.methods.get(tag)
                if not actual or any(v["owner"] in row.names.detached for v in item["sites"]):
                    continue
                cards.add(key)
                counts["considered"] += 1
                counts[item["status"]] += 1
                if actual not in item["baseline"]:
                    counts["baseline_miss"] += 1
                if actual in item["rejected"]:
                    counts["excluded_truth"] += 1
                    errors.append(dict(id=key, reference=list(tag), fold=fold, source="excluded",
                                       actual=actual, issues=item["rejected"][actual]))
                if item["status"] == "inferred":
                    check("narrowed" if len(item["baseline"]) > 1 else "prior", actual, item["name"], tag)
                if item["form_hypothesis"]:
                    check("form", actual, item["form_hypothesis"], tag)
                choice = item["field_hypothesis"]
                if choice:
                    check("field_role" if choice["sufficient"] else "single_role", actual, choice["name"], tag)
            if observe:
                callback(row, base, details, props)
    return dict(folds=5, training_cards=len(samples), evaluated_cards=len(cards), counts=dict(counts),
                families=dict(families), names={k: dict(v) for k, v in names.items()}, errors=errors,
                reference_is_ground_truth=False, execution_verified=False)
