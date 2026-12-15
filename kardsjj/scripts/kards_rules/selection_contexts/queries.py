"""Replay local selectors from the fixture, including live IDs and instance arrays."""
from copy import deepcopy

from .. import pool_choices, pool_trials
from ..bytecode import require
from ..choice_sources.evaluator import FACTIONS, Query
from ..storage import digest
from .plans import group_scene, ordered, same


def equal(left, right, reason):
    require(same(left, right), reason)


def flags(name):
    return [dict(key=name, type="Boolean", value="1")] if name else []


class Costs(Query):
    def _call(self, fn, receiver, args, pc):
        answer = super()._call(fn, receiver, args, pc)
        if fn == "getTotalKreditCost":
            name, card, _, _ = self.expr(receiver)
            require(card == 0 and self.database["definitions"][name]["cost"] == answer,
                    "dynamic_cost_in_static_filter")
            self.costs.append(dict(pc=pc, id=card, name=name, total=answer, result=answer, handled=True))
        return answer


def _arrays(env):
    return {name: [dict(id=num, name=card) for card, num, *_ in value]
            for (_, name), value in env.items()}


def _cards(s):
    return [(r["card"]["name"], r["card"]["id"], r["card"]["owner"], r["location"]) for r in s["cards"]]


def _pack(ordered_cards):
    return dict(names=[r[0] for r in ordered_cards], ids=[r[1] for r in ordered_cards])


class Replay:
    """Reuse equal inputs only; never obtain a filter from a recorded choice."""

    def __init__(self, pool, programs, evidence, labels):
        self.pool, self.programs = pool, programs
        self.scopes = pool_trials._scopes(pool)
        self.groups = evidence["groups"]
        self.labels = labels
        self.cache = {}

    def _compute(self, trial, source, snapshots, seed, inherited):
        scene = dict(source["scene"], markers=trial["markers"], seed=seed)
        token = digest([scene, snapshots, _arrays(inherited)])
        if token in self.cache:
            return self.cache[token]
        pg = self.programs[trial["id"]]
        evaluator = Costs(pg, scene, self.pool, self.scopes, self.labels)
        evaluator.costs = []
        evaluator.env.update(deepcopy(inherited))
        evaluator.cards = snapshots
        evaluator.self_card = snapshots[2]
        result = evaluator.evaluate()
        extra = {k: v for k, v in evaluator.env.items() if k[0] == "instance"}
        output = evaluator.env["local", "cards"]
        aliases = sorted(name for (_, name), value in extra.items() if value is output and output is not None)
        values = result, evaluator.costs, extra, aliases
        self.cache[token] = values
        return values

    def query(self, trial, shape, actual, n, snapshot, inherited):
        key = trial["id"]
        source = group_scene(self.groups[key], trial, n > 0)
        entered = actual["entered"]
        owner = trial["owner"]
        state = entered["state"]
        require(entered["source"] == 31 and entered["side"] == owner
                and entered["faction"] == FACTIONS[trial["faction"]], "wrong_query_owner")
        equal(_cards(state), _cards(snapshot), "changed_query_cards")
        equal(state["cards"][2]["flags"], snapshot["cards"][2]["flags"], "changed_query_flag")
        for field in ("seed", "cursor", "left", "right", "slots", "turn", "active"):
            equal(state[field], snapshot[field], "changed_query_" + field)
        require(state["queued"] == (n if shape.effect else 0) and not state["queue"], "query_order")
        equal(entered["arrays"], _arrays(inherited), "stale_instance_array")
        proof, costs, saved, aliases = self._compute(trial, source, _cards(snapshot), snapshot["seed"], inherited)
        equal(actual["arrays"], _arrays(saved), "instance_array_write")
        equal(actual["aliases"], aliases, "return_alias_mismatch")
        equal(actual["costs"], costs, "static_cost_trace")
        for field in ("count", "pc_sha256", "output"):
            equal(actual[field], proof[field], "mismatched_query_" + field)
        equal(actual["after"], dict(state, seed=proof["end"], cursor=state["cursor"] + proof["consumed"]),
              "side_effect_in_query")
        # A second call can see an additional hand card, a fresh random
        # position or previously filled instance variables. The first
        # detached observation never supplies the answer to the new call.
        equal(proof["observed"], source["observed"], "isolated_choice_difference")
        identical = all(same(proof[k], source[k]) for k in (
            "pc_sha256", "count", "draws", "queries", "reads", "guard_masks", "consumed", "branches"))
        require(identical or bool(inherited) or shape.live, "isolated_control_flow_difference")
        require(source["null_list"] is (proof["output"]["ids"] is None), "changed_list_absence")
        rows, end, consumed = ordered(proof)
        data = dict(count=len(rows), candidate_sha256=digest(proof["observed"]),
                    ordered_sha256=digest(rows), cursor=state["cursor"], end_cursor=state["cursor"] + consumed,
                    end_seed=end, kept=proof["observed"]["keep"], marked=proof["observed"]["mark"],
                    pc_sha256=proof["pc_sha256"], steps=proof["count"], null_list=source["null_list"],
                    isolated_pc_same=identical, isolated_trace_sha256=source["trace_sha256"],
                    costs=len(costs), cost_sha256=digest(costs), template_reads=proof["reads"],
                    tag_calls=proof["queries"], unconfirmed_tags=proof["unresolved"],
                    cached_arrays=sorted(k for _, k in inherited), aliases=aliases, draws=proof["draws"])
        # The API shuffles the returned object in place. Aliased instance
        # arrays must therefore carry the new order into the next query.
        updated = dict(saved)
        for alias in aliases:
            field = ("instance", alias)
            updated[field] = pool_choices._shuffle(saved[field], proof["end"], proof["observed"]["keep"])[0]
        return data, proof, rows, updated

    def audit(self, trial, shape, actual, expected):
        key = trial["id"]
        before = deepcopy(expected)
        environment = {}
        results = []
        flags_seen = actual["evidence"]["flags"]
        reads = actual["evidence"]["reads"]
        count = len(trial["picks"]) + int(trial["mode"] == "direct_empty")
        require(all(len(actual[k]) == count for k in ("choices", "pools", "shuffles")), "query_count")
        i = 0
        steps = self.programs[key]["locals"][pool_trials.CHOOSE]
        reserved = self.pool["definitions"][key]["reserved"]
        for j in range(count):
            # These transitions are also checked separately at the reply,
            # against the pick, created object and trigger-queue evidence.
            if j and not shape.effect:
                before["cards"][2]["flags"] = flags(shape.loop)
                card = actual["developed"][j - 1]["card"]
                before["cards"].append(dict(card=card, location=trial["owner"] + 2))
            data, proof, rows, environment = self.query(
                trial, shape, actual["choices"][j], j, before, environment)
            obs = proof["observed"]
            equal(actual["pools"][j], dict(source=31, cards=dict(names=obs["names"], ids=obs["ids"]),
                mark=obs["mark"], keep=obs["keep"], seed=proof["end"],
                cursor=before["cursor"] + proof["consumed"]), "different_query_list")
            equal(actual["shuffles"][j], dict(cards=_pack(rows), seed=data["end_seed"], cursor=data["end_cursor"],
                                                aliases=data["aliases"], arrays=_arrays(environment)),
                  "shuffle_or_cursor")
            for read in proof["reads"]:
                raw = reads[i]
                require(pool_trials._binding(key, reserved, steps, flags_seen[i:i+1], raw)
                        and raw["index"] == read["pc"] and raw["reserve"] is read["reserve"]
                        and raw["special"] is read["special"] and digest(raw["ids"]) == read["sha256"],
                        "invalid_static_scope")
                i += 1
            before.update(seed=data["end_seed"], cursor=data["end_cursor"])
            data["offered"] = [dict(name=name, id=num) for name, num in rows[:3]]
            results.append(data)
        require(len(reads) == i and (not flags_seen or len(flags_seen) == i), "unexpected_pool_read")
        raw = actual["evidence"]["raw_choice"]
        if count:
            body = proof["output"]
            equal(raw, dict(ids=body["names"], mark=body["mark"], keep=body["keep"]), "raw_return_changed")
        else:
            require(raw is None, "unplanned_query")
        expected.update(seed=before["seed"], cursor=before["cursor"])
        return results
