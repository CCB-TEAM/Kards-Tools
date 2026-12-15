"""One source of truth for evidence scopes and deterministic query comparisons."""
from collections import Counter
from ..bytecode import require
from ..storage import digest
from .evaluator import Query, FACTIONS, HQ


def _initial(scene, pool):
    def entry(name, number, side, location, slot, flags=()):
        d = pool["definitions"][name] if name != HQ else dict(attack=0, defense=20, cost=0)
        return dict(name=name, id=number, owner=side, location=location, slot=slot, flags=list(flags),
                    attack=d["attack"], defense=d["defense"], total_kredit_cost=d["cost"])
    owner = scene["owner"]
    flags = []
    if scene["value"] is not None:
        flags.append(dict(key=scene["flag"], type="String" if scene["as_text"] else "Boolean",
                          value="1" if scene["value"] else "0"))
    cards = [entry(HQ, 1, 1, 5, 0), entry(HQ, 41, 2, 6, 0), entry(scene["id"], 31, owner, 2 + owner, 0, flags)]
    cards.extend(entry(m["name"], m["id"], m["owner"], m["location"], m["slot"]) for m in scene["markers"])
    return dict(turn=7, active=owner, credits=[12, 12], hq=[20, 20], cards=cards, actions=0)


def check(program, scene, pool, scopes, labels, first, second):
    require(digest(first) == digest(second), "repeat_disagrees")
    require(first["finishes"] == 1 and first["faction"] == FACTIONS[scene["faction"]]
            and digest(first["scene"]) == digest(scene) and not any(first[k] for k in
                ("faults", "unsupported", "missing", "diagnostics", "error")), "unexplained_query")
    require(digest(first["before"]) == digest(first["after"]) == digest(_initial(scene, pool)),
            "unmatched_inputs_or_side_effect")
    proof = Query(program, scene, pool, scopes, labels).evaluate()
    for key in ("first", "last", "steps", "count", "pc_sha256", "output", "observed", "consumed", "end"):
        require(digest(first[key]) == digest(proof[key]), "query_disagrees_" + key)
    raw = proof.pop("output")
    proof.update(null_list=raw["names"] is None, trace_sha256=digest(first),
                 state_sha256=digest(first["before"]), scene=scene, matched=True)
    return proof


def _key(scene, field):
    return digest({k: v for k, v in scene.items() if k != field})


def compare(pairs):
    """Require a same-path witness for each masked numeric or incorrectly typed value."""
    for pair in pairs:
        scene = pair["scene"]
        if scene["probe_attack"]:
            base, = (v for v in pairs if not v["scene"]["probe_attack"]
                     and _key(v["scene"], "probe_attack") == _key(scene, "probe_attack"))
            require(pair["guard_masks"] and pair["guard_masks"] == base["guard_masks"]
                    and pair["observed"] == base["observed"] and pair["pc_sha256"] == base["pc_sha256"]
                    and pair["state_sha256"] == base["state_sha256"], "attack_guard_not_isolating")
        if scene["as_text"]:
            control = dict(scene, as_text=False, value=None)
            base, = (v for v in pairs if v["scene"] == control)
            require(pair["observed"] == base["observed"] and pair["pc_sha256"] == base["pc_sha256"],
                    "text_read_as_boolean")


def summary(groups):
    cases = [c for g in groups.values() for c in g["cases"]]
    return dict(subjects=len(groups), matched_cards=sum(g["status"] == "observed" for g in groups.values()),
                cases=len(cases), matched=sum(c["matched"] for c in cases),
                statements=sum(c.get("count", 0) for c in cases),
                guards=sum(c.get("guard_masks", 0) for c in cases if c["scene"]["probe_attack"]),
                flag_counterexamples=sum(c["scene"]["as_text"] for c in cases),
                tag_cases=sum(bool(c.get("queries")) for c in cases),
                tag_reads=sum(sum(c.get("queries", {}).values()) for c in cases),
                draws=sum(len(c.get("draws", [])) for c in cases), consumed=sum(c.get("consumed", 0) for c in cases),
                null_lists=sum(c.get("null_list", False) for c in cases),
                issues=dict(Counter(c["issue"] for c in cases if not c["matched"])))
