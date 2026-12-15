"""Separate complete-card and repeated-structure exclusions. No advice is executed."""
from collections import Counter, defaultdict

from ..bytecode import require
from ..storage import digest
from ._model import ROUTES


def shape(groups):
    """No names, string literals, raw indices, instruction addresses or reference outputs."""
    keys = sorted({s.index for g in groups.values() for u in g.uses for s in u.slots if s})
    ordinal = {k: i for i, k in enumerate(keys)}
    return digest([
        (g.shape, g.events, g.overrides,
         [(u.form, u.graph, u.loop,
           [(ordinal[s.index], s.temporary, s.early, s.next_use) if s else None for s in u.slots])
          for u in g.uses])
        for _, g in sorted(groups.items(), reverse=True)])


def consensus(options):
    """A common annotation is weaker than evidence of what the function writes."""
    if not options or any(o.extra or not o.consistent for o in options):
        return None
    directions = {o.outputs for o in options}
    return next(iter(directions)) if len(directions) == 1 else None


def _counts():
    return Counter(cards=0, symbols=0, calls=0, correct=0, wrong=0, receiver_mismatch=0,
                   annotation_mismatch=0, variable_mismatch=0, extra_write=0, matched=0)


def _stats():
    return dict(routes={k: _counts() for k in ROUTES}, methods={k: defaultdict(_counts) for k in ROUTES},
                consensus=Counter(calls=0, matched=0, wrong=0), skipped=Counter())


def _check(group, reference, option):
    count = len(group.uses)
    metrics = Counter(symbols=1, calls=count)
    if option.name != reference.name:
        metrics["wrong"] += count
        return metrics
    metrics["correct"] += count
    for directions, aliases, stems in zip(reference.directions, reference.aliases, option.stems, strict=True):
        if option.library != reference.library:
            metrics["receiver_mismatch"] += 1
        elif not option.consistent or option.outputs != directions:
            metrics["annotation_mismatch"] += 1
        elif stems != aliases:
            metrics["variable_mismatch"] += 1
        elif option.extra:
            metrics["extra_write"] += 1
        else:
            metrics["matched"] += 1
    return metrics


def _score(key, sample, results, table, failures, mode):
    seen, seen_names = set(), set()
    for i, answer in results.items():
        g, label = sample.groups[i], sample.labels[i]
        count = len(g.uses)
        outputs = consensus(answer.typed)
        if outputs is not None:
            table["consensus"]["calls"] += count
            for original, slots in zip(label.directions, label.aliases, strict=True):
                ok = outputs == original == tuple(j for j, _ in slots if j < g.arity)
                table["consensus"]["matched" if ok else "wrong"] += 1
        option, route = answer.candidate, answer.route
        if not option or answer.support < 2:
            status = ("low_support" if option else "conflict" if not answer.consistent
                      else "ambiguous" if answer.ranked else "unknown")
            table["skipped"][status] += count
            continue
        seen.add(route)
        seen_names.add((route, option.name))
        metrics = _check(g, label, option)
        table["routes"][route].update(metrics)
        table["methods"][route][option.name].update(metrics)
        if metrics["matched"] != count:
            failures.append(dict(holdout=mode, id=key, reference=i, opcode=g.opcode, evidence=route,
                                 routine=g.uses[0].owner, pc=g.uses[0].pc, calls=count,
                                 predicted=option.name, expected=label.name,
                                 reasons={k: v for k, v in metrics.items()
                                          if k not in ("correct", "matched", "calls", "symbols")}))
    for route in seen:
        table["routes"][route]["cards"] += 1
    for route, name in seen_names:
        table["methods"][route][name]["cards"] += 1


def validate(corpus, samples):
    by_shape = defaultdict(set)
    for key, sample in samples.items():
        if sample.groups:
            by_shape[shape(sample.groups)].add(key)
    one, many, failures, rows = _stats(), _stats(), [], {}
    for fingerprint, held in sorted(by_shape.items()):
        for key in sorted(held):
            s = samples[key]
            single = dict(corpus.predict(s.groups, key))
            cohort = single if len(held) == 1 else dict(corpus.predict(s.groups, held))
            _score(key, s, single, one, failures, "one_card")
            _score(key, s, cohort, many, failures, "same_structure")
            rows[key] = dict(shape_sha256=fingerprint, cohort_size=len(held), imports=len(s.groups),
                             calls=sum(len(g.uses) for g in s.groups.values()))
    for run in (one, many):
        require(sum(r["calls"] for r in run["routes"].values()) + sum(run["skipped"].values())
                == sum(r["calls"] for r in rows.values()), "missing_native_holdout")
        run["methods"] = {route: dict(methods) for route, methods in run["methods"].items()}
    return dict(grouping="one_complete_card", held_cards=len(rows), cards=rows,
                repeated_structure_cards=sum(len(s) for s in by_shape.values() if len(s) > 1),
                same_structure=many, counterexamples=failures, execution_verified=False, **one)


def supported(validation, route, name):
    for run in (validation, validation["same_structure"]):
        metrics = run["methods"].get(route, {}).get(name)
        if not metrics or metrics["cards"] < 2 or metrics["matched"] != metrics["calls"]:
            return False
    return True
