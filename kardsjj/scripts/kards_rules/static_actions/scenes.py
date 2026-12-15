"""The tested unit and every combat counterpart are current catalog definitions."""
from collections import Counter

from ..bytecode import require
from ..storage import digest


MASKS = {"Blitz", "Fury", "Guard", "Smokescreen", "Ambush", "Shock", "Alpine", "Mobilize", "Salvage"}
ABILITY = {"lethal", "excess", "CantLoseShock", "cantBePinned", "cantBeSuppressed", "cantRetreat"}


def classify(row, candidate, *, legacy_tags=()):
    data = candidate["static_fields"]
    p = row["static"]
    face = data["stats"]
    blockers = set()
    inherited = set(candidate["blocked_by"])
    require(row["status"] == "matched" and row["sha256"] == p["sha256"] == candidate["sha256"]
            and p["id"] == candidate["id"] == data["id"] == row["id"]
            and p["has_local_functions"] is False and row.get("compiled") is False
            and type(row["segments"]) is int and row["segments"] == 0 and not row.get("entries")
            and not row.get("has_hand_entry") and not row.get("local_events")
            and all(digest(face[k]) == digest(row[k]) for k in
                    ("kind", "cost", "attack", "defense", "operation_cost", "faction", "range"))
            and all(k in p and digest(v) == digest(p[k]) for k, v in data.items()), "stale_static_declaration")
    if (candidate["direct"] is not True or candidate["data_only"] is not True
            or row["is_data_only"] is not True or row["parent_verified"] is not True
            or row["native_parent_class"] != "/Script/kards.BaseCardObject"):
        blockers.add("not_plain_native_child")
    if (p["trigger_count"] or p["suppression_trigger_count"] or p["trigger_indices"]
            or p["suppression_trigger_indices"] or inherited & {"registered_trigger", "legacy_callbacks"}):
        blockers.add("registered_trigger")
    if (p["has_deployment"] or p["has_destruction"] or "event_keyword" in inherited
            or {"Deployment", "Destruction"} & set(p["keywords"])):
        blockers.add("event_keyword")
    elif set(data["keywords"]) - MASKS:
        blockers.add("unknown_keyword")
    if p["select_target"] or p["wait_for_hand_target"] or p["choice_targets"] or "choice_or_target" in inherited:
        blockers.add("target_selection")
    if (not p["reference_pinned"] or p["differing_fields"] or inherited & {
            "legacy_mismatch", "unknown_effect_code", "uncorroborated_fields", "identity_or_face_conflict"}
            or not candidate["matches_legacy"] and not (p["status"] == "no_reference" and
                row["category"] == "spawnable" and p["unknowns"] == ["no_reference"])):
        blockers.add("field_conflict")
    if (set(data["innate_abilities"]) - ABILITY
            or any(digest(v) != digest([0]) for v in data["innate_abilities"].values())):
        blockers.add("unknown_ability")
    if (not 0 <= face["cost"] <= 12 or not 0 <= face["operation_cost"] <= 6 or
            any(face[k] <= 0 for k in ("attack", "defense")) or face["range"] not in (1, 2)):
        blockers.add("unsupported_stats")
    conditions = inherited | set(candidate["opaque"]) | set(p["unknowns"])
    tags = sorted(legacy_tags)
    if tags:
        conditions.add("legacy_tag_table")
    return dict(id=row["id"], sha256=row["sha256"], profile_sha256=digest(data), legacy_tags=tags,
                blocked_by=sorted(blockers), limitations=sorted(conditions), scope=candidate["scope"],
                reference=candidate["matches_legacy"], data_only=candidate["data_only"],
                contextual_slots=candidate["contextual_slots"], category=candidate["category"],
                direct_parent=candidate["direct"], profile=data,
                eligible=False, executable=False, effect_verified=False, inheritance_verified=False)


def fixtures(available):
    plain = {key: item["profile"]["stats"] for key, item in available.items()
             if item["scope"] == "ordinary" and not item["blocked_by"] and not item["limitations"]
             and not item["profile"]["keywords"] and not item["profile"]["heavy_armor"]
             and not item["profile"]["target_tax"] and not item["profile"]["cipher"]
             and not item["profile"]["innate_abilities"]}

    def match(kind, attack, defense, operation, cost=None):
        values = [k for k, f in sorted(plain.items())
                  if (f["kind"], f["attack"], f["defense"], f["operation_cost"]) ==
                     (kind, attack, defense, operation) and (cost is None or f["cost"] == cost)]
        require(values, "no_verified_opponent")
        return values[0]

    return dict(light=match("infantry", 1, 1, 0), regular=match("infantry", 1, 4, 1),
                strong=match("infantry", 5, 6, 1), heavy=match("infantry", 3, 1, 1),
                air=match("bomber", 1, 3, 1), costly=match("bomber", 4, 4, 2, 5),
                fighter=match("fighter", 1, 3, 1), draw=match("infantry", 4, 4, 1))


def cases(profile, opponents, seed, *, legacy_tags=(), extra_placement=False):
    """Enumerate actions by declared features. A pair removes one source property only."""
    face = profile["stats"]
    words = set(profile["keywords"])
    abilities = set(profile["innate_abilities"])
    op = face["operation_cost"]
    bond = "ability.bond" in legacy_tags
    turn = "play pass pass "
    for owner in (1, 2):
        def scene(test, steps, *, foe="regular", **fields):
            return dict(dict(id=profile["id"], owner=owner, test=test, omit=None,
                             foe=opponents[foe], draw=opponents["draw"], foes=1, front=True,
                             friends=0, away=0, fill=0, wound=0, credits=face["cost"],
                             occupied=0, opposing_hand=0, seen=0, budget=None,
                             steps=steps.split(), seed=seed, legacy_bond=bond), **fields)

        def pair(word, name, steps, **kw):
            trial = scene(name, steps, **kw)
            yield trial
            yield dict(trial, omit=word)

        # Immediate readiness, crossing the front, response, and a lethal
        # threshold all begin with PlayCard rather than a fabricated unit.
        fresh = scene("immediate", "play off1", credits=face["cost"] + op)
        yield fresh
        if "Blitz" in words:
            yield dict(fresh, omit="Blitz")
        yield scene("duel", turn+"off1", foe="light")
        yield scene("retaliation", "play pass def1")
        yield scene("range", turn+"off1", front=False)
        yield scene("advance", turn+"advance off1", front=False)
        yield scene("contested", turn+"advance off1")
        yield scene("strike_then_move", turn+"off1 advance", foe="light")
        if op:
            yield scene("short", turn+"budget off1", budget=op-1)
            yield scene("exact", turn+"budget off1", budget=op)
        if extra_placement:
            yield scene("last_space", "play", occupied=3)
            yield scene("crowded", "play", occupied=4)
            if face["cost"]:
                yield scene("too_expensive", "play", credits=face["cost"]-1)
        if face["kind"] in ("fighter", "bomber"):
            yield scene("defend_air", "play pass def1", foe="air")
            yield scene("air_duel", turn+"off1", foe="fighter")
        if "Fury" in words:
            yield from pair("Fury", "three_attempts", turn+"off1 off2 off3", foes=3, foe="air")
        if "Guard" in words:
            yield from pair("Guard", "protect_hq", "play pass guard")
            yield from pair("Guard", "bypass_hq", "play pass guard", foe="air")
            yield from pair("Guard", "distant_hq", "play pass guard", occupied=1)
        if "Smokescreen" in words:
            yield from pair("Smokescreen", "hidden", "play pass def1")
            yield from pair("Smokescreen", "exposed", turn+"off1 pass def2", foe="air", foes=2)
            yield from pair("Smokescreen", "smoke_move", turn+"advance pass def1", front=False)
        if "Ambush" in words:
            yield from pair("Ambush", "consecutive", "play pass def1 def2", foe="light", foes=2)
        if "Shock" in words:
            yield from pair("Shock", "shock", turn+"off1", foe="heavy")
        if "Mobilize" in words:
            yield from pair("Mobilize", "grow", turn+"pass pass")
            yield from pair("Mobilize", "grow_and_hit", turn+"off1 pass pass")
        if "Alpine" in words:
            for peers, enemy in ((0, 1), (1, 0), (2, 0)):
                yield from pair("Alpine", f"mountain_{peers}_{enemy}", turn+"off1", friends=peers, away=enemy)
        if "Salvage" in words:
            yield from pair("Salvage", "capture_defending", "play pass def1", foe="light")
            for key, kwargs in (("capture", dict(foe="light")),
                                ("last_slot", dict(foe="costly", wound=3, fill=7)),
                                ("full_hand", dict(foe="costly", wound=3, fill=8))):
                yield from pair("Salvage", key, turn+"off1 copy", **kwargs)
        if profile["heavy_armor"]:
            yield from pair("HeavyArmor", "armor_one", "play pass def1")
            yield from pair("HeavyArmor", "armor_three", "play pass def1", foe="heavy")
        if profile["target_tax"]:
            tax = profile["target_tax"]
            yield from pair("target_tax", "tax_exact", "play pass budget def1", budget=1+tax)
            yield from pair("target_tax", "tax_short", "play pass budget def1", budget=tax)
        if profile["cipher"]:
            cipher = profile["cipher"]
            for label, count in (("below", cipher-1), ("exact", cipher), ("above", cipher+1)):
                yield from pair("cipher", "cipher_"+label, turn+"off1", foe="light",
                                opposing_hand=count+1, seen=1)
        if "lethal" in abilities:
            yield from pair("lethal", "lethal", turn+"off1", foe="strong")
        if "excess" in abilities:
            yield from pair("excess", "spill", turn+"off1", foe="light")
        if "CantLoseShock" in abilities:
            yield from pair("CantLoseShock", "keep_shock", turn+"off1", foe="heavy")
            yield from pair("CantLoseShock", "shock_again", turn+"off1 pass pass off2",
                            foes=2, foe="heavy")
        if bond:
            # Legacy tag only. A real handover in both directions refreshes
            # the engine's start-turn faction set before the subject is played.
            for label, own, enemy in (("absent", 0, 0), ("ally", 1, 0), ("enemy", 0, 1)):
                yield from pair("legacy_bond", "bond_"+label, "pass pass play off1",
                                friends=own, away=enemy)
        for name, challenge in (("cantBePinned", "pin"), ("cantBeSuppressed", "suppress"),
                                ("cantRetreat", "retreat")):
            if name in abilities:
                action = "replay" if challenge == "retreat" else "off1"
                yield from pair(name, challenge, turn+challenge+" "+action)


def plan(subjects, seed):
    require(type(seed) is int and 0 <= seed < 2**64, "invalid_seed")
    selected = {k: r["profile"] for k, r in subjects.items() if not r["blocked_by"]}
    opponents = fixtures(subjects)
    tests = [t for key in sorted(selected)
             for t in cases(selected[key], opponents, seed, legacy_tags=subjects[key]["legacy_tags"],
                            extra_placement=subjects[key]["scope"] != "ordinary")]
    distinct = Counter((r["id"], r["owner"], r["test"], r["omit"]) for r in tests)
    require(tests and set(distinct.values()) == {1}, "duplicate_static_case")
    return selected, opponents, tests
