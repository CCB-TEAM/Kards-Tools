"""Identify plain units suitable for a creation-only trial, never for global effects."""
from collections import Counter
import re

from .. import analysis, asset_registry, innate_profiles, inventory, pool, rarity, static_evidence
from ..alignment import HOME
from ..bytecode import require
from ..storage import digest, fingerprint

TAGS = "b2035b20d5a28abee3a2ac48fbdd640ec061599cc967e16c525d2662f3f35808"
SUPPORTED = ("ordinary", "passive", "restricted")
FIELDS = ("id", "stats", "keywords", "heavy_armor", "effect_type", "cipher", "target_tax", "innate_abilities")
LEGACY_FIELDS = (
    "name", "type", "kredits", "operationcost", "attack", "defense", "range", "faction",
    "rarity", "cardSet", "heavyArmor", "hasGuard", "effectType", "customName1", "customName2",
    "targetTax", "cipher", "selectTargetOnPlayedFromHand", "waitForHandTarget", "chooseOneOptionCount",
    "chooseOneSelectTargets", "innateAbilities", "usedTriggers", "suppressionExceptionTriggers",
)


def _tags(home):
    path = (home / "KLink.Bot/Effects/GameplayTagTable.cs").resolve()
    require(path.is_relative_to(home), "标签表路径超出独立内核目录")
    data = path.read_bytes()
    require(fingerprint(data) == TAGS, "离线标签表版本变化")
    text = data.decode("utf-8-sig")
    pairs = re.findall(r'\["(card_\w+)"\]\s*=\s*\[([^\]]*)\]', text)
    tags = {key: sorted(re.findall(r'"([^"]+)"', group)) for key, group in pairs}
    require(len(tags) == len(pairs) == text.count('["card_'), "离线标签表布局变化")
    return tags


def _classify(item, face, registered, p, ref, tags):
    row = innate_profiles._classify(item, face, registered, p)
    name = p["id"]
    reasons = set(row["blocked_by"]) - {"opaque_custom_name", "custom_name", "additional_names", "extra_names"}
    slots = set(p["numeric_slots"])
    old = ref["live"].get(name)
    if name.endswith(("_vet", "_alt", "_bal", "_gold")) or face["edition"] == "Special":
        reasons.add("variant")
    if (not old or not row["matches_legacy"] or not ref["pinned"] or old.get("name") != name
            or not all(p["compared_fields"].values())):
        reasons.add("legacy_fields")
    if (item.get("segments") != 0 or item.get("compiled") is not False or item.get("has_hand_entry")
            or item.get("local_events") or item.get("entries") or p["related_ids"] or 51 in slots):
        reasons.add("program_or_relationship")
    if old and (old.get("usedTriggers") != [] or old.get("suppressionExceptionTriggers") != []
                or old.get("chooseOneOptionCount", 0) or old.get("chooseOneSelectTargets", [])
                or old.get("selectTargetOnPlayedFromHand", False) or old.get("waitForHandTarget", False)):
        reasons.add("legacy_callbacks")
    if (p["custom_name_indices"].keys() != {str(k) for k in slots & {119, 120}}
            or old and any(bool(old.get("customName" + str(k - 118))) != (k in slots) for k in (119, 120))):
        reasons.add("name_presence")
    if bool(tags.get(name)) != (0 in slots):
        reasons.add("tag_presence")
    if old:
        matches, _, _ = static_evidence._legacy_fields(p, old, *ref["innate"].get(name, ([], 0)))
        if not all(matches.values()) or matches != p["compared_fields"]:
            reasons.add("legacy_mismatch")
    opaque = sorted(({"custom"} if slots & {119, 120} else set()) | ({"tag"} if 0 in slots else set()))
    scope = "blocked" if reasons else "restricted" if opaque else (
        "ordinary" if p["eligible_for_probe"] else "passive")
    return dict(id=name, sha256=p["sha256"], category=item["category"], scope=scope,
                blocked_by=sorted(reasons), opaque=opaque, contextual_slots=row["unknown_slots"],
                direct=row["direct_native"], matches_legacy=row["matches_legacy"],
                static_fields={k: p[k] for k in FIELDS}, declared_fields=len(p["compared_fields"]),
                old_sha256=digest({k: old[k] for k in LEGACY_FIELDS if k in old}) if old else None,
                data_only=registered["is_data_only"], eligible=False, effect_verified=False)


def _inspect(cards, catalog, manifest, home):
    build, official, rows, _ = pool._members(cards, catalog, None)
    require(build == static_evidence.BUILD and catalog["sha256"] == rarity.SNAPSHOT, "静态子项未核对该构建")
    manifest, home = pool._local(manifest), pool._local(home)
    reference = static_evidence.load_reference(home)
    require(reference["pinned"], "静态子项依赖的旧表已变化")
    tags = _tags(home)
    pak, paths, metadata = asset_registry._source(manifest)
    require(metadata["steam_build"] == build, "客户端构建与清单不一致")
    with pak.open("rb", buffering=0) as stream:
        data, _, source = asset_registry._locate(stream)
    registry, _, _ = asset_registry._parse_registry(data, paths)
    candidates = {}
    for name, row in sorted(rows.items()):
        if row["kind"] not in pool.UNIT or row["static"].get("has_local_functions") is not False:
            continue
        item = dict(row, steam_build=build)
        current = static_evidence.compare_record(item, analysis.read_record(item, manifest), reference)
        require(all(k in current and digest(current[k]) == digest(v) for k, v in row["static"].items()),
                "静态子项声明已变化")
        candidates[name] = _classify(item, official[name], registry[name], current, reference, tags)
    require((pak, paths, metadata) == asset_registry._source(manifest)
            and reference["hashes"] == static_evidence.load_reference(home)["hashes"] and _tags(home) == tags,
            "检查期间静态子项来源变化")
    result = dict(build=build, catalog_sha256=catalog["sha256"], registry_sha256=source["sha256"],
                  legacy=reference["hashes"], tags_sha256=TAGS, candidates=candidates,
                  input_sha256=digest(candidates), eligible=False, effect_verified=False)
    return result, reference


def audit(cards, catalog, *, manifest=inventory.STEAM, home=HOME):
    """Read original exports, both registered parents, official faces and pinned static tables."""
    return _inspect(cards, catalog, manifest, home)[0]


def summary(report):
    entries = report["candidates"].values()
    return dict(build=report["build"], count=len(entries), scopes=dict(Counter(t["scope"] for t in entries)),
                unresolved=dict(Counter(k for t in entries for k in t["blocked_by"])),
                opaque=dict(Counter(k for t in entries for k in t["opaque"] if t["scope"] != "blocked")),
                eligible=False, effect_verified=False)
