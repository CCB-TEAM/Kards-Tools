"""Run from the KardsJJ root with python -B -m unittest client.sources.test_kardstool."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from client.sources import convert, ImportIssue


def demo():
    return json.loads(Path(__file__).with_name("kardstool-demo.json").read_text("utf-8"))


class KardsToolTest(unittest.TestCase):
    def check_issue(self, raw, index, text):
        with self.assertRaisesRegex(ImportIssue, text) as err:
            convert(raw)
        issue = err.exception
        self.assertEqual(index, issue.index)
        if index:
            self.assertEqual(index - 1, len(issue.partial["events"]))
        else:
            self.assertIsNone(issue.partial)
        return issue

    def test_two_sides_follow_order_and_keep_same_name_instances(self):
        record = convert(demo())
        self.assertEqual(record["source"], "kardstool")
        initial, frames = record["initial"], record["events"]
        self.assertEqual([c["id"] for c in initial["cards"]], ["11", "12", "21", "22"])
        self.assertEqual(initial["cards"][0]["key"], initial["cards"][1]["key"])
        self.assertEqual([c["slot"] for c in initial["cards"]], [0] * 4)
        self.assertEqual([e["action"] for e in frames], ["turn", "deploy", "end", "turn", "deploy"])
        self.assertEqual([e.get("card") for e in frames], [None, "12", None, None, "21"])
        states = [initial] + [e["state"] for e in frames]
        for side, counts, fees in [("my", [1, 2, 1, 1, 1, 1], [0, 1, 0, 0, 0, 0]),
                                   ("enemy", [1, 1, 1, 1, 2, 1], [0, 0, 0, 0, 1, 0])]:
            self.assertEqual([sum(c["side"] == side and c["zone"] == "hand" for c in s["cards"])
                              for s in states], counts)
            self.assertEqual([s[side]["credits"] for s in states], fees)
        self.assertEqual([c["known"] for c in states[-1]["cards"]], [False, True, True, False])

    def test_opening_only_and_right_perspective(self):
        raw = demo()
        raw.update(actions=[], perspective="right")
        record = convert(raw)
        self.assertEqual(record["events"], [])
        self.assertEqual(record["initial"]["active"], "enemy")
        self.assertEqual(record["initial"]["my"]["nation"], "法国")

    def test_input_unchanged_and_no_user_metadata(self):
        raw = demo()
        raw["starting_data"]["left_player_name"] = "outside-field"
        raw["actions"][1]["action_data"]["extra"] = "outside-field"
        old = deepcopy(raw)
        record = convert(raw)
        self.assertNotIn("outside-field", json.dumps(record))
        record["events"][0]["state"]["cards"][0]["tags"].append("changed")
        self.assertEqual(raw, old)

    def test_summary_is_not_a_complete_game(self):
        for row in [{"phase": "observe", "turn": 1, "action_id": 1}, {"result": "win"}]:
            self.check_issue(row, 0, "摘要日志")
        raw = demo()
        raw["actions"][1].pop("action_data")
        raw["actions"][1]["action_data_keys"] = ["0", "1"]
        self.check_issue(raw, 2, "action_data")

    def test_opening_incomplete_or_duplicate(self):
        raw = demo()
        raw["starting_data"]["deck_left"].clear()
        self.check_issue(raw, 0, "起手牌或牌库")
        raw = demo()
        raw["starting_data"]["deck_right"][0]["card_id"] = 11
        self.check_issue(raw, 0, "实例编号重复")
        raw = demo()
        raw["starting_data"]["deck_right"][0]["location_number"] = 2
        self.check_issue(raw, 0, "序号错误")
        raw = demo()
        raw["starting_data"]["deck_left"][0].pop("known")
        self.check_issue(raw, 0, "known")

    def test_idempotent_retransmission_and_conflict(self):
        raw = demo()
        original = convert(raw)
        raw["actions"].append(deepcopy(raw["actions"][1]))
        self.assertEqual(convert(raw), original)
        raw["actions"][-1]["state"]["hq_left"] = 19
        issue = self.check_issue(raw, 6, "冲突")
        self.assertEqual(issue.partial, original)

    def test_return_and_replay_use_different_action_ids(self):
        raw = demo()
        state = deepcopy(raw["actions"][-1]["state"])
        state["cards"][2].update(location="hand_right", location_number=0)
        state["cards"][3].update(location="board_hqright", location_number=0, known=True)
        raw["actions"].append(dict(action_id=6, player_id=2, turn_number=2, state=state,
                                   action_type="PC", action_data={"0": "22", "1": "0", "2": "21"}))
        again = deepcopy(state)
        again["cards"][2].update(location="board_hqright", location_number=1)
        raw["actions"].append(dict(action_id=7, player_id=2, turn_number=2, state=again,
                                   action_type="PC", action_data={"0": "21", "1": "1"}))
        events = convert(raw)["events"]
        self.assertEqual([e["card"] for e in events[-3:]], ["21", "22", "21"])
        self.assertEqual(events[-2]["params"]["targetCardID"], 21)

    def test_parameters_and_turn_boundary(self):
        raw = demo()
        raw["actions"][1]["action_data"]["cardID"] = 11
        self.check_issue(raw, 2, "cardID")
        raw = demo()
        raw["actions"][1]["action_data"]["2"] = "9876"
        self.check_issue(raw, 2, "目标")
        raw = demo()
        raw["actions"][1]["action_type"] = "XActionStartOfTurn"
        self.check_issue(raw, 2, "重复或缺失")

    def test_stop_at_first_bad_action(self):
        raw = demo()
        raw["actions"].pop(2)
        self.check_issue(raw, 3, "不连续")
        raw = demo()
        raw["actions"][2].pop("state")
        raw["actions"][3]["action_type"] = "Unknown"
        issue = self.check_issue(raw, 3, "state")
        self.assertEqual(issue.partial["events"], convert(demo())["events"][:2])
        raw = demo()
        raw["actions"][3]["action_type"] = "Unknown"
        self.check_issue(raw, 4, "不支持")

    def test_bad_actor_turn_and_id(self):
        raw = demo()
        raw["actions"][1]["player_id"] = 2
        self.check_issue(raw, 2, "行动方")
        raw = demo()
        raw["actions"][1]["turn_number"] = 2
        self.check_issue(raw, 2, "回合编号")
        raw = demo()
        raw["actions"][0]["action_id"] = True
        self.check_issue(raw, 1, "action_id")

    def test_missing_or_replaced_instance(self):
        raw = demo()
        raw["actions"][1]["state"]["cards"].pop()
        self.check_issue(raw, 2, "缺失已有实例")
        raw = demo()
        raw["actions"][1]["state"]["cards"][1]["originalSide"] = "right"
        self.check_issue(raw, 2, "原始归属")
        raw = demo()
        raw["actions"][1]["state"]["cards"][1]["card_id"] = 2
        self.check_issue(raw, 2, "实例编号重复")
        raw = demo()
        raw["actions"][0]["state"]["cards"][1]["location_number"] = 0
        self.check_issue(raw, 1, "位置重复")

    def test_control_transfer_and_generated_instance(self):
        raw = demo()
        cards = raw["actions"][-1]["state"]["cards"]
        cards[1].update(side="right", location="Board_HQright", location_number=1)
        cards.append(dict(cards[3], card_id=23, location_number=1))
        result = convert(raw)["events"][-1]["state"]["cards"]
        self.assertEqual((result[1]["side"], result[1]["owner"]), ("enemy", "my"))
        self.assertEqual(result[-1]["id"], "23")

    def test_terminal_winner(self):
        raw = demo()
        final = dict(raw["actions"][-1]["state"], winner_side="right")
        raw["actions"].append(dict(action_id=6, player_id=2, turn_number=2, state=final,
                                   action_type="ActionEndMatch", action_data={"winner_side": "right"}))
        self.assertEqual(convert(raw)["events"][-1]["state"]["winner"], "enemy")
        final["winner_side"] = "left"
        self.check_issue(raw, 6, "终局胜负")


if __name__ == "__main__":
    unittest.main()
