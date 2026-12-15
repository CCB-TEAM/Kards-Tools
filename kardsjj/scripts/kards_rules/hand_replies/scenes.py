"""Rebuild offer sets from the independently repeated hand-target predicate."""
from .. import passive_events as pe
from ..bytecode import require
from ..predicate_trials import scenes
from ..storage import digest


def _profile(v, defs, marks):
    attrs = {k: val for k, val in v.items() if k not in ("enemy", "kind")}
    kind = v["kind"]
    if kind != "gotcha":
        return scenes._card(defs, marks, kind, **attrs)
    # Inert countermeasure available as an in-hand object, never activated.
    prototype = scenes._card(defs, marks, "order", **attrs)
    d = dict(defs[prototype], type="gotcha")
    key = scenes.PREFIX + digest([d, "inert"])[:16]
    defs[key] = dict(d, name=key)
    marks[key] = dict(marks[prototype], name=key)
    return key


def build(row, program, defs):
    require(row["static"]["reference_pinned"] and row["static"]["reference_match"]
            and row["static"]["wait_for_hand_target"] and not row["static"]["choice_targets"]
            and "OnHandTargetSelected" in program["entrypoints"] and "OnPlayedFromHand" in program["entrypoints"]
            and program["definition"]["waitForHandTarget"] and row["program_sha256"] == digest(program),
            "unsupported_hand_continuation")
    ev = row["query_checks"][pe.HAND]
    require(ev["query_verified"] and ev["replay_equal"] and ev["status"] == "conditional"
            and ev["static_sha256"] == row["sha256"] and ev["program_sha256"] == row["program_sha256"]
            and not ev["effect_verified"] and not ev["missing_pc"], "unbound_hand_filter")
    steps = pe.shape(program, pe.HAND)
    source, profiles, marks = pe.source(row, program), {}, {}
    yes, no = [], []
    for v, state in pe.generate(source, pe.HAND, steps, profiles):
        if (state["owner"] != 1 or not v.get("kind") or v.get("enemy") or v.get("cost", 0) > 12
                or not v.keys() <= {"kind", "faction", "rarity", "cost", "attack", "enemy"}
                or v["kind"] not in (*scenes.UNITS, "gotcha", "order")):
            continue
        outcome = pe.predict(state, profiles, steps)["result"]
        require(type(outcome) is bool, "non_boolean_hand_predicate")
        name = _profile(v, defs, marks)
        group = yes if outcome else no
        if name not in group:
            group.append(name)
    require(yes and no and not set(yes).intersection(no), "need_true_false_hand_pair")
    if row["static"]["select_target"]:
        board = scenes.target_cases(row, program, row["query_checks"].get(pe.PLAY), defs)
        options = [s for s in board if s["expected"] and not s["scene"]["front"] and
                   all(not m["tag"] and not m["keywords"] and not m["attacked"] and not m["damage"]
                       for m in s["markers"])]
        require(options, "no_confirmed_board_target")
        board = options[0]
        marks.update({m["name"]: m for m in board["markers"]})
        zone = {k: board["scene"][k] for k in ("left", "right")}
        zone.update(preferred=board["preferred"], expected=True)
    else:
        zone = dict(left=[scenes._card(defs, marks, "infantry")], right=[scenes._card(defs, marks, "tank")])
    deck = [scenes._card(defs, marks, k) for k in ("fighter", "infantry", "order", "artillery")]
    cases = []
    for label, hand in (("single", [no[0], yes[0]]), ("twins", [yes[0], no[-1], yes[0]]),
                        ("last", [yes[-1], no[0]]), ("empty", [no[0]])):
        scene = scenes._case(label, defs, marks, **zone, hand=hand, deck=deck, slot=len(hand))
        scene["offered"] = [10 + i for i, key in enumerate(hand) if key in yes]
        cases.append(scene)
    return cases
