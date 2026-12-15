"""Card-name candidates from local object metadata, never text descriptions.

The inferred names remain fallible even with an exact permutation match.
Only callers with separate operation and argument evidence may consume them.
"""
from collections import Counter
from dataclasses import dataclass
import re
import struct

from .. import bytecode, inventory, static_evidence, symbol_evidence
from ..bytecode import require


def split_name(value):
    """A numbered Unreal name stores the external decimal suffix plus one."""
    require(re.fullmatch(r"card_[a-z0-9_]+", value), "name_spelling")
    numbered = re.fullmatch(r"(.+)_(0|[1-9][0-9]{0,8})", value)
    return (numbered[1], int(numbered[2]) + 1) if numbered else (value, 0)


@dataclass(frozen=True)
class Names:
    related: tuple
    mapping: dict
    anchors: dict
    own_index: int
    upper_bound: int


def propose(key, own, references, anchors, occurrences):
    """Derive slots by name order independent of relation-list order and use order."""
    require(references and len(references) == len(set(references)) and key not in references, "relation_identity")
    base, suffix = split_name(key)
    require(own[1] == suffix, "own_suffix")
    require(tuple(anchors.values()).count("cardfunction") == 1, "cardfunction_anchor")
    high = next(i for i, name in anchors.items() if name == "cardfunction")
    names = sorted({base} | {split_name(value)[0] for value in references})
    positions = {name: high - len(names) + n for n, name in enumerate(names)}
    require(min(positions.values()) >= 0 and positions[base] == own[0], "own_name_rank")
    indexed = {v: k for k, v in positions.items()}
    require(not indexed.keys() & anchors.keys() and symbol_evidence._ordered({**anchors, **indexed}), "name_order")
    mapping = {("name", positions[root], n): value
               for value in references for root, n in [split_name(value)]}
    require(len(mapping) == len(references) and set(mapping) == occurrences, "unmatched_literal")
    return Names(tuple(references), mapping, indexed, own[0], high)


def extract(export, manifest):
    item = export.item
    require(item.get("record_source") != "registry" and item.get("parent_verified"), "identity_or_parent")
    raw = inventory.read_record(item, manifest)
    profile = static_evidence.parse_record(item, raw)
    refs = profile.get("related_ids")
    require(refs and 51 in profile["numeric_slots"], "no_machine_relation")
    # Use the already validated card-property layout. Seek to the serialized
    # FName immediately before the first FText, then re-read slot 51 alone.
    position = inventory.KEY.search(raw).start() - 17
    require(position >= static_evidence._header(raw)[1], "invalid_name_field")
    own = struct.unpack_from("<ii", raw, position)
    _, title_at = inventory._identity(raw)
    reader = static_evidence._Fields(raw, inventory._string(raw, title_at)[1])
    reader.properties([x for x in profile["numeric_slots"] if x < 51])
    ordered = tuple(reader.string().split(";"))
    require(sorted(ordered) == refs, "ambiguous_relation_list")
    occurrences = {node for fn in export.routines.values() for row in fn.steps.values()
                   for node in bytecode.walk(row) if node[0] == "name"}
    return propose(item["id"], own, ordered, dict(export.fields["anchors"]), occurrences)


def catalog(exports, index, manifest):
    candidates, rejected = {}, Counter()
    for key, export in exports.items():
        if not any(v[0] == "name" for fn in export.routines.values() for row in fn.steps.values()
                   for v in bytecode.walk(row)):
            continue
        try:
            result = extract(export, manifest)
            require(all(name in index for name in result.related), "unverified_destination")
            candidates[key] = result
        except (ValueError, KeyError, IndexError, struct.error) as exc:
            rejected[str(exc)] += 1
    return candidates, dict(rejected)


def compare(candidates, training):
    """Document counterexamples to name-rank matching before any semantic filter."""
    errors = []
    compared = Counter()
    for key, proposal in candidates.items():
        if key not in training:
            continue
        known = training[key].names.literals
        for symbol, literal in proposal.mapping.items():
            if symbol not in known:
                compared["unknown"] += 1
            elif known[symbol] == literal:
                compared["matched"] += 1
            else:
                compared["different"] += 1
                errors.append(dict(id=key, index=symbol[1], suffix=symbol[2],
                                   candidate=literal, aligned=known[symbol]))
    return dict(compared, differences=errors, rank_alone_accepted=False)
