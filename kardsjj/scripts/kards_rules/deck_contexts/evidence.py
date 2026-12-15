"""Accept only matched full paths with both actor identities and independent boundary cases."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.evidence import _difference, _normalize, _receipt
from ..turn_contexts.receipts import repair
from ..veteran_contexts.verification import _unit
from . import fixtures as fx, receipts, selection, states


def _ordinary_draws(outcome, window):
    """Each automatic draw must begin at that arm's end, which can have a different trace length."""
    return [dict(r, start=r["start"]-window["end"], end=r["end"]-window["end"])
            for r in outcome["controls"]]


def _names(pair, masks, values):
    def clean(row, expected):
        copy = deepcopy(row)
        snapshots = [copy[k] for k in ("initial", "before", "after")]
        snapshots.extend(s for w in copy["windows"] for s in (w["before"], w["after"]))
        for snapshot in snapshots:
            fields = _unit(snapshot, 31)["fields"]
            present = {k: fields[k] for k in values.keys() & fields.keys()}
            require(present == expected, "unconfirmed_label_state")
            for key in present:
                del fields[key]
        return digest(copy)
    require(len(masks) == 2, "missing_label_controls")
    basis = [clean(r, values) for r in pair]
    for arms, mask in zip(masks, ({}, dict.fromkeys(values, "deck_opaque_alternative")), strict=True):
        require(mask != values and basis == [clean(r, mask) for r in arms], "label_dependent_draw")
    return dict(keys=sorted(values), masked=[digest(arms) for arms in masks], labels_verified=False)


def assess(scene, active, withheld, trials, masks, data, helpers, seed):
    first, control = active[0], withheld[0]
    result = dict(scene=scene, checked=False, accepted=False, complete=False, boundary=False, denied=False,
                  negative_verified=False, transition_observed=False, grade="red", issues=[],
                  ok=False, output_verified=False, effect_verified=False, eligible=False,
                  experiment=dict(active=_receipt(first), control=_receipt(control),
                                  repeats=[digest(active[1:]), digest(withheld[1:])],
                                  trials=[digest(t) for t in trials]))
    try:
        require(len(active) == len(withheld) == 2 and digest(first) == digest(active[1])
                and digest(control) == digest(withheld[1]), "unstable_deck_replay")
        actual = receipts.inspect(first, scene, data)
        baseline = receipts.inspect(control, dict(scene, enabled=False), data)
        require(digest(first["initial"]) == digest(control["initial"])
                and digest(first["before"]) == digest(control["before"])
                and (actual is None) == (baseline is None), "nonmatching_admission")
        if actual:
            require(actual["start"] == baseline["start"] and digest(actual["before"]) == digest(baseline["before"])
                    and first["trace"][:actual["start"]] == control["trace"][:baseline["start"]],
                    "different_before_draw")
            result["transition_observed"] = digest(actual["before"]) != digest(actual["after"])
        for index, (row, window) in enumerate(((first, actual), (control, baseline))):
            proof = repair(row, [trial[index] for trial in trials], data, helpers)
            result["experiment"]["control_returns" if index else "returns"] = proof
            plans = selection.plans(row, window, data)
            outcome = states.settle(row, window, data, seed, plans)
            if index == 0:
                settlement = outcome
            else:
                require(not outcome["physical"] and outcome["cost"] == settlement["cost"]
                        and _ordinary_draws(outcome, baseline) == _ordinary_draws(settlement, actual),
                        "unmatched_withheld_action")
        if scene["name"] in data["opaque"]:
            result["experiment"]["names"] = _names((first, control), masks, data["opaque"][scene["name"]])
        motions = [r for r in settlement["physical"] if r["actual"] is not None]
        received = [r["actual"] for r in motions if r["after"]["location"] == scene["owner"]+2]
        burned = [r["actual"] for r in motions if r["after"]["location"] == 8]
        negative = scene["pack"] in ("empty", "miss", "short", "gate")
        require(len(motions) == len(received)+len(burned) and bool(motions) is not negative,
                "unexpected_draw_boundary")
        require(not burned or scene["pack"] == "full", "unexpected_overflow")
        if scene["pack"] == "full":
            require(len(states.zone(first["initial"], scene["owner"]+2)) == 9
                    and (received or burned), "full_hand_not_exercised")
        snapshots = [first["initial"]]
        if actual:
            snapshots += [actual["before"], actual["after"]]
        snapshots += [first["after"], control["after"]]
        basis = digest([_normalize(dict(s, restrictions=[]), scene) for s in snapshots])
        if motions:
            result["difference"] = dict(in_window=_difference(actual["before"], actual["after"]),
                                        final_vs_control=_difference(control["after"], first["after"]))
            require(result["difference"]["in_window"] and result["difference"]["final_vs_control"],
                    "unattributed_draw")
        result.update(checked=bool(received), complete=True, negative_verified=negative,
                      boundary=scene["pack"] in ("full", "empty", "short", "gate", "miss"),
                      denied=scene["pack"] == "short", mirror_basis=basis,
                      settlement=dict(settlement, received=received, burned=burned,
                            final_sha256=digest(first["after"]), withheld_sha256=digest(control["after"])),
                      target=dict(event=scene["event"], source=31, consumer=data["predicates"][scene["name"]]["pc"],
                                  start=actual["start"] if actual else None,
                                  end=actual["end"] if actual else None))
    except fx.ERRORS as exc:
        result["issues"].append(str(exc) or "unresolved_deck")
    return result


def required(desc, cost):
    packs = ["normal", "empty", "miss", "full"]
    if desc["family"] != "self":
        packs += ["reversed", "insertion"]
    if desc["event"] == fx.PLAY and cost > 0:
        packs.append("short")
    if desc["opposing"]:
        packs.append("gate")
    if desc["family"] == "minimum":
        packs.append("chain")
    return sorted(packs)


def pair(group):
    rows = group["samples"]
    by_pack = defaultdict(list)
    group.update(accepted=False, accepted_count=0, verified_packs=[], issues=[],
                 observed=sum(r["transition_observed"] for r in rows),
                 checked_count=sum(r["checked"] for r in rows))
    for r in rows:
        r.update(accepted=False, grade="red")
        r.pop("mirror_sha256", None)
        by_pack[r["scene"]["pack"]].append(r)
    if not rows:
        return
    try:
        desc = group["predicate"]
        packs = required(desc, group["current_cost"])
        require(sorted(by_pack) == packs, "missing_deck_boundary")
        for pack in packs:
            pair_rows = by_pack[pack]
            require(len(pair_rows) == 2 and {r["scene"]["owner"] for r in pair_rows} == {1, 2}
                    and all(r["complete"] and not r["issues"] for r in pair_rows), "incomplete_pair_"+pack)
            one, two = pair_rows
            require(dict(one["scene"], owner=1) == dict(two["scene"], owner=1)
                    and one["mirror_basis"] == two["mirror_basis"] and one["checked"] == two["checked"]
                    and all(one["settlement"][k] == two["settlement"][k] for k in
                            ("received", "burned", "draws", "cost")), "differing_mirrors_"+pack)
            require(all(r["negative_verified"] is (pack in ("empty", "miss", "gate", "short"))
                        and r["denied"] is (pack == "short") for r in pair_rows), "wrong_boundary_status")
            group["verified_packs"].append(pack)
        normal = by_pack["normal"][0]
        identity = normal["settlement"]["received"][0]
        if desc["family"] != "self":
            reverse = by_pack["reversed"][0]["settlement"]["received"][0]
            insertion = by_pack["insertion"][0]["settlement"]["received"][0]
            entries = {e["id"]: e for e in normal["scene"]["entities"]}
            require(identity != reverse and entries[identity]["name"] == entries[reverse]["name"] ==
                    normal["scene"]["witness"] and entries[identity]["slot"] != entries[reverse]["slot"]
                    and insertion == (identity if desc["order"] == "slot" else reverse),
                    "same_name_entity_not_distinguished")
            group["identities"] = dict(normal=identity, reversed=reverse, insertion=insertion,
                                       order=desc["order"], same_name=True)
        else:
            require(identity == 31, "self_identity_changed")
            group["identities"] = dict(normal=31, order="self", same_name=False)
        if desc["family"] == "minimum":
            chain = by_pack["chain"][0]["settlement"]["received"]
            require(len(chain) == 2 and chain[0] > desc["threshold"] >= chain[1], "missing_repeat_draw")
        for r in rows:
            r["mirror_sha256"] = r["mirror_basis"]
            if r["checked"]:
                r.update(accepted=True, grade="yellow")
        group.update(accepted=True, accepted_count=sum(r["accepted"] for r in rows))
    except fx.ERRORS as exc:
        group["issues"].append(str(exc) or "incomplete_deck_controls")
