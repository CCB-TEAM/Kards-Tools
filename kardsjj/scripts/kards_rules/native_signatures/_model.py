"""Typed domains, partial import order and the distinct local-name order."""
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations

from ..bytecode import require


def _normalize(kind):
    return "list" if kind.startswith("list[") else kind


def _context(g, u, positions, level):
    if level == "form":
        return u.form
    if level == "order":
        return u.form, g.events, g.overrides
    if level == "flow":
        return u.form, g.events, g.overrides, u.graph, tuple(u.slots[j].next_use for j in positions)
    raise ValueError("unreviewed_context")


CONTEXT = ("form", "order", "flow")
ROUTES = ("loop", "typed", "rank", *CONTEXT, "neighbor")


@dataclass
class Template:
    name: str
    library: str | None
    shape: tuple
    positions: tuple
    cards: set = field(default_factory=set)
    kinds: dict = field(default_factory=lambda: defaultdict(lambda: defaultdict(set)))
    opaque: dict = field(default_factory=lambda: defaultdict(lambda: defaultdict(set)))
    stems: dict = field(default_factory=lambda: defaultdict(lambda: defaultdict(set)))
    reports: dict = field(default_factory=lambda: defaultdict(set))
    contexts: dict = field(default_factory=lambda: defaultdict(set))

    def learn(self, key, g, label):
        require((self.shape, self.library) == (g.shape, label.library), "ambiguous_native_contract")
        self.cards.add(key)
        for u, direction, slots in zip(g.uses, label.directions, label.aliases, strict=True):
            require(self.positions == tuple(j for j, _ in slots), "inconsistent_native_generated_slots")
            self.reports[direction].add(key)
            for j, (origin, kind) in enumerate(u.parameters):
                self.opaque[j][origin == "struct"].add(key)
                if kind != "?":
                    self.kinds[j][_normalize(kind)].add(key)
            for j, name in slots:
                self.stems[j, u.slots[j].early][name].add(key)
            for level in CONTEXT:
                self.contexts[level, _context(g, u, self.positions, level)].add(key)


@dataclass(frozen=True)
class Option:
    name: str
    library: str | None
    ranks: tuple
    outputs: tuple
    extra: tuple
    stems: tuple
    support: int
    consistent: bool


def _count(keys, held):
    if isinstance(held, str):
        return len(keys) - int(held in keys)
    return len(keys) - len(keys.intersection(held))


def _ranked(a, b):
    return all((i == j and left == right) or (i < j and left < right) or (i > j and left > right)
               for i, left in a for j, right in b)


def fit(g, template, held):
    count = _count(template.cards, held)
    if not count:
        return None
    directions = [d for d, cards in template.reports.items() if _count(cards, held)]
    stable = len(directions) == 1
    explicit = directions[0] if stable else ()
    extra = tuple(j for j in template.positions if j < g.arity and j not in explicit)
    ranks, all_stems = {}, []
    for u in g.uses:
        if u.loop and template.name != u.loop:
            return None
        for j, (origin, kind) in enumerate(u.parameters):
            if not _count(template.opaque[j].get(origin == "struct", set()), held):
                return None
            if kind == "?":
                continue
            kinds = template.kinds.get(j, {})
            if not _count(kinds.get(_normalize(kind), set()), held) and (
                    kind == "other" or any(_count(cards, held) for cards in kinds.values())):
                return None
        stems = []
        for j in template.positions:
            slot = u.slots[j]
            if not slot or not slot.temporary:
                return None
            labels = [name for name, keys in template.stems.get((j, slot.early), {}).items() if _count(keys, held)]
            if not labels or len({s.casefold() for s in labels}) != 1:
                return None
            base = labels[0].casefold()
            if ranks.setdefault(slot.index, base) != base:
                return None
            if len(labels) > 1:
                stable = False
            stems.append((j, labels[0] if len(labels) == 1 else None))
        all_stems.append(tuple(stems))
    ranked = tuple(sorted(ranks.items()))
    if any(a >= b for (_, a), (_, b) in zip(ranked, ranked[1:])):
        return None
    return Option(template.name, template.library, ranked, explicit, extra, tuple(all_stems), count, stable)


class Corpus:
    def __init__(self, training):
        self.tables = defaultdict(dict)
        self.aliases = {}
        self.before = defaultdict(set)
        self.adjacent = defaultdict(set)
        for key, sample in training.items():
            for idx, group in sample.groups.items():
                ref = sample.labels[idx]
                if ref.name not in self.aliases:
                    slots = tuple(j for j, _ in ref.aliases[0])
                    self.aliases[ref.name] = Template(ref.name, ref.library, group.shape, slots)
                template = self.aliases[ref.name]
                template.learn(key, group, ref)
                self.tables[group.shape][ref.name] = template
            for i, j in combinations(sorted(sample.labels, reverse=True), 2):
                pair = sample.labels[i].name, sample.labels[j].name
                self.before[pair].add(key)
                if i == j + 1:
                    self.adjacent[pair].add(key)

    def domain(self, group, held):
        return tuple(option for t in self.tables.get(group.shape, {}).values()
                     if (option := fit(group, t, held)))

    def compatible(self, first, second, left, right, held):
        if first.name == second.name:
            return False
        if first.library and second.library and (first.library == second.library) != (left.library == right.library):
            return False
        pair = (first.name, second.name) if left.reference > right.reference else (second.name, first.name)
        if _count(self.before.get(pair[::-1], set()), held) >= 2 and not _count(self.before.get(pair, set()), held):
            return False
        return _ranked(first.ranks, second.ranks)

    def propagate(self, groups, domains, held):
        """Arc consistency only. An inconsistent unknown group cannot make a match unique."""
        current = {i: opts for i, opts in domains.items() if opts}
        while True:
            refined = {}
            for i, choices in current.items():
                supported = tuple(a for a in choices if all(
                    i == j or any(self.compatible(a, b, groups[i], groups[j], held) for b in alternatives)
                    for j, alternatives in current.items()))
                if not supported:
                    return dict(domains), False
                refined[i] = supported
            if refined == current:
                return {**domains, **refined}, True
            current = refined

    def evidence(self, g, option, route, anchored, held):
        t = self.aliases[option.name]
        if route in ("loop", "typed", "rank"):
            return option.support
        if route == "neighbor":
            neighbors = []
            for offset in (-1, 1):
                neighbor = anchored.get(g.reference + offset)
                if neighbor:
                    pair = (option.name, neighbor) if offset < 0 else (neighbor, option.name)
                    neighbors.append(_count(self.adjacent.get(pair, set()), held))
            return min(neighbors, default=0)
        return min(_count(t.contexts.get((route, _context(g, u, t.positions, route)), set()), held)
                   for u in g.uses)

    def predict(self, groups, held=frozenset()):
        typed = {i: self.domain(g, held) for i, g in groups.items()}
        ranked, compatible = self.propagate(groups, typed, held)
        # Never use another contextual guess as an anchor.
        anchored = {i: opts[0].name for i, opts in ranked.items() if len(opts) == 1 and opts[0].support >= 2}
        for i, g in groups.items():
            if not compatible and len(typed[i]) == 1 and any(u.loop for u in g.uses):
                # A structural loop is independent of lexical order, including unrelated new imports.
                only, = typed[i]
                yield i, Prediction(typed[i], typed[i], only, "loop", only.support, False)
                continue
            if not ranked[i] or not compatible:
                yield i, Prediction(typed[i], ranked[i], None, None, 0, compatible)
                continue
            if len(ranked[i]) == 1:
                route = "rank" if len(typed[i]) > 1 else "loop" if any(u.loop for u in g.uses) else "typed"
                only, = ranked[i]
                yield i, Prediction(typed[i], ranked[i], only, route, only.support, True)
                continue
            # Every use must agree. A single positive counterexample competes even if rare.
            witnesses = []
            for route in (*CONTEXT, "neighbor"):
                options = []
                for opt in ranked[i]:
                    support = self.evidence(g, opt, route, anchored, held)
                    if support:
                        options.append((opt, route, support))
                if len(options) == 1 and options[0][-1] >= 2:
                    witnesses.extend(options)
            if len({w[0].name for w in witnesses}) == 1:
                yield i, Prediction(typed[i], ranked[i], *witnesses[0], True)
            else:
                yield i, Prediction(typed[i], ranked[i], None, None, 0, True)


@dataclass(frozen=True)
class Prediction:
    typed: tuple
    ranked: tuple
    candidate: Option | None
    route: str | None
    support: int
    consistent: bool
