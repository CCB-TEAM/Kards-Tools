"""Read paired array/element declarations. Keep the function or class owner in every key."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re
import struct

from .. import asset_registry, inventory


HEADER = struct.Struct("<7IQ")
DIMENSION = re.compile(rb"\x01\0\0\0\x01\0\0\0")
KINDS = {(4, 47): "Int", (8, 51): "Object", (1, 51): "Byte", (12, 47): "Name"}
VARIABLE_TYPES = {"Int": "num", "Object": "object", "Byte": "byte", "Name": "name"}


def _fields(body, start, stop):
    for match in DIMENSION.finditer(body, start, stop):
        pos = match.start() - 16
        if pos < start or pos + 47 > stop:
            continue
        typ, extra, name, serial, _, _, width, mask = HEADER.unpack_from(body, pos)
        if extra == 0 and max(typ, name, serial) < 100000 and 0 < width <= 8192:
            yield pos, (name, serial), typ, width, mask


def local(body, begin, fn):
    """Width alone never proves an array. Check name, adjacency, flags and record length."""
    declarations = list(_fields(body, begin, fn.offset))
    # Nested property descriptions may repeat the same local key. Never
    # guess which record belongs to the outer declaration in that case.
    counts = Counter(key for _, key, _, _, _ in declarations)
    found = {}
    for i, (p, key, outer, width, _) in enumerate(declarations[:-1]):
        if width != 16 or fn.types.get(key) != "list" or counts[key] != 2:
            continue
        q, other, inner, stride, flags = declarations[i + 1]
        end = declarations[i + 2][0] if i + 2 < len(declarations) else fn.offset
        shape = (stride, end - q)
        if (q - p != 47 or other != key or inner == outer or not inner or flags != 0
                or shape not in KINDS):
            continue
        found[key] = shape
    return found


def inspect(export, manifest):
    reader = asset_registry if export.item.get("record_source") == "registry" else inventory
    body = reader.read_record(export.item, manifest)
    begin, declarations = 0, {}
    for i, fn in export.routines.items():
        for key, shape in local(body, begin, fn).items():
            declarations[i, key] = shape
        begin = fn.offset + 8 + fn.size
    return declarations


def _annotations(node):
    if isinstance(node, dict):
        if "element_type" in node and node.get("scope") == "local":
            yield node.get("var"), node["element_type"]
        for sub in node.values():
            yield from _annotations(sub)
    elif isinstance(node, list):
        for sub in node:
            yield from _annotations(sub)


def labels(sample, declarations):
    """Reference aliases are confined to a held-out routine, never used in target programs."""
    for i, fn in sample.export.routines.items():
        if i in sample.names.detached:
            continue
        by_name = defaultdict(set)
        for key in fn.types:
            name = sample.names.locals.get((i, key))
            if name:
                by_name[name].add(key)
        if fn.graph:
            steps = sample.reference["steps"]
        else:
            steps = sample.reference.get("locals", {}).get(sample.names.functions.get(i), [])
        for name, annotation in _annotations(steps):
            if len(by_name.get(name, ())) == 1:
                key = next(iter(by_name[name]))
                if (i, key) in declarations:
                    yield declarations[i, key], annotation


@dataclass
class Model:
    support: dict

    def resolve(self, shape):
        known = self.support.get(shape, {})
        label = KINDS.get(shape)
        return label if len(known) == 1 and len(known.get(label, ())) >= 2 else None

    def counts(self):
        return {KINDS[k]: len(rows[KINDS[k]]) for k, rows in self.support.items() if self.resolve(k)}


def fit(records):
    evidence = defaultdict(lambda: defaultdict(set))
    for key, rows in records.items():
        for shape, label in rows:
            evidence[shape][label].add(key)
    return Model(evidence)


def summary(exports, declarations):
    all_lists = sum(v == "list" for u in exports.values() for fn in u.routines.values() for v in fn.types.values())
    counts = Counter(KINDS[s] for key in exports for s in declarations[key].values())
    return dict(declared=all_lists, typed=sum(counts.values()), unknown=all_lists - sum(counts.values()),
                kinds=dict(counts))
