"""Offline regressions at the boundary between records and the visible history."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from client.library import Library, review
from client.record import display, normalize
from client.samples import example, panel


def frame(action, state, card=None):
    return dict(id="audit-" + action, type="frame", action=action, side="enemy",
                card=card, state=deepcopy(state), label="构造记录")


def hidden_draw(redraw_known):
    """Two possible hidden shuffles, with identical public observations."""
    p = panel()
    s = deepcopy(p["events"][-1]["state"])
    seen = next(c for c in s["cards"] if c["zone"] == "support" and c["side"] == "enemy")
    deck = sorted((c for c in s["cards"] if c["zone"] == "deck" and c["side"] == "enemy"),
                  key=lambda c: c["slot"])
    seen.update(zone="deck", known=False)
    deck.insert(0 if redraw_known else 1, seen)
    for slot, card in enumerate(deck):
        card["slot"] = slot
    p["events"].append(frame("shuffle", s, seen["id"]))
    drawn = deck.pop(0)
    drawn.update(zone="hand", slot=4)
    for slot, card in enumerate(deck):
        card["slot"] = slot
    p["events"].append(frame("draw", s, drawn["id"]))
    return normalize(p)


class VisibleHistory(unittest.TestCase):
    def test_hidden_draw_cannot_point_back_to_a_public_instance(self):
        a = hidden_draw(True)
        b = hidden_draw(False)
        self.assertNotIn("issue", a)
        self.assertNotIn("issue", b)
        self.assertNotEqual(display(a, 7)["rows"][-1], display(b, 7)["rows"][-1])
        va, vb = display(a, 7, True), display(b, 7, True)
        self.assertEqual(va["rows"][-1]["ids"], [])
        self.assertEqual(va, vb)

    def test_after_concealment_reveal_uses_fresh_public_id(self):
        p = hidden_draw(True)
        s = deepcopy(p["events"][-1]["state"])
        drawn = next(c for c in s["cards"] if c["id"] == p["events"][-1]["card"])
        drawn.update(known=True, zone="support", slot=0)
        p["events"].append(frame("deploy", s, drawn["id"]))
        view = display(normalize(p), 8, True)
        ids = [c["id"] for c in view["state"]["cards"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotEqual(view["rows"][4]["ids"], view["rows"][7]["ids"])

    def test_shuffle_is_auditable_only_in_full_mode(self):
        p = normalize(example("match"))
        full = display(p, 3)["rows"][2]
        public = display(p, 3, True)["rows"][2]
        self.assertEqual(set(full["ids"]), {"m2", "m4", "m5"})
        self.assertTrue(full["changes"])
        self.assertEqual(public["ids"], [])
        self.assertNotIn("后备队", str(public))
        self.assertNotIn("集中行动", str(public))

    def test_spawned_companion_is_not_another_deployment(self):
        p = panel()
        cards = p["events"][-1]["state"]["cards"]
        source = next(c for c in cards if c["zone"] == "support" and c["side"] == "enemy")
        cards.append(dict(source, id="generated", name="额外生成", slot=1))
        record = normalize(p)
        for public in (False, True):
            shown = display(record, 5, public)
            self.assertEqual(shown["state"]["counts"]["enemy"]["support"], 2)
            self.assertEqual(len(shown["played"]), 2)
            self.assertNotIn("额外生成", [c["name"] for c in shown["played"]])

    def test_actions_after_terminal_do_not_reopen_the_match(self):
        p = example("match")
        s = deepcopy(p["events"][-1]["state"])
        s.update(winner=None)
        s["my"]["hq"] = 4
        p["events"].append(frame("turn", s))
        result = normalize(p)
        self.assertEqual(len(result["events"]), 27)
        self.assertEqual(result["issue"]["index"], 28)
        self.assertEqual(result["events"][-1]["state"]["winner"], "enemy")

    def test_one_unchanged_terminal_confirmation_allowed(self):
        p = example("match")
        final = p["events"][-1]["state"]
        marker = frame("win", final)
        p["events"].append(marker)
        result = normalize(p)
        self.assertEqual(len(result["events"]), 28)
        self.assertNotIn("issue", result)
        p["events"].append(dict(marker, id="another-win"))
        result = normalize(p)
        self.assertEqual(result["issue"]["index"], 29)
        self.assertEqual(len(result["events"]), 28)

    def test_terminal_confirmation_cannot_rewrite_the_result(self):
        p = example("match")
        marker = frame("win", p["events"][-1]["state"])
        marker["state"]["enemy"]["hq"] += 1
        p["events"].append(marker)
        result = normalize(p)
        self.assertEqual(result["issue"]["index"], 28)
        self.assertEqual(len(result["events"]), 27)

    def test_terminal_confirmation_cannot_recount_the_winning_card(self):
        p = example("match")
        marker = frame("win", p["events"][-1]["state"])
        marker["played"] = ["e3"]
        p["events"].append(marker)
        result = normalize(p)
        self.assertEqual(result["issue"]["index"], 28)
        self.assertEqual(len(display(result, 27)["played"]), 5)

    def test_kardstool_terminal_marker_keeps_the_final_state(self):
        raw = example("opening")
        final = raw["actions"][-1]["state"]
        final.update(winner_side="right", hq_left=0)
        raw["actions"].append(dict(action_id=6, player_id=2, turn_number=2,
                                   action_type="ActionEndMatch", action_data={"winner_side": "right"},
                                   state=deepcopy(final)))
        result = normalize(raw)
        self.assertNotIn("issue", result)
        self.assertEqual(len(result["events"]), 6)
        self.assertEqual(result["events"][-1]["action"], "win")
        self.assertEqual(result["events"][-1]["state"], result["events"][-2]["state"])

    def test_same_turn_victory_clears_miss_even_when_opponent_acting(self):
        p = example("match")
        p["events"] = p["events"][:24]
        s = deepcopy(p["events"][-1]["state"])
        s.update(winner="my")
        s["enemy"]["hq"] = 0
        p["events"].append(frame("win", s))
        result = normalize(p)
        self.assertNotIn("issue", result)
        self.assertEqual(review(result)["missed"], [])

    def test_invalid_frame_stops_at_previous_state_before_rendering(self):
        for key, value in (("action", []), ("played", None), ("seq", True)):
            with self.subTest(field=key):
                p = panel()
                p["events"][0][key] = value
                result = normalize(p)
                self.assertEqual(len(result["events"]), 0)
                self.assertEqual(result["issue"]["index"], 1)
                self.assertEqual(display(result, 0, True)["rows"], [])

    def test_invalid_header_returns_a_validation_error(self):
        for key, value in (("issue", "invalid"), ("version", True)):
            with self.subTest(field=key):
                p = panel()
                p[key] = value
                with self.assertRaises(ValueError):
                    normalize(p)

    def test_card_zone_and_continuous_slots_required(self):
        for key, value in (("zone", []), ("slot", 40)):
            with self.subTest(field=key):
                p = panel()
                p["initial"]["cards"][0][key] = value
                with self.assertRaises(ValueError):
                    normalize(p)

    def test_duplicate_must_preserve_json_field_types(self):
        p = panel()
        dupe = deepcopy(p["events"][0])
        dupe["state"]["cards"][0]["armed"] = 0
        p["events"].append(dupe)
        result = normalize(p)
        self.assertEqual(result["issue"]["index"], 6)
        self.assertEqual(len(result["events"]), 5)


class LocalHistory(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(folder.cleanup)
        self.db = Library(folder.name)
        self.addCleanup(self.db.close)

    def request(self, op, **kwargs):
        key, _, _, _, rev, _ = self.db.current()
        return self.db.request(dict(op=op, id=key, rev=rev, **kwargs))

    def test_duplicate_append_cannot_change_boolean_to_number(self):
        before = self.db.current()
        dupe = deepcopy(before[3]["events"][0])
        dupe["state"]["cards"][0]["armed"] = 0
        with self.assertRaises(ValueError):
            self.request("append", event=dupe)
        self.assertEqual(self.db.current(), before)

    def test_invalid_branch_index_never_executes_an_action(self):
        with self.db.db:
            self.db.create(example("match"), "match", cursor=23)
        self.request("fork")
        before = self.db.current()
        for index in (-1, 900, True):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    self.request("act", index=index)
                self.assertEqual(self.db.current(), before)

    def test_terminal_append_has_the_same_limits_as_file_import(self):
        with self.db.db:
            self.db.create(example("match"), "match", cursor=27)
        final = self.db.current()[3]["events"][-1]["state"]
        marker = frame("win", final)
        view = self.request("append", event=marker)
        self.assertEqual(view["cursor"], 28)
        self.assertEqual(len(view["played"]), 5)
        self.assertEqual(self.request("append", event=marker)["cursor"], 28)
        before = self.db.current()
        with self.assertRaises(ValueError):
            self.request("append", event=dict(marker, id="extra-terminal"))
        self.assertEqual(self.db.current(), before)


if __name__ == "__main__":
    unittest.main()
