"""Reference checks for the constructed 27-frame match."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from client.analysis import options, simulate, solve
from client.fixtures.build_match import build
from client.library import Library, state_at
from client.record import display, normalize
from client.samples import example


def instance(pack, step, uid):
    return next(c for c in state_at(pack, step)["cards"] if c["id"] == uid)


class ConstructedMatch(unittest.TestCase):
    def setUp(self):
        self.pack = normalize(example("match"))
        self.assertNotIn("issue", self.pack)
        self.decision = state_at(self.pack, 23)

    def test_fixture_matches_builder_and_slots(self):
        self.assertEqual(self.pack, build())
        self.assertEqual(len(self.pack["events"]), 27)
        for index in range(28):
            state = state_at(self.pack, index)
            self.assertEqual(bool(state.get("analysisReady")), index == 23)
            self.assertEqual(state["winner"], "enemy" if index == 27 else None)
            groups = {}
            for card in state["cards"]:
                groups.setdefault((card["side"], card["zone"]), []).append(card["slot"])
            for slots in groups.values():
                self.assertEqual(sorted(slots), list(range(len(slots))))
            if index == 23:
                self.assertEqual(state["analysisHandCounts"],
                                 {side: len(groups[side, "hand"]) for side in ("my", "enemy")})

    def test_distinct_instances_and_lineage(self):
        p = self.pack
        self.assertEqual(instance(p, 0, "m1")["name"], instance(p, 0, "m2")["name"])
        self.assertEqual(instance(p, 1, "m2")["zone"], "deck")
        self.assertEqual(instance(p, 3, "m4")["slot"], 0)
        self.assertEqual(instance(p, 6, "g1")["kind"], "unit")
        self.assertEqual(instance(p, 9, "g1")["kind"], "order")
        self.assertEqual(instance(p, 10, "g1")["zone"], "discard")
        self.assertEqual([instance(p, i, "c1")["cost"] for i in (7, 8)], [2, 1])
        taken = instance(p, 17, "c1")
        self.assertEqual((taken["origin"], taken["owner"], taken["side"]), ("m1", "my", "enemy"))
        self.assertEqual(display(p, 16)["state"]["front"], "enemy")
        self.assertIsNone(display(p, 18)["state"]["front"])
        for public in (False, True):
            plays = display(p, 27, public)["played"]
            self.assertEqual([c["step"] for c in plays if c["name"] == "联络队"], [15, 19])

    def test_hidden_counter_and_future_not_revealed(self):
        public = display(self.pack, 23, True)
        text = json.dumps(public, ensure_ascii=False)
        self.assertNotIn("阻断", text)
        self.assertNotIn("决胜时刻", text)
        self.assertEqual(public["state"]["counts"]["enemy"]["hidden_hand"], 3)
        self.assertEqual(display(self.pack, 23)["state"]["counts"]["enemy"]["armed"], 1)
        report = solve(self.decision, "public")
        self.assertEqual(report["status"], "conditional")
        self.assertFalse(report["lethal"])
        self.assertNotIn("阻断", json.dumps(report, ensure_ascii=False))

    def test_verified_line_and_actual_loss_are_independent(self):
        s = self.decision
        original = deepcopy(s)
        report = solve(s)
        self.assertEqual(report["status"], "confirmed")
        self.assertTrue(report["verified"] and report["complete"])
        self.assertEqual(report["damage"], 5)
        self.assertEqual(len(report["steps"]), 4)
        self.assertEqual([step["card"] for step in report["steps"] if step.get("counter")], ["m3"])
        for step in report["steps"]:
            s = simulate(s, step)
        self.assertEqual((s["winner"], s["enemy"]["hq"], s["my"]["credits"]), ("my", 0, 0))
        self.assertEqual(original, self.decision)
        actual = self.pack["events"][23]
        self.assertEqual((actual["side"], actual["action"]), ("my", "end"))
        self.assertEqual(state_at(self.pack, 27)["winner"], "enemy")

    def test_unpruned_search_exhausts_all_maximal_sequences(self):
        def walk(s):
            actions = options(s)
            if not actions:
                yield s["enemy"]["hq"]
            for a in actions:
                yield from walk(simulate(s, a))

        branches = {a["card"]: list(walk(simulate(self.decision, a))) for a in options(self.decision)}
        self.assertEqual(sum(len(x) for x in branches.values()), 36)
        self.assertEqual(sum(x.count(0) for x in branches.values()), 6)
        self.assertEqual(min(branches["m4"]), 1)
        self.assertEqual(min(branches["m3"]), 0)

    def test_tampered_frame_preserves_previous_evidence(self):
        broken = example("match")
        instance(broken, 23, "e2")["armed"] = False
        record = normalize(broken)
        self.assertEqual(record["issue"]["index"], 23)
        self.assertEqual(len(record["events"]), 22)
        self.assertFalse(state_at(record, 22).get("analysisReady"))

    def test_persistent_branch_does_not_replace_the_record(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            db = Library(folder)
            try:
                with db.db:
                    original = db.create(self.pack, "match", cursor=23)
                view = db.request({"op": "read"})
                view = db.request(dict(op="fork", id=view["id"], rev=view["rev"]))
                branch = view["id"]
                for step in solve(self.decision)["steps"]:
                    state = state_at(db.current()[3], view["cursor"])
                    index = next(i for i, a in enumerate(options(state))
                                 if all(a.get(k) == step.get(k) for k in ("type", "card", "target", "slot")))
                    view = db.request(dict(op="act", id=branch, rev=view["rev"], index=index))
                self.assertEqual(view["state"]["winner"], "my")
            finally:
                db.close()
            db = Library(folder)
            try:
                self.assertEqual(db.current()[0], branch)
                self.assertEqual(state_at(db.current()[3], 27)["winner"], "my")
                self.assertEqual(state_at(db.current()[3], 23), self.decision)
                view = db.request({"op": "read"})
                db.request(dict(op="open", key=original, id=branch, rev=view["rev"]))
                self.assertEqual(db.current()[3], self.pack)
                self.assertEqual(state_at(db.current()[3], 27)["winner"], "enemy")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
