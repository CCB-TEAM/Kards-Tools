"""Read-only, in-memory official static definitions. No game session or server state."""
from collections import Counter, defaultdict
import os
from pathlib import Path
import re

from . import catalog as official, inventory, static_evidence
from .alignment import HOME
from .storage import digest, fingerprint


CATEGORIES = ("active", "reserved", "spawnable")
COUNTS = {"27198077": dict(active=944, reserved=712, spawnable=89)}
POOL_ID = {"27198077": "84c5096baff41050dcbe3b93b76b157c5d5ac01b8d4d059306a98bff1c492a67"}
UNIT = {"infantry", "tank", "fighter", "bomber", "artillery"}
EDITION_NAMES = {"Base": "Basic", "Allegiance": "Expansion2019",
                 "TheatersOfWar": "Campaign2020", "CovertOps": "CurrentExpansion"}
LEGACY_TABLE = "08ea1798710e2325a848c7903e4063c1d7a092f195346b4167d5e66d321ab547"
LEGACY_DATABASE = "8638e308a2d67a7bd1ae1cab92771b3fd7d823d8850a6e3234e0d34078c11621"
IDENTITY = ("id", "official_id", "import_id", "edition")
FACE = ("kind", "faction", "cost", "attack", "defense", "operation_cost")
NUMBERS = {"cost", "attack", "defense", "operation_cost", "range", "heavy_armor", "cipher", "target_tax"}
EXTRAS = ("rarity", "range", "keywords", "heavy_armor", "cipher", "target_tax")
FIELDS = (*IDENTITY, "category", "reserved", "card_set", "ordinary", "is_unit", *FACE, *EXTRAS)
KEYWORDS = set(static_evidence.KEYWORDS.values())
ENUMS = dict(kind=UNIT | {"order", "countermeasure"}, category=set(CATEGORIES),
             faction=set(inventory.FACTIONS.values()), rarity=set(static_evidence.RARITIES.values()),
             card_set=set(static_evidence.SETS.values()), keywords=KEYWORDS)


def _require(condition, code):
    if not condition:
        raise ValueError(code)


def _local(path):
    raw = os.fspath(path).replace("\\", "/")
    _require(raw.strip() and not raw.startswith("//") and "://" not in raw, "local_paths_only")
    return Path(path).resolve()


def _legacy(home):
    """Use only the pinned independent KLink revision for *comparison*, never membership."""
    root = _local(home)
    directory = root / "KLink.Bot/Cards"
    files = [directory / name for name in ("CardPoolTable.cs", "CardDatabase.cs", "CardInnateTable.cs")]
    files.append(root / "BotData/cards.live.json")
    _require(all(p.resolve().is_relative_to(root) for p in files), "legacy_path")
    raw = files[0].read_bytes()
    _require(fingerprint(raw) == LEGACY_TABLE and fingerprint(files[1].read_bytes()) == LEGACY_DATABASE,
             "legacy_code_changed")
    reference = static_evidence.load_reference(root)
    _require(reference["pinned"], "legacy_data_changed")
    table = raw.decode("utf-8-sig").split("HashSet<string> Reserved =", 1)[1].split("};", 1)[0]
    reserved = set(re.findall(r'"(card_\w+)"', table))
    _require(len(reserved) == 563 and reserved <= reference["live"].keys(), "legacy_reserved_changed")
    return reference["live"], reference["innate"], reserved


def _members(rows, catalog, path):
    build = catalog["steam_build"]
    _require(isinstance(build, str) and re.fullmatch("[1-9][0-9]*", build), "unknown_build")
    _require(catalog.get("available") is True, "missing_catalog")
    snapshot = official.load_snapshot(build, _local(path) if path is not None else None)
    _require(snapshot.get("available") and snapshot["sha256"] == catalog["sha256"]
             and snapshot["source"] == "https://herokuapi.kards.com/graphql", "catalog_identity")
    cards = snapshot["cards"]
    _require(len(cards) == catalog["total"] == catalog["matched"] and not catalog.get("issues"),
             "incomplete_catalog_match")
    for key in IDENTITY[:3]:
        ids = [c[key] for c in cards]
        _require(all(isinstance(k, str) and k.strip() for k in ids) and len(ids) == len(set(ids)),
                 "duplicate_" + key)
    by_id = {card["id"]: card for card in cards}
    if build in POOL_ID:
        identity = digest(sorted(tuple(c[k] for k in (*IDENTITY, "reserved")) for c in cards))
        _require(identity == POOL_ID[build], "unexpected_catalog_membership")
    local = {}
    for row in rows:
        key = row["id"]
        if key not in by_id:
            continue  # Includes anonymous test fixtures, HQ markers and client-only variants.
        _require(key not in local, "duplicate_client_id")
        local[key] = row
    _require(local.keys() == by_id.keys(), "missing_client_id")
    counts = Counter()
    for key, card in by_id.items():
        row = local[key]
        profile = row.get("static") or {}
        category = ("spawnable" if card["edition"] == "OnlySpawnable" else
                    "reserved" if card["reserved"] else "active")
        _require(re.fullmatch(r"card_(event|unit)_[a-zA-Z0-9_]+", key)
                 and card["kind"] in ENUMS["kind"] and card["faction"] in ENUMS["faction"]
                 and type(card["reserved"]) is bool and row["category"] == category
                 and all(row[k] == card[k] for k in IDENTITY)
                 and row["status"] == row["official_status"] == "matched" and row["extracted"] is True,
                 "unverified_client_identity")
        _require(profile.get("id") == key and profile.get("steam_build") == build
                 and profile.get("sha256") == row.get("sha256") and re.fullmatch("[a-f0-9]{64}", row["sha256"]),
                 "mixed_static_source")
        counts[category] += 1
    _require(counts == catalog["categories"] and counts == COUNTS.get(build, counts), "category_totals")
    return build, by_id, local, dict(counts)


def _values(row, face, old, innate):
    """Never substitute an old field. Corroboration and differences are field-local."""
    src = row["static"]
    stats = src.get("stats") or {}
    data = {k: face[k] for k in (*IDENTITY, "reserved")}
    data["category"] = row["category"]
    unknown = {}
    for key in FACE:
        v = stats.get(key)
        if key in face:
            if (type(v) is type(face[key]) is type(row.get(key)) and v == row[key] == face[key]
                    and (key not in NUMBERS or type(v) is int and v >= 0)):
                data[key] = v
            else:
                unknown[key] = "face_conflict"
        elif key in NUMBERS and type(v) is int and v >= 0:
            data[key] = v
        else:
            unknown[key] = "missing"
    if "kind" in data:
        data["is_unit"] = data["kind"] in UNIT
    else:
        unknown["is_unit"] = "missing_kind"
    card_set = stats.get("card_set")
    if (card_set in static_evidence.SETS.values()
            and card_set == EDITION_NAMES.get(face["edition"], face["edition"])):
        data.update(card_set=card_set, ordinary=card_set not in ("Special", "OnlySpawnable"))
    else:
        unknown.update(card_set="edition_conflict", ordinary="edition_conflict")
    for key in EXTRAS:
        v = stats.get(key) if key in ("rarity", "range") else src.get(key)
        valid = ((key in NUMBERS and type(v) is int and v >= 0)
                 or (key == "rarity" and v in static_evidence.RARITIES.values())
                 or (key == "keywords" and isinstance(v, list) and all(isinstance(w, str) for w in v)
                     and len(set(v)) == len(v) and set(v) <= KEYWORDS))
        if valid:
            data[key] = sorted(v) if key == "keywords" else v
        else:
            unknown[key] = "missing"
    differences = set()
    if old:
        names = {"kind": "type", "cost": "kredits", "operation_cost": "operationcost",
                 "card_set": "cardSet", "heavy_armor": "heavyArmor", "target_tax": "targetTax"}
        words, armor = innate
        for field in (*FACE, *EXTRAS, "card_set"):
            if field not in data:
                continue
            previous = words if field == "keywords" else old.get(names.get(field, field))
            if field == "kind" and previous == "gotcha":
                previous = "countermeasure"
            if (type(data[field]) is not type(previous) or data[field] != previous
                    or field == "heavy_armor" and data[field] != armor):
                differences.add(field)
        if src.get("reference_pinned") is True:
            differences.update(src.get("differing_fields", ()))
    for field in (*EXTRAS, *(k for k in FACE if k not in face)):
        if field in data:
            if not old:
                unknown[field] = "no_comparison"
            elif field in differences:
                unknown[field] = "legacy_difference"
    return data, unknown, sorted(differences)


def build_pool(cards, catalog, *, home=HOME, snapshot=None):
    """Join inspect_card output to a versioned official snapshot, entirely in memory.

    snapshot can override the local JSON path for tests. A failed identity check
    never produces a partial pool. Optional fields may still be uncorroborated.
    """
    result = dict(build=catalog.get("steam_build"), complete=False, definitions={}, unknown={},
                  categories={}, issues=[], legacy={}, live_equivalent=False)
    try:
        build, by_id, local, counts = _members(cards, catalog, snapshot)
    except (KeyError, TypeError, AttributeError, ValueError, OSError) as exc:
        result["issues"].append(str(exc) if type(exc) is ValueError else "catalog_unavailable")
        return result
    try:
        old, innate, reserved = _legacy(home)
        compared = True
    except (OSError, TypeError, ValueError, KeyError, IndexError, AttributeError):
        old, innate, reserved, compared = {}, {}, set(), False
    differences = {}
    for name in sorted(by_id):  # ASCII identities agree with StringComparer.Ordinal.
        data, unknown, changed = _values(local[name], by_id[name], old.get(name), innate.get(name, ([], 0)))
        result["definitions"][name] = data
        if unknown:
            result["unknown"][name] = unknown
        if changed:
            differences[name] = changed
    legacy = {"available": compared}
    if compared:
        shared = old.keys() & by_id.keys()
        direct = {name for name in shared if by_id[name]["reserved"]}
        base = lambda name: re.sub(r"_(?:bal|vet|alt|gold)$", "", name)
        legacy.update(total=len(old), direct_reserved=len(reserved), outside_catalog=len(old.keys() - by_id.keys()),
                      new=sorted(by_id.keys()-old.keys()), differences=differences,
                      moved_to_reserved=sorted(direct-reserved), returned=sorted((reserved & shared)-direct),
                      suffix_fallback=sorted(n for n in shared-reserved if base(n) in reserved))
    result.update(complete=True, build=build, categories=counts, legacy=legacy, catalog_sha256=catalog["sha256"])
    from . import rarity
    rarity.bind(result, by_id)
    return result


def _predicate(key, expected):
    _require(key in FIELDS, "unsupported_field")
    if isinstance(expected, dict):
        _require(key in NUMBERS and expected and expected.keys() <= {"min", "max"}
                 and all(type(n) is int for n in expected.values())
                 and expected.get("min", 0) <= expected.get("max", float("inf")), "invalid_range")
        return lambda value: (("min" not in expected or value >= expected["min"])
                              and ("max" not in expected or value <= expected["max"]))
    choices = expected if isinstance(expected, (tuple, list, set, frozenset)) else (expected,)
    kind = int if key in NUMBERS else bool if key in ("reserved", "ordinary", "is_unit") else str
    _require(choices and all(type(v) is kind for v in choices), "invalid_filter_type")
    if key in ENUMS:
        _require(set(choices) <= ENUMS[key], "unknown_" + key)
    if key == "keywords":
        return lambda value: bool(set(choices).intersection(value))
    return lambda value: value in choices


def query(pool, filters=None, *, categories=("active",), fields=()):
    """Return IDs only for a fully checkable static query, never a biased subset.

    Filters are conjunctive. Each accepts one value, any of a collection, or an
    inclusive {min, max} range for numbers. 'keywords' matches any requested
    keyword. Extra fields are required only for cards surviving the filters.
    """
    answer = dict(ok=False, ids=[], confirmed=0, uncertain=[], issues=list(pool["issues"]),
                  by_field={}, live_equivalent=False)
    if not pool["complete"]:
        return answer
    try:
        filters = {} if filters is None else filters
        chosen = {categories} if isinstance(categories, str) else set(categories)
        required = {fields} if isinstance(fields, str) else set(fields)
        _require(chosen and chosen <= set(CATEGORIES), "invalid_category")
        _require(required <= set(FIELDS) and isinstance(filters, dict), "unsupported_field")
        predicates = {k: _predicate(k, value) for k, value in filters.items()}
    except (ValueError, TypeError) as exc:
        answer["issues"].append(str(exc) if type(exc) is ValueError else "invalid_query")
        return answer
    confirmed, uncertain = [], {}
    for name, data in pool["definitions"].items():
        if data["category"] not in chosen:
            continue
        unknown = pool["unknown"].get(name, {})
        # One corroborated exclusion suffices, even if another field is unknown.
        if any(k not in unknown and k in data and not test(data[k]) for k, test in predicates.items()):
            continue
        missing = {k for k in required | predicates.keys() if k in unknown or k not in data}
        if missing:
            uncertain[name] = missing
        else:
            confirmed.append(name)
    answer["confirmed"] = len(confirmed)
    if uncertain:
        answer.update(uncertain=sorted(uncertain), issues=["unconfirmed_fields"],
                      by_field=dict(Counter(k for missing in uncertain.values() for k in sorted(missing))))
    else:
        answer.update(ok=True, ids=sorted(confirmed))
    return answer


def summary(pool):
    """Compact counters only. The static definitions never enter the saved report."""
    result = dict(build=pool["build"], complete=pool["complete"], total=len(pool["definitions"]),
                  categories=pool["categories"], issues=pool["issues"], live_equivalent=False)
    if not pool["complete"]:
        return result
    result["rarity"] = pool.get("rarity_evidence", {})
    trusted = defaultdict(Counter)
    for name, row in pool["definitions"].items():
        trusted[row["category"]].update(k for k in FIELDS if k in row and k not in pool["unknown"].get(name, {}))
    legacy = pool["legacy"]
    delta = dict(available=legacy["available"])
    if legacy["available"]:
        delta.update(total=legacy["total"], direct_reserved=legacy["direct_reserved"],
                     outside_catalog=legacy["outside_catalog"],
                     by_field=dict(Counter(k for fields in legacy["differences"].values() for k in fields)),
                     new_by_category=dict(Counter(pool["definitions"][k]["category"] for k in legacy["new"])))
        for key in ("new", "moved_to_reserved", "returned", "suffix_fallback", "differences"):
            delta[key] = len(legacy[key])
    ordinary = query(pool, {"ordinary": True})
    result.update(catalog_sha256=pool["catalog_sha256"], legacy=delta,
                  ordinary_active=len(ordinary["ids"]) if ordinary["ok"] else None,
                  confirmed_fields={group: {k: trusted[group][k] for k in FIELDS} for group in CATEGORIES})
    return result
