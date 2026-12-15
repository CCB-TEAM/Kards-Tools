"""Learn names and scopes from independent, same-build reference exports only."""
from collections import defaultdict
import struct

from .. import analysis, asset_registry, bytecode, class_fields, compiler, inventory
from .. import novel_candidates as novel, shared_signatures as shared, static_evidence as static
from ..bytecode import require
from ..inherited_actions import lineage
from ..storage import digest


def _table():
    return defaultdict(lambda: defaultdict(set))


def numeric_default(body, item, fields):
    """Accept exactly a graph frame and one explicitly serialized four-byte class field."""
    raw, start = static._header(body)
    normalized = static._normalize(raw, item)
    declarations = fields["declarations"]
    require(raw[normalized.index(1)] == len(declarations) + 1, "subclass_slot_count")
    before = [i for i, slot in zip(raw, normalized) if slot < 0]
    if len(before) != 2 or before[0] != 0:
        return None
    end = inventory.KEY.search(body).start() - 17
    if end - start != 6 or body[start:start+2] != b"\x00\x01" or before[1] >= len(declarations):
        return None
    prop = declarations[before[1]]
    if (declarations[0]["kind"] != "graph_frame" or prop["kind"] != "num" or prop["suffix"]
            or prop["property_flags"] != 65541 or prop["declaration_bytes"] != 47 or prop["width"] != 4
            or dict(fields["anchors"]).get(prop["type_index"]) != "intproperty"):
        return None
    value, = struct.unpack_from("<i", body, start + 2)
    return dict(slot=before[1], index=prop["index"], offset=start+2, value=value)


def _stem(raw, slot):
    if not raw:
        return None
    if slot[1]:
        tail = "_" + str(slot[1] - 1)
        if not raw.endswith(tail):
            return None
        return raw[:-len(tail)]
    return raw


def single(votes, error):
    require(len(votes) == 1, error)
    (word, keys), = votes.items()
    require(word and len(keys) >= 2, error)
    return word


class Evidence:
    def __init__(self):
        self.methods = _table()
        self.formals = _table()
        self.outputs = _table()
        self.roles = _table()
        self.adjacent = defaultdict(set)
        self.defaults = {}
        self.cards = {}

    def learn(self, key, body, item, fields, routines, labels, program):
        self.cards[key] = (item["sha256"], item["program_sha256"])
        inherited = {m["index"]: labels.members.get((m["index"],))
                     for m in fields["members"] if m["scope"] == "inherited" and not m["suffix"]}
        for index, name in inherited.items():
            if name and inherited.get(index + 1):
                self.adjacent[name, inherited[index+1]].add(key)
        for method in fields["methods"]:
            name = class_fields._label(method, labels)
            if not name:
                continue
            self.methods[class_fields._shape(method)][name].add(key)
            owner = method.get("graph", method["index"])
            for j, slot in enumerate(novel._keys(method, routines[owner])):
                stem = slot and _stem(labels.locals.get((owner, slot)), slot)
                if stem:
                    self.formals[name, j][stem].add(key)
        for i, fn in routines.items():
            if i in labels.detached or fn.wrapper:
                continue
            block = program["steps"] if fn.graph else program["locals"][labels.functions[i]]
            by_pc = {step["i"]: step for step in block}
            for pc, c in bytecode.calls(fn):
                if c[1] != 0x45 or c[2] <= 0:
                    continue
                row = by_pc.get(pc)
                name = labels.name(c)
                if not row or row.get("fn") != name or row.get("recv", {}).get("var") != "cardFunction":
                    continue
                for output in row["outs"]:
                    j = output["param"]
                    arg = c[3][j]
                    if arg[0] == "var":
                        stem = _stem(output["slot"], arg[1])
                        self.outputs[name, j][stem].add(key)
                for j, arg in enumerate(c[3]):
                    prop = arg[2] if arg[0] == "on" else arg
                    if prop[0] == "member" and len(prop) == 2 and prop[1] in inherited:
                        self.roles[name, j, arg[0]][inherited[prop[1]]].add(key)
        default = numeric_default(body, item, fields)
        if default:
            label = labels.members.get((default["index"],))
            if label and label in program.get("instance_defaults", {}):
                check = program["instance_defaults"][label]
                self.defaults[key] = dict(default, matches=type(check) is int and check == default["value"])

    def summary(self):
        return dict(training_cards=len(self.cards), programs_sha256=digest(self.cards),
                    wrapper_shapes=len(self.methods), observed_defaults=self.defaults,
                    unique_outputs=sum(len(v) == 1 and len(next(iter(v.values()))) >= 2
                                       for v in self.outputs.values()),
                    verified_effects=False)


def learn(rows, targets, manifest, build, helpers, index):
    """Exclude the complete signature targets even when projecting just one specified card."""
    pak, paths, meta = asset_registry._source(manifest)
    require(meta["steam_build"] == build == static.BUILD, "signature_body_version_changed")
    evidence = Evidence()
    with pak.open("rb", buffering=0) as stream:
        data, _, origin = asset_registry._locate(stream)
        registry = asset_registry._Archive(data)
        records, _ = registry.records()
        for key, row in sorted(rows.items(), key=lambda kv: kv[1]["offset"]):
            if key in targets or not row.get("compiled"):
                continue
            lineage.parents(registry, records, key, row, paths[key])
            body = inventory._entry(stream, row["offset"], row["size"])
            current, profile, routines = shared._consumer(body, row, build)
            try:
                program, symbols, _ = compiler.compile_current(current, routines, index.get(key), helpers, training=True)
            except (KeyError, ValueError, TypeError, IndexError):
                continue
            analysis._apply_profile(program, profile)
            require(digest(program) == row["program_sha256"], "stale_signature_body_training")
            fields = class_fields.inspect_record(body, routines)
            evidence.learn(key, body, current, fields, routines, symbols, program)
    require((pak, paths, meta) == asset_registry._source(manifest), "training_source_changed")
    require(evidence.cards and not evidence.cards.keys() & targets, "signature_body_leak")
    return evidence, origin["sha256"], meta["manifest_sha256"]
