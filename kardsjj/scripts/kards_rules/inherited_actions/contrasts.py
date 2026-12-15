"""Compare full legacy definitions without treating a legacy label as a current symbol."""
from collections import Counter

from .. import analysis, static_evidence
from ..bytecode import require
from ..selection_contexts.effects import ranged
from ..static_actions import oracle
from ..static_children import profiles as children
from ..storage import digest
from . import _driver, controls


MOBILE = "CanMoveAndAttackInTheSameTurn"
LEGACY_MARKERS = {MOBILE, "cantBeTargetedByEnemyOrder", "cantAttack:location",
                  "AlwaysSelectedAsRandom", "isAlsoTank", "cantBePinned"}


class _LegacyMobility(oracle.Expected):
    """Only the two operation flags change. The unit remains its original type."""
    def _advance(self):
        allowance = self.subject["left"]
        result = super()._advance()
        if result["accepted"]:
            self.subject["left"] = allowance
        return result

    def _combat(self, actor, target, effects):
        moved = actor["moved"]
        hit = super()._combat(actor, target, effects)
        if actor is self.subject:
            actor["moved"] = moved
        return hit


def _records(rows, groups, home, manifest):
    reference = static_evidence.load_reference(home)
    require(reference["pinned"], "unmatched_legacy_table")
    available = {k for k, g in groups.items() if g["reference"] and not g["blocked_by"]}
    # A current, checked order serves only as a targeting object. The engine
    # tests the card type and price. It does not execute the order.
    eligible = [r for r in rows if r.get("official_id") and r["kind"] == "order" and r["category"] == "active"
                and r.get("compiled") and r["static"].get("select_target") and r["static"].get("reference_match")
                and r["cost"] <= 3 and not r["static"]["custom_name_indices"] and not r["static"]["trigger_count"]]
    require(eligible, "missing_order_fixture")
    order = min(eligible, key=lambda r: r["id"])
    item = dict(order, steam_build=static_evidence.BUILD)
    current = static_evidence.compare_record(item, analysis.read_record(item, manifest), reference)
    require(all(k in current and digest(v) == digest(current[k]) for k, v in order["static"].items()),
            "stale_order_fixture")
    original, markers = {}, {}
    for key in sorted(available | {order["id"]}):
        old = reference["live"][key]
        definition = {k: old[k] for k in children.LEGACY_FIELDS if k in old}
        require(old["name"] == key and not old.get("usedTriggers") and not old.get("suppressionExceptionTriggers"),
                "unmodelled_legacy_callback")
        if key in available and "custom" in groups[key]["limitations"]:
            labels = definition.get("customName1", "").split(";")
            require(set(labels) <= LEGACY_MARKERS and not definition.get("customName2"),
                    "unreviewed_legacy_label")
            markers[key] = labels
        original[key] = definition
    masked = {k: {field: value for field, value in v.items() if k not in markers or field != "customName1"}
              for k, v in original.items()}
    return available, original, masked, markers, order


def _challenge(t, names, profile, order):
    # Every precondition and effect is independently predicted from the
    # indicated legacy input. The current plaintext label remains unknown.
    face = profile["stats"]
    priority = "AlwaysSelectedAsRandom" in names and not t["skip"]
    seed, position, cursor = ranged(t["seed"] & 0xffffffff, 0 if priority else 1)
    sample = [31] if priority else [33, 31] if t["reverse"] else [31, 33]
    hit = "cantAttack:location" not in names
    pinned = "cantBePinned" not in profile["innate_abilities"]
    spend = face["operation_cost"] if hit else 0
    return dict(scene=t, name=t["id"], custom_name1=";".join(names) or "None", custom_name2="None",
                order_type="order", order_cost=order["cost"],
                can_move_and_attack_in_same_turn=face["kind"] == "tank" or MOBILE in names,
                enemy="cantBeTargetedByEnemyOrder" not in names, friendly=True, selected=sample[position],
                legal=hit, hit=hit, pinned=pinned, remaining=20-face["attack"]*int(hit), own=20,
                spent=spend, credits=12-spend, seed=seed, cursor=cursor, unresolved={}, vm_missing={},
                unsupported_ops={}, faults=0, programs_executed=0, pending=False, queue=0,
                actions=(["ZActionAttackCard"] if hit else [])+(["ZActionPinUnit"] if pinned else []))


def _actions(home, groups, pairs, profiles, tests, markers, original, masked):
    baseline = {(k, p["owner"], p["test"]): p["state_sha256"] for k, row in groups.items()
                for p in row["paths"] if p["matched"]}
    count, deviations = 0, 0
    for is_masked, table in ((False, original), (True, masked)):
        selected = [t for t in tests if t["id"] in profiles and (not is_masked or t["id"] in markers)
                    and (t["id"], t["owner"], t["test"]) in baseline]
        observed = _driver.legacy(home, "legacy", profiles, table, selected)
        for expected, (t, a, b) in zip(selected, observed, strict=True):
            require(digest(t) == digest(expected), "legacy_action_changed")
            key = t["id"]
            mobile = not is_masked and MOBILE in markers.get(key, ())
            model = _LegacyMobility if mobile else oracle.Expected
            check = controls.check("empty", t, profiles, pairs, a, b, model_type=model)
            changed = check["physical"] != baseline[key, t["owner"], t["test"]]
            require(changed is (mobile and check["initiated"]), "unexpected_legacy_difference")
            evidence = groups[key]["legacy_action"]
            evidence["masked" if is_masked else "original"].append(check["trace"])
            if changed:
                evidence["different"].append(dict(test=t["test"], owner=t["owner"], strikes=check["strikes"]))
            deviations += int(changed)
            count += 1
    return count, deviations


def _special(home, groups, profiles, markers, order, original, masked, control, seed):
    trials = [dict(id=k, owner=side, control=control, order=order["id"], reverse=rev, skip=skip, seed=seed)
              for k in markers for side in (1, 2) for rev in (False, True) for skip in (False, True)]
    seen = {}
    dimensions = ("enemy", "friendly", "can_move_and_attack_in_same_turn", "hit", "selected", "pinned")
    for hide, table in ((False, original), (True, masked)):
        runs = _driver.legacy(home, "fields", profiles, table, trials)
        for expected, (t, a, b) in zip(trials, runs, strict=True):
            key = t["id"]
            labels = [] if hide else markers[key]
            predicted = _challenge(t, labels, profiles[key], order)
            require(digest(t) == digest(expected) and digest(a) == digest(b) == digest(predicted),
                    "legacy_stimulus_mismatch")
            if not hide:
                seen[digest(t)] = a
                continue
            prior = seen[digest(t)]
            delta = {k: [prior[k], a[k]] for k in dimensions if prior[k] != a[k]}
            groups[key]["legacy_action"]["controls"].append(dict(owner=t["owner"], reverse=t["reverse"],
                skip=t["skip"], changed=delta, sha256=digest([prior, a])))
    return len(trials)*2


def inspect(home, manifest, rows, groups, pairs, profiles, tests, opponents, seed):
    keys, original, masked, labels, order = _records(rows, groups, home, manifest)
    eligible = {k: p for k, p in profiles.items() if k in keys}
    require(set(opponents.values()) <= eligible.keys(), "missing_legacy_fixture")
    for key, row in groups.items():
        row["legacy_action"] = dict(available=key in keys, labels=labels.get(key, []), original=[], masked=[],
                                    controls=[], different=[], label_verified=False, eligible=False)
    trials, deviations = _actions(home, groups, pairs, eligible, tests, labels, original, masked)
    special = _special(home, groups, eligible, labels, order, original, masked, opponents["light"], seed)
    counter, agree = Counter(), 0
    for key, group in groups.items():
        proof = group["legacy_action"]
        proof["same_basic_actions"] = (proof["available"] and group["locally_matched"] and not proof["different"]
                                       and len(proof["original"]) == len(group["paths"]))
        agree += int(proof["same_basic_actions"])
        group["minimal_inputs_matched"] &= proof["same_basic_actions"]
        kinds = sorted({k for event in proof["controls"] for k in event["changed"]})
        proof["sensitive"] = kinds
        counter.update(kinds)
    return dict(available=len(eligible), cases=trials, different_paths=deviations,
                different_units=sum(bool(g["legacy_action"]["different"]) for g in groups.values()),
                same_basic_actions=agree, custom_names=len(labels), custom_trials=special,
                changed_dimensions=dict(counter), field_sha256=digest([original, masked]),
                order=dict(id=order["id"], sha256=order["sha256"], cost=order["cost"]),
                order_executed=False, labels_verified=False)
