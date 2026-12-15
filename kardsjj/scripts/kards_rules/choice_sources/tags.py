"""Bind only tag counts to current records. Names remain old, card-local hypotheses."""
from collections import Counter, defaultdict
import hashlib
import json
import re
import struct

from .. import inventory, static_evidence as static
from ..analysis import read_record
from ..bytecode import require

TABLE = "b2035b20d5a28abee3a2ac48fbdd640ec061599cc967e16c525d2662f3f35808"


def _slots(prefix, negative):
    # Count followed by local FName pairs, immediately before the asset name.
    # An unknown subclass prefix cannot be guessed from a plausible suffix.
    require((not negative and not prefix.startswith(b"\0\1"))
            or (len(negative) in (1, 2) and prefix.startswith(b"\0\1")), "unknown_tag_prefix")
    start = (0, 2, 6)[len(negative)]
    require(len(prefix) >= start + 4, "tag_count_missing")
    count, = struct.unpack_from("<I", prefix, start)
    require(1 <= count <= 32 and len(prefix) == start + 4 + count * 8, "tag_extent_changed")
    pairs = list(struct.iter_unpack("<II", prefix[start + 4:]))
    require(all(0 < key < 2**31 and suffix == 0 for key, suffix in pairs)
            and len(set(pairs)) == count, "ambiguous_local_tag")
    return [key for key, _ in pairs]


def read_slots(item, manifest):
    require(not item.get("record_source") and item["steam_build"] == static.BUILD, "no_tag_schema")
    body = read_record(item, manifest)
    p = static.parse_record(item, body)
    raw, start = static._header(body)
    layout = static._normalize(raw, item)
    require(layout == p["numeric_slots"] and 1 in layout and 2 in layout, "tag_layout_changed")
    if 0 not in layout:
        return []
    end = inventory.KEY.search(body).start() - 17
    require(start < end, "missing_name_boundary")
    index, suffix = struct.unpack_from("<II", body, end)
    digits = re.search(r"_(0|[1-9][0-9]*)$", item["id"])
    require(index > 0 and suffix == (int(digits[1]) + 1 if digits else 0), "name_suffix_changed")
    return _slots(body[start:end], [k for k in layout if k < 0])


def table(home):
    raw = (home / "KLink.Bot/Effects/GameplayTagTable.cs").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == TABLE, "tag_reference_changed")
    found = re.findall(r'^\s*\["(card_\w+)"\] = (\[[^\n]+\]),', raw.decode("utf-8-sig"), re.M)
    declared = {k: json.loads(s) for k, s in found}
    require(len(found) == len(declared) == 170 and all(len(set(v)) == len(v) for v in declared.values()),
            "incomplete_tag_reference")
    return declared


def audit(items, manifest, legacy, observed):
    """No cross-asset lookup by FName. Verify actual runtime table separately."""
    labels = {s for tags in legacy.values() for s in tags}
    require(set(observed) == labels, "missing_tag_columns")
    runtime = defaultdict(list)
    for label, names in sorted(observed.items()):
        require(names == sorted(set(names)) and set(names) <= items.keys(), "unbound_tag_rows")
        for name in names:
            runtime[name].append(label)
    rows = {}
    for name, item in items.items():
        declared = sorted(legacy.get(name, ()))
        actual = runtime.get(name, [])
        fields = []
        try:
            fields = read_slots(item, manifest)
            if declared != actual:
                status = "variant_fallback"
            elif len(fields) != len(declared):
                status = "count_mismatch" if declared else "unlabelled"
            else:
                status = "same_count" if declared else "empty"
        except (ValueError, IndexError, KeyError, TypeError, struct.error):
            status = "layout_unknown"
        if status != "empty":
            rows[name] = dict(sha256=item["sha256"], status=status, slots=fields, reference=declared,
                              kernel=actual, label_verified=False)
    summary = dict(records=len(items), labelled_columns=len(labels), stored=len(rows),
                   empty=len(items) - len(rows), present=sum(bool(r["slots"]) for r in rows.values()),
                   statuses=dict(Counter(r["status"] for r in rows.values())), label_verified=False)
    return rows, summary
