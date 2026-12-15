"""Join tag observations only within one card and one local name domain."""
from collections import Counter
import json
from pathlib import Path

from .. import catalog, pool, rarity, static_evidence as static, symbol_evidence as symbols
from ..bytecode import require
from ..choice_sources import tags
from ..storage import digest
from ._hypotheses import matching


BOND = "ability.bond"
PUBLIC_BOND = "4bc01aeed01561e3485a81bff2b0aeb02d7094a60b556a8edc9a1a66c8a8827b"


def _fingerprint(faces, keys):
    return digest(sorted((key, faces[key]["official_id"], faces[key]["import_id"]) for key in keys))


def attest(path):
    """Optionally reproduce the digest from the original local public snapshot."""
    source = rarity.attest(path)
    nodes = json.loads(Path(path).read_bytes())
    faces = {c["id"]: c for c in catalog.load_snapshot(static.BUILD)["cards"]}
    rows = [n["json"] for n in nodes.values()]
    keys = {r["real_name"] for r in rows if "bond" in (r.get("attributes") or [])}
    require(len(rows) == len(faces) and {r["real_name"] for r in rows} == faces.keys()
            and _fingerprint(faces, keys) == PUBLIC_BOND, "different_public_attribute")
    return dict(public_sha256=source["source_sha256"], attribute="bond", cards=len(keys),
                fingerprint=PUBLIC_BOND, label_verified=False)


def _ordered(indices, labels, anchors):
    """Only pair a complete, lexically distinct set. Never zip the raw arrays."""
    if not indices or len(indices) != len(labels) or len({x.lower() for x in labels}) != len(indices):
        return {}
    if len(indices) != len(set(indices)) or set(indices).intersection(anchors):
        return {}
    result = dict(zip(sorted(indices), sorted(labels, key=str.lower)))
    if not symbols._ordered({**anchors, **{i: s.lower() for i, s in result.items()}}):
        return {}
    return {str(i): v for i, v in result.items()}


def audit(groups, faces, branch, home):
    legacy = tags.table(home)
    tagged = {k for k, g in groups.items() if g["tags"]}
    require(set(faces).intersection(legacy) <= tagged, "missing_tagged_record")
    units = {k for k in tagged if faces[k]["kind"] in pool.UNIT and BOND in legacy.get(k, ())}
    bond = _fingerprint(faces, units)
    require(bond == PUBLIC_BOND and branch["bond_literals"], "unmatched_bond_comparison")
    labels = {tag for names in legacy.values() for tag in names}
    methods = Counter(a["method"] for g in groups.values() for a in g["attributes"])
    scores, lengths = Counter(), Counter()
    for key, row in groups.items():
        indices = row["tags"]
        names = legacy.get(key, [])
        a = row["blueprint_index"]
        b = row["asset_index"]
        anchors = {a: "blueprinttype", b: key.lower()}
        pairs = _ordered(indices, names, anchors)
        if indices:
            scores["named_set" if pairs else "unknown_set"] += 1
            if pairs:
                scores["legacy_array_order_disagrees"] += int([pairs[str(i)] for i in indices] != names)
            row.update(reference_tags=names, ordered_hypothesis=pairs)
            if key in units:
                row["bond"] = dict(public_attribute=True, matches_shared_literal=True,
                                   compatible_indices=[v for v in indices if v < a], label_verified=False)
                scores["bond_single_slot"] += len(indices) == 1
                scores["bond_unique_before_anchor"] += sum(v < a for v in indices) == 1
            elif BOND in names:
                scores["bond_without_attribute"] += 1
        for site in row["attributes"]:
            if site.get("same_local_token") is True:
                scores["matched_calls"] += 1
                site["agrees_with_ordered_hypothesis"] = pairs.get(str(site["index"])) == site["reference_label"]
                scores["matching_aliases"] += site["agrees_with_ordered_hypothesis"]
        for q in row["tag_queries"]:
            compatible = matching(anchors, q["index"], labels)
            q["reference_candidates"] = compatible
            lengths[len(compatible)] += 1
            scores["aligned_queries" if row["compiled"] else "tentative_queries"] += 1
    return dict(tags=dict(records=len(tagged), names=sum(len(g["tags"]) for g in groups.values()),
                          reference_sha256=tags.TABLE, public_sha256=rarity.PUBLIC_SOURCE,
                          bond_set_sha256=bond, public_bond_units=len(units),
                          shared_tag_literal_sites=len(branch["bond_literals"]),
                          candidate_counts={str(k): v for k, v in sorted(lengths.items())},
                          label_verified=False, **scores),
                scopes=dict(methods=dict(methods), attribute_calls=sum(methods.values()),
                            dynamic_custom=sum(a.get("dynamic", False) for g in groups.values() for a in g["attributes"]),
                            same_token_cards=sum(bool(g["local_matches"]) for g in groups.values()),
                            same_token_references=sum(len(g["local_matches"]) for g in groups.values()),
                            matching_custom_tokens=sum(bool(m["custom"]) for g in groups.values() for m in g["local_matches"]),
                            exclusions=sum(sum(g["excluded"].values()) for g in groups.values()),
                            label_verified=False))
