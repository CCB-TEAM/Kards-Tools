"""Renaming-invariant evidence for a complete target query, without old steps or card text."""
from collections import defaultdict
from dataclasses import dataclass

from .. import bytecode, class_fields, symbol_evidence
from ..bytecode import require
from ..passive_events.scenes import FORMALS, PLAY
from ..signature_bodies import _evidence, _paths
from ..storage import digest


OUTPUTS = ("bool", "string_like", "string_like", "string_like", "object")
MIN_CARDS = 3


def declaration(fn):
    return (not fn.issue and not fn.graph and not fn.wrapper and fn.parent < 0
            and not fn.inputs and tuple(fn.types.get(k) for k in fn.outputs) == OUTPUTS)


@dataclass(frozen=True)
class Labels:
    entry: str
    slots: tuple
    fields: tuple
    calls: tuple


class Layout:
    """Retain branch destinations, repeated identities, local rank and opaque return literals."""
    def __init__(self, fields, fn, method):
        require(declaration(fn) and method["kind"] == "override" and method["index"] == fn.index
                and tuple(method["outputs"]) == OUTPUTS and not method["inputs"]
                and method["local_name"][1] == 0, "unreviewed_query_declaration")
        self.method, self.fn, self.fields = method, fn, fields
        self.graph = _paths.scope(fn, method)
        self.slots, self.props, self.refs, self.sites, self.strings = {}, {}, {}, [], []
        self.ordinal = {pc: i for i, pc in enumerate(sorted(self.graph.body))}
        outputs = [self._operand(("var", key)) for key in fn.outputs]
        require(len(set(outputs)) == len(OUTPUTS), "aliased_formals")
        steps = [self._statement(pc, fn.steps[pc]) for pc in self.ordinal]
        require(self.sites, "no_query_calls")
        # Within a record the name map is ordered. Compare ranks among just the
        # referenced entries, never compare raw FName indices across cards.
        names = [method["local_name"][0], *(key[0] for key in self.slots), *self.props,
                 *(n for _, n in self.refs if n > 0)]
        ranks = {n: i for i, n in enumerate(sorted(set(names)))}
        self.bare = digest([class_fields._shape(method), outputs, steps, [ranks[n] for n in names]])
        self.exact = digest([self.bare, self.strings])

    def _operand(self, e):
        if e[0] == "var":
            key = e[1]
            require(len(key) == 2 and key in self.fn.types, "untyped_slot")
            return "var", self.slots.setdefault(key, len(self.slots)), self.fn.types[key], key[1]
        if e[0] == "member":
            require(len(e) == 2, "nontrivial_member")
            props = [m for m in self.fields["members"] if m["index"] == e[1] and not m["suffix"]]
            require(len(props) == 1 and props[0]["scope"] == "inherited", "unverified_query_member")
            return "member", self.props.setdefault(e[1], len(self.props)), props[0]["scope"]
        if e[0] == "const":
            value = e[1]
            if type(value) is str and value:
                self.strings.append(digest(value))
                return "literal", "opaque_nonempty_string"
            require(type(value) in (type(None), int, str, bool), "unreviewed_literal")
            return "literal", type(value).__name__, value
        require(e == ("self",), "unreviewed_query_operand")
        return e

    def _statement(self, pc, e):
        op = e[0]
        if op == "call" or op == "on" and e[2][0] == "call":
            call = e if op == "call" else e[2]
            require((call[1] == 0x45 and call[2] > 0 or call[1] == 0x1c and call[2] < 0),
                    "unreviewed_receiver_call")
            group = self.refs.setdefault(call[1:3], len(self.refs))
            self.sites.append((pc, call))
            receiver = self._operand(e[1]) if op == "on" else None
            return op, receiver, call[1], group, [self._operand(a) for a in call[3]]
        if op == "set":
            return op, self._operand(e[1]), self._operand(e[2])
        if op in ("jump", "unless"):
            require(e[1] in self.ordinal, "dangling_query_branch")
            return op, self.ordinal[e[1]], None if op == "jump" else self._operand(e[2])
        require(e == ("return", ("const", None)), "unreviewed_query_instruction")
        return op,

    def labels(self, symbols, program):
        name = symbols.functions[self.fn.index]
        steps = {row["bo"]: row for row in program["locals"][name]}
        calls = []
        for pc, call in self.sites:
            row = steps[pc]
            word = symbols.name(call)
            require(word and row["op"] == "call" and row["fn"] == word, "changed_annotation")
            calls.append((word, tuple(v["param"] for v in row["outs"])))
        slots = tuple(_evidence._stem(symbols.locals.get((self.fn.index, key)), key) for key in self.slots)
        props = tuple(symbols.members.get((i,)) for i in self.props)
        require(all(slots) and all(props), "incomplete_query_names")
        return Labels(name, slots, props, tuple(calls))

    def check(self, labels):
        require(labels.entry == PLAY and labels.slots[:len(OUTPUTS)] == tuple(FORMALS[PLAY][1]),
                "unexpected_query_formals")
        anchors = dict(self.fields["anchors"])
        def add(n, word):
            require(anchors.setdefault(n, word.casefold()) == word.casefold(), "inconsistent_query_names")
        add(self.method["local_name"][0], labels.entry)
        for key, stem in zip(self.slots, labels.slots, strict=True):
            add(key[0], stem)
        for n, stem in zip(self.props, labels.fields, strict=True):
            add(n, stem)
        refs = {}
        for (_, call), info in zip(self.sites, labels.calls, strict=True):
            require(refs.setdefault(call[1:3], info) == info, "contradictory_callee")
            if call[2] > 0:
                add(call[2], info[0])
        require(symbol_evidence._ordered(anchors), "query_rank_conflict")


def _votes(table, layout, labels, key):
    table[layout][labels].add(key)


class Corpus:
    def __init__(self):
        self.bare = _evidence._table()
        self.exact = _evidence._table()
        self.declarations = _evidence._table()
        self.samples = {}
        self.unusable = defaultdict(set)
        self.training = {}
        self.failed = set()

    def add(self, key, layout, labels, expected):
        require(key not in self.samples, "duplicate_query_example")
        self.samples[key] = layout, labels, expected
        _votes(self.exact, layout.exact, labels, key)
        _votes(self.bare, layout.bare, labels, key)

    @staticmethod
    def predict(votes, exclude=None):
        held = {exclude} if exclude is not None else set()
        options = [(labels, keys-held) for labels, keys in votes.items() if keys-held]
        if len(options) != 1 or len(options[0][1]) < MIN_CARDS - (exclude is not None):
            return None
        return options[0]

    def find(self, layout):
        result = self.predict(self.exact[layout.exact])
        require(result and layout.exact not in self.failed and not self.unusable[layout.exact],
                "query_not_unique_or_unvalidated")
        labels, keys = result
        layout.check(labels)
        return labels, keys
