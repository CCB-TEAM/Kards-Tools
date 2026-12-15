"""Current static units missing the ordinary deployment cohort.

No suffix is an inheritance rule. The local Blueprint and generated-class
parent tags must agree. A passive with no verified representation remains
blocked, and even a clean profile says nothing about veteran transitions.
"""
from collections import Counter

from . import analysis, asset_registry, inventory, pool, static_evidence as static
from .alignment import HOME
from .bytecode import require
from .keyword_trials.assertions import VARIANTS
from .storage import digest


NATIVE = "/Script/kards.BaseCardObject"
ADDITIONAL = {11, 18, 20, 21, 22, 23, 28, 33, 55, 57, 85}
OPAQUE = {25, 26, 27, 32}
SUPPORTED = {"lethal", "excess"}
SCOPES = ("corroborated", "opaque_context", "face_only", "blocked")


def _classify(row, face, parent, profile):
    p = profile
    stats = p["stats"]
    slots = set(p["numeric_slots"])
    name = row["id"]
    direct = (parent["id"] == name == p["id"] == face["id"]
              and parent["parent_verified"] is True and parent["native_direct_parent"] is True
              and parent["parent_class"] == parent["native_parent_class"] == NATIVE
              and asset_registry._manifest_asset(parent["asset"]) == row["asset"])
    face_match = (parent["faction"] == stats["faction"]
                  and parent["card_set"] == stats["card_set"] == pool.EDITION_NAMES.get(face["edition"], face["edition"])
                  and stats["kind"] in pool.UNIT
                  and all(type(face.get(k)) is type(stats[k]) and face[k] == stats[k] for k in pool.FACE))
    old = p["status"] == "matched" and p["reference_match"] is True and p["base_match"] is True \
        and p["keyword_match"] is True and not p["differing_fields"]
    fresh = (p["status"] == "no_reference" and row["category"] == "spawnable"
             and stats["card_set"] == "OnlySpawnable" and p["unknowns"] == ["no_reference"]
             and not name.endswith("_vet") and not p["innate_abilities"] and not p["effect_type"])
    reasons = []
    if not direct or not face_match or row.get("sha256") != p["sha256"] or p["steam_build"] != static.BUILD:
        reasons.append("identity_or_face_conflict")
    if row.get("is_data_only") is not True or parent["is_data_only"] is not True or p["has_local_functions"]:
        reasons.append("not_data_only")
    if not p["reference_pinned"] or not (old or fresh):
        reasons.append("uncorroborated_fields")
    if (p["trigger_count"] or p["suppression_trigger_count"] or p["trigger_indices"]
            or p["suppression_trigger_indices"] or slots & {31, 37}):
        reasons.append("registered_trigger")
    if (p["has_deployment"] or p["has_destruction"] or slots & {38, 39}
            or {"Deployment", "Destruction"} & set(p["keywords"])):
        reasons.append("event_keyword")
    if p["custom_name_indices"] or 119 in slots or 120 in slots:
        reasons.append("opaque_custom_name")
    if p["select_target"] or p["wait_for_hand_target"] or p["choice_targets"] or 30 in slots:
        reasons.append("choice_or_target")
    if set(p["keywords"]) - VARIANTS.keys():
        reasons.append("unmodelled_keyword")
    if not 0 <= stats["cost"] <= 12 or stats["attack"] <= 0 or stats["defense"] <= 0:
        reasons.append("unmodelled_face")
    abilities = p["innate_abilities"]
    if abilities and (len(abilities) != 1 or set(abilities) - SUPPORTED
                      or any(digest(value) != digest([0]) for value in abilities.values())):
        reasons.append("unmodelled_passive")
    # Preserve the exact numeric effect code. No active effect is inferred.
    if p["effect_type"] not in (0, 9, 13) or bool(p["effect_type"]) != (29 in slots):
        reasons.append("unknown_effect_code")
    if (sum(map(bool, (abilities, p["target_tax"], p["cipher"]))) > 1 or bool(abilities) != (53 in slots)
            or bool(p["target_tax"]) != (11 in slots)
            or bool(p["cipher"]) != (55 in slots) or slots & (ADDITIONAL - {11, 55})):
        reasons.append("unknown_parameters")
    if 0 in slots or 51 in slots:
        reasons.append("additional_names")
    recognised = {"variant_parent", "effect_type", "special_ability", "additional_parameters", "no_reference"}
    reasons.extend(sorted(set(p["unknowns"]) - recognised))
    mechanisms = sorted(abilities)
    if p["target_tax"]:
        mechanisms.append("target_tax")
    if p["cipher"]:
        mechanisms.append("cipher")
    opaque = sorted(slots & OPAQUE)
    scope = ("blocked" if reasons else "face_only" if fresh else
             "opaque_context" if opaque else "corroborated")
    return dict(id=name, category=row["category"], direct_native=direct, face_match=face_match,
                matches_legacy=old, variant=name.endswith("_vet"), scope=scope,
                unknown_slots=opaque, blocked_by=sorted(set(reasons)), mechanisms=mechanisms,
                profile=p, profile_sha256=digest(p), eligible=False, effect_verified=False)


def summary(audit):
    entries = list(audit["results"].values())
    groups = Counter(r["scope"] for r in entries)
    return dict(build=audit["build"], no_local=audit["no_local"], ordinary=audit["ordinary"],
                remaining=len(entries), direct_native=sum(r["direct_native"] for r in entries),
                face_matches=sum(r["face_match"] for r in entries),
                legacy_matches=sum(r["matches_legacy"] for r in entries),
                legacy_missing=sum(r["profile"]["status"] == "no_reference" for r in entries),
                legacy_fields_differ=dict(Counter(k for r in entries for k in r["profile"]["differing_fields"])),
                categories=dict(Counter(r["category"] for r in entries)),
                groups={k: groups[k] for k in SCOPES}, variants=sum(r["variant"] for r in entries),
                declared=dict(Counter(k for r in entries for k in r["profile"]["unknowns"])),
                mechanisms=dict(Counter(k for r in entries if r["scope"] != "blocked" for k in r["mechanisms"])),
                registry_sha256=audit["registry_sha256"], eligible=False, effect_verified=False)


def audit(cards, catalog, *, manifest=inventory.STEAM, home=HOME):
    """Reopen the matching installation's class registry and each candidate export.

    cards is the report's full inspect_card inventory. Records with no bytecode
    are deliberately counted even when IsDataOnly is false.
    """
    build, official, rows, _ = pool._members(cards, catalog, None)
    require(build == static.BUILD, "无指令单位字段尚未针对这个版本核对")
    home = pool._local(home)
    manifest = pool._local(manifest)
    ref = static.load_reference(home)
    require(ref["pinned"], "基础单位参照来源已变化")
    pak, paths, source = asset_registry._source(manifest)
    require(source["steam_build"] == build, "客户端与卡池版本不同")
    with pak.open("rb", buffering=0) as stream:
        data, _, location = asset_registry._locate(stream)
    classes, _, _ = asset_registry._parse_registry(data, paths)
    ordinary = total = 0
    results = {}
    for name, row in sorted(rows.items()):
        if official[name]["kind"] not in pool.UNIT or row["static"].get("has_local_functions") is not False:
            continue
        item = dict(row, steam_build=build)
        body = analysis.read_record(item, manifest)
        fresh = static.compare_record(item, body, ref)
        require(fresh["has_local_functions"] is False and fresh["sha256"] == row["sha256"]
                and all(k in fresh and digest(fresh[k]) == digest(v) for k, v in row["static"].items()),
                "静态证据与当前记录不符")
        total += 1
        if fresh["eligible_for_probe"]:
            ordinary += 1
            continue
        results[name] = _classify(row, official[name], classes[name], fresh)
    require(asset_registry._source(manifest) == (pak, paths, source)
            and static.load_reference(home)["hashes"] == ref["hashes"], "基础单位核对期间输入变化")
    return dict(build=build, no_local=total, ordinary=ordinary, results=results,
                registry_sha256=location["sha256"], catalog_sha256=catalog["sha256"],
                legacy=ref["hashes"], input_sha256=digest(results), eligible=False, effect_verified=False)
