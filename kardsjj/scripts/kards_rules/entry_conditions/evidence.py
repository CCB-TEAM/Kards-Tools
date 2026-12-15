"""Derive operation labels from typed data flow on disjoint training cards."""
from collections import defaultdict
from dataclasses import dataclass

from .. import bytecode, class_fields, field_evidence, helper_evidence, symbol_evidence
from ..bytecode import require
from .graph import loops


LOCATION = "GetLocationCardBySide"
DAMAGE = "GetPlayFromHandDamage"
MULTIPLE = "DamageMultipleCards"
CHOOSE = "WhichChooseOne"
OTHER = "GetOppositeSide"


def location_add(node, sources):
    if not class_fields._math(node, 2):
        return False
    a, b = node[2][3]
    return (a[0] == "on" and a[1][0] == "var" and sources.get(a[1][1]) == LOCATION
            and a[2][0] == "member" and b[0] == "const" and type(b[1]) is int and b[1] > 0)


def multi_declaration(body):
    """Identify the wrapper's parameter shuffle. The two integer roles are not interchangeable."""
    routines = bytecode.decode(body)
    table = field_evidence.function_map(body, routines)
    wrapper, inner = routines[52], routines[17]
    require(helper_evidence._signature(wrapper) == helper_evidence._signature(inner) ==
            "list num num out:list", "multi_signature")
    raw = wrapper.steps[107]
    args = [("var", key) for key in wrapper.inputs]
    require(raw[:2] == ("call", symbol_evidence.DYNAMIC) and table[raw[2], 0] == inner.index
            and len(raw[3]) == 4 and raw[3][:3] == [args[0], args[2], args[1]]
            and wrapper.steps[157] == ("set", ("var", wrapper.outputs[0]), raw[3][3])
            and wrapper.inputs[1] == routines[51].inputs[1], "multi_argument_order")
    return dict(wrapper=wrapper.index, delegated=inner.index, input_order=[0, 2, 1],
                shared_amount_with=51, output_pc=157)


def facts(sample):
    """Collect labels for structures without copying a source card's expressions."""
    names = sample.names
    for idx, fn in sample.export.routines.items():
        if idx in names.detached:
            continue
        for loop in loops(fn):
            yield "loop", (names.name(fn.steps[loop.increment][2]), names.name(fn.steps[loop.check][2]))
        origins = {}
        for pc, op in fn.steps.items():
            if op[0] == "on" and op[2][0] == "call":
                label, args = names.name(op[2]), op[2][3]
                if label == LOCATION and len(args) == 3 and args[0][0] == "var":
                    origins[args[0][1]] = label
                if label == "SpawnCardInHandBySide" and len(args) == 10 and args[7][0] == "var":
                    key = args[7][1]
                    name = names.locals.get((idx, key), "")
                    yield "hand_text", name.removesuffix("_" + str(key[1] - 1)) if key[1] else name
            elif location_add(op, origins):
                target = op[2][3][0][2]
                yield "location", (names.members.get(target[1:]), names.name(op[2]))
            elif op[:2] == ("call", symbol_evidence.IMPORT) and names.name(op) in (CHOOSE, OTHER):
                if len(op[3]) == 1 and op[3][0][0] == "var":
                    dest = op[3][0][1]
                    if fn.types.get(dest) == "byte":
                        origins[dest] = names.name(op)
                        yield "byte_query", names.name(op)
            elif class_fields._math(op, 2):
                a, b = op[2][3]
                if (a[0] == "var" and origins.get(a[1]) == CHOOSE and b[0] == "const"
                        and type(b[1]) is int and b[1] in (0, 1)):
                    yield "choice", names.name(op[2])


@dataclass
class Operators:
    votes: dict

    def support(self, kind, value):
        choices = self.votes.get(kind, {})
        return len(choices.get(value, ())) if len(choices) == 1 or kind == "byte_query" else 0

    def check(self, kind, value):
        require(self.support(kind, value) >= 2, "insufficient_" + kind)


def operators(records):
    votes = defaultdict(lambda: defaultdict(set))
    for key, rows in records.items():
        for kind, value in rows:
            votes[kind][value].add(key)
    return Operators(votes)
