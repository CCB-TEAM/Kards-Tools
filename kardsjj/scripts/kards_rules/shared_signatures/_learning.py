"""Whole-program holdouts for physical signatures and conditional aliases."""
from collections import Counter, defaultdict
from dataclasses import dataclass

from .. import symbol_evidence
from ..bytecode import require
from ..storage import digest
from . import _physical


@dataclass(frozen=True)
class Label:
    name: str
    outputs: tuple


@dataclass(frozen=True)
class Example:
    groups: dict
    labels: dict


def _slots(step, name):
    require(step.get("op") == "call" and step.get("fn") == name and
            step.get("recv") == dict(var="cardFunction", scope="instance"), "reference_shared_receiver")
    pins = []
    for out in step["outs"]:
        index = out["param"]
        require(type(index) is int and 0 <= index < len(step["args"]) and index not in pins
                and out["slot"] == step["args"][index].get("var"), "unaligned_output_declaration")
        pins.append(index)
    return tuple(pins)


def compare(groups, names, program):
    labels = {}
    for idx, group in groups.items():
        name = names.methods[0x45, idx]
        require(names.members.get((group.receiver,)) == "cardFunction" and
                name not in names.functions.values(), "wrong_shared_class")
        outputs = []
        for s in group.sites:
            block = program["steps"] if s.graph else program["locals"][names.functions[s.owner]]
            matches = [r for r in block if r.get("i") == s.pc == r.get("bo")]
            require(len(matches) == 1, "unbound_reference_address")
            outputs.append(_slots(matches[0], name))
        labels[idx] = Label(name, tuple(outputs))
    return Example(groups, labels)


@dataclass(frozen=True)
class Model:
    aliases: dict
    unique: dict
    support: dict
    held: frozenset


@dataclass(frozen=True)
class Guess:
    route: str
    name: str
    candidates: tuple
    support: int


def _count(keys, held):
    return len(keys) - len(keys.intersection(held))


class Corpus:
    """Indexes count distinct cards. Excluding a card removes all its labels, uses and roles."""
    def __init__(self, training, library):
        self.lib = library
        self.options = defaultdict(lambda: defaultdict(set))
        self.shapes = defaultdict(lambda: defaultdict(set))
        self.uses = defaultdict(set)
        self.patterns = defaultdict(lambda: defaultdict(set))
        self.contracts = defaultdict(lambda: defaultdict(set))
        for key, example in training.items():
            for idx, group in example.groups.items():
                label = example.labels[idx]
                self.uses[label.name].add(key)
                self.options[label.name][group.raw].add(key)
                for site, outputs in zip(group.sites, label.outputs, strict=True):
                    self.shapes[site.shape][label.name].add(key)
                    self.contracts[label.name][outputs].add(key)
                for pattern in group.patterns:
                    self.patterns[pattern][label.name].add(key)
        self.order = sorted(self.options, key=str.lower)
        require(len({n.lower() for n in self.order}) == len(self.order), "ambiguous_shared_name")

    def model(self, held=frozenset()):
        support, options = {}, []
        for name in self.order:
            n = _count(self.uses[name], held)
            if not n:
                continue
            support[name] = n
            groups = [set(group) for group, keys in self.options[name].items() if _count(keys, held)]
            options.append(set.intersection(*groups))
        domains = _physical.reduce_order(options, self.lib.ranks)
        aliases = dict(zip(support, domains, strict=True))
        unique = {ids[0]: k for k, ids in aliases.items() if len(ids) == 1}
        return Model(aliases, unique, support, held)

    def guesses(self, group, model):
        """All routes start from the full declaration space, including unseen methods."""
        held = model.held
        ids = group.declarations
        if len(ids) == 1 and ids[0] in model.unique:
            name = model.unique[ids[0]]
            yield Guess("declaration", name, ids, model.support[name])
        # A pattern match is a weaker hypothesis. Require all uses of the
        # group to be compatible, including other routines of this card.
        alternatives = {n for n, indices in model.aliases.items() if not set(ids).isdisjoint(indices)}
        fits = alternatives.copy()
        support = {}
        for site in group.sites:
            entries = self.shapes.get(site.shape, {})
            current = {}
            for name in fits:
                if name in entries and (n := _count(entries[name], held)):
                    current[name] = n
                    support[name] = min(n, support.get(name, n))
            fits.intersection_update(current)
        if len(fits) == 1:
            name, = fits
            yield Guess("shape", name, tuple(i for i in ids if i in model.aliases[name]), support[name])
        for role in group.patterns:
            words = {name: _count(keys, held) for name, keys in self.patterns[role].items()
                     if _count(keys, held)}
            if len(words) == 1:
                name, = words
                if name in alternatives:
                    yield Guess(role, name, tuple(i for i in ids if i in model.aliases[name]), words[name])

    def patterns_summary(self):
        return {role: {name: len(keys) for name, keys in sorted(styles.items())}
                for role, styles in sorted(self.patterns.items())}

    def outputs(self, name):
        return [dict(positions=list(slots), cards=len(keys)) for slots, keys in sorted(self.contracts[name].items())]


def _evidence():
    return Counter(cards=0, symbols=0, calls=0, correct=0, wrong=0, output_match=0, output_mismatch=0)


def directions(lib, candidates):
    signatures = {tuple(lib.signatures[i]) for i in candidates}
    if len(signatures) != 1:
        return None
    signature, = signatures
    return tuple(i for i, pin in enumerate(signature) if pin.startswith("out:"))


def _record(c, items):
    c["cards"] += 1
    for ok, count, output_match in items:
        c["symbols"] += 1
        c["calls"] += count
        c["correct" if ok else "wrong"] += count
        if output_match is not None:
            c["output_match"] += output_match
            c["output_mismatch"] += count-output_match


def validate(corpus, training):
    routes = defaultdict(_evidence)
    aliases = defaultdict(lambda: defaultdict(_evidence))
    grades, failures, cards = [], [], {}
    for key, sample in sorted(training.items()):
        if not sample.groups:
            continue
        model = corpus.model(frozenset((key,)))
        card, by_route, by_name = [], defaultdict(list), defaultdict(list)
        for idx, group in sorted(sample.groups.items()):
            truth = sample.labels[idx]
            for guess in corpus.guesses(group, model):
                if guess.support < 2:
                    continue
                status = guess.name == truth.name
                expected = directions(corpus.lib, guess.candidates)
                aligned = None if expected is None else sum(t == expected for t in truth.outputs)
                category = (status, len(group.sites), aligned)
                by_route[guess.route].append(category)
                by_name[guess.route, guess.name].append(category)
                card.append([idx, guess.route, guess.name, truth.name, guess.support, status, aligned])
                if not status:
                    failures.append(dict(id=key, index=idx, route=guess.route, predicted=guess.name,
                                         observed=truth.name, support=guess.support, calls=len(group.sites)))
        for name, items in by_route.items():
            _record(routes[name], items)
        for (route, label), items in by_name.items():
            _record(aliases[route][label], items)
        grades.append([key, digest(card)])
        cards[key] = dict(symbols=len(sample.groups), evaluated=len(card),
                          labels_compared=sum(sum(c for _, c, _ in rows) for rows in by_route.values()),
                          wrong=sum(c for rows in by_route.values() for ok, c, _ in rows if not ok),
                          evidence_sha256=grades[-1][1])
    challenges = {mode: _challenge(corpus, training, mode) for mode in ("five_folds", "same_call_shapes")}
    return dict(held_cards=len(grades), training_cards=len(training), challenges=challenges,
                total_symbols=sum(len(s.groups) for s in training.values()),
                total_calls=sum(len(g.sites) for s in training.values() for g in s.groups.values()),
                routes={k: dict(v) for k, v in sorted(routes.items())},
                methods={k: {name: dict(r) for name, r in sorted(stats.items())}
                         for k, stats in sorted(aliases.items())},
                failures=failures, cards=cards, results_sha256=digest(grades),
                grouping="one_complete_card", execution_verified=False)


def _challenge(corpus, training, mode):
    """Also remove cohorts together, including consumers with identical call forms."""
    cohorts = defaultdict(set)
    for key, sample in training.items():
        if not sample.groups:
            continue
        family = (symbol_evidence._fold(key, 5) if mode == "five_folds"
                  else tuple(tuple(s.shape for s in g.sites) for _, g in sorted(sample.groups.items())))
        cohorts[family].add(key)
    attempts, errors, misses = Counter(), Counter(), []
    for cohort in cohorts.values():
        model = corpus.model(frozenset(cohort))
        for key in sorted(cohort):
            sample = training[key]
            for index, group in sorted(sample.groups.items()):
                truth = sample.labels[index].name
                for guess in corpus.guesses(group, model):
                    if guess.support < 2:
                        continue
                    attempts[guess.route] += len(group.sites)
                    if guess.name != truth:
                        errors[guess.route] += len(group.sites)
                        misses.append(dict(id=key, index=index, route=guess.route, predicted=guess.name,
                                           observed=truth, support=guess.support, calls=len(group.sites)))
    return dict(cohorts=len(cohorts), calls=dict(attempts), wrong=dict(errors),
                failures=sorted(misses, key=lambda r: (r["id"], r["index"], r["route"])))
