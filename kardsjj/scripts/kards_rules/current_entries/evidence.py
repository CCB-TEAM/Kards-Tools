"""Pair normal actions with no-callback controls, raw return types and both seats."""
from collections import Counter

from ..bytecode import require
from ..storage import digest
from . import execution, state
from .scenes import MOVE

OBSERVED = ("before", "after", "acted", "legal", "reason", "created", "moved", "choices",
            "actions", "output_frames", "programs_executed", "applied", "skips")
FLAGS = ("error", "faults", "waiting", "stop_further_actions", "variant_fallbacks", "truncated",
         "unimplemented_calls", "unsupported_ops")
ERRORS = (IndexError, KeyError, StopIteration, TypeError, ValueError, AttributeError)


def _contrast(row, native):
    for q in (row, native):
        expected = {"<frontline-blocked-full>": 1} if q["scene"]["mode"] == "front_blocked" else {}
        require(not any(q[k] for k in FLAGS) and q["state_issues"] == expected, "execution_fault")
    require(not row["diagnostics"] and not row["missing"] and row["scene"] == native["scene"]
            and digest([row[k] for k in OBSERVED]) == digest([native[k] for k in OBSERVED]),
            "raw_action_changed")
    absent, expected, changed = [], [], []
    for out in row["outputs"]:
        if out["fn"] == "DamageCard":
            absent.append({k: out[k] for k in ("fn", "param", "pc", "slot", "source")})
        elif out["fn"] in (execution.BOARD, execution.HAND):
            expected.append(dict(out, raw_type="CardInstance", stored_type="CardInstance"))
            changed.append(out["fn"])
        else:
            expected.append(out)
    require(digest(expected) == digest(native["outputs"]) and absent == native["missing"]
            and len(native["diagnostics"]) == len(absent)
            and all(w.startswith("[!] DamageCard ") for w in native["diagnostics"]),
            "unexplained_native_outputs")
    reads = [dict(a, result=None) if a["fn"] == "DamageCard" else a for a in row["ledger"]]
    require(digest(reads) == digest(native["ledger"]), "raw_call_changed")
    return dict(missing=[q["fn"] for q in absent], instance_to_id=changed)


def assess(scene, pair, definitions, program, known):
    entry, owner = scene["event"], scene["owner"]
    trial = dict(scene=scene, accepted=False, matched=False, negative=False, issues=[],
                 repeatable=False, eligible=False, execution_verified=False, output_verified=False)
    try:
        require(len(pair) == 4 and all(len(x) == 2 for x in pair), "missing_repeat")
        hashes = [[digest(row) for row in x] for x in pair]
        trial["repeats"] = hashes
        require(hashes[:2] == hashes[2:], "different_repeats")
        trial["repeatable"] = True
        (a, b), (native, withheld) = pair[:2]
        for k, v in scene.items():
            require(a["scene"][k] == v and b["scene"][k] == (False if k == "enabled" else v), "other_scene")
        require(dict(a["scene"], enabled=False) == b["scene"], "other_baseline")
        trial["returns"] = _contrast(a, native)
        _contrast(b, withheld)
        base, accepted, price = state.base_action(scene, definitions, a, b)
        require(not b["programs_executed"] and not b["output_frames"] and not b["ledger"]
                and not b["outputs"] and not b["choices"] and not b["created"], "effect_in_control")
        after = state.view(a["after"])
        subject = after["cards"][31]
        trial.update(cost=price, paid=price if accepted else 0, before=scene["balance"], after=after["credits"],
                     source=dict(id=31, side=subject["owner"], zone=subject["zone"], slot=subject["slot"]),
                     opening_sha256=digest(a["before"]), muted_sha256=digest(b["after"]),
                     final_sha256=digest(a["after"]), entry=program["entrypoints"][entry])
        normal = state.relative(base, owner)
        before = digest(normal)
        if not accepted:
            require(not a["programs_executed"] and not a["ledger"] and not a["output_frames"] and
                    not a["outputs"] and not a["choices"] and trial["opening_sha256"] == trial["final_sha256"]
                    == trial["muted_sha256"], "rejected_effect")
            trial["negative"] = True
        else:
            effect = state.Settlement(scene, definitions, base, known)
            steps = execution.run(program, effect, a)
            require(digest(after) == digest(effect.state) and trial["muted_sha256"] != trial["final_sha256"],
                    "unverified_settlement")
            require([(c["unit"]["id"], c["unit"]["name"]) for c in a["created"]] ==
                    [(c["id"], c["name"]) for c in effect.created], "creation_order")
            trial.update(steps, created=effect.created, returned=effect.returned, drawn=effect.draws,
                         damage=effect.damages, issues=sorted(effect.issues))
        trial.update(matched=True, mirror=digest([before, state.relative(after, owner), trial.get("path"),
                                            trial.get("branches"), trial.get("selected")]))
    except ERRORS as exc:
        trial["issues"] = [str(exc) or "unknown_path"]
    return trial


def reconcile(samples):
    """A new positive path needs its matching rejection and an independent mirror, per choice."""
    pairs, denied = {}, set()
    for t in samples:
        t["accepted"] = t["paired"] = False
        s = t["scene"]
        key = (s["event"], s["choice"], s["pick"], s["mode"])
        group = pairs.setdefault(key, {})
        require(s["owner"] in (1, 2) and s["owner"] not in group, "duplicate_seat")
        group[s["owner"]] = t
    for key, sides in pairs.items():
        if set(sides) != {1, 2}:
            continue
        a, b = sides[1], sides[2]
        ok = all(t["matched"] and not t["issues"] and t["repeatable"] and
                 t["repeats"][:2] == t["repeats"][2:] and t["after"] == t["before"]-t["paid"]
                 for t in (a, b))
        if (not ok or a["mirror"] != b["mirror"] or a["negative"] != b["negative"]
                or dict(a["scene"], owner=2) != b["scene"] or a["cost"] != b["cost"]):
            continue
        for t in (a, b):
            t["paired"] = True
        if key[-1] == "denied" and a["negative"] and a["before"] < a["cost"]:
            denied.add(key[:3])
    for key, sides in pairs.items():
        if key[:3] in denied or all(t.get("cost") == 0 for t in sides.values()):
            for t in sides.values():
                t["accepted"] = bool(t["paired"] and not t["negative"] and t.get("calls")
                                     and t["final_sha256"] != t["muted_sha256"] and t["paid"] == t["cost"])
    positives = [v for v in samples if v["accepted"]]
    return dict(cases=len(samples), matched=sum(s["matched"] for s in samples),
                negative=sum(s["paired"] and s["negative"] for s in samples),
                accepted=len(positives), events=sorted({s["scene"]["event"] for s in positives}),
                isolated=sum(not s["paired"] for s in samples),
                reasons=dict(sorted(Counter(e for s in samples for e in s["issues"]).items())))
