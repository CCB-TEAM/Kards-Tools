"""Cross-card symbol candidates from visible call conventions, never an execution map.

The positive name indices of this build are sorted within each export. Negative
import indices do not obey that order. The model never carries an index, card
name, text, string value or instruction address from one card to another.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import hashlib
import json
import mmap
from pathlib import Path
import re
import struct

from . import alignment, asset_registry, bytecode, compiler, helper_evidence, inventory
from .bytecode import require


DYNAMIC, IMPORT, MATH = 0x45, 0x1C, 0x68
FAMILIES = {DYNAMIC: "dynamic", IMPORT: "import", MATH: "math"}
UNKNOWN = "?"
_TYPE_NAMES = {"num": "intproperty", "object": "objectproperty", "list": "arrayproperty",
               "bool": "boolproperty", "name": "nameproperty"}
_WIDTHS = {"bool": 1, "byte": 1, "num": 4, "object": 8, "name": 12, "list": 16, "string_like": 16}


class _Reader(bytecode.Reader):
    """Retain byte versus integer literal opcodes erased by normalized decoding."""
    def __init__(self, body):
        super().__init__(body)
        self.ops = {}

    def expr(self):
        start = self.at
        value = super().expr()
        self.ops[id(value)] = self.body[start]
        return value


def _anchors(body, routines):
    """Recover only property type names with validated local keys and widths."""
    positions = defaultdict(set)
    start = 0
    for fn in routines.values():
        end = fn.offset
        if fn.types:
            for m in re.finditer(rb"\x01\0\0\0\x01\0\0\0", body[start:end]):
                at = start + m.start() - 16
                if at < start or at + 47 > end:
                    continue
                typ, ext, key, suffix, width = struct.unpack_from("<4I8xI", body, at)
                category = fn.types.get((key, suffix))
                valid = 0 < typ < 100000 or (typ == 0 and category == "list")
                if ext == 0 and valid and _WIDTHS.get(category) == width:
                    positions[typ].add(category)
        start = end + fn.size + 8
    single = {k: next(iter(v)) for k, v in positions.items() if len(v) == 1}
    anchors = {k: _TYPE_NAMES[v] for k, v in single.items() if v in _TYPE_NAMES}
    # A lone 16-byte scalar may be either String or Text. Only use pairs.
    for value, names in (("byte", ("byteproperty", "enumproperty")),
                         ("string_like", ("strproperty", "textproperty"))):
        keys = sorted(k for k, v in single.items() if v == value)
        if len(keys) == 2:
            anchors.update(zip(keys, names))
    return anchors if _ordered(anchors) else {}


def _ordered(mapping):
    values = [v for i, v in sorted(mapping.items())]
    # Distinct indices with only a difference of case have been observed.
    return all(a <= b for a, b in zip(values, values[1:]))


@dataclass(frozen=True)
class _Pin:
    kind: str
    origin: str
    index: int = 0
    suffix: int = 0


def _pin(x, fn, ops):
    if x is None:
        return _Pin(UNKNOWN, "unused")
    tag = x[0]
    if tag == "var":
        return _Pin(fn.types.get(x[1], UNKNOWN), tag, *x[1])
    if tag == "member":
        return _Pin(UNKNOWN, tag, *x[1:])
    if tag == "const":
        kind = {0x24: "byte", 0x1D: "num", 0x25: "num", 0x26: "num", 0x2C: "num",
                0x1E: "other", 0x37: "other", 0x27: "bool", 0x28: "bool",
                0x1F: "string_like", 0x34: "string_like", 0x2A: "object"}.get(ops[id(x)], UNKNOWN)
        return _Pin(kind, tag)
    if tag in ("self", "object"):
        return _Pin("object", tag)
    if tag == "name":
        return _Pin("name", tag)
    if tag == "text":
        return _Pin("string_like", tag)
    if tag in ("on", "safe_on", "class_on"):
        return _pin(x[2], fn, ops)
    return _Pin(UNKNOWN, tag)


@dataclass(frozen=True)
class _Site:
    owner: int
    pc: int
    receiver: int
    library: int
    scope: str
    pins: tuple

    @property
    def shape(self):
        return tuple((pin.kind, pin.origin) for pin in self.pins)


@dataclass
class _Card:
    anchors: dict
    groups: dict
    skipped: int = 0


def _extract(body, routines, detached=()):
    groups = defaultdict(list)
    skipped = 0
    for fn in routines.values():
        require(not fn.issue, "未完整解析的函数不参与候选生成")
        if fn.wrapper or fn.index in detached:
            continue
        reader = _Reader(body[fn.offset + 8:fn.offset + 8 + fn.size])
        steps = reader.read(fn.compiled)
        require(steps == fn.steps, "调用位置复读不一致")
        for pc, expression in steps.items():
            nodes = list(bytecode.walk(expression))
            for e in nodes:
                if e[0] != "call":
                    continue
                _, opcode, index, args = e
                outer = next((v for v in nodes if v[0] in ("on", "safe_on", "class_on")
                              and v[2] is e), None)
                target = next((v[1] for v in nodes if v[0] == "set" and v[2] is (outer or e)), None)
                recv = outer[1] if outer else None
                # Direct 0x45/0x1b calls may refer to a custom function local to this card.
                # Do not learn those as common library symbols.
                if opcode == DYNAMIC and index > 0 and recv and recv[0] == "member":
                    scope, receiver = "member", recv[1]
                elif opcode in (IMPORT, MATH) and index < 0:
                    scope, receiver = ("library" if recv and recv[0] == "object" else "normal"), 0
                else:
                    skipped += 1
                    continue
                pins = tuple(_pin(x, fn, reader.ops) for x in [*args, target])
                library = recv[1] if recv and recv[0] == "object" else 0
                mode = scope + ("_assigned" if target else "")
                groups[(opcode, index)].append(_Site(fn.index, pc, receiver, library, mode, pins))
    return _Card(_anchors(body, routines), dict(groups), skipped)


def _label(site, pin, names):
    if pin.origin == "member":
        key = (pin.index, pin.suffix) if pin.suffix else (pin.index,)
        value = names.members.get(key, "")
    elif pin.origin == "var":
        value = names.locals.get((site.owner, (pin.index, pin.suffix)), "")
    else:
        return ""
    if pin.suffix:
        suffix = "_" + str(pin.suffix - 1)
        if not value.endswith(suffix):
            return ""
        value = value[:-len(suffix)]
    return value.casefold()


@dataclass
class _Model:
    name: str
    members: dict = field(default_factory=lambda: defaultdict(set))
    libraries: set = field(default_factory=set)
    support: set = field(default_factory=set)
    kinds: dict = field(default_factory=lambda: defaultdict(set))
    outputs: dict = field(default_factory=dict)
    exact: dict = field(default_factory=lambda: defaultdict(set))

    def observe(self, card_id, site, names):
        self.support.add(card_id)
        if site.library:
            tag = names.literals.get(("object", site.library))
            if tag:
                self.libraries.add(tag)
        self.exact[site.shape].add(card_id)
        for i, pin in enumerate(site.pins):
            if pin.kind not in (UNKNOWN, "other"):
                self.kinds[i].add(pin.kind)
            label = _label(site, pin, names)
            if pin.origin == "member" and label:
                self.members[i].add(label)
            # Output anchors require every training occurrence to use that label.
            if pin.origin != "var" or not label.startswith("callfunc_" + self.name.casefold() + "_"):
                label = ""
            if self.outputs.setdefault(i, label) != label:
                self.outputs[i] = ""


def _train(samples):
    table = defaultdict(dict)
    for card_id, (card, names) in samples.items():
        for key, sites in card.groups.items():
            name = names.methods.get(key)
            if not name or name in names.functions.values():
                continue
            for site in sites:
                if site.receiver:
                    require(names.members.get((site.receiver,), "").casefold() == "cardfunction",
                            "共享方法接收字段发生变化")
                shape = (key[0], site.scope, len(site.pins))
                model = table[shape].setdefault(name, _Model(name))
                model.observe(card_id, site, names)
    return table


def _library(body):
    """The shared export keeps its numbered declarations separate from each consumer."""
    code = bytecode.decode(body)
    require(code and all(not fn.issue for fn in code.values()), "共享函数存在未解码的声明")
    return {i: tuple((fn.types[k], k in fn.outputs, k[0]) for k in helper_evidence._pins(fn))
            for i, fn in code.items()}


def _slots(model, signature):
    """Map only labels of actual output arguments, never infer unnamed inputs."""
    prefix = "callfunc_" + model.name.casefold() + "_"
    return {index: model.outputs[j][len(prefix):]
            for j, (_, out, index) in enumerate(signature) if out and model.outputs.get(j)}


def _fits(model, signature, members=None):
    for j, (kind, out, _) in enumerate(signature):
        kinds = model.kinds.get(j)
        if kinds and kind not in kinds:
            return False
        if model.outputs.get(j) and not out:
            return False
        if out and any(shape[j][1] != "var" for shape in model.exact):
            return False
        if members and any(members.get(name, kind) != kind for name in model.members.get(j, ())):
            return False
    return True


def _chains(possible):
    """Retain every slot reachable in a complete, strictly increasing chain."""
    if not possible:
        return []
    choices = [sorted(options) for options in possible]
    low = -1
    for i, opts in enumerate(choices):
        choices[i] = [j for j in opts if j > low]
        require(choices[i], "共享声明顺序或参数冲突")
        low = choices[i][0]
    high = float("inf")
    for i in range(len(choices) - 1, -1, -1):
        choices[i] = [j for j in choices[i] if j < high]
        high = choices[i][-1]
    return choices


def _association(table, library):
    # Compare the *set* of complete alignments, not the first compatible option.
    methods = sorted(((name, n - 1, m) for (op, _, n), group in table.items() if op == DYNAMIC
                      for name, m in group.items()), key=lambda entry: entry[0].casefold())
    require(len({v[0].casefold() for v in methods}) == len(methods), "同名共享方法已重载")
    choices = _chains([[slot for slot, signature in library.items() if len(signature) == n and _fits(m, signature)]
                       for _, n, m in methods])
    slots = {}
    while True:
        evidence = defaultdict(lambda: defaultdict(set))
        for (_, _, model), opts in zip(methods, choices):
            if len(opts) == 1:
                for j, (kind, _, _) in enumerate(library[opts[0]]):
                    for name in model.members.get(j, ()):
                        evidence[name][kind].add(model.name)
                for index, label in _slots(model, library[opts[0]]).items():
                    require(slots.setdefault(index, label) == label, "共享输出字段标签冲突")
        require(_ordered(slots), "共享输出字段未按名称排序")
        members = {name: next(iter(types)) for name, types in evidence.items()
                   if len(types) == 1 and len(next(iter(types.values()))) >= 2}
        refined = []
        for (_, _, model), opts in zip(methods, choices):
            valid = []
            for slot in opts:
                if not _fits(model, library[slot], members):
                    continue
                pins = _slots(model, library[slot])
                if all(slots.get(k, v) == v for k, v in pins.items()) and _ordered({**slots, **pins}):
                    valid.append(slot)
            refined.append(valid)
        if refined == choices:
            break
        choices = _chains(refined)
    return {m[0]: ids for m, ids in zip(methods, choices)}, slots


def _import_order(samples):
    """Use a pair only when at least two different training cards agree."""
    votes = Counter()
    for card, names in samples.values():
        seen = sorted((-index, names.methods[(op, index)]) for op, index in card.groups
                      if index < 0 and (op, index) in names.methods)
        votes.update({(x, y) for j, (_, x) in enumerate(seen) for _, y in seen[j+1:] if x != y})
    return {pair for pair, n in votes.items() if n >= 2 and not votes[pair[::-1]]}


def _compatible_declaration(sites, signature):
    for site in sites:
        if len(signature) + 1 != len(site.pins):
            return False
        members = {}
        output = {}
        for i, (kind, out, index) in enumerate(signature):
            pin = site.pins[i]
            if kind != "other" and pin.kind not in ("other", UNKNOWN, kind):
                return False
            if pin.origin == "member" and members.setdefault(pin.index, kind) != kind:
                return False
            if out:
                if pin.origin != "var" or output.setdefault(pin.index, index) != index:
                    return False
        if not _ordered(output):
            return False
    return True


@dataclass
class _Choice:
    model: _Model
    ranks: dict
    types: dict
    exact: int
    library: int


def _candidate(key, sites, model, anchors):
    ranks = {key[1]: model.name.casefold()} if key[0] == DYNAMIC else {}
    members = {}
    for site in sites:
        for i, pin in enumerate(site.pins):
            kinds = model.kinds.get(i)
            if kinds and pin.kind not in (UNKNOWN, "other") and pin.kind not in kinds:
                return None
            if pin.origin == "member" and kinds:
                types = members.setdefault(pin.index, set(kinds))
                types.intersection_update(kinds)
                if not types:
                    return None
            label = model.outputs.get(i)
            if label:
                if pin.origin != "var" or ranks.setdefault(pin.index, label) != label:
                    return None
    if any(k in anchors and anchors[k] != v for k, v in ranks.items()) or not _ordered({**anchors, **ranks}):
        return None
    exact = min(len(model.exact.get(site.shape, ())) for site in sites)
    return _Choice(model, ranks, members, exact, sites[0].library)


def _compatible(a, b, left, right, order):
    if left < 0 and right < 0:
        pair = (a.model.name, b.model.name)
        if (pair if left < right else pair[::-1]) in order:
            return False
    if a.library and b.library and len(a.model.libraries) == len(b.model.libraries) == 1:
        if (a.library == b.library) != (a.model.libraries == b.model.libraries):
            return False
    if a.model.name == b.model.name:
        return False
    for key, types in a.types.items():
        if key in b.types and types.isdisjoint(b.types[key]):
            return False
    for x, label in a.ranks.items():
        for y, other in b.ranks.items():
            if (x == y and label != other) or (x < y and label > other) or (x > y and label < other):
                return False
    return True


def _predict(card, table, order, library, association):
    anchors = dict(card.anchors)
    for sites in card.groups.values():
        for site in sites:
            if site.receiver:
                require(anchors.setdefault(site.receiver, "cardfunction") == "cardfunction",
                        "接收字段与类型声明冲突")
    require(_ordered(anchors), "接收字段与声明顺序不一致")
    choices, slots = {}, {}
    for key, sites in sorted(card.groups.items()):
        shapes = {(key[0], site.scope, len(site.pins)) for site in sites}
        models = table.get(next(iter(shapes)), {}) if len(shapes) == 1 else {}
        if key[0] == DYNAMIC:
            slots[key] = [i for i, pins in library.items() if _compatible_declaration(sites, pins)]
            models = {name: m for name, m in models.items() if not set(association[name]).isdisjoint(slots[key])}
        options = [_candidate(key, sites, model, anchors) for model in models.values()]
        choices[key] = sorted((v for v in options if v), key=lambda x: x.model.name)
    # Only use a neighbor with at least one candidate. The universe is open:
    # absent methods and mutually inconsistent groups remain explicitly unknown.
    conflicts = set()
    for _ in range(len(choices) + 1):
        revised = {}
        for k, options in choices.items():
            valid = [a for a in options if all(any(_compatible(a, b, k[1], j[1], order) for b in neighbors)
                                              for j, neighbors in choices.items() if j != k and neighbors)]
            if options and not valid:
                conflicts.add(k)
            revised[k] = valid
        if all(len(revised[k]) == len(choices[k]) for k in choices):
            break
        choices = revised
    return choices, slots, conflicts


@dataclass
class _Dictionary:
    table: dict
    order: set
    library: dict
    association: dict
    pins: dict


def _fit(samples, library):
    table = _train(samples)
    association, pins = _association(table, library)
    return _Dictionary(table, _import_order(samples), library, association, pins)


def _row(key, sites, matches, slots, conflict, model):
    name = matches[0].model.name if len(matches) == 1 else None
    exclusive = bool(name and slots and len(slots) == 1 and model.association.get(name) == slots)
    status = ("conflict" if conflict else "unknown" if not matches else
              "unique" if name else "ambiguous")
    row = dict(family=FAMILIES[key[0]], opcode=key[0], reference=key[1], status=status,
               count=len(sites), candidates=[v.model.name for v in matches], name=name,
               exact_support=matches[0].exact if name else None, exclusive=exclusive,
               shared_slots=slots, sites=[[site.owner, site.pc] for site in sites],
               argument_types=[sorted({pin.kind for pin in pins}) for pins in zip(*(v.pins[:-1] for v in sites))])
    return row


def _rows(card, model):
    choices, slots, conflicts = _predict(card, model.table, model.order, model.library, model.association)
    return [_row(key, card.groups[key], options, slots.get(key), key in conflicts, model)
            for key, options in choices.items()]


def _fold(key, folds):
    return int(hashlib.sha256(key.encode()).hexdigest(), 16) % folds


def _metrics(rows, truth=None):
    info = Counter(total=0, calls=0, unique=0, exclusive=0, conflict=0, unknown=0, ambiguous=0)
    if truth is not None:
        info.update(correct=0, wrong=0, exclusive_wrong=0, contains_expected=0)
    labels = set()
    for key, row in rows:
        info.update({row["status"]: 1}, total=1, calls=row["count"], exclusive=int(row["exclusive"]))
        if row["name"]:
            labels.add(row["name"])
        if truth is not None:
            expected = truth[key, row["opcode"], row["reference"]]
            info["contains_expected"] += int(expected in row["candidates"])
            if row["name"]:
                wrong = row["name"] != expected
                info["wrong" if wrong else "correct"] += 1
                info["exclusive_wrong"] += int(wrong and row["exclusive"])
    return dict(info, distinct_names=len(labels))


def _summary(results, truth=None):
    pairs = [(k, row) for k, rows in results.items() for row in rows]
    groups = {label: _metrics(((k, v) for k, v in pairs if v["family"] == label), truth)
              for label in FAMILIES.values()}
    return dict(_metrics(pairs, truth), cards=len(results), families=groups,
                dynamic_cards=sum(any(row["opcode"] == DYNAMIC for row in rows) for rows in results.values()),
                unique_cards=sum(any(row["name"] for row in rows) for rows in results.values()),
                exclusive_cards=sum(any(row["exclusive"] for row in rows) for rows in results.values()))


def _validate(samples, library, folds):
    """Keep every site and every alias of a card on the same side of each split."""
    require(2 <= folds <= 10, "留出分组数超出范围")
    sizes, results, truth, errors, control = [], {}, {}, [], []
    for fold in range(folds):
        training = {k: v for k, v in samples.items() if _fold(k, folds) != fold}
        heldout = samples.keys() - training.keys()
        require(training and heldout, "训练集或留出集为空")
        sizes.append(len(heldout))
        model = _fit(training, library)
        for key in sorted(heldout):
            card, labels = samples[key]
            results[key] = []
            for row in _rows(card, model):
                expected = labels.methods.get((row["opcode"], row["reference"]))
                if not expected:
                    continue
                truth[key, row["opcode"], row["reference"]] = expected
                results[key].append(row)
                if row["name"] and row["name"] != expected:
                    errors.append(dict(id=key, family=row["family"], reference=row["reference"],
                                       expected=expected, predicted=row["name"], exclusive=row["exclusive"]))
                if expected == "TakeControlOfEnemyUnit":
                    control.append(dict(id=key, reference=row["reference"], candidates=row["candidates"],
                                        shared_slots=row["shared_slots"]))
    require(results.keys() == samples.keys(), "留出未覆盖每张已对齐卡牌")
    return dict(folds=folds, sizes=sizes, summary=_summary(results, truth), errors=errors,
                transfer_holdouts=control, comparison="aligned KLink labels", execution_verified=False)


# Optional independent class-symbol evidence for two declarations lacking any
# aligned consumer. A changed binary disables these hints, never the inventory.
_EXE_SHA = "9373c561e6840c522e3135f2ec8235a6f71e72e69942e3e505de4e9d433b4391"
_TWIN_HINTS = {
    "BoardHasValidSecondTarget": (
        "object object out:bool out:object out:string_like", "must_have_a_valid_second_target",
        ("targetingCard", "firstTarget", "hasValidSecondTarget", "possibleSecondTarget")),
    "GetTwoTargetedCards": (
        "object out:bool out:bool out:object out:object", "GetTargetedCard",
        ("hasFirstTarget", "hasSecondTarget", "secondTarget")),
}


def _public_markers(manifest):
    # Only test literal public identifiers. No code, addresses or binary bytes
    # are copied to the report. No executable is launched.
    _, listing, _ = inventory._paths(manifest)
    path = listing.parent / "kards/Binaries/Win64/kards-Win64-Shipping.exe"
    if not path.is_file() or not path.stat().st_size:
        return {"status": "missing"}
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        digest = hashlib.sha256(data).hexdigest()
        if digest != _EXE_SHA:
            return dict(status="unreviewed", sha256=digest)
        for name, (_, _, local) in _TWIN_HINTS.items():
            offset = data.find(name.encode("ascii") + b"\0")
            if offset < 0 or data.find(name.encode("utf-16-le") + b"\0\0") < 0:
                return dict(status="absent", sha256=digest)
            block = data[max(0, offset - 512):offset]
            if any(b"\0" + tag.encode() + b"\0" not in block for tag in local):
                return dict(status="incomplete", sha256=digest)
    return dict(status="found", sha256=digest)


def _dual_hints(manifest, helper, model):
    evidence = _public_markers(manifest)
    if evidence["status"] != "found":
        return dict(source=evidence, hints={})
    decl = bytecode.decode(helper)
    rows, pins = {}, dict(model.pins)
    order = {v[0]: name.casefold() for name, v in model.association.items() if len(v) == 1}
    for name, (expected, marker, _) in _TWIN_HINTS.items():
        possible = [f for f in decl.values() if helper_evidence._signature(f) == expected]
        require(len(possible) == 1, "双目标声明签名不唯一")
        fn = possible[0]
        require(any(marker in s for s in bytecode.strings(fn)), "双目标检查标记缺失")
        require(fn.index not in order, "已有共享符号与双目标线索重叠")
        order[fn.index] = name.casefold()
        rows[name] = dict(routine=fn.index, signature=expected.split(), status="inferred",
                          markers=list(_TWIN_HINTS[name][2]), execution_verified=False)
    board = decl[rows["BoardHasValidSecondTarget"]["routine"]]
    pair = decl[rows["GetTwoTargetedCards"]["routine"]]
    require(board.inputs[1] == pair.outputs[2], "两处第一目标字段不一致")
    for key, label in zip((*board.inputs, *board.outputs[:2], *pair.outputs),
                          (*_TWIN_HINTS["BoardHasValidSecondTarget"][2], "hasFirstTarget",
                           "hasSecondTarget", "firstTarget", "secondTarget"), strict=True):
        require(pins.setdefault(key[0], label.casefold()) == label.casefold(), "目标参数字段名冲突")
    require(_ordered(pins) and _ordered(order), "双目标函数或字段名排序冲突")
    return dict(source=evidence, hints=rows)


def _corpus(result, refs, manifest, helpers):
    samples, targets, excluded = {}, {}, Counter()
    for row in result["cards"]:
        if row["status"] != "matched":
            excluded[row["status"]] += 1
            continue
        key = row["id"]
        reader = asset_registry if row.get("record_source") == "registry" else inventory
        body = reader.read_record(row, manifest)
        routines = bytecode.decode(body)
        if not routines:
            excluded["no_local_functions"] += 1
            continue
        if any(f.issue for f in routines.values()):
            excluded["decode_issue"] += 1
            continue
        if key not in refs:
            if row.get("official_id"):
                targets[key] = _extract(body, routines)
            else:
                excluded["client_only_without_reference"] += 1
            continue
        try:
            _, names, _ = compiler.compile_current(row, routines, refs[key], helpers, training=True)
        except (KeyError, ValueError, IndexError, TypeError):
            excluded["not_aligned"] += 1
            continue
        # An unrelated unbound function must never provide a training label.
        card = _extract(body, routines, names.detached)
        if not card.groups:
            excluded["no_common_calls"] += 1
            continue
        samples[key] = card, names
    return samples, targets, dict(excluded)


def _definitions(model):
    result = {}
    for (op, _, n), group in model.table.items():
        if op != DYNAMIC:
            continue
        for name, method in group.items():
            slots = model.association[name]
            candidates = {str(slot): [("out:" if out else "") + kind for kind, out, _ in model.library[slot]]
                          for slot in slots}
            result[name] = dict(routines=slots, signatures=candidates, support=len(method.support),
                                observed_types=[sorted(method.kinds.get(i, ())) for i in range(n - 1)],
                                status="inferred" if len(slots) == 1 else "ambiguous", execution_verified=False)
    return result


def inspect_symbols(manifest=inventory.STEAM, home=alignment.HOME, *, inventory_result=None, folds=5):
    """Return review-only evidence. No generated card, simulation or cached binding."""
    refs, digest = alignment.load_index(home)
    manifest = Path(manifest)
    helpers = helper_evidence.inspect_helpers(manifest)
    helper = helper_evidence._read(manifest)
    library = _library(helper)
    result = inventory_result if inventory_result is not None else inventory.scan(manifest)
    if "registry" not in result:
        result = asset_registry.augment(result, manifest)
    require(result["source"]["steam_build"] == helpers["source"]["steam_build"], "卡牌和共享库版本不同")
    samples, targets, excluded = _corpus(result, refs, manifest, helpers)
    model = _fit(samples, library)
    shared = _definitions(model)
    new = _dual_hints(manifest, helper, model)
    hints = {e["routine"]: name for name, e in new["hints"].items()}
    rows = {key: _rows(card, model) for key, card in targets.items()}
    counts = Counter()
    for calls in rows.values():
        for entry in calls:
            slots = entry["shared_slots"]
            if entry["status"] == "unknown" and slots and len(slots) == 1 and slots[0] in hints:
                suggested = hints[slots[0]]
                entry["separate_hint"] = suggested
                counts[suggested] += 1
    validation = _validate(samples, library, folds)
    current = asset_registry._source(manifest)[2]
    require(all(result["registry"]["source"][k] == v for k, v in current.items()), "检查期间客户端发生变化")
    return dict(source=dict(result["source"], reference_sha256=digest, helper_sha256=helper_evidence.DIGEST,
                            registry_sha256=result["registry"]["source"]["sha256"]),
                training=dict(cards=len(samples), method_names=len({n for g in model.table.values() for n in g}),
                              shared_methods=len(shared), declarations=len(library), output_names=len(model.pins),
                              unique_declarations=sum(v["status"] == "inferred" for v in shared.values()),
                              excluded=excluded),
                shared=shared, new_symbols=dict(new, candidate_counts=dict(counts)),
                summary=_summary(rows), validation=validation, cards=rows,
                skipped_local_calls={k: v.skipped for k, v in targets.items() if v.skipped},
                bindings_reusable=False, execution_verified=False)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="包括所有作用域内的符号与候选")
    parser.add_argument("--manifest", type=Path, default=inventory.STEAM)
    args = parser.parse_args()
    evidence = inspect_symbols(args.manifest)
    if not args.full:
        evidence.pop("cards")
        evidence.pop("skipped_local_calls")
        evidence["ambiguous_shared"] = {k: v["routines"] for k, v in evidence.pop("shared").items()
                                        if v["status"] == "ambiguous"}
    print(json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True))
