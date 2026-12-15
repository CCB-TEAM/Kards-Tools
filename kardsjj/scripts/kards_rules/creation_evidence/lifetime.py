"""Prove a narrowly bounded non-effect of unknown subscriptions on a hand creation."""
from collections import Counter
from itertools import combinations, product

from ..bytecode import require
from ..storage import digest
from ._driver import FIELDS


PHASES = ("initialize", "own", "modifiers", "post", "settled")
MAX_CONTROLS = 64
MAPPED = {"Type": "kind", "Faction": "faction", "FactionId": "faction", "Rarity": "rarity",
          "CardSet": "card_set", "OperationCost": "operation_cost", "Kredits": "cost",
          "Attack": "attack", "Defense": "defense", "HeavyArmor": "heavy_armor", "Keywords": "keywords",
          "Range": "range", "Cipher": "cipher", "TargetTax": "target_tax"}
PROFILE = {"EffectType": "effect_type", "SelectTargetOnPlayedFromHand": "select",
           "ChooseOneOptionCount": "targets", "ChooseOneSelectTargets": "targets",
           "WaitForHandTarget": "wait", "InnateAbilities": "innate"}


def _fields(trace, pool, profile, record):
    name = trace["name"]
    current, fallback = pool["definitions"][name], pool["unknown"].get(name, {})
    static = record["static"]
    require(static["reference_match"] is static["reference_pinned"] is True
            and static["custom_name_indices"] == {} and static["suppression_trigger_count"] == 0
            and static["suppression_trigger_indices"] == [], "unbound_metadata")
    totals = Counter()
    for key, count in trace["reads"].items():
        phase, field = key.split(".")
        require(phase in ("before", *PHASES) and field in FIELDS and type(count) is int and count > 0,
                "unsupported_field_read")
        totals[field] += count
        if field in MAPPED:
            key = MAPPED[field]
            require(key in current and key not in fallback, "unverified_consumed_field:" + key)
        elif field in PROFILE:
            require(PROFILE[field] in profile, "absent_profile:" + field)
        else:
            require(field in {"CustomName1", "CustomName2", "SuppressionExceptionTriggers", "UsedTriggers"},
                    "unknown_consumed_field:" + field)
    require({"Kredits", "OperationCost", "Attack", "Defense", "Keywords", "InnateAbilities"} <= totals.keys(),
            "missing_initialization_reads")
    require(totals["UsedTriggers"] == len(trace["registration"]), "untracked_subscription_read")
    return dict(totals)


def _identity(trace, created):
    name, uid, slot = created["name"], created["id"], created["slot"]
    require(trace["name"] == name and created["owner"] == 1 and created["zone"] == "HandLeft"
            and type(uid) is int and uid > 0 and type(slot) is int and slot >= 0, "wrong_hand_identity")
    expected = [dict(phase=phase, id=uid, name=name, owner=1, location="HandLeft", slot=slot)
                for phase in PHASES]
    require(digest(trace["lifecycle"]) == digest(expected) and trace["phase"] == "settled",
            "creation_lifecycle_changed")
    initial = [("Name", name), ("Owner", 1), ("Definition", name), ("Location", "HandLeft"),
               ("LocationNumber", slot)]
    writes = [dict(id=uid, phase="before", property=prop, value=value) for prop, value in initial]
    require(digest(trace["writes"]) == digest(writes), "transient_or_unobserved_movement")
    require(trace["manual"] is False and trace["vm_steps"] == 0 and trace["invocations"] == 0,
            "created_effect_executed")


def _queries(trace, program, assigned):
    require(trace["assigned"] == assigned, "assignment_changed")
    queries = []
    for item in trace["registration"]:
        name, label, phase = item["trigger"], item["registered"], item["phase"]
        require(name and label and phase in PHASES and item["matched"] is (label in assigned),
                "unverified_registration")
        queries.append((phase, name, label))
    require(("modifiers", "OnOtherCardCreatedAlterCard", "OnOtherCardCreatedAlterCard") in queries,
            "missing_creation_modifier_check")
    require(set(assigned) <= {label for _, _, label in queries}, "unused_control")
    lookups = trace["lookups"]
    require(any(t == dict(phase="own", function="OnCreateCard", local=False) for t in lookups),
            "missing_own_creation_lookup")
    bodies = set(program.get("entrypoints", {})) | set(program.get("locals", {}))
    # A saved recipient can be the same card as the spawned subject. A mere
    # registration check is not a dispatch. Reject any actual program lookup
    # that can resolve to a body on this card, even if a subsequent guard exits.
    require(all(t["function"] not in bodies for t in lookups), "target_program_reachable")
    return queries


def inspect(lifetimes, created, assigned, pool, rows, profiles, programs):
    require(set(lifetimes) == set(created) == set(assigned), "incomplete_lifetime")
    summary = {}
    for name, trace in lifetimes.items():
        _identity(trace, created[name])
        fields = _fields(trace, pool, profiles[name], rows[name])
        queries = _queries(trace, programs.get(name, {}), assigned[name])
        summary[name] = dict(identity=digest(trace["lifecycle"]), writes=digest(trace["writes"]),
                             queries=queries, reads=fields)
    return summary


def controls(summary, rows, missing):
    """Every assignment distinguishable by these reads, including no matches.

    An unqueried registration can fill any remaining slot. The number of
    matching *distinct* names cannot exceed the observed declaration count.
    """
    names = sorted(summary)
    alternatives = []
    count = 1
    for name in names:
        static = rows[name]["static"]
        slots, declared = static["trigger_indices"], static["trigger_count"]
        require(type(declared) is int and declared == len(slots) and len(set(slots)) == declared
                and all(type(slot) is int and slot > 0 for slot in slots)
                and (declared > 0) == (name in missing), "subscription_count_not_bound")
        labels = sorted({label for _, _, label in summary[name]["queries"]})
        require(len(labels) <= MAX_CONTROLS, "excessive_query_count")
        choices = []
        for size in range(min(declared, len(labels)) + 1):
            for subset in combinations(labels, size):
                choices.append(list(subset))
                require(count * len(choices) <= MAX_CONTROLS, "too_many_controls")
        count *= len(choices)
        alternatives.append(choices)
    return [dict(zip(names, selected, strict=True)) for selected in product(*alternatives)]
