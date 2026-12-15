"""Integration checks for the local pinned library and saved tracker fixtures."""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from client.analysis import solve
from client.klink import crosscheck
from client.klink.export_frames import HERE, DEFAULT_HOME, check_input, compile_driver, demo, export
from client.record import display, normalize


HOME = Path(os.environ.get("KARDS_KLINK_HOME", DEFAULT_HOME))


def card(state, uid):
    return next(c for c in state["cards"] if c["id"] == str(uid))


class FixtureTests(unittest.TestCase):
    def test_board_effects(self):
        record = normalize(json.loads((HERE / "example.json").read_bytes()))
        for public in (False, True):
            cards = display(record, 16, public)["state"]["cards"]
            units = [c for c in cards if c["zone"] in ("support", "front")]
            self.assertEqual(sorted((c["key"], c["effectType"], c["armor"]) for c in units),
                             [("card_unit_111th_indian_brigade", 13, 0),
                              ("card_unit_4_pioneer", 0, 0), ("card_unit_4_pioneer", 0, 0)])
            if public:
                self.assertFalse(any(c["zone"] == "deck" or
                                     c["side"] == "enemy" and not c["known"] for c in cards))

    def test_saved_replay(self):
        record = normalize(json.loads((HERE / "example.json").read_bytes()))
        self.assertNotIn("issue", record)
        frames = [record["initial"], *(e["state"] for e in record["events"])]
        self.assertEqual(len(frames), 17)
        for state in frames:
            self.assertNotIn("analysisReady", state)
            self.assertEqual(len(state["cards"]), 17)
            self.assertTrue(all(c.get("catalogId") for c in state["cards"]))
            groups = defaultdict(list)
            for c in state["cards"]:
                groups[c["side"], c["zone"]].append(c["slot"])
            for slots in groups.values():
                self.assertEqual(sorted(slots), list(range(len(slots))))
        self.assertEqual(card(frames[0], 47)["zone"], "deck")
        self.assertEqual(card(frames[3], 47)["zone"], "hand")
        self.assertEqual(card(frames[6], 6)["zone"], "hand")
        self.assertEqual(card(frames[8], 2)["zone"], "front")
        self.assertEqual(card(frames[8], 2)["moves"], 0)
        self.assertEqual(card(frames[9], 3)["zone"], "hand")
        self.assertTrue(card(frames[9], 3)["armed"])
        self.assertFalse(card(frames[9], 3)["known"])
        self.assertFalse(card(frames[12], 3)["armed"])
        self.assertEqual(card(frames[12], 3)["zone"], "discard")
        self.assertEqual(card(frames[12], 43)["zone"], "discard")
        self.assertEqual(card(frames[12], 42)["zone"], "support")
        self.assertEqual(frames[15]["enemy"]["hq"], 19)
        self.assertEqual(card(frames[15], 2)["defense"], 3)
        self.assertEqual(card(frames[16], 2)["defense"], 4)
        self.assertEqual(Counter(c["id"] for c in display(record, 16)["played"]),
                         Counter(["2", "42", "43", "3", "5"]))

    def test_saved_search(self):
        record = normalize(json.loads((HERE / "attack.json").read_bytes()))
        self.assertNotIn("issue", record)
        for mode in ("full", "public"):
            result = solve(record["initial"], mode)
            self.assertEqual((result["status"], result["damage"], len(result["steps"])), ("confirmed", 5, 3))

    def test_integrity(self):
        record = json.loads((HERE / "example.json").read_bytes())
        record["events"][11]["state"]["enemy"]["hq"] -= 1
        self.assertEqual(normalize(record)["issue"]["index"], 12)

    def test_malformed_opening(self):
        s, a = demo()
        s["starting_info"]["match_and_starting_data"]["starting_data"]["deck_left"][0]["card_id"] = 2
        with self.assertRaisesRegex(ValueError, "编号"):
            check_input(s, a["actions"])

    def test_rejected_actions(self):
        for kind in ("XActionCheat", "XActionStartOfTurn", "unknown"):
            s, a = demo()
            a["actions"][1]["action_type"] = kind
            with self.assertRaisesRegex(ValueError, "动作 2 "):
                check_input(s, a["actions"])


@unittest.skipUnless((HOME / "Trial/bin/Release/net10.0/KLink.Bot.dll").is_file(), "本机离线 KLink 未安装")
class KernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="KardsJJ-Frames-Test-")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.driver = compile_driver(cls.root, HOME)

    def test_reproduce(self):
        actual = export(self.root, self.driver, *demo(), is_demo=True)
        self.assertEqual(actual, json.loads((HERE / "example.json").read_bytes()))

    def test_right_view(self):
        record = normalize(export(self.root, self.driver, *demo(), "right"))
        self.assertNotIn("issue", record)
        self.assertEqual(record["initial"]["my"]["nation"], "英国")
        self.assertEqual(record["events"][14]["state"]["my"]["hq"], 19)
        self.assertNotIn("无心漫谈", json.dumps(display(record, 9, True), ensure_ascii=False))
        self.assertIn("无心漫谈", json.dumps(display(record, 12, True), ensure_ascii=False))

    def test_injection_rejected(self):
        s, a = demo()
        a["actions"][1]["action_data"]["0"] = "7"
        with self.assertRaisesRegex(ValueError, "动作 2 补入手牌"):
            export(self.root, self.driver, s, a)

    def test_position_mismatch(self):
        s, a = demo()
        a["actions"][1]["action_data"]["1"] = "0"
        with self.assertRaisesRegex(ValueError, "动作 2 部署位置"):
            export(self.root, self.driver, s, a)

    def test_hq_mismatch(self):
        s, a = demo()
        for action in a["actions"]:
            action["action_data"]["84"] = "20"
        with self.assertRaisesRegex(ValueError, "动作 16 发生偏差"):
            export(self.root, self.driver, s, a)

    def test_solver_crosscheck(self):
        result, example = crosscheck.run(self.root, self.driver)
        self.assertEqual(result["boards"], 504)
        self.assertEqual(result["lethal"], 142)
        self.assertEqual(result["nonlethal"], 362)
        self.assertEqual(example, json.loads((HERE / "attack.json").read_bytes()))


if __name__ == "__main__":
    unittest.main()
