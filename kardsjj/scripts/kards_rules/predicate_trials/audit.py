"""Audit a paid hand play against the very same play with only its entry disabled."""
from collections import Counter

from .. import validation
from ..bytecode import require
from ..storage import digest
from .scenes import PREFIX
from .names import slots


def expected_inputs(sample, definitions):
    s = sample["scene"]
    marks = {m["name"]: m for m in sample["markers"]}
    require(len(marks) == len(sample["markers"]), "duplicate_mark")
    expected, hands, decks = [], [], []
    for side, offset, field in ((1, 0, "left"), (2, 40, "right")):
        def add(name, identifier, location, slot):
            m, d = marks[name], definitions[name]
            require(name.startswith(PREFIX) and d["name"] == name, "foreign_subject")
            expected.append(dict(cardId=identifier, name=name, owner=side, location=location, slot=slot,
                                 type=d["type"], faction=d["faction"], rarity=d["rarity"],
                                 tag=m["tag"], hasBeenAttackedThisTurn=m["attacked"], keywords=m["keywords"],
                                 attack=d["attack"], maxDefense=d["defense"], defense=d["defense"] - m["damage"],
                                 totalKreditCost=d["kredits"]))

        advance = int(s["front"] == side)
        for i, name in enumerate(s[field]):
            add(name, offset + 2 + i, 7 if advance and i == 0 else 4 + side, i + 1 - advance)
        hand, deck = [], []
        for i, name in enumerate(s["hand"]):
            hand.append(offset + 10 + i)
            add(name, hand[-1], 2 + side, i + int(side == 1 and i >= s["sourceSlot"]))
        if side == 1:
            hand.insert(s["sourceSlot"], 31)
        for i, name in enumerate(s["deck"]):
            deck.append(offset + 20 + i)
            add(name, deck[-1], side, i)
        hands.append(hand)
        decks.append(deck)
    require(set(marks) == {item["name"] for item in expected}, "unused_mark")
    return expected, hands, decks


def inputs(trial, scene, source, definitions, seed):
    require(trial["name"] == source["id"] and trial["seed"] == seed and trial["label"] == scene["label"]
            and trial["entry"] == source["entries"]["OnPlayedFromHand"], "wrong_entry")
    expected, hands, decks = expected_inputs(scene, definitions)
    require(digest(expected) == digest(trial["checkedInputs"]), "input_mismatch")
    pieces = {p["id"]: p for p in trial["atStart"]}
    ids = {1, 41, 31} | {m["cardId"] for m in expected}
    require(len(pieces) == len(trial["atStart"]) and pieces.keys() == ids, "input_count")
    for m in expected:
        p = pieces[m["cardId"]]
        require(all(m[k] == p[k] for k in ("name", "owner", "location", "slot", "attack", "defense",
                                            "maxDefense", "keywords")) and m["totalKreditCost"] == p["kredits"],
                "input_position")
    hp = 20 - scene["scene"]["hqLoss"]
    for side, i in enumerate((1, 41), 1):
        hq = pieces[i]
        require((hq["name"], hq["owner"], hq["location"], hq["slot"], hq["defense"]) ==
                ("card_location_berlin", side, side + 4, 0, hp), "hq_input")
    p, b, meta = pieces[31], trial["before"], source["static"]["stats"]
    opaque = slots(source)
    if opaque:
        check = trial.get("name_check") or {}
        require(check.get("matched") is True and check["slots"] == opaque
                and check["projection"] and check["masked_sha256"], "unknown_source_marker")
    require((p["name"], p["owner"], p["location"], p["slot"], p["attack"], p["defense"], p["kredits"]) ==
            (source["id"], 1, 3, scene["scene"]["sourceSlot"], meta["attack"], meta["defense"], meta["cost"])
            and 0 <= b["cost"] == meta["cost"] <= 12 and b["kredits"] == 12 and b["resources"] == [12, 12, 12]
            and b["hands"] == hands and b["decks"] == decks and b["discards"] == [[], []] and b["location"] == 3
            and b["zone"] == "hand" and b["hq"] == [hp, hp]
            and set(b["flags"]) == ({str(m["cardId"]) for m in expected if m["tag"]} | ({"31"} if opaque else set()))
            and sorted(b["units"], key=lambda p: p["id"]) == [pieces[m["cardId"]] for m in expected
                                                                if m["location"] in (5, 6, 7)], "source_or_zone")
    if scene["expected"] is not None:
        require(source["static"]["select_target"] is True and scene["preferred"] in ids - {31}
                and f"GetTargetedCard({source['id']}#31)" in trial["guardCalls"], "target_not_checked")


def clean_control(t):
    return (not any(t.get(k) for k in ("error", "warnings", "faults", "choicePending", "truncated", "dependencies",
                                      "calls", "steps", "requestedSpawns", "created", "unimplemented", "entryReached"))
            and not validation.unknowns(t))


def rejected(t):
    return (t["status"] == "no_legal_target" and not t["canPlay"] and not t["played"] and t["target"] is None
            and not t["entryCount"] and not t["skipped"] and t["before"] == t["after"]
            and t["atStart"] == t["atEnd"] and clean_control(t) and t["control"] is None)


def compare(t, scene, source):
    """Fail closed if a normal placement, debit or target selection explains the difference."""
    c = t.get("control")
    require(t["entryReached"] and t["entry"] in t["steps"] and t["calls"] and t["extraChange"]
            and t["played"] and t["canPlay"] and t["entryCount"] == 1 and t["skipped"] == 0
            and not t["error"] and not t["choicePending"] and not t["truncated"] and not t["faults"]
            and any(x.endswith(f"({source['id']}#31)") for x in t["calls"]), "no_effect")
    require(c and c["played"] and c["canPlay"] and c["entryCount"] == c["skipped"] == 1
            and c["status"] == "entry_not_reached" and clean_control(c)
            and all(t[k] == c[k] for k in ("name", "label", "seed", "checkedInputs", "atStart", "before",
                                          "target", "guardCalls", "entry")), "invalid_control")
    if source["static"]["select_target"]:
        require(t["target"] in scene["scene"]["targets"] and
                (scene["preferred"] is None or scene["preferred"] == t["target"]), "target_changed")
    else:
        require(t["target"] is None, "unexpected_target")
    before, after = c["before"], c["after"]
    placement = "discard" if source["static"]["stats"]["kind"] == "order" else "support"
    require(after["zone"] == placement and 31 not in after["hands"][0] and
            after["kredits"] == before["kredits"] - before["cost"], "normal_action_missing")
    changed = [key for key in sorted(after) if key != "flags" and t["after"][key] != after[key]]
    left, right = ({p["id"]: p for p in path["atEnd"]} for path in (t, c))
    require(len(left) == len(t["atEnd"]) and len(right) == len(c["atEnd"]) and left and right, "invalid_end")
    ids = [i for i in sorted(left.keys() | right.keys()) if left.get(i) != right.get(i)]
    require(changed or ids, "no_extra_result")
    return dict(fields=changed, ids=ids, paid=before["cost"], normal_zone=placement)


def missing(t):
    gap = set(validation.unknowns(t)) | set(validation.unresolved_dependencies(t))
    calls = {x.partition("(")[0] for x in t.get("calls", []) + t.get("guardCalls", [])}
    gap.update(calls & {"IsExile", "ConvertCard", "MakeVeteran", "getHasVeteranUpgrade", "WhichChooseOne"})
    if t.get("requestedSpawns") or t.get("created") or t.get("dependencies") or any(fn.startswith("Spawn") for fn in calls):
        gap.add("未核对生成对象")
    return sorted(gap)


def stamp(trial):
    return {k: trial[k] for k in ("before", "after", "atStart", "atEnd", "checkedInputs", "target",
                                  "entryCount", "skipped", "control")}


def describe(scene, t, issue, **extra):
    return dict(label=scene["label"], expected=scene["expected"], preferred=scene["preferred"],
                scene_sha256=digest(scene), raw_sha256=digest(t), status=t.get("status"), target=t.get("target"),
                missing=missing(t), issue=issue, accepted=False, eligible=False, **extra)


def summarize(groups, failures):
    samples = [s for g in groups.values() for s in g["samples"]]
    ok = [s for s in samples if s["accepted"]]
    return dict(cards=len(groups), cases=len(samples), failed_inputs=len(failures),
                query_cases=sum(s["expected"] is not None for s in samples),
                negative=sum(s["expected"] is False for s in samples),
                rejected=sum(s.get("rejected", False) for s in samples),
                matched_skips=len(ok), cards_with_effect=sum(g["accepted"] for g in groups.values()),
                query_cards=len({s["name"] for s in ok if s["expected"] is True}),
                retries=sum("experiment" in s for s in ok),
                issues=dict(sorted(Counter(s["issue"] for s in samples if s["issue"]).items())))
