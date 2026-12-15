"""Independent class evidence for the complete pinned official catalog.

A class's child count, function map and default-property alignment are three
separate checks. The class of the parent comes only from the registry paths,
never the local negative import index or a card-name suffix.
"""
from collections import Counter
import struct

from .. import analysis, asset_registry as registry, class_fields, innate_profiles, inventory, pool
from .. import static_evidence as static
from ..bytecode import require
from ..storage import digest


PARENT = innate_profiles.NATIVE
NATIVE = "/Script/CoreUObject.Class'" + PARENT + "'"


def envelope(body, item):
    """Read the ordinary class layout even if there are no declared functions."""
    require(body.count(inventory.MARKER) == 1 and body.endswith(inventory.TAG), "unknown_class_boundary")
    end = body.index(inventory.MARKER)
    require(end >= 90, "truncated_class")
    marker, entry = struct.unpack_from("<Hi", body)
    if (marker, entry) == (269, 0):
        at = 10
    else:
        require(marker == 778 and entry >= 3 and struct.unpack_from("<I", body, 6)[0] == 0,
                "unexpected_class_prefix")
        at = 14
    parent, count = struct.unpack_from("<iI", body, at-4)
    start, stop = at+4+count*4, end-72-count*12
    require(parent < 0 and count < 65536 and stop >= start+4, "class_children_overlap")
    indices = set(range(3, count+3))
    require(set(struct.unpack_from(f"<{count}I", body, at+4)) == indices
            and (entry == 0 or entry in indices), "class_child_order")
    attrs = class_fields._properties(body, start, stop)
    require(struct.unpack_from("<III", body, stop) == (0, 0, count), "method_count_disagreement")
    records = list(struct.iter_unpack("<iii", body[stop+12:end-60]))
    require({z for _, _, z in records} == indices and len({(x, y) for x, y, _ in records}) == count
            and all(0 <= v < 100000 for x, y, _ in records for v in (x, y)), "class_method_targets")
    tail = struct.unpack_from("<15i", body, end-60)
    require(tail[0] == 262144 and tail[1] < 0 and not any(tail[3:7])
            and tail[8:12] == (0, 1, 2, 1) and tail[13:] == (0, 14), "class_trailer")
    # Independently normalize the property layout by known face fields.
    raw, _ = static._header(body)
    slots = static._normalize(raw, item)
    require([k-len(attrs) for k in raw] == slots, "unconfirmed_member_shift")
    require(type(item.get("segments")) is int and item["segments"] == count
            and item["static"].get("has_local_functions") is bool(count),
            "class_report_mismatch")
    return dict(parent_import=parent, children=count, function_entries=len(records),
                members=list(attrs.values()), slot_shift=len(attrs), method_map_sha256=digest(records),
                context_slots=sorted(set(slots) & innate_profiles.OPAQUE),
                reserved=26 in slots, class_bytes=end)


def _reservation(body, item):
    key, title = inventory._identity(body)
    require(key == item["id"], "reservation_identity")
    _, start = inventory._string(body, title)
    reader = static._Fields(body, start)
    slots = static._normalize(static._header(body)[0], item)
    values = reader.properties(slots)
    return values.get(26, False)


def parents(archive, records, key, item, path):
    row, _ = registry._blueprint(archive, records, key)
    raw, generated = records[key][2], records[key+"_C"][2]
    require(row["asset"] == path and registry._manifest_asset(path) == item["asset"]
            and row["parent_verified"] and item["parent_verified"] is True
            and row["native_direct_parent"] and row["parent_class"] == row["native_parent_class"] == PARENT
            and item["native_parent_class"] == PARENT
            and row["is_data_only"] is item["is_data_only"], "unconfirmed_registry_path")
    for field, expected in (("BlueprintType", "BPTYPE_Normal"), ("ClassFlags", "4458496"),
                            ("NumReplicatedProperties", "0")):
        require(archive.value(raw[field]) == archive.value(generated[field]) == expected,
                "generated_class_disagrees")
    require(archive.value(raw["BlueprintComponents"]) == archive.value(raw["NativeComponents"]) == "0"
            and archive.value(raw["ImportedNamespaces"]) == "()", "unknown_components")
    flag = archive.value(raw["isReserved"])
    native = archive.value(raw["NativeClass"])
    require(flag in ("True", "False") and native in (NATIVE, "None"), "unknown_native_metadata")
    return dict(parent=row["parent_class"], generated_class=row["generated_class"],
                declared_native=native == NATIVE, is_data_only=row["is_data_only"],
                components=0, replicated=0, registry_reserved=flag == "True")


def inspect(cards, catalog, manifest, index, home):
    build, official, rows, _ = pool._members(cards, catalog, None)
    pak, paths, metadata = registry._source(manifest)
    require(build == metadata["steam_build"] == index["build"] == static.BUILD, "unreviewed_build")
    with pak.open("rb", buffering=0) as stream:
        data, _, origin = registry._locate(stream)
    require(origin["sha256"] == index["registry_sha256"], "stale_registry")
    archive = registry._Archive(data)
    records, _ = archive.records()
    roots, cohort = {}, {}
    for key, item in sorted(rows.items()):
        require(item.get("identity_kind") == "named" and not item.get("record_source"), "unreviewed_identity")
        roots[key] = info = parents(archive, records, key, item, paths[key])
        body = analysis.read_record(dict(item, steam_build=build), manifest)
        info.update(envelope(body, item))
        info.update(official_reserved=official[key]["reserved"], sha256=item["sha256"])
        require(info["registry_reserved"] is info["reserved"] is _reservation(body, item),
                "reservation_fields_disagree")
        require(info["is_data_only"] is (not (info["children"] or info["members"])), "data_flag_inconsistent")
        if not info["children"]:
            require(info["declared_native"] and key in index["candidates"]
                    and info["context_slots"] == index["candidates"][key]["contextual_slots"],
                    "unconfirmed_native_base")
            cohort[key] = info
    require(cohort.keys() == index["candidates"].keys()
            and (pak, paths, metadata) == registry._source(manifest), "static_sources_changed")
    changes = [k for k, r in roots.items() if r["registry_reserved"] != r["official_reserved"]]
    _, _, legacy = pool._legacy(home)
    client = {k for k, r in roots.items() if r["registry_reserved"]}
    totals = dict(catalog=len(roots), direct=len(roots), registry_sha256=origin["sha256"],
                  declaration_sha256=digest(roots), with_methods=len(roots)-len(cohort), empty_maps=len(cohort),
                  method_entries=sum(r["children"] for r in roots.values()),
                  positive_without_members=sum(bool(r["children"]) and not r["members"] for r in roots.values()),
                  no_native_tag=sum(not r["declared_native"] for r in roots.values()),
                  member_shifts_checked=len(roots), reserve_slot_matches=len(roots),
                  registry_reserved=sum(r["registry_reserved"] for r in roots.values()),
                  direct_legacy_differences=len(legacy ^ client),
                  reservation_differences=dict(Counter(rows[k]["category"] for k in changes)),
                  empty_reservation_differences=len(set(changes).intersection(cohort)),
                  empty_with_members=sum(bool(r["members"]) for r in cohort.values()),
                  empty_with_zero_members=sum(not r["members"] for r in cohort.values()),
                  native_implementation_verified=False)
    return cohort, totals


def tier(group, metadata, base):
    """Separate uncertainty in modeled inputs from unresolved native behavior."""
    if group["blocked_by"]:
        return "blocked"
    if base:
        return "variant_lookup"
    if group["scope"] != "ordinary" or group["limitations"] or metadata["members"]:
        return "other_fields"
    if metadata["context_slots"] == [26]:
        return "reservation_only"
    if metadata["context_slots"]:
        return "other_context"
    return "basic"
