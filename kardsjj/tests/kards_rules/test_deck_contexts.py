"""Independent deck ordering, physical identity, real cost and overflow tests."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_veteran_profiles import _profile
from kards_rules import alignment, deck_contexts as deck, inventory
from kards_rules.deck_contexts import _driver, evidence, fixtures as fx, receipts, selection, states
from kards_rules.storage import digest


KERNEL = bool(shutil.which("dotnet") and (alignment.HOME/"KLink.Bot").is_dir())
REPORT = ROOT/"data/kards-rules/27198077/27198077-28e5f3e1c0b9a87a767e/report.json"


def populated():
    data = dict(definitions={"one": dict(stats=dict(kind="order", faction="USA"), keywords=[]),
                             "second": dict(stats=dict(kind="tank", faction="Soviet"), keywords=["Covert"])},
                labels={"one": [], "second": ["subtype.example"]})
    state = dict(battle=[77, 42, 66, 13, 57, 94], deck=[13, 77, 66, 57], units=[
        dict(id=k, name="one" if k != 57 else "second", zone=2 if k == 42 else 3 if k == 94 else 1,
             owner=2 if k == 42 else 1, cost=4 if k == 13 else 1)
        for k in (77, 42, 66, 13, 57, 94)])
    return state, data


class IndependentSelection(unittest.TestCase):
    def test_deck_slot_order_is_distinct_from_creation_order(self):
        state, data = populated()
        for order, expected in (("battle", [77, 66, 13]), ("slot", [13, 77, 66])):
            self.assertEqual(expected, selection.eligible(dict(family="order", order=order), state, 1, data))
            self.assertEqual(expected, selection.eligible(dict(family="name", value="one", order=order), state, 1, data))
        self.assertEqual([77, 66], selection.eligible(dict(family="threshold", threshold=57, order="battle"),
                                                      state, 1, data))

    def test_keep_first_cheapest_physical_copy(self):
        state, _ = populated()
        for ids in ([13, 77, 66], [13, 66, 77]):
            best, comparisons = selection.minimum(state, ids)
            self.assertEqual(ids[1], best)
            self.assertEqual([(ids[1], 1), (13, 4), (ids[2], 1), (ids[1], 1)], comparisons)
        self.assertEqual((None, []), selection.minimum(state, []))

    def test_filters_check_live_ownership_and_explicit_tag_source(self):
        state, data = populated()
        for family, value in (("unit", None), ("covert", None), ("faction", "Soviet"), ("tag", "subtype.example")):
            predicate = dict(family=family, value=value, order="battle")
            self.assertEqual([57], selection.eligible(predicate, state, 1, data))
        data["labels"].pop("second")
        with self.assertRaises(KeyError):
            selection.eligible(predicate, state, 1, data)
        data["opaque"] = {"one": {"customName1": "unknown"}}
        with self.assertRaisesRegex(ValueError, "unresolved_random_preference"):
            selection.eligible(dict(family="order", order="slot"), state, 1, data)

    def test_direct_draw_refuses_unrelated_ids_and_full_hand_burns_the_selected_copy(self):
        s = dict(deck=[12, 27], enemy_deck=[70], units=[
            dict(id=i, name="duplicate", owner=1, zone=1, slot=j, card_seen=False) for j, i in enumerate((12, 27))
        ]+[dict(id=i, owner=1, zone=3, slot=i) for i in range(9)])
        row = dict(scene=dict(owner=1))
        actions = []
        obs, got = states._draw(s, row, 1, 27, actions, selected=True, seen=True, position=35)
        self.assertIsNone(got)
        self.assertTrue(obs["same"] and obs["after"]["visible"])
        self.assertEqual(8, obs["after"]["location"])
        self.assertEqual([12], s["deck"])
        self.assertEqual(1, actions[0]["values"][-1]["value"])
        with self.assertRaisesRegex(ValueError, "nonmember_draw"):
            states._draw(s, row, 1, 27, actions, selected=True, seen=True, position=36)

    def test_only_trace_offset_can_differ_in_automatic_draws(self):
        def controls(pos, uid):
            return evidence._ordinary_draws(dict(controls=[dict(start=pos, end=pos, actual=uid)]), dict(end=pos))
        self.assertEqual(controls(30, 71), controls(1, 71))
        self.assertNotEqual(controls(30, 71), controls(1, 70))


def synthetic():
    n, other = "card_unit_deck_synthetic", "card_unit_same_physical"
    profile = _profile(n)
    second = _profile(other)
    args = [dict(var="cardID", scope="instance"), {"int": 67}, dict(var="side", scope="instance"), {"bool": True}]
    pg = dict(steps=[dict(i=10, bo=10, op="call", fn=fx.DRAW, recv=dict(var="cardFunction", scope="instance"),
                          args=args, outs=[]), dict(i=40, bo=40, op="return")], entrypoints={fx.PLAY: 10})
    programs = {n: pg}
    data = dict(staged=programs, programs=programs, definitions={n: profile, other: second},
                predicates={n: dict(pc=10, seen=True, event=fx.PLAY)})
    card = lambda k, zone, slot: dict(id=k, name=other, player=1, zone=zone, slot=slot)
    scene = dict(name=n, event=fx.PLAY, owner=1, enabled=True, pack="normal", mode="deck", ending=1,
                 zone="hand", amount=0, stimulus="ordinary", slots=2, dealer=0, receiver=0, dealing=None,
                 receiving=None, choice=-1, adjacent=0, opposing=10, warmup=0, witness=other, tag=None,
                 entities=[card(67, "deck", 1), card(21, "deck", 0), card(30, "hand", 0),
                           dict(id=31, name=n, player=1, zone="hand", slot=1)])
    return data, scene


@unittest.skipUnless(KERNEL, "requires independent offline KLink")
class RealDeck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, scene = synthetic()
        cls.scenes = [scene, dict(scene, enabled=False), dict(scene, pack="short", slots=1), dict(scene, owner=2)]
        batches, cls.signature = _driver.invoke(alignment.HOME, 919, list(cls.data["definitions"].values()),
                                                cls.scenes, cls.data["staged"])
        cls.rows = batches[0]["cases"]
        cls.repeat = digest(cls.rows) == digest(batches[1]["cases"])

    def check(self, index, mutate=None):
        row = deepcopy(self.rows[index])
        if mutate:
            mutate(row)
        w = receipts.inspect(row, self.scenes[index], self.data)
        plans = [dict(position=w["start"]+1, id=67)] if index in (0, 3) else []
        return states.settle(row, w, self.data, 919, plans)

    def test_direct_draw_pays_credits_preserves_other_copy_and_rejects_short_payment(self):
        self.assertEqual(_driver.signature(alignment.HOME), self.signature)
        self.assertTrue(self.repeat)
        for index in (0, 3):
            got = self.check(index)
            self.assertEqual(2, got["cost"])
            self.assertEqual([21], got["physical"][0]["after"]["deck"])
            self.assertEqual([30, 67], got["physical"][0]["after"]["hand"])
            self.assertTrue(got["physical"][0]["same"])
        self.assertEqual(2, self.check(1)["cost"])
        self.assertEqual(0, self.check(2)["cost"])
        self.assertFalse(self.rows[2]["acted"])
        self.assertEqual(self.rows[2]["initial"], self.rows[2]["after"])

    def test_effect_is_rejected_if_any_physical_witness_is_wrong(self):
        for change in (lambda r: r["draw_checks"][0].update(same=False),
                       lambda r: r["draw_checks"][0].update(requested=21),
                       lambda r: r["draw_checks"][0]["after"].update(hand=[30, 21]),
                       lambda r: r["movements"][-1]["values"][-1].update(value=1),
                       lambda r: r["windows"][0]["before"].update(credits=3),
                       lambda r: r["receipts"][0].update(result=21),
                       lambda r: r["after"].update(deck=[]),
                       lambda r: r["calls"].append("unsupported()"),
                       lambda r: r.update(stop_further_actions=True)):
            with self.assertRaises(ValueError):
                self.check(0, change)


@unittest.skipUnless(KERNEL and REPORT.is_file() and inventory.STEAM.exists(), "requires matching local snapshot")
class DeckSnapshot(unittest.TestCase):
    def test_recompile_and_replay_all_specific_draw_sites(self):
        snapshot = json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM) != snapshot["build"]:
            raise unittest.SkipTest("client changed after the archived run")
        original = digest(snapshot["cards"])
        result = deck.observe(snapshot["cards"], snapshot["catalog"], snapshot["helpers"], seed=27198077)
        self.assertEqual(original, digest(snapshot["cards"]))
        self.assertEqual(result["driver_sha256"], deck.context_info()["driver_sha256"])
        self.assertEqual(result["summary"], deck.summary(result))
        summary = result["summary"]
        self.assertEqual(15, summary["effect_cards"])
        self.assertEqual(14, summary["same_name"])
        self.assertEqual(198, summary["cases"])
        self.assertEqual(108, summary["accepted"])
        self.assertEqual(54, summary["mirrors"])
        self.assertEqual(80, summary["negative"])
        self.assertEqual(116, summary["physical"])
        self.assertEqual(12, summary["burned"])
        self.assertEqual(18, summary["denied"])
        self.assertEqual(30, summary["full"])
        self.assertEqual(30, summary["empty"])
        self.assertEqual(3, summary["inferred_tags"])
        self.assertEqual({}, summary["issues"])
        self.assertEqual(digest(result["groups"]), "6d1bba69b1738d59387272042120933301ac940036c8b4336cc6a4220110bc6b")
        name = "card_unit_2nd_west_africa"
        group = result["groups"][name]
        self.assertEqual([2, 3], result["overrides"][name]["current"])
        self.assertEqual([1, 2], result["overrides"][name]["previous"])
        self.assertEqual("minimum", group["predicate"]["family"])
        self.assertEqual(1106, group["predicate"]["pc"])
        self.assertEqual(fx.PLAY, group["predicate"]["event"])
        self.assertEqual(73, group["identities"]["normal"])
        self.assertEqual(61, group["identities"]["reversed"])
        for x in group["samples"]:
            pack = x["scene"]["pack"]
            if pack == "chain":
                self.assertEqual([7012, 61], x["settlement"]["received"])
            self.assertEqual(0 if pack == "short" else 2, x["settlement"]["cost"])
        for mutation in (lambda g: g["samples"].pop(),
                         lambda g: g["samples"][0].update(mirror_basis="different"),
                         lambda g: g["samples"][0].update(complete=False),
                         lambda g: g["samples"][0]["settlement"]["received"].clear()):
            altered = deepcopy(group)
            mutation(altered)
            evidence.pair(altered)
            self.assertFalse(altered["accepted"])
            self.assertTrue(altered["issues"])
        for g in result["groups"].values():
            self.assertFalse(g["eligible"] or g["effect_verified"] or g["output_verified"])
            self.assertTrue(g["accepted"])
            for r in g["samples"]:
                self.assertTrue(r["complete"] and not r["issues"])
                if r["accepted"]:
                    self.assertTrue(r["settlement"]["received"])
                    self.assertTrue(r["difference"]["final_vs_control"])
                    self.assertTrue(r["difference"]["in_window"])
                    self.assertTrue(r["transition_observed"])
                    self.assertFalse(r["effect_verified"] or r["output_verified"] or r["eligible"])


if __name__ == "__main__":
    unittest.main()
