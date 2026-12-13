import json
import unittest
from unittest.mock import patch

from kards_tools import afk_manager as manager
from kards_tools.routes import api_afk_battle


class BattleViewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        workers = {"one": {"currentMatchId": 7, "status": "running"},
                   "two": {"currentMatchId": 9, "status": "running"}}
        for name, value in (("_workers", workers), ("_boards", {})):
            mock = patch.object(manager, name, value)
            mock.start()
            self.addCleanup(mock.stop)

    def publish(self, action_id, match=7):
        manager._publish_board("one", match,
            board={"turn": 5, "cards": [{"id": 42, "hidden": True, "side": "right"}]},
            action_id=action_id, actor="right", kind="PC", source="42",
            target="1", code="private_card_code")

    async def test_bounded_history_hides_covert_card_and_separates_accounts(self):
        for n in range(1, 30):
            self.publish(n)
        self.publish(10)
        response = await api_afk_battle("one")
        snapshot = json.loads(response.body)["snapshot"]
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(snapshot["revision"], 29)
        self.assertEqual(len(snapshot["events"]), 20)
        self.assertNotIn(b"private_card_code", response.body)
        self.assertIsNone(manager.get_battle_view("two")["snapshot"])
        self.assertNotIn("cards", manager._workers["one"])

    async def test_new_match_rejects_previous_snapshot(self):
        self.publish(10)
        manager._update_worker("one", currentMatchId=11)
        self.publish(11)
        self.assertIsNone(manager.get_battle_view("one")["snapshot"])
        self.publish(1, 11)
        self.assertEqual(manager.get_battle_view("one")["snapshot"]["revision"], 1)
        manager._update_worker("one", currentMatchId=None)
        self.assertIsNone(manager.get_battle_view("one")["snapshot"])
