"""Version-local permissions for reading a reviewed static layout.

The old offsets are never used to read a newer archive. Their verified
fingerprints are evidence for unchanged named records. A changed record
can only be parsed as an experimental layout if the same build contains
unaltered anchors and the current fields pass the full structural checks.
"""
from collections import Counter
from functools import lru_cache
import json

from . import catalog, helper_evidence
from .bytecode import require
from .storage import fingerprint


BASE = helper_evidence.BUILD
INDEX = "2caa14c93ba25154d9a24a951243ce1fcf03d40a0aa91d4bcded9bd41357ab5b".lower()


@lru_cache(maxsize=1)
def _reviewed():
    source = (catalog.CATALOG_DIR / f"{BASE}.offsets.json").read_bytes()
    require(fingerprint(source) == INDEX, "旧版静态记录依据不可用")
    data = json.loads(source)
    require(data["key"]["steam_build"] == BASE and data["format"] == "kardsjj-plaintext-offsets-v1",
            "旧版静态记录来源不符")
    counts = Counter(k for k, _, _, _ in data["offsets"])
    return {k: (size, sha) for k, _, size, sha in data["offsets"] if counts[k] == 1}


def _same(item, templates):
    return (item.get("record_source") != "registry" and item.get("id") in templates and
            (item.get("size"), item.get("sha256")) == templates[item["id"]])


def qualify(inv, helpers, *, reference_sha256=None):
    """Give each current record an explicit eligibility reason. Never propagate a grade."""
    build = inv["source"]["steam_build"]
    if build == BASE:
        return dict(status="reviewed", build=build, reference_build=BASE)
    result = dict(build=build, reference_build=BASE, status="unconfirmed", exact=0, changed=0, isolated=0)
    for c in inv["cards"]:
        c.pop("layout_evidence", None)
    try:
        templates = _reviewed()
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        return dict(result, reason=str(exc), isolated=len(inv["cards"]))
    source = helpers.get("source", {})
    library = (helpers.get("status") == "inferred" and source.get("steam_build") == build
               and source.get("exact_plaintext") is True and source.get("rescanned") is True
               and source.get("sha256") == helper_evidence.DIGEST)
    from .library_delta import permitted
    limited = permitted(helpers, build, reference_sha256)
    def named(c):
        return (c.get("steam_build") == build and c.get("status") == "matched"
                and c.get("record_source") != "registry" and c.get("parent_verified") is True
                and c.get("official_id") and c.get("official_status") != "conflict")
    anchors = Counter(c.get("kind") for c in inv["cards"] if named(c) and _same(c, templates))
    result.update(anchors=dict(anchors), helper_exact=library, reference_index=INDEX,
                  status="candidate" if library else "limited" if limited else "static_only")
    for c in inv["cards"]:
        if not named(c):
            result["isolated"] += 1
            continue
        if _same(c, templates):
            mode = "exact"
        elif (library and anchors.get(c.get("kind"), 0) > 0 and c["id"] in templates
              and inv["catalog"].get("available") and inv["catalog"].get("total") == inv["catalog"].get("matched")):
            mode = "changed"
        else:
            result["isolated"] += 1
            continue
        c["layout_evidence"] = dict(build=build, mode=mode, reference=INDEX,
                                    program_review=library, id=c["id"], sha256=c["sha256"])
        if limited and mode == "exact":
            c["layout_evidence"].update(limited_sha256=helpers["access_sha256"], reference_sha256=reference_sha256)
        result[mode] += 1
    return result


def proof(item):
    stamp = item.get("layout_evidence") or {}
    return bool(stamp.get("mode") in ("exact", "changed") and item.get("status") == "matched"
                and item.get("parent_verified") is True and stamp.get("reference") == INDEX
                and stamp.get("id") == item.get("id") and stamp.get("sha256") == item.get("sha256")
                and stamp.get("build") == item.get("steam_build") and item["id"] in _reviewed()
                and _same(item, _reviewed()) == (stamp["mode"] == "exact"))


def same_static(profile):
    """A later build can recheck *static* actions on an identical, named unit."""
    if profile.get("steam_build") == BASE:
        return True
    item = profile.get("identity") or {}
    return bool(item.get("official_id") and item.get("official_status") == "matched"
                and not item.get("record_source") == "registry"
                and item.get("steam_build") == profile.get("steam_build")
                and item.get("sha256") == profile.get("sha256") and item.get("id") == profile.get("id")
                and item.get("layout_evidence", {}).get("mode") == "exact" and proof(item))


def unit_profiles(rows):
    profiles = {}
    for row in rows:
        profile = row.get("static", {})
        if not profile.get("eligible_for_probe"):
            continue
        if profile.get("steam_build") != BASE:
            identity = {k: row[k] for k in ("official_id", "official_status", "record_source", "sha256",
                                             "id", "size", "status", "parent_verified", "layout_evidence") if k in row}
            identity["steam_build"] = profile.get("steam_build")
            profile = dict(profile, identity=identity)
        if same_static(profile):
            profiles[row["id"]] = profile
    return profiles


def can_evaluate(item, profile, helpers):
    """Changed layout fields are allowed only within independently decoded base statistics."""
    if item.get("steam_build") == BASE:
        return True
    if not proof(item) or profile.get("status") == "unreadable":
        return False
    if helpers and helpers.get("status") == "limited":
        from .library_delta import permitted
        stamp = item["layout_evidence"]
        return bool(stamp.get("mode") == "exact" and stamp.get("limited_sha256") == helpers.get("access_sha256")
                    and profile.get("reference_pinned") is True and profile.get("reference_match") is True
                    and permitted(helpers, item["steam_build"], stamp.get("reference_sha256")))
    if not (item["layout_evidence"]["program_review"] and helpers
            and helpers.get("source", {}).get("steam_build") == item["steam_build"]
            and helpers["source"].get("sha256") == helper_evidence.DIGEST):
        return False
    if item["layout_evidence"]["mode"] == "exact":
        return True
    return (profile.get("reference_pinned") is True and profile.get("keyword_match") is True
            and profile.get("status") != "no_reference"
            and set(profile.get("differing_fields", [])) <= {"attack", "defense", "operation_cost", "cost"})
