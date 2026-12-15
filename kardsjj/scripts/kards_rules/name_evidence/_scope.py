"""Recover only record-local names and class-relative ownership."""
from collections import Counter
import re
import struct

from .. import asset_registry, bytecode, inventory, static_evidence as static
from .. import symbol_evidence as symbols
from ..bytecode import require
from ..choice_sources import tags
from ..inherited_actions import lineage
from ..storage import digest
from . import _sites


def _layout(raw, item, profile, routines):
    meta = lineage.envelope(raw, dict(item, segments=len(routines)))
    require(item.get("segments", len(routines)) == len(routines)
            and item["is_data_only"] is (not (routines or meta["members"])), "inconsistent_class_members")
    marker = raw.index(inventory.MARKER)
    typ, = struct.unpack_from("<I", raw, marker-12)
    end = inventory.KEY.search(raw).start() - 17
    asset, suffix = struct.unpack_from("<II", raw, end)
    key = item["id"]
    digits = re.search(r"_(0|[1-9][0-9]*)$", key)
    require(0 <= typ < asset < 100000 and suffix == (int(digits[1])+1 if digits else 0),
            "ambiguous_asset_or_blueprint_anchor")
    words = {typ: "blueprinttype", asset: key[:digits.start()].lower() if digits else key.lower()}
    require(symbols._ordered(words), "unordered_class_names")
    slots = profile["numeric_slots"]
    _, start = static._header(raw)
    require(start <= end and 1 in slots and 2 in slots, "inconsistent_local_name_boundary")
    indices = tags._slots(raw[start:end], [v for v in slots if v < 0]) if 0 in slots else []
    return words, indices


def joins(indices, names, routines):
    """Only a zero-suffix FName belongs to this domain. Function exports do not."""
    matches, collisions = [], Counter()
    tokens = set(indices) | set(names.values())
    if not tokens:
        return [], {}
    for i, fn in routines.items():
        for pc, step in fn.steps.items():
            for e in bytecode.walk(step):
                if e[0] == "name" and e[1] in tokens and e[2] == 0:
                    matches.append(dict(routine=i, pc=pc, index=e[1], tag=e[1] in indices,
                                        custom=sorted(k for k, v in names.items() if v == e[1])))
                elif e[:2] == ("call", 0x46) and e[2] in tokens:
                    collisions["export_call"] += 1
                elif e[0] == "name" and e[1] in tokens and e[2] != 0:
                    collisions["different_suffix"] += 1
    return matches, dict(collisions)


def _record(body, item, index, helpers, full):
    profile = static.parse_record(item, body)
    for key in ("id", "sha256", "steam_build", "static_end", "has_local_functions",
                "custom_name_indices", "innate_abilities", "stats"):
        require(digest(profile[key]) == digest(item["static"][key]), "stale_name_profile")
    routines = bytecode.decode(body)
    anchors, indices = _layout(body, item, profile, routines)
    sites, tentative, attributes, queries = _sites.inspect(body, item, profile, anchors, indices,
                                                          routines, index, helpers, full)
    names = profile["custom_name_indices"]
    require(not set(anchors).intersection(names.values()), "custom_name_hides_anchor")
    same, ignored = joins(indices, names, routines) if full else ([], {})
    group = dict(sha256=item["sha256"], program_sha256=item.get("program_sha256"),
                 has_local_functions=bool(routines), compiled=bool(item.get("compiled")),
                 category=item["category"], kind=item["kind"], custom=names, tags=indices,
                 innate=profile["innate_abilities"], blueprint_index=min(anchors), asset_index=max(anchors),
                 local_matches=same, excluded=ignored, attributes=attributes, tag_queries=queries,
                 label_verified=False, eligible=False)
    return group, sites, tentative, anchors, bool(any(f.issue for f in routines.values()))


def scan(rows, manifest, index, helpers, full):
    """One verified read per card, sharing a single ordinary archive handle."""
    pak, paths, metadata = asset_registry._source(manifest)
    require(metadata["steam_build"] == static.BUILD, "unreviewed_binary")
    random_sites, tentative_sites, groups, anchors, unreadable = {}, {}, {}, {}, []
    with pak.open("rb", buffering=0) as stream:
        data, _, origin = asset_registry._locate(stream)
        archive = asset_registry._Archive(data)
        records, _ = archive.records()
        for key in sorted(rows, key=lambda name: rows[name]["offset"]):
            item = dict(rows[key], steam_build=static.BUILD)
            require(item.get("identity_kind") == "named" and not item.get("record_source"),
                    "unreviewed_identity_for_names")
            lineage.parents(archive, records, key, item, paths[key])
            body = inventory._entry(stream, item["offset"], item["size"])
            group, sites, tentative, words, missing = _record(body, item, index, helpers, full)
            if missing:
                unreadable.append(key)
            if sites:
                random_sites[key] = sites
            if tentative:
                tentative_sites[key] = tentative
            if group["custom"]:
                anchors[key] = words
            if group["custom"] or group["attributes"] or sites or tentative or group["tag_queries"] or (full and group["tags"]):
                groups[key] = group
    require((pak, paths, metadata) == asset_registry._source(manifest), "name_source_changed")
    origin = dict(steam_build=static.BUILD, registry_sha256=origin["sha256"],
                  manifest_sha256=metadata["manifest_sha256"],
                  identities_sha256=digest(sorted((k, v["sha256"]) for k, v in rows.items())))
    return origin, groups, anchors, random_sites, tentative_sites, sorted(unreadable)
