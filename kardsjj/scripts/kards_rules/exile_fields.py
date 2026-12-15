"""Join the current client's optional faction byte to the independent catalog field.

This establishes the static field only. A match cannot prove the gameplay predicate,
the observer's registration, deck construction, or its faction-dependent effects.
"""
from collections import Counter

from . import inventory, pool, revision
from .bytecode import require
from .storage import digest


def binding(profile, expected):
    """Return the optional host, distinguishing absence from malformed byte or catalog values."""
    raw, host = profile.get("exile_code"), profile.get("exile_faction")
    if "exile_code" not in profile and "exile_faction" not in profile:
        require(expected is False, "exile_field_missing")
        return None
    require(type(raw) is int and raw in inventory.FACTIONS and host == inventory.FACTIONS[raw],
            "exile_faction_unknown")
    require(type(expected) is str and expected == host, "exile_catalog_difference")
    return host


def audit(rows, catalog, *, snapshot=None):
    result = dict(build=catalog.get("steam_build"), catalog_sha256=catalog.get("sha256"),
                  slot=57, status="unavailable", compared=0, positive=0, negative=0,
                  conflicts={}, hosts={}, factions={}, field_only=True, effect_verified=False)
    try:
        build, faces, items, _ = pool._members(rows, catalog, snapshot)
        require(build == revision.BASE, "unverified_exile_layout")
    except (ValueError, TypeError, AttributeError, KeyError, OSError) as exc:
        return dict(result, reason=str(exc) or "exile_identity_unavailable")
    for name, face in sorted(faces.items()):
        try:
            host = binding(items[name]["static"], face["exile"])
        except (KeyError, ValueError) as exc:
            result["conflicts"][name] = str(exc) or "exile_unbound"
            continue
        if host is not None:
            result["hosts"][name] = host
        else:
            result["negative"] += 1
    result.update(compared=len(faces), positive=len(result["hosts"]),
                  factions=dict(sorted(Counter(result["hosts"].values()).items())),
                  source_sha256=digest([(n, r["sha256"]) for n, r in sorted(items.items())]),
                  status="partial" if result["conflicts"] else "matched")
    return result
