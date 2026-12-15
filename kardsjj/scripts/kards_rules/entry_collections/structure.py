"""Close the induction path around a checked array read. Keep the producer and consumer separate."""
from dataclasses import dataclass

from .. import bytecode, class_fields
from ..bytecode import require
from .elements import VARIABLE_TYPES


@dataclass(frozen=True)
class Cursor:
    owner: int
    start: int
    seed_index: int
    length: int
    less: int
    branch: int
    index: int
    push: int
    read: int
    increment: int
    copy: int
    invert: int | None
    conjunction: int | None
    array: tuple
    iterator: tuple
    item: tuple
    break_pin: tuple | None
    member_kind: str | None
    append: int | None
    output: tuple | None
    output_kind: str | None
    field: tuple | None

    def element(self, model, declarations):
        if self.member_kind is not None:
            return self.member_kind
        shape = declarations.get((self.owner, self.array[1]))
        return model.resolve(shape)


def member(export, arg):
    require(arg[0] == "member", "missing_member")
    key = class_fields._member_key(arg)
    matches = [r for r in export.fields["members"] if (r["index"], r["suffix"]) == key]
    require(len(matches) == 1, "member_not_unique")
    return matches[0]


def _member_kind(export, arg):
    prop = member(export, arg)
    require(prop["scope"] == "class", "not_owned_array")
    for label, kind in VARIABLE_TYPES.items():
        if prop["kind"] == f"list[{kind}]":
            return label
    raise ValueError("unknown_class_array")


def _initial(fn, target):
    found = [pc for pc, op in fn.steps.items() if op == ("set", target, ("const", 0))
             and type(op[2][1]) is int]
    require(len(found) == 1, "missing_unique_seed")
    return found[0]


def _reaches(fn, following, start, end):
    """The compiler emits both jump-to and fall-through initializer forms."""
    pc = following.get(start)
    return pc == end or fn.steps.get(pc) == ("jump", end)


def _body(export, fn, get, following, library, arr, item):
    """Recognize an entire unguarded append body or leave it opaque."""
    at = following.get(get)
    step = fn.steps.get(at)
    if (not step or step[0] != "set" or not class_fields._local(fn, step[1], "num")
            or step[2][:2] != ("on", library) or step[2][2][:2] != ("call", 0x1C)
            or len(step[2][2][3]) != 2 or fn.steps.get(following.get(at)) != ("pop",)):
        return None
    out, expr = step[2][2][3]
    if out == arr or out[0] != "member":
        return None
    try:
        kind = _member_kind(export, out)
        if expr == item:
            return at, out, kind, None
        if expr[:2] == ("on", item) and expr[2][0] == "member":
            prop = member(export, expr[2])
            require(prop["scope"] == "inherited" and prop["name"] == "cardID" and kind == "Int",
                    "unknown_object_field")
            return at, out, kind, expr[2]
    except ValueError:
        pass
    return None


def parse(export, fn, length, roles):
    """Decode the compiler's iterator structure from this function only."""
    pcs = list(fn.steps)
    nxt = dict(zip(pcs, pcs[1:]))
    nodes = fn.steps
    index = pcs.index(length)
    size = nodes[length]
    lib, call = size[2][1:]
    array, = call[3]
    require(lib[0] == "object" and lib[1] < 0 and call[2] < 0 and size[2][0] == "on",
            "array_library_owner")
    array_kind = None
    if array[0] == "member":
        array_kind = _member_kind(export, array)
    else:
        require(class_fields._local(fn, array, "list"), "unsupported_array_source")
    less = nxt[length]
    counter = nodes[less][2][3][0]
    invert, conjunction, flag = None, None, None
    branch = nxt[less]
    if roles.get(branch) == "BooleanAND":
        invert, conjunction = pcs[index - 1], branch
        flag = nodes[invert][2][3][0]
        require(roles.get(invert) == "Not_PreBool" and class_fields._local(fn, flag, "bool"),
                "untyped_break")
        branch = nxt[conjunction]
    require(roles.get(less) == "Less_IntInt" and nodes[branch][0] in ("unless", "pop_unless"),
            "unknown_comparison")
    at = nxt[branch]
    index_slot = nodes[at][1]
    jump = nxt[at]
    push = nodes[jump][1] if nodes[jump][0] == "jump" else jump
    require(nodes[push][0] == "push" and push in nxt, "unknown_continuation")
    read = nxt[push]
    inc = nodes[push][1]
    require(roles.get(inc) == "Add_IntInt" and roles.get(read) == "Array_Get", "not_first_operation")
    get = nodes[read]
    require(get[:2] == ("on", lib) and get[2][3][:2] == [array, index_slot]
            and get[2][2] < 0 and get[2][2] != call[2], "array_read_mismatch")
    item = get[2][3][2]
    start, seed = _initial(fn, counter), _initial(fn, index_slot)
    head = invert if invert is not None else length
    require(_reaches(fn, nxt, start, seed) and _reaches(fn, nxt, seed, head), "unexplained_seed")
    copy = nxt[inc]
    require(nodes[inc][2][3] == [counter, ("const", 1)] and nodes[copy] == ("set", counter, nodes[inc][1])
            and _reaches(fn, nxt, copy, head), "wrong_induction")
    independent = [size[1], nodes[less][1], counter, index_slot, nodes[inc][1], item]
    if flag:
        independent += [nodes[invert][1], nodes[conjunction][1], flag]
    require(len(set(independent)) == len(independent)
            and all(v[0] == "var" and v[1] not in (*fn.inputs, *fn.outputs) for v in independent),
            "aliased_iterator")
    require(sum(v == counter for step in nodes.values() for v in bytecode.walk(step)) == 5,
            "unexplained_counter_access")
    body = _body(export, fn, read, nxt, lib, array, item) or (None,) * 4
    return Cursor(fn.index, start, seed, length, less, branch, at, push, read, inc, copy, invert, conjunction,
                  array, index_slot, item, flag, array_kind, *body)


def discover(export):
    known = {(v["opcode"], v["reference"]): v["name"] for v in export.fields["operations"]
             if v["status"] == "inferred"}
    for fn in export.routines.values():
        roles = {pc: name for pc, call, name in class_fields._loops(fn) if known.get(call[1:3]) == name}
        for pc, name in roles.items():
            if name != "Array_Length":
                continue
            try:
                yield fn, pc, parse(export, fn, pc, roles), ""
            except (ValueError, KeyError, IndexError) as exc:
                yield fn, pc, None, str(exc)
