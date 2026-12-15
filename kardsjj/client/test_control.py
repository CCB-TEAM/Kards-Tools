"""Control boundaries independent of accounts, the console installation and network."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from .control import Hub, Pilot, handle, options


END={"cmd":{"kind":"end_turn"}}
MENU={"plays":[END]}
STATE={"cards":[]}


class HandoverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.p=Pilot(20)
        self.p.observed(7)

    def request(self,op,**args):
        return dict(match=20,ownership=self.p.ownership,ticket=self.p.ticket,command=op,revision=7,**args)

    async def manual(self):
        self.p.command(self.request("manual"))
        await self.p.decide(SimpleNamespace(call=AsyncMock(return_value=MENU)),8)
        self.assertEqual(self.p.status(7,STATE,"left")["options"][0]["type"],"end")
        self.assertFalse(self.p.status(6,STATE,"left")["options"])
        return self.request("play",index=0)

    async def test_takeover_during_ai_planning_cancels_uncommitted_action(self):
        async def planning(op,action_id):
            self.p.command(self.request("manual"))
            return {"action":{"action_type":"PC"}}
        plan,ticket=await self.p.decide(SimpleNamespace(call=planning),8)
        self.assertIn("action",plan)
        self.assertFalse(self.p.commit(ticket,8))
        self.assertEqual(self.p.mode,"manual")

    async def test_pending_action_waits_for_echo_even_after_handover(self):
        cmd=await self.manual()
        self.p.command(cmd)
        engine=SimpleNamespace(call=AsyncMock(return_value={"action":{"action_type":"XActionEndOfTurn"}}))
        _,ticket=await self.p.decide(engine,8)
        engine.call.assert_awaited_once_with("plan",action_id=8,pick=END)
        self.assertTrue(self.p.commit(ticket,8))
        self.p.command(self.request("ai"))
        self.assertFalse(self.p.commit(ticket,8))
        self.assertEqual(await self.p.decide(engine,8),(None,None))
        self.p.reconnect()
        self.p.observed(7)
        self.assertTrue(self.p.status(7,STATE,"left")["pending"])
        self.p.observed(8)
        self.assertFalse(self.p.status(8,STATE,"left")["pending"])
        await self.p.decide(engine,9)
        engine.call.assert_awaited_with("plan",action_id=9)

    async def test_double_click_stale_revision_invalid_index_and_cancel(self):
        cmd=await self.manual()
        for bad in ({"revision":8},{"index":True},{"index":-1},{"index":1},{"ticket":"old"},{"match":21}):
            with self.assertRaises(ValueError):
                self.p.command({**cmd,**bad})
        self.p.command(cmd)
        with self.assertRaises(ValueError):
            self.p.command(cmd)
        ticket=self.p.ticket
        self.p.command(self.request("ai"))
        self.assertFalse(self.p.commit(ticket,8))
        self.assertIsNone(self.p.pick)
        self.p.command(self.request("manual"))
        with self.assertRaises(ValueError):
            self.p.command(cmd)

    async def test_stale_response_cannot_reopen_menu(self):
        self.p.command(self.request("manual"))
        async def refresh(op):
            self.p.observed(8)
            return MENU
        await self.p.decide(SimpleNamespace(call=refresh),8)
        self.assertIsNone(self.p.menu)

    async def test_manual_allows_bookkeeping_only_while_menu_unavailable(self):
        self.p.command(self.request("manual"))
        for kind in ("PC","XActionEndOfTurn","XActionStartOfTurn"):
            plan={"action":{"action_type":kind}}
            reply,_=await self.p.decide(SimpleNamespace(call=AsyncMock(side_effect=[None,plan])),8)
            self.assertEqual(reply,plan if kind=="XActionStartOfTurn" else None)

    async def test_rejected_selection_returns_to_manual_instead_of_falling_back_to_ai(self):
        self.p.command(await self.manual())
        self.assertEqual(await self.p.decide(SimpleNamespace(call=AsyncMock(side_effect=RuntimeError)),8),(None,None))
        self.assertEqual(self.p.mode,"manual")
        self.assertIsNone(self.p.pick)
        self.assertTrue(self.p.error)

    async def test_menu_error_does_not_stop_or_surrender(self):
        self.p.command(self.request("manual"))
        engine=SimpleNamespace(call=AsyncMock(side_effect=[RuntimeError(),MENU]))
        self.assertEqual(await self.p.decide(engine,8),(None,None))
        self.assertTrue(self.p.error)
        await self.p.decide(engine,8)
        status=self.p.status(7,STATE,"left")
        self.assertEqual(status["mode"],"manual")
        self.assertEqual(status["error"],"")
        self.assertEqual(status["options"][0]["type"],"end")

    def test_session_binding_is_unique(self):
        hub=Hub()
        with hub.attach("seat",20,SimpleNamespace()) as pilot:
            cmd=dict(seat=handle("seat"),match=20,ownership=pilot.ownership,command="manual")
            with self.assertRaises(ValueError):
                hub.command({**cmd,"seat":handle("other")})
            hub.command(cmd)
            with self.assertRaises(ValueError):
                hub.command(cmd)
        self.assertIsNone(hub.lookup(handle("seat"),20))
        with hub.attach("seat",20,SimpleNamespace()):
            with self.assertRaises(ValueError):
                hub.command(cmd)

    def test_right_side_hqs_choices_and_deployment(self):
        state={"active":"my","my":{"hqSlot":0},"cards":[{"id":"45","kind":"unit","name":"步兵"}]}
        choices=[dict(cmd=dict(kind="deploy",card_id=45,target_id=1,second_target_id=41),slot=i,choice=i,cost=1)
                 for i in range(2)]
        before,after=options(choices,[],state,"right")
        self.assertEqual((before["target"],before["target2"]),("hq","own-hq"))
        self.assertIn("选项 1 → 敌方总部 → 我方总部",before["label"])
        self.assertEqual(after["choice"],1)
        self.assertTrue(before["beforeHq"])
        self.assertFalse(after["beforeHq"])
