"""Identity evidence for normal/veteran forms, separate from execution evidence.

The public snapshot omitted the VeteranOf tags. A reproducible digest binds
the two endpoints, including both catalog IDs, to the complete public tag
relation. No rules text, asset bodies or caller programs are retained here.
"""
from collections import Counter
import hashlib
import json

from . import alignment, analysis, extra_signatures, helper_evidence as he, inventory
from . import more_helpers, pool, rarity, static_evidence as static
from .bytecode import decode, require
from .storage import digest


BUILD = "27198077"
RELATION = "718b72d31b594794638cc56d58a4821dfb8bcd5e639c497d90526ef8ccad4b51"
MAKE = "MakeVeteran"
QUERY = "getHasVeteranUpgrade"
SELF = "OnBecomingVeteran"
OTHER = "OnOtherCardBecomingVeteran"
MOVE = "OnMoveToFrontline"


def _official_relation(nodes):
    by_id = {row["id"]: row for row in nodes}
    require(all(len({r[key] for r in nodes}) == len(nodes) for key in ("id", "import_id", "real_name")),
            "官网老练身份重复")
    pairs, forward = [], []
    for row in nodes:
        for attribute in row.get("attributes") or []:
            if attribute.startswith("BecomesVeteran:"):
                forward.append((row["id"], attribute.removeprefix("BecomesVeteran:")))
            if attribute.startswith("VeteranOf:"):
                key = attribute.removeprefix("VeteranOf:")
                require(key in by_id, "官网老练记录没有基础牌")
                base = by_id[key]
                pairs.append((base["real_name"], key, base["import_id"],
                              row["real_name"], row["id"], row["import_id"]))
    require(len({p[0] for p in pairs}) == len({p[3] for p in pairs}) == len(pairs),
            "官网老练配对有歧义")
    require(sorted(forward) == sorted((p[1], p[4]) for p in pairs), "官网正反方向的老练对应不一致")
    return sorted(pairs)


def attest(path):
    """Optional one-time check against the original public response, never fetched."""
    path = pool._local(path)
    evidence = rarity.attest(path)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == evidence["source_sha256"], "官网来源在核对时发生变化")
    pairs = _official_relation([item["json"] for item in json.loads(raw).values()])
    require(len(pairs) == 44 and digest(pairs) == RELATION, "老练标签与核对时不同")
    return dict(steam_build=BUILD, source_sha256=evidence["source_sha256"], catalog_sha256=rarity.SNAPSHOT,
                count=len(pairs), fingerprint=RELATION)


def _references(body, profile):
    """Read exactly slot 51 after a complete validated property traversal."""
    slots = profile["numeric_slots"]
    if 51 not in slots:
        return []
    name, title = inventory._identity(body)
    require(name == profile["id"] and slots.count(51) == 1, "关联字段身份或位置异常")
    _, start = inventory._string(body, title)
    cursor = static._Fields(body, start)
    cursor.properties(slots[:slots.index(51)])
    related = [token.strip() for token in cursor.string().split(";") if token.strip()]
    cursor.properties(slots[slots.index(51) + 1:])
    require(cursor.at + 4 == profile["static_end"], "关联字段后续布局变化")
    require(related and profile.get("related_ids", sorted(set(related))) == sorted(set(related)),
            "关联字段与静态核对结果不同")
    return related


def _relations(faces, candidates, links):
    """Require a bijection. An additional non-veteran link is not a second option."""
    targets = {name for name in faces if name.endswith("_vet")}
    pairs, errors = {}, {}
    for base in sorted(candidates - targets):
        refs = [v for v in links.get(base, ()) if v.endswith("_vet")]
        if base not in faces:
            errors[base] = "missing_base"
            continue
        if not refs and base + "_vet" not in targets:
            continue
        if refs != [base + "_vet"] or refs[0] not in targets:
            errors[base] = "missing_or_ambiguous_link"
            continue
        vet = refs[0]
        front, back = faces[base], faces[vet]
        if not (front["kind"] in pool.UNIT and back["edition"] == "Special"
                and front["edition"] not in ("Special", "OnlySpawnable")
                and front["official_id"] + "_vet" == back["official_id"]
                and all(front[k] == back[k] for k in ("kind", "faction", "cost"))):
            errors[base] = "identity_conflict"
            continue
        pairs[base] = vet
    for missing in targets.difference(pairs.values()):
        errors.setdefault(missing, "unpaired_variant")
    evidence = sorted(tuple(faces[n][k] for n in (base, vet) for k in pool.IDENTITY[:3])
                      for base, vet in pairs.items())
    fingerprint = digest(evidence)
    match = len(pairs) == 44 and fingerprint == RELATION and not errors
    return pairs, dict(matched=match, count=len(pairs), fingerprint=fingerprint, conflicts=errors,
                       official_sha256=rarity.PUBLIC_SOURCE, expected=RELATION)


def _shared(manifest):
    """Resolve reviewed local call edges and literal writes; leave unnamed targets open."""
    body, source = he.reviewed_export(manifest)
    code = decode(body)
    facts = extra_signatures._helpers(code)[MAKE]
    fn = code[facts["routine"]]
    fields = he._changes(code) | more_helpers._helpers(code)
    labels = {fields[key]["routine"]: key for key in
              ("JSON_SetBool", "ChangeAttack", "ChangeDefense", "ChangeHeavyArmor")}
    links = [(pc, t) for i, pc, _, _, t in he.call_sites(code, he.class_names(code))
             if i == fn.index and t is not None]
    steps = []
    for pc, target in sorted(links):
        name = labels.get(target)
        if name is not None:
            expr = he._instruction(fn, pc, "call")
            args = expr[3]
            require(args[0] == ("var", fn.inputs[0]), "升级子调用的目标不同")
            if name == "JSON_SetBool":
                require(he._literal(args[1], "veteran") and he._literal(args[2], True),
                        "升级标识写入变化")
            else:
                require(he._literal(args[3], 5) and he._literal(args[4], False), "属性写入模式变化")
        steps.append(dict(pc=pc, routine=target, label=name))
    require([s["label"] for s in steps if s["label"]] ==
            ["JSON_SetBool", "ChangeAttack", "ChangeDefense", "ChangeHeavyArmor"], "升级调用顺序变化")
    return dict(source=source, routine=fn.index, signature=facts["signature"], children=steps,
                unresolved=sum(x["label"] is None for x in steps), output_known=False,
                labels_inferred=True, live_verified=False)


def _events(row):
    return {**row.get("local_events", {}), **row.get("entries", {})}


def _coverage(rows):
    return {name: sorted(key for key, r in rows.items() if r.get("compiled")
                         and name in (_events(r) if name in (SELF, OTHER) else r.get("dependencies", ())))
            for name in (MAKE, QUERY, SELF, OTHER)}


def _inspect(cards, catalog, manifest, home):
    build, faces, rows, _ = pool._members(cards, catalog, None)
    require(build == BUILD and catalog["sha256"] == rarity.SNAPSHOT, "这个构建缺少独立老练标签证据")
    manifest, home = pool._local(manifest), pool._local(home)
    ref = static.load_reference(home)
    require(ref["pinned"], "老练静态参照版本变化")
    source = _shared(manifest)
    coverage = _coverage(rows)
    variants = {k for k, c in faces.items() if c["edition"] == "Special" or k.endswith("_vet")}
    possible = variants | {k.removesuffix("_vet") for k in variants}
    possible.update(k for k, r in rows.items() if "related_cards" in r["static"].get("unknowns", ()))
    subjects = set().union(*coverage.values(), variants, {k.removesuffix("_vet") for k in variants})
    controls = sorted(k for k, r in rows.items() if r["category"] == "active" and r["kind"] == "infantry"
                      and r.get("compiled") and set(_events(r)) == {MOVE} and k not in possible
                      and r["static"].get("reference_match") and not r["static"].get("keywords")
                      and not r["static"].get("trigger_count") and not r["static"].get("innate_abilities"))
    require(controls, "缺少无升级阴性对照")
    subjects.add(controls[0])
    links, profiles = {}, {}
    for name in sorted((subjects | possible) & rows.keys()):
        item = dict(rows[name], steam_build=build)
        body = analysis.read_record(item, manifest)
        p = static.compare_record(item, body, ref)
        require(p["sha256"] == item["sha256"] and all(k in p and digest(p[k]) == digest(v)
                for k, v in item["static"].items()), "老练静态声明与本机来源不符")
        if name in possible:
            links[name] = _references(body, p)
        if name in subjects:
            face = faces[name]
            require(all(type(p["stats"][k]) is type(face[k]) and p["stats"][k] == face[k]
                        for k in pool.FACE if k in face)
                    and p["stats"]["card_set"] == pool.EDITION_NAMES.get(face["edition"], face["edition"])
                    and item["parent_verified"] is True
                    and item["native_parent_class"] == "/Script/kards.BaseCardObject", "升级定义与官网或基类冲突")
            profiles[name] = p
    pairs, proof = _relations(faces, possible, links)
    results = {}
    for base, vet in pairs.items():
        row = rows[base]
        p, v = profiles[base], profiles[vet]
        agreement = all(t["reference_pinned"] and t["base_match"] and t["keyword_match"]
                        and t["id"] in ref["live"] for t in (p, v))
        unknown = {n: profiles[n]["differing_fields"] for n in (base, vet) if profiles[n]["differing_fields"]}
        results[base] = dict(id=base, variant=vet, category=row["category"], related_count=len(links[base]),
                             records_sha256=[p["sha256"], v["sha256"]], legacy_fields_match=agreement,
                             legacy_differences=unknown, identity=agreement and proof["matched"],
                             variant_trigger_count=v["trigger_count"], variant_script=v["has_local_functions"],
                             self_event=SELF in _events(row), move_event=MOVE in _events(row),
                             compiled=row.get("compiled") is True, makes=base in coverage[MAKE],
                             eligible=False, effect_verified=False)
    require(inventory._build(manifest) == build and static.load_reference(home)["hashes"] == ref["hashes"],
            "升级核对期间输入变化")
    return (dict(build=build, catalog_sha256=catalog["sha256"], source=source, relation=proof, results=results,
                 control=controls[0], coverage=coverage, legacy=ref["hashes"], input_sha256=digest(profiles),
                 eligible=False, effect_verified=False), profiles, rows)


def audit(cards, catalog, *, manifest=inventory.STEAM, home=alignment.HOME):
    """Use full inspect_card rows and the matching report's catalog metadata."""
    return _inspect(cards, catalog, manifest, home)[0]


def summary(audit):
    entries = list(audit["results"].values())
    return dict(build=audit["build"], pairs=len(entries), identity=sum(t["identity"] for t in entries),
                categories=dict(Counter(t["category"] for t in entries)),
                make_base=sum(t["makes"] for t in entries), self_event=sum(t["self_event"] for t in entries),
                move_event=sum(t["move_event"] for t in entries),
                variant_triggers=sum(bool(t["variant_trigger_count"]) for t in entries),
                variant_scripts=sum(t["variant_script"] for t in entries),
                legacy_differences=sum(bool(t["legacy_differences"]) for t in entries),
                coverage={k: len(v) for k, v in audit["coverage"].items()},
                relation=audit["relation"], eligible=False, effect_verified=False)
