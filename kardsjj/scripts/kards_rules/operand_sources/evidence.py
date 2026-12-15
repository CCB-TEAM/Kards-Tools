"""Learn typed operand roles, not strings, scalar values, card IDs or source-card programs."""
from collections import defaultdict
from dataclasses import dataclass, field

from .. import bytecode, class_fields, novel_candidates, symbol_evidence as symbols
from ..bytecode import require


COMPARE = ("EqualEqual_IntInt", "NotEqual_IntInt", "Greater_IntInt",
           "GreaterEqual_IntInt", "Less_IntInt", "LessEqual_IntInt")
ABILITIES = ("isBuffedByCard", "HasCustomAbilityFromCard")
OPPOSITE = "GetOppositeSide"
TURN = "GetTurnNumber"
ENTERED = "enterPlayOnTurn"


def _property(fields, node):
    if node[0] != "member":
        return None
    key = class_fields._member_key(node)
    group = fields.get(key, ())
    return group[0] if len(group) == 1 else None


def _operand(fields, node, pin):
    root = node
    if node[0] == "on" and node[2][0] == "member":
        root = node[2]
    member = _property(fields, root)
    if not member:
        return pin.origin, pin.kind
    scope = member["scope"]
    role = scope if root is node else "context_" + scope
    if scope == "class":
        return role, member["kind"]
    if scope == "inherited" and member["name"] == "cardID":
        return role + "_card_id", "num"
    return role, "?"


def _unwrap(node):
    target = recv = None
    if node[0] == "set":
        _, target, node = node
    if node[0] == "on":
        _, recv, node = node
    if node[0] == "call":
        return node, recv, target
    return None, None, None


def _receiver(recv, fn, fields):
    if recv is None:
        return "implicit"
    if recv[0] == "var" and class_fields._local(fn, recv, "object"):
        return "object"
    prop = _property(fields, recv)
    if prop and prop["scope"] == "class" and prop["kind"] == "object":
        return "class_object"
    return "unknown"


@dataclass(frozen=True)
class Use:
    key: tuple
    owner: int
    pc: int
    receiver: str
    pins: tuple
    # Each result's index refers to the actual call, or to an extra position
    # after the last argument for a return captured by an assignment.
    output_index: int
    destination: tuple
    branch: bool

    @property
    def shape(self):
        return self.key[0], self.receiver, self.pins, self.output_index

    @property
    def result_type(self):
        return self.pins[self.output_index][1]


def inspect(export, *, complete=True):
    """Only top-level, typed local outputs. Leave nested and overlapping writes unclassified."""
    fields, sites, used = defaultdict(list), defaultdict(list), defaultdict(list)
    for prop in export.fields["members"]:
        fields[prop["index"], prop["suffix"]].append(prop)
    for key, calls in export.calls.groups.items():
        if key[0] in (symbols.IMPORT, symbols.MATH):
            for site in calls:
                sites[site.owner, site.pc, key].append(site)
    for idx, fn in export.routines.items():
        if fn.wrapper:
            continue
        formal = {p for m in export.fields["methods"] if m.get("graph") == idx
                  for p in novel_candidates._keys(m, fn) if p}
        pcs = list(fn.steps)
        for pc, successor in zip(pcs, pcs[1:]):
            call, recv, target = _unwrap(fn.steps[pc])
            if not call or call[1] not in (symbols.IMPORT, symbols.MATH) or call[2] >= 0:
                continue
            key = call[1:3]
            group = sites.get((idx, pc, key), ())
            if len(group) != 1:
                continue
            args = call[3]
            if call[1] == symbols.MATH:
                if recv is not None or not target:
                    continue
                values = [*args, target]
            else:
                if target or not args:
                    continue
                values = args
            result = values[-1]
            if (result[0] != "var" or result[1] in formal or result[1] in (*fn.inputs, *fn.outputs)
                    or fn.types.get(result[1]) not in ("bool", "num", "byte", "object")
                    or sum(result == node for node in bytecode.walk(fn.steps[pc])) != 1):
                continue
            receiver = _receiver(recv, fn, fields)
            if receiver == "unknown":
                continue
            inputs = group[0].pins[:len(values)]
            pins = tuple(_operand(fields, node, p) for node, p in zip(values, inputs, strict=True))
            following = fn.steps[successor]
            branch = following[0] in ("unless", "pop_unless") and following[-1] == result
            used[key].append(Use(key, idx, pc, receiver, pins, len(values)-1, result[1], branch))
    # Do not constrain another use of the same import using an incomplete subset.
    return {key: rows for key, rows in used.items() if not complete or len(rows) == len(export.calls.groups[key])}


def _alias(raw, serial):
    if not raw:
        return ""
    if serial:
        suffix = "_" + str(serial - 1)
        if not raw.endswith(suffix):
            return ""
        raw = raw[:-len(suffix)]
    return raw.casefold()


def event_formals(samples):
    """An Unreal FName serial belongs to the local slot, not to the event's base name."""
    aliases = defaultdict(lambda: defaultdict(set))
    for key, row in samples.items():
        for method in row.export.fields["methods"]:
            owner = method.get("graph")
            if not owner or owner in row.names.detached:
                continue
            label = class_fields._label(method, row.names)
            if not label:
                continue
            for j, slot in enumerate(novel_candidates._keys(method, row.export.routines[owner])):
                if not slot:
                    continue
                value = row.names.locals.get((owner, slot))
                if not value:
                    continue
                normalized = _alias(value, slot[1])
                stem = value[:len(normalized)] if normalized.startswith("k2node_event_") else ""
                aliases[label, j][stem].add(key)
    result = {}
    for key, candidates in aliases.items():
        if len(candidates) == 1 and "" not in candidates:
            (name, sources), = candidates.items()
            if len(sources) >= 2:
                result[key] = name, len(sources)
    return result


def formal(name, index, slot, formals, ranks):
    stem, count = formals.get((name, index), ("", 0))
    if count < 2 or not slot or not positioned(ranks, slot[0], stem.casefold()):
        return None
    return dict(index=index, alias=stem + ("_" + str(slot[1]-1) if slot[1] else ""),
                serial=slot[1], support=count)


@dataclass
class Profile:
    cards: set = field(default_factory=set)
    aliases: set = field(default_factory=set)
    shapes: dict = field(default_factory=lambda: defaultdict(set))
    branches: dict = field(default_factory=lambda: defaultdict(set))
    outputs: set = field(default_factory=set)
    typed: dict = field(default_factory=lambda: defaultdict(set))
    inherited: dict = field(default_factory=lambda: defaultdict(set))


def _tables(row):
    for idx, fn in row.export.routines.items():
        if idx in row.names.detached or fn.wrapper:
            continue
        if fn.graph:
            steps = row.reference.get("steps", ())
        else:
            steps = row.reference.get("locals", {}).get(row.names.functions.get(idx), ())
        yield idx, {r["bo"]: r for r in steps}


def train(samples, all_uses):
    profiles = defaultdict(Profile)
    for key, row in samples.items():
        tables = dict(_tables(row))
        for tag, occurrences in all_uses[key].items():
            label = row.names.methods.get(tag)
            if not label:
                continue
            for use in occurrences:
                old = tables.get(use.owner, {}).get(use.pc)
                if not old:
                    continue
                if tag[0] == symbols.MATH:
                    if old.get("src", {}).get("math") != label:
                        continue
                    original = old.get("dst")
                    outs = (use.output_index,)
                else:
                    if old.get("fn") != label:
                        continue
                    outs = tuple(o["param"] for o in old.get("outs", ()))
                    original = next((o["slot"] for o in old.get("outs", ())
                                     if o["param"] == use.output_index), None)
                profile = profiles[tag[0], label, len(use.pins)]
                profile.cards.add(key)
                profile.shapes[use.shape].add(key)
                if use.branch:
                    profile.branches[use.shape].add(key)
                profile.outputs.add(outs)
                raw = row.names.locals.get((use.owner, use.destination))
                profile.aliases.add(_alias(raw, use.destination[1]) if original == raw else "")
                for i, (_, kind) in enumerate(use.pins):
                    if kind not in ("?", "other", "unknown"):
                        profile.typed[i].add(kind)
                raw_call, _, _ = _unwrap(row.export.routines[use.owner].steps[use.pc])
                for i, arg in enumerate(raw_call[3]):
                    role = use.pins[i][0]
                    if role.startswith(("inherited", "context_inherited")):
                        member = arg if arg[0] == "member" else arg[2]
                        name = row.names.members.get(member[1:])
                        if name:
                            profile.inherited[i, name].add(key)
    return dict(profiles)


def positioned(names, index, label):
    return names.get(index, label) == label and symbols._ordered({**names, index: label})


def _ranks(export, solution):
    ranks = dict(export.fields["anchors"])
    for key, choices in solution.choices.items():
        if len(choices) != 1 or not solution.unique(key, choices[0].model.name):
            continue
        for slot, alias in choices[0].ranks.items():
            require(ranks.setdefault(slot, alias) == alias, "conflicting_rank")
    require(symbols._ordered(ranks), "invalid_rank_order")
    return ranks


def _reject(candidate, use, profile, ranks):
    """A different label frequency is never a reason to exclude a method."""
    for i, (origin, kind) in enumerate(use.pins):
        kinds = candidate.model.kinds.get(i, ())
        if (origin.endswith("_card_id") or origin in ("class", "context_class")) and kind in (
                "num", "bool", "object", "byte", "name") and kinds and kind not in kinds:
            return "field_type"
    if not profile:
        return ""
    if use.branch and not any(use.output_index in pins for pins in profile.outputs):
        return "missing_output"
    aliases = profile.aliases
    if (aliases and all(a.startswith(("callfunc_", "k2node_switch")) for a in aliases)
            and not any(positioned(ranks, use.destination[0], a) for a in aliases)):
        return "output_rank"
    return ""


def resolve(export, uses, solution, profiles):
    try:
        ranks = _ranks(export, solution)
    except ValueError:
        return {}
    results = {}
    for tag, sites in uses.items():
        if tag in solution.conflict:
            continue
        pool = solution.choices.get(tag, ())
        accepted, rejected = {}, {}
        for option in pool:
            label = option.model.name
            p = profiles.get((tag[0], label, len(sites[0].pins)))
            causes = {reason for use in sites if (reason := _reject(option, use, p, ranks))}
            if causes:
                rejected[label] = sorted(causes)
                continue
            exact = min((len(p.shapes.get(use.shape, ())) if p else 0) for use in sites)
            guarded = min((len(p.branches.get(use.shape, ())) if p else 0)
                          for use in sites if use.branch) if any(v.branch for v in sites) else None
            accepted[label] = dict(cards=exact, guards=guarded, outputs=sorted(p.outputs) if p else [],
                                   aliases=sorted(p.aliases) if p else [])
        name = next(iter(accepted)) if len(accepted) == 1 else None
        valid = name and accepted[name]["cards"] >= 2 and all(
            accepted[name]["outputs"] == [(use.output_index,)] for use in sites)
        status = ("inferred" if valid else "single_name" if name else "ambiguous" if accepted else "unknown")
        results[tag] = dict(opcode=tag[0], reference=tag[1], name=name, status=status, candidates=accepted,
                            baseline=sorted(v.model.name for v in pool), rejected=rejected,
                            sites=[dict(owner=v.owner, pc=v.pc, receiver=v.receiver,
                                        destination=list(v.destination), result=v.result_type,
                                        branch=v.branch, slot=v.output_index) for v in sites],
                            execution_verified=False)
    return results


def hypothesis(item):
    """Keep a unique observed form separate from an unambiguous method label."""
    if item["status"] != "ambiguous":
        return None
    slots = {v["slot"] for v in item["sites"]}
    if len(slots) != 1:
        return None
    slot = next(iter(slots))
    supported = {name for name, c in item["candidates"].items() if c["cards"] and c["outputs"] == [(slot,)]}
    if len(supported) != 1:
        return None
    name = next(iter(supported))
    return name if item["candidates"][name]["cards"] >= 2 else None


def inherited(samples):
    names = defaultdict(set)
    for key, row in samples.items():
        for prop in row.export.fields["members"]:
            if prop["scope"] != "inherited" or prop["suffix"]:
                continue
            name = row.names.members.get((prop["index"],))
            if name:
                names[name].add(key)
    return dict(names)


def fields(export, names, solution):
    """Constrain inherited fields between actual Engine and EnumProperty anchors."""
    try:
        ranks = _ranks(export, solution)
    except ValueError:
        return {}
    rows = {}
    for prop in export.fields["members"]:
        if prop["scope"] != "inherited" or prop["suffix"] or prop["name"]:
            continue
        index = prop["index"]
        left = max((i for i in ranks if i < index), default=-1)
        right = min((i for i in ranks if i > index), default=-1)
        if (ranks.get(left), ranks.get(right)) != ("engine", "enumproperty"):
            continue
        if any(left < other["index"] < right and other["index"] != index and
               other["scope"] == "inherited" for other in export.fields["members"]):
            continue
        options = {name: len(training) for name, training in names.items()
                   if positioned(ranks, index, name.casefold())}
        if len(options) != 1 or options.get(ENTERED, 0) < 2:
            continue
        rows[index] = dict(name=ENTERED, forms=options, between=[left, right], execution_verified=False)
    return rows


def compare_field(export, tag, item, uses, props, profiles):
    """Only bind a known inherited integer role, without deciding a tie from frequency."""
    if item["status"] != "ambiguous" or not set(item["candidates"]) <= set(COMPARE):
        return None
    choices = {}
    for site in uses[tag]:
        fn = export.routines[site.owner]
        call, _, _ = _unwrap(fn.steps[site.pc])
        hits = [i for i, pin in enumerate(call[3]) if pin[0] == "member" and pin[1] in props]
        if len(hits) != 1 or not site.branch or len(site.pins) != 3:
            return None
        index = hits[0]
        label = props[call[3][index][1]]["name"]
        if label != ENTERED or call[3][index] != ("member", call[3][index][1]):
            return None
        for name in item["candidates"]:
            profile = profiles.get((symbols.MATH, name, 3))
            if profile:
                n = len(profile.inherited.get((index, label), ()))
                choices[name] = min(choices.get(name, n), n)
    supported = [name for name, count in choices.items() if count]
    if len(supported) != 1:
        return None
    name = supported[0]
    return dict(name=name, observations=choices, sufficient=choices[name] >= 2, execution_verified=False)
