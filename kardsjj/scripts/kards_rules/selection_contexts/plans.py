"""Choose fixtures by the shape of the query and its caller, not by card ID."""
from dataclasses import dataclass
from itertools import product

from .. import pool_choices as choices, pool_trials as pools
from ..bytecode import require
from ..choice_sources import _driver as query_driver, scenes, tags, verification
from ..choice_sources.evaluator import LIBRARY, Query
from ..storage import digest


def same(a, b):
    return digest(a) == digest(b)


def select(program):
    ops = [s for s in program["steps"] if s.get("fn") == choices.SELECT]
    if not ops or "OnPlayedFromHand" not in program["entrypoints"]:
        return None
    require(len(ops) == 1, "multiple_selection_sites")
    call, = ops
    require(call["op"] == "call" and call.get("recv") == LIBRARY and pools._out(call, 3) and
            same(call["args"][:2], [{"var": "cardID", "scope": "instance"}, {"bool": False}])
            and set(call["args"][2]) == {"bool"} and type(call["args"][2]["bool"]) is bool,
            "unsupported_selection_pins")
    return call


def labels(evidence, home):
    names = sorted({tag for values in tags.table(home).values() for tag in values})
    fields = evidence["tag_fields"]
    require(all(r["label_verified"] is False and set(r["kernel"]) <= set(names)
                for r in fields.values()), "unbound_tag_columns")
    return dict(labels={tag: {key for key, r in fields.items() if tag in r["kernel"]} for tag in names},
                unknown={key for key, row in fields.items() if row["status"] != "same_count"})


def checked(pool, programs, evidence, home, seed):
    require(type(seed) is int and 0 <= seed < 2**64 and seed == evidence["seed"] and
            evidence["scope"] == "isolated_chooser" and evidence["build"] == pool["build"] and
            evidence["repeats"] == 2 and evidence["live_verified"] is evidence["eligible"] is False
            and evidence["static_table_sha256"] == tags.TABLE and not evidence["tag_summary"]["label_verified"]
            and evidence["probe_sha256"] == query_driver.signature(home), "stale_isolated_query")
    require(evidence["groups"] and evidence["summary"] == verification.summary(evidence["groups"])
            and evidence["tag_summary"]["stored"] == len(evidence["tag_fields"])
            and evidence["tag_fields"].keys() <= pool["definitions"].keys(), "incomplete_isolated_evidence")
    for key, group in evidence["groups"].items():
        require(key in pool["definitions"] and key in programs and digest(programs[key]) == group["program_sha256"]
                and group["status"] == "observed"
                and group["eligible"] is group["bindings_reusable"] is group["execution_verified"] is False,
                "unconfirmed_query_source")
        rows = group["cases"]
        require(same(list(scenes.cases(key, programs[key], pool, seed)), [c["scene"] for c in rows])
                and all(c["matched"] and c["count"] == c["steps"] > 0 and c["pc_sha256"] and c["trace_sha256"]
                        and len(c["observed"]["ids"]) == len(c["observed"]["names"]) for c in rows),
                "incomplete_query_scenes")
        verification.compare(rows)


def fixture(pool, air=False, label=None):
    for name, d in sorted(pool["definitions"].items()):
        if (d["is_unit"] and d["category"] == "active" and (d["kind"] in ("fighter", "bomber")) is air
                and (label is None or name in label)
                and not {"cost", "attack", "defense", "target_tax", "keywords"} & pool["unknown"].get(name, {}).keys()
                and d["target_tax"] == 0):
            return name
    raise ValueError("no_bound_unit_marker")


def only(steps, fn):
    return [s for s in steps if s.get("fn") == fn]


@dataclass(frozen=True)
class Shape:
    call: dict | None
    effect: bool
    loop: str | None
    board: str | None
    preflag: str | None
    local: bool
    target: bool
    faction: bool
    live: bool
    catalog: bool
    costs: tuple
    remaining: int | None
    deck: bool

    @classmethod
    def from_program(cls, pg):
        steps = pg["steps"]
        query = pg["locals"][pools.CHOOSE]
        local = pg["locals"].get("CanPlayFromHand", ())
        call = select(pg)
        effect = bool(call and call["args"][2]["bool"])
        loop = preflag = board = None
        if call and only(steps, "AddToTriggerQueue"):
            writes = {s["args"][1]["str"] for s in only(steps, "JSON_SetBool")}
            require(len(writes) == 1, "ambiguous_trigger_key")
            key, = writes
            if "OnHandTargetSelected" in pg["entrypoints"]:
                loop = key
                if lookups := only(steps, "getHasGameplayTag"):
                    check, = lookups
                    board = check["args"][0]["array"][0]["name"]
            elif "OnOtherCardDeveloped" in pg["entrypoints"]:
                # This is an explicit previous-effect premise. It is not
                # evidence the normal play would have set the flag.
                preflag = key
            else:
                raise ValueError("unknown_trigger_chain")
        if effect:
            require(only(query, "RandomIntFromRangeWithStream") and not loop, "unknown_effect_branch")
        remaining = None
        if only(steps, "GetKreditsBySide"):
            get, = only(steps, "GetKreditsBySide")
            require(pools._out(get, 1) and get["args"][0] == {"var": "side", "scope": "instance"},
                    "unbound_spend_query")
            comparison, = [s["src"]["args"] for s in steps if s.get("src", {}).get("math") == "GreaterEqual_IntInt"
                           and s["src"]["args"][0] == get["args"][1]]
            remaining = comparison[1]["int"]
            require(type(remaining) is int and 1 <= remaining <= 12, "invalid_spend_threshold")
        return cls(call, effect, loop, board, preflag, bool(local), bool(only(local, "GetTargetedCard")),
                   bool(only(query, "GetMainNationForSide")),
                   bool(only(query, "GetAllCards") or only(query, "GetCardsInHandBySide")),
                   bool(only(query, "GetAllActiveStaticCards")),
                   tuple(s["i"] for s in only(query, "getTotalKreditCost")), remaining,
                   bool(only(steps, "AddCustomGameplayTag") or only(steps, "MoveCardToTopOfOwnersDeck")))


def _marker(name, owner, pos=1):
    return dict(name=name, owner=owner, id=81, location=owner + 4, slot=pos)


def cases(key, shape, pool, labels, group, seed):
    cost = pool["definitions"][key]["cost"]
    for ref in group["cases"]:
        src = ref["scene"]
        if (src["seed"] != seed or src["probe_attack"] or src["value"] is not None or src["as_text"]):
            continue
        owner = src["owner"]
        base = dict(id=key, owner=owner, seed=seed, faction=src["faction"], other=src["other"],
                    markers=src["markers"], credits=cost, target=None, local=shape.local,
                    picks=[], mode="play", flag=None)
        if shape.live and not src["markers"]:
            require(shape.local and shape.call and not shape.effect and not ref["observed"]["ids"],
                    "unbound_empty_control")
            yield dict(base, mode="empty_guard")
            yield dict(base, mode="direct_empty")
            continue
        if shape.target:
            require(not base["markers"], "target_overlay")
            yield dict(base, mode="no_target")
            yield dict(base, mode="ground", target=81, markers=[_marker(fixture(pool), owner)])
            base.update(target=81, markers=[_marker(fixture(pool, air=True), owner)])
        if shape.preflag:
            yield dict(base, mode="initial_flag_absent")
            base.update(mode="prior_flag", flag=shape.preflag)
        if not shape.call:
            yield dict(base, mode="no_hand_selector")
            continue
        if cost:
            yield dict(base, mode="insufficient", credits=cost - 1)
        if shape.board:
            for i in range(3):
                yield dict(base, picks=[i])
            base.update(mode="board_tag", markers=[_marker(fixture(pool, label=labels["labels"][shape.board]), owner)])
        count = 2 if shape.loop or shape.effect else 1
        for picks in product(range(3), repeat=count):
            yield dict(base, picks=list(picks))
        if shape.remaining:
            require(cost + shape.remaining <= 12, "spend_case_above_cap")
            shield = next(k for k, d in sorted(pool["definitions"].items())
                          if d["category"] == "active" and d["kind"] == "infantry" and not d.get("keywords")
                          and d.get("defense", 0) >= 4 and d.get("heavy_armor") == 0 and d.get("cipher") == 0
                          and not pool["unknown"].get(k))
            for left in (shape.remaining - 1, shape.remaining):
                yield dict(base, picks=[0], mode="balance", credits=cost+left, markers=[_marker(shield, 3-owner)])
        if shape.deck:
            stack = [dict(id=85+j, name=fixture(pool), owner=owner, location=owner, slot=j) for j in range(4)]
            yield dict(base, picks=[0], mode="populated_deck", markers=stack)
        if shape.loop:
            # Source is one of the nine hand cards. Only one new card fits.
            keep = [m for m in base["markers"] if m["location"] != owner + 2]
            keep.extend(dict(name=fixture(pool), owner=owner, id=90+j, location=owner+2, slot=1+j)
                        for j in range(8))
            yield dict(base, mode="last_slot", markers=keep, picks=[0])


def group_scene(group, trial, secondary=False):
    candidates = [c for c in group["cases"] if all(c["scene"][k] == trial[k] for k in ("owner", "faction", "seed"))
                  and not c["scene"]["probe_attack"] and not c["scene"]["as_text"]
                  and c["scene"]["value"] is (True if secondary and c["scene"]["flag"] else None)]
    if len(candidates) > 1:
        populated = trial["mode"] not in ("direct_empty", "empty_guard")
        candidates = [c for c in candidates if bool(c["scene"]["markers"]) == populated]
    require(len(candidates) == 1, "missing_isolated_baseline")
    return candidates[0]


def ordered(proof):
    obs = proof["observed"]
    rows = list(zip(obs["names"], obs["ids"], strict=True))
    result, end = choices._shuffle(rows, proof["end"], obs["keep"])
    return result, end, proof["consumed"] + (0 if obs["keep"] else len(rows))


def next_list(first, second, pg, pool, scopes, labels, end):
    """Re-enter the query at the post-shuffle cursor, retaining only instance fields."""
    if not first["draws"] and not second["draws"]:
        # In a deterministic filter the list is stable. Its shuffle still
        # starts after every draw consumed by the previous request.
        return dict(second, end=end)
    initial = Query(pg, first["scene"], pool, scopes, labels)
    original = initial.evaluate()
    require(same(original["observed"], first["observed"]), "unbound_first_list")
    followup = Query(pg, dict(second["scene"], seed=end), pool, scopes, labels)
    for key, value in initial.env.items():
        if key[0] == "instance":
            if value is initial.env["local", "cards"]:
                value = choices._shuffle(value, first["end"], first["observed"]["keep"])[0]
            followup.env[key] = value
    return followup.evaluate()


def dependencies(pool, programs, evidence, labels, plan):
    """Find both replies before loading effect programs. Names never define the effect."""
    wanted = set(evidence["groups"])
    scopes = pools._scopes(pool)
    seen = set()
    for trial in plan:
        key = trial["id"]
        pg = programs[key]
        wanted.update(x["name"] for x in trial["markers"])
        wanted.update(choices._literal_spawns(pg))
        wanted.update(a["name"] for s in only(pg["steps"], "ConvertCard") for a in s["args"] if "name" in a)
        if not trial["picks"]:
            continue
        group = evidence["groups"][key]
        token = (key, trial["owner"], trial["faction"], len(trial["picks"]))
        if token in seen:
            continue
        seen.add(token)
        first = group_scene(group, trial)
        cards, end, _ = ordered(first)
        wanted.update(name for name, _ in cards[:3])
        if len(trial["picks"]) == 2:
            second = group_scene(group, trial, True)
            second = next_list(first, second, pg, pool, scopes, labels, end)
            wanted.update(name for name, _ in ordered(second)[0][:3])
    require(wanted <= pool["definitions"].keys(), "unknown_candidate_dependency")
    return sorted(wanted)
