"""Check actual VM entry, selection, outputs and native draw/subaction correspondence."""
from collections import Counter, defaultdict, deque

from ..bytecode import require
from ..damage_contexts.receipts import _slot_sites
from ..storage import digest
from ..veteran_contexts.verification import _frames
from . import fixtures as fx


ARRAYS = {"Array_Get", "Array_Length", "Array_IsNotEmpty", "Array_Clear", "Array_Add", "Array_RemoveItem"}
READS = {"GetCardFromID", "IsLocatedInDeck", "IsLocatedOnBoard", "IsSideActive", "IsUnit", "IsOrder",
         "IsGotcha", "GetDeckByside", "GetAllCards", "getAndDecryptKredit", "getTotalKreditCost",
         "getHasGameplayTag", "GetLocationCardBySide", "GetOppositeSide", "GetCardsOnBoardBySide",
         "GetClientSide", "WhichChooseOne", "ShowNotification"}
WRITES = {"ChangeAttack", "ChangeDefense", "GiveBlitz", "ChangeKreditCost", "SpawnCardInHandBySide"}
ALLOWED = ARRAYS | READS | WRITES | {"GetRandomCard", fx.DRAW}


def _choice(row, pg, scene):
    local = [f for f in row["output_frames"] if f["local"]]
    queries = row["target_queries"]
    if scene["choice"] < 0:
        require(not queries and not local and row["setup"] == 0, "unexpected_choice")
        return
    require(scene["choice"] == 0 and len(queries) == len(local) == 1
            and local[0]["body"] == "CanPlayFromHand" and local[0]["start"] == 0
            and local[0]["end"] == row["setup"] and set(pg["local_outputs"]["CanPlayFromHand"]) ==
            {"canIt", "reason", "reasonParam1", "reasonParam2", "targetedCard"}, "unverified_choice_program")
    expected = dict(source=31, target=None, pos=row["setup"], direct=True, required=False,
                    outputs=dict(canIt=True, reason="", reasonParam1="", reasonParam2="", targetedCard=None))
    require(digest(queries[0]) == digest(expected), "unverified_no_target_option")
    setup = [r for r in row["receipts"] if r["start"] <= row["setup"]]
    require(len(setup) == 1 and setup[0]["fn"] == "WhichChooseOne" and type(setup[0]["result"]) is int
            and setup[0]["result"] == 0, "incorrect_option")


def _calls(row, pg):
    require(not (Counter(c.split("(", 1)[0] for c in row["calls"]) -
                 Counter(r["fn"] for r in row["receipts"])), "untracked_call")
    used = set()
    returned = defaultdict(deque)
    for out in row["outputs"]:
        returned[out["pc"], out["fn"]].append(out)
    for r in row["receipts"]:
        name, start = r["fn"], r["start"]
        require(name in ALLOWED and r["source"] == 31, "unsupported_call_"+name)
        require(start not in used and 0 < start == r["end"] <= len(row["trace"])
                and (name == "GetRandomCard" or r["consumed"] == 0), "unbound_dispatch")
        used.add(start)
        marker = row["trace"][start-1]
        require(marker["source"] == 31 and marker["kind"] == "step", "foreign_effect")
        if marker["fn"] != name:
            require(name in ARRAYS and not marker["fn"]
                    and any(s["i"] == marker["pc"] and s.get("src", {}).get("call") == name
                            for s in pg["steps"]), "unbound_expression")
        elif r["result"] is not None:
            frame, = [f for f in row["output_frames"] if f["start"] < start <= f["end"]]
            body = pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
            step, = [s for s in body if s["i"] == marker["pc"]]
            pins = step.get("outs", [])
            values = r["result"] if len(pins) > 1 else [r["result"]]
            for index, pin in enumerate(pins):
                out = returned[marker["pc"], name].popleft()
                require(out["param"] == pin["param"] and out["slot"] == pin["slot"]
                        and digest(out["result"]) == digest(values[index]), "wrong_slot_or_value")
                if len(pins) > 1:
                    require(out["pos"] == start and out["count"] == len(pins) == len(values)
                            and out["index"] == index, "wrong_tuple_result")
    require(not any(returned.values()), "unmatched_output_record")
    for i, step in enumerate(row["trace"]):
        if step.get("fn") not in (None, "EnumCompareFaction"):
            require(i+1 in used, "dispatch_not_observed")
    for out in row["outputs"]:
        require(out["source"] == 31 and out["value"] is not None
                and digest(out["result"]) == digest(out["value"]), "unconfirmed_output")
    for v in row["variables"]:
        require(v["source"] == 31 and row["trace"][v["pos"]-1]["pc"] == v["pc"]
                and digest(v["result"]) == digest(v["value"])
                and any(s["op"] == "set" and s["i"] == s["bo"] == v["pc"] and s.get("dst") == v["slot"]
                        and s.get("dst_scope") == "instance" for s in pg["steps"]), "invalid_instance_assignment")


def inspect(row, scene, data):
    require(digest(row["scene"]) == digest(scene) and row["limit"] == 9 and row["actions"] == 0
            and not any(row[k] for k in ("error", "waiting", "stop_further_actions", "faults", "unimplemented_calls",
                "unsupported_ops", "variant_fallbacks", "requested", "truncated", "applied", "private_calls",
                "reveals", "state_issues")), "incomplete_engine")
    programs = data["staged"]
    pg = programs[scene["name"]]
    _frames(row, programs)
    require(all(f["source"] == 31 and f["name"] == scene["name"] for f in row["output_frames"]),
            "unconfirmed_secondary_program")
    _slot_sites(row, pg)
    _choice(row, pg, scene)
    _calls(row, pg)
    denied = scene["pack"] == "short"
    require(row["acted"] is not denied and row["legal"] is not denied
            and digest(row["before"]) == digest(row["initial"]), "invalid_admission")
    if denied:
        require(row["reason"] == "kredit 不足" and scene["event"] == fx.PLAY
                and not any(row[k] for k in ("windows", "draw_checks", "moved", "history", "movements", "created"))
                and len(row["trace"]) == row["setup"] and digest(row["before"]) == digest(row["after"]),
                "insufficient_credits_mutated_state")
        return None
    require(len(row["windows"]) == 1 and not row["reason"], "wrong_number_of_callbacks")
    w = row["windows"][0]
    start, end, event = w["start"], w["end"], scene["event"]
    signals = [s for s in row["trace"] if s["kind"] == "event"]
    frames = [f for f in row["output_frames"] if not f["local"]]
    if event == fx.PLAY:
        require(not signals and start == row["setup"], "unexpected_play_callback")
    else:
        expected = {fx.DESTROY: (31, [42, False]), fx.UPGRADE: (22, [22]), fx.DISCARD: (22, [22, 42]),
                    fx.END: (None, [7])}
        target, args = expected[event]
        require(signals == [dict(kind="event", source=31, target=target, name=event, args=args)]
                and row["trace"][start-1] == signals[0], "wrong_event_arguments")
    if scene["enabled"]:
        require(len(frames) == 1 and frames[0]["body"] == event and frames[0]["start"] == start
                and frames[0]["end"] == end and row["trace"][start]["pc"] == pg["entrypoints"][event],
                "wrong_draw_entry")
    else:
        require(not frames and start == end and digest(w["before"]) == digest(w["after"]),
                "unwithheld_control")
    require(end == len(row["trace"]), "unexpected_followup")
    return w


def movement(label, **params):
    return dict(name=label, values=[dict(name=k, value=-1, text=v) if isinstance(v, str) else
                                    dict(name=k, value=int(v), text="") for k, v in params.items()])


def draw_movement(actor, uid, name, cause, quantity):
    return movement("ZActionDrawCardFromDeck", instigatorID=cause, side="left" if actor == 1 else "right",
                    cardID=uid, cardType=name, PreQtyInHand=quantity, handIsFull=quantity >= 9)
