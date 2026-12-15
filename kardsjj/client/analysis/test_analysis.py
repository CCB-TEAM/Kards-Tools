"""Local deterministic fixtures. Run with python -B -m unittest client.analysis.test_analysis."""

import json
import unittest
from copy import deepcopy
from itertools import combinations, product
from pathlib import Path

from client.analysis import options, simulate, solve
from client.record import normalize, validate


def card(uid, zone="front", side="my", **attributes):
    c = dict(id=uid, key="fixture_" + uid, name=uid, side=side, owner=side, zone=zone,
             kind="unit", slot=0, cost=1, op=1, attack=3, defense=2,
             moves=1, attacks=1, tags=[], known=True, armed=False)
    c.update(attributes)
    return c


def order(uid, amount, target="hq", **kw):
    return card(uid, "hand", kind="order", effect=dict(type="damage", target=target, amount=amount), **kw)


def counter(uid, on, **kw):
    return card(uid, "hand", "enemy", kind="counter", armed=True, effect=dict(type="cancel", on=on), **kw)


def position(*cards, credits=3, hp=5):
    slots = {}
    for c in cards:
        key = c["side"], c["zone"]
        c["slot"] = slots.get(key, 0)
        slots[key] = c["slot"] + 1
    player = dict(name="玩家", nation="离线", hq=20, credits=credits, limit=10)
    return dict(turn=2, active="my", winner=None, analysisReady=True,
                analysisHandCounts={side: slots.get((side, "hand"), 0) for side in ("my", "enemy")},
                my=player, enemy=dict(player, hq=hp), cards=list(cards))


def demo():
    match = json.loads(Path(__file__).with_name("example.json").read_text(encoding="utf-8"))
    return normalize(match)["initial"]


class AnalysisTests(unittest.TestCase):
    def replay(self, state, result):
        original = deepcopy(state)
        current = state
        for step in result["steps"]:
            next_state = simulate(current, step)
            validate(next_state, current)
            self.assertEqual(step["before"], current["my"]["credits"])
            self.assertEqual(step["after"], next_state["my"]["credits"])
            self.assertEqual(step["hq"], next_state["enemy"]["hq"])
            self.assertEqual(step["myHq"], next_state["my"]["hq"])
            self.assertEqual(step["damage"], current["enemy"]["hq"] - next_state["enemy"]["hq"])
            current = next_state
        self.assertEqual(original, state)
        return current

    def test_importable_branches_replay_and_source_preservation(self):
        s = demo()
        r = solve(s)
        self.assertTrue(r["lethal"] and r["verified"] and r["complete"])
        self.assertEqual(r["damage"], 7)
        self.assertEqual([a["after"] for a in r["steps"]], [3, 2, 1, 0])
        self.assertEqual(r["steps"][0]["counter"], "stop")
        end = self.replay(s, r)
        self.assertEqual(end["winner"], "my")
        self.assertEqual(options(end), [])
        wrong = next(a for a in options(s) if a["card"] == "clear")
        branch = simulate(s, {**wrong, "cost": -99})
        self.assertEqual(branch["my"]["credits"], 3)
        self.assertEqual(solve(branch)["status"], "none")
        self.assertEqual(solve(s)["status"], "confirmed")
        with self.assertRaises(ValueError):
            simulate(branch, wrong)
        with self.assertRaises(ValueError):
            simulate(s, dict(type="attack", card="tank", target="hq"))

    def test_hidden_information_changes_neither_route_nor_explanation(self):
        s = demo()
        before = solve(s, "public")
        secret = s["cards"][-1]
        secret.update(id="hidden2", name="隐藏名", key="secret", armed=False, kind="unknown",
                      tags=["unknown"], effect={"type": "private"})
        s["cards"] += [card("d1", "deck", tags=["unknown"]), card("d2", "deck", "enemy")]
        after = solve(s, "public")
        for report in before, after:
            report.pop("elapsedMs")
            self.assertEqual(report["status"], "conditional")
            self.assertTrue(report["conditions"])
            self.assertFalse(report["lethal"] or report["complete"])
            self.assertEqual(report["damage"], 0)
            self.assertEqual(report["possibleDamage"], 7)
        self.assertEqual(before, after)
        self.assertNotIn("stop", json.dumps(after))
        self.assertEqual(solve(s)["status"], "unknown")

    def test_known_card_does_not_reveal_if_counter_armed(self):
        s = position(card("a"), counter("ct", "attack"), hp=3)
        self.assertEqual(solve(s)["status"], "none")
        self.assertEqual(solve(s, "public")["status"], "conditional")
        s["cards"][1]["armed"] = False
        self.assertEqual(solve(s)["status"], "confirmed")
        self.assertEqual(solve(s, "public")["status"], "conditional")

    def test_public_cards_only_cannot_prove_empty_opposing_hand(self):
        s = demo()
        s["cards"].pop()
        self.assertEqual(solve(s)["status"], "unknown")
        self.assertEqual(solve(s, "public")["status"], "conditional")
        del s["analysisHandCounts"]["enemy"]
        r = solve(s, "public")
        self.assertEqual(r["status"], "conditional")
        self.assertTrue(all(not set(a) & {"card", "target", "target2", "counter"} for a in r["steps"]))
        s["analysisHandCounts"]["enemy"] = 0
        self.assertEqual(solve(s, "public")["status"], "confirmed")
        del s["analysisHandCounts"]
        self.assertEqual(solve(s, "public")["status"], "unknown")

    def test_concealed_board_blocks_analysis_and_redacts_failure(self):
        s = position(card("visible"), card("secret-name", "support", "enemy", known=False), hp=2)
        for mode in ("public", "full"):
            r = solve(s, mode)
            self.assertEqual(r["status"], "unknown")
            self.assertNotIn("secret-name", json.dumps(r))
            self.assertFalse(r["steps"] or r["verified"] or r["complete"])
        self.assertFalse(options(s))

    def test_same_display_name_has_unambiguous_public_position(self):
        s = position(card("private-id-a", name="甲"), card("private-id-b", name="甲"), hp=6)
        r = solve(s, "public")
        self.assertEqual(r["status"], "confirmed")
        self.assertIn("第 1 位", r["steps"][0]["label"])
        self.assertIn("第 2 位", r["steps"][1]["label"])
        self.assertNotIn("private-id", json.dumps(r))

    def test_unknown_never_means_no_lethal(self):
        for change in ({"pending": [1]}, {"incomplete": True}, {"analysisReady": False},
                       {"counts": {}}, {"active": "enemy"}, {"winner": "draw"},
                       {"cards": [card("a", tags=["unmodelled"])]},
                       {"cards": [card("x", effect={"type": "unmodelled"})]},
                       {"cards": [card("x", delayed=True)]},
                       {"cards": [card("x", attacks=2)]},
                       {"cards": [card("a"), card("x", "front", "enemy")]},
                       {"cards": [card("b", "hand", kind="order")]},
                       {"cards": [card("x", moves=-1)]},
                       {"cards": [card("z", "hand", "my", kind="counter", armed=True)]},
                       {"cards": [counter("a", "order"), counter("b", "order")]},
                       {"cards": [card("x"), card("x", "hand")]}):
            with self.subTest(change=change):
                s = {**position(card("a"), hp=2), **change}
                r = solve(s)
                self.assertEqual(r["status"], "unknown")
                self.assertFalse(r["complete"] or r["lethal"])
                self.assertTrue(r["reasons"])
                self.assertEqual(options(s), [])
                with self.assertRaises(ValueError):
                    simulate(s, {})

    def test_budget_exhaustion_preserves_proven_lower_bound(self):
        s = position(card("x"), card("y"), hp=6)
        for cap in [dict(max_nodes=0), dict(timeout_ms=0), dict(max_nodes=2)]:
            r = solve(s, **cap)
            self.assertEqual(r["status"], "unknown")
            self.assertFalse(r["complete"])
            self.assertTrue(r["reasons"])
            self.assertEqual(r["damage"], 3 if cap.get("max_nodes") == 2 else 0)
            self.replay(s, r)
        self.assertEqual(solve(s)["status"], "confirmed")

    def test_repeated_states_are_expanded_once(self):
        s = position(card("x"), card("y"), hp=9)
        r = solve(s)
        self.assertEqual(r["status"], "none")
        self.assertEqual(r["nodes"], 4)  # empty, x, y, {x,y}
        self.assertEqual(r["damage"], 6)

    def test_guard_adjacency_shifts_when_unit_removed(self):
        s = position(card("x"), card("nearest", "support", "enemy"),
                     card("guard", "support", "enemy", tags=["guard"]), hp=3)
        self.assertEqual(solve(s)["status"], "confirmed")
        s["enemy"]["hqSlot"] = 1
        self.assertEqual(solve(s)["status"], "none")
        s["cards"][0]["role"] = "fighter"
        self.assertEqual(solve(s)["status"], "none")
        s["cards"][0]["role"] = "artillery"
        self.assertEqual(solve(s)["status"], "confirmed")
        s["cards"][0]["role"] = "bomber"
        s["cards"][1]["role"] = "fighter"
        self.assertEqual(solve(s)["status"], "none")

    def test_front_must_be_cleared_and_tank_pays_per_action(self):
        s = position(card("x", "support", role="tank"), card("occupant", "front", "enemy"),
                     order("clear", 2, "unit"), hp=3)
        r = solve(s)
        self.assertEqual([a["type"] for a in r["steps"]], ["order", "move", "attack"])
        self.assertEqual(self.replay(s, r)["winner"], "my")
        s["my"]["credits"] = 2
        self.assertEqual(solve(s)["status"], "none")
        s["my"]["credits"] = 3
        s["cards"][0]["role"] = "ground"
        self.assertEqual(solve(s)["status"], "none")

    def test_retaliation_ambush_shock_and_armor(self):
        s = position(card("x", attacks=2, tags=["fury"]),
                     card("g", "support", "enemy", tags=["guard", "ambush"]), hp=3)
        self.assertEqual(solve(s)["damage"], 0)
        branch = simulate(s, options(s)[0])
        self.assertEqual(branch["cards"][0]["zone"], "discard")
        self.assertEqual(branch["cards"][1]["defense"], 2)
        s["cards"][0]["tags"].append("shock")
        self.assertEqual(solve(s)["status"], "confirmed")
        s["cards"][1]["armor"] = 2
        self.assertEqual(solve(s)["status"], "none")

    def test_smoke_and_pinned_units(self):
        s = position(card("x", tags=["pinned"]),
                     card("y", "support", "enemy", tags=["smokescreen"]), order("o", 2, "unit"))
        self.assertEqual([(a["type"], a["target"]) for a in options(s)], [("order", "y")])
        s["cards"][0]["tags"] = []
        self.assertNotIn(("attack", "y"), [(a["type"], a["target"]) for a in options(s)])

    def test_deploy_then_activate_fury_and_pay_op(self):
        s = position(card("new", "hand", role="artillery", tags=["blitz", "fury"]), hp=6)
        r = solve(s)
        self.assertEqual([a["type"] for a in r["steps"]], ["deploy", "attack", "attack"])
        self.assertEqual(self.replay(s, r)["winner"], "my")
        s["cards"][0]["tags"].remove("blitz")
        self.assertEqual(solve(s)["damage"], 0)

    def test_only_middle_deployment_allows_lethal(self):
        s = position(card("a", "support", role="artillery"), card("b", "support", role="artillery"),
                     card("boost", "hand", effect={"type": "adjacent", "amount": 1}), hp=8)
        self.assertEqual({(a["slot"], bool(a.get("beforeHq"))) for a in options(s) if a["type"] == "deploy"},
                         {(0, True), (0, False), (1, False), (2, False)})
        r = solve(s)
        self.assertEqual(r["steps"][0]["slot"], 1)
        self.assertEqual(self.replay(s, r)["winner"], "my")

    def test_twin_targets_and_choice(self):
        effect = dict(type="choose", choices=[dict(type="damage", amount=3, target="hq"),
                                              dict(type="damage", amount=2, target="enemy", count=2)])
        s = position(card("x"), card("guard", "support", "enemy", tags=["guard"]),
                     card("order", "hand", kind="order", effect=effect))
        pairs = {(a["target"], a["target2"]) for a in options(s) if "target2" in a}
        self.assertEqual(pairs, {("guard", "hq"), ("hq", "guard")})
        r = solve(s)
        self.assertEqual(r["steps"][0]["choice"], 1)
        self.assertEqual(self.replay(s, r)["winner"], "my")
        with self.assertRaises(ValueError):
            simulate(s, dict(type="order", card="order", target="hq", target2="hq", choice=1))

    def test_order_funds_follow_up(self):
        s = position(card("fund", "hand", kind="order", effect={"type": "credits", "amount": 2}),
                     order("o", 5, cost=2), credits=1)
        r = solve(s)
        self.assertEqual([a["after"] for a in r["steps"]], [2, 0])
        self.assertEqual(self.replay(s, r)["winner"], "my")

    def test_counter_order_and_budget(self):
        s = position(order("a", 5), order("b", 5), order("c", 5),
                     counter("late", "order", armedAt=5), counter("early", "order", armedAt=2))
        r = solve(s)
        self.assertEqual([a.get("counter") for a in r["steps"]], ["early", "late", None])
        end = self.replay(s, r)
        self.assertEqual(end["my"]["credits"], 0)
        self.assertEqual(end["enemy"]["credits"], s["enemy"]["credits"])
        self.assertEqual(end["analysisHandCounts"], {"my": 0, "enemy": 0})
        self.assertEqual(end["winner"], "my")

    def test_cancel_order_and_any_counter_leave_different_branches(self):
        s = position(order("a", 5), card("x", attack=5),
                     counter("any", "any", armedAt=1), counter("attack", "attack", armedAt=2))
        # Attack consumes the flexible reaction, allowing the order through.
        # Order first leaves only the attack reaction and neither deals damage.
        r = solve(s)
        self.assertEqual([a["type"] for a in r["steps"]], ["attack", "order"])
        self.assertEqual(self.replay(s, r)["winner"], "my")
        bad = simulate(s, next(a for a in options(s) if a["type"] == "order"))
        self.assertEqual(solve(bad)["status"], "none")
        self.assertTrue(s["cards"][2]["armed"])
        s["cards"][3]["armedAt"] = 0
        self.assertEqual(solve(s)["status"], "none")

    def test_random_bounds_full_and_public(self):
        s = position(order("a", [1, 3, 4]), order("b", [2, 4]), hp=7)
        r = solve(s)
        self.assertEqual((r["status"], r["damage"], r["possibleDamage"]), ("unknown", 3, 7))
        self.assertFalse(r["steps"] or r["lethal"])
        self.assertTrue(r["reasons"])
        r = solve(s, "public")
        self.assertEqual(r["status"], "conditional")
        self.assertTrue(r["conditions"])
        self.assertEqual([a["outcome"] for a in r["steps"]], [4, 4])
        self.assertEqual([a["outcome"] for a in options(s) if a["card"] == "a"], [1, 3, 4])
        first = simulate(s, options(s)[0])
        self.assertEqual(first["enemy"]["hq"], 6)
        with self.assertRaises(ValueError):
            simulate(s, dict(type="order", card="a", target="hq"))
        with self.assertRaises(ValueError):
            simulate(s, dict(type="order", card="a", target="hq", outcome=2))
        s["enemy"]["hq"] = 3
        r = solve(s)
        self.assertEqual(r["status"], "confirmed")
        self.assertEqual(self.replay(s, r)["winner"], "my")
        s["enemy"]["hq"] = 10
        r = solve(s)
        self.assertEqual((r["status"], r["damage"], r["possibleDamage"]), ("none", 3, 8))

    def test_cancelled_random_order_does_not_branch(self):
        s = position(order("a", [0, 5]), counter("stop", "order"))
        r = solve(s)
        self.assertEqual((r["status"], r["possibleDamage"]), ("none", 0))

    def test_small_complete_search_against_independent_subset_oracle(self):
        # Each legal operation deals direct damage at most once in this family.
        # Brute force all subsets independently of the module's cost simulation.
        for credits, hp, op, price in product(range(5), (1, 4, 9, 15), range(3), range(3)):
            payments = [(op, 2), (1, 4), (price, 5)]
            best = max(sum(v for _, v in moves) for n in range(4) for moves in combinations(payments, n)
                       if sum(k for k, _ in moves) <= credits)
            s = position(card("a", attack=2, op=op), card("b", attack=4),
                         order("c", 5, cost=price), credits=credits, hp=hp)
            r = solve(s)
            self.assertEqual((r["damage"], r["lethal"], r["complete"]), (min(best, hp), best >= hp, True))


if __name__ == "__main__":
    unittest.main()
