import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from .control.policy import Sessions
from .control import Hub
from .admin import dispatch


class PolicyTests(TestCase):
    def setUp(self):
        self.now = 0
        self.s = Sessions(clock=lambda: self.now)

    def start(self, mode="single", limit=0, after="pause", key="a"):
        plan = dict(mode=mode, limit=limit, after={key:after}, revisions={key:""},queue="casual",picks={key:["a"*64]})
        self.s.queue(key,"owner","japan",plan)
        self.s.grant(key)
        return plan

    def row(self, key="a"):
        return self.s.view()[key]

    def resume(self):
        self.s.queue("a","owner","japan",dict(resume=True, revisions={"a":self.row()["revision"]}))
        self.s.grant("a")

    def test_missing_plan_does_not_start_and_single_stops(self):
        with self.assertRaises(ValueError):
            self.s.queue("a","owner","japan")
        self.start()
        self.assertFalse(self.s.settled("a",1,True))
        self.assertEqual(self.row()["status"],"complete")
        self.assertEqual(self.row()["after"],"pause")
        self.assertNotIn("owner",self.row())

    def test_final_controller_and_independent_assignments(self):
        from types import SimpleNamespace
        self.start("games",3)
        self.start("continuous",after="continue",key="b")
        self.start("continuous",after="end",key="c")
        hub = Hub()
        for key in "abc":
            with hub.attach(key,1,SimpleNamespace()) as pilot:
                pilot.command(dict(match=1,command="manual",ownership=pilot.ownership))
                if key=="a":
                    pilot.command(dict(match=1,command="ai",ownership=pilot.ownership))
            self.s.settled(key,1,pilot.mode=="manual")
        self.assertEqual([self.row(k)["status"] for k in "abc"],["running","running","ended"])
        self.assertFalse(self.s.settled("a",2,True))
        self.assertEqual(self.row()["status"],"paused")
        self.assertEqual(self.row("b")["completed"],1)
        self.resume()
        self.assertFalse(self.s.settled("a",3,True))
        self.assertEqual(self.row()["completed"],3)
        self.assertEqual(self.row()["status"],"complete")

    def test_no_time_charged_for_queue_or_pause(self):
        self.s.queue("a","owner","japan",dict(mode="minutes",limit=1,revisions={"a":""},queue="casual",picks={"a":["a"*64]}))
        self.now=150
        self.s.grant("a")
        self.now+=22.25
        self.assertFalse(self.s.settled("a",1,True))
        self.now+=100
        self.assertEqual(self.row()["seconds"],38)
        self.resume()
        self.now+=37.74
        self.assertFalse(self.s.done("a"))
        self.now+=0.02
        self.assertTrue(self.s.done("a"))
        self.assertEqual(self.row()["status"],"running")
        self.assertFalse(self.s.settled("a",2,True))
        self.assertEqual(self.row()["status"],"complete")
        self.assertEqual(self.row()["seconds"],0)

    def test_expiry_between_games(self):
        self.start("minutes",1)
        self.s.settled("a",2,False)
        self.now=60
        self.assertTrue(self.s.done("a"))
        self.s.release("a")
        self.assertEqual(self.row()["status"],"complete")

    def test_drain_with_stale_request(self):
        self.start("continuous")
        rev=self.row()["revision"]
        self.s.change("a",rev,"after","continue")
        with self.assertRaises(ValueError):
            self.s.change("a",rev,"end")
        self.assertTrue(self.s.settled("a",8,True))
        self.s.change("a",self.row()["revision"],"end")
        self.assertTrue(self.s.done("a"))
        self.assertFalse(self.s.settled("a",9,False))
        self.assertEqual(self.row()["status"],"ended")
        self.assertEqual(self.row()["completed"],2)

    def test_no_duplicate_or_failed_match(self):
        self.start("games",4)
        self.assertTrue(self.s.settled("a",1,False))
        with self.assertRaises(ValueError):
            self.s.settled("a",1,False)
        self.s.release("a",error=True)
        self.assertEqual(self.row()["completed"],1)
        self.assertEqual(self.row()["status"],"error")

    def test_validation_and_stale_start(self):
        for bad in [True,0,-1,1.5,"1",525601]:
            with self.assertRaises(ValueError):
                self.start("games",bad)
        for mode,after in [("unknown","pause"),("minutes","invalid")]:
            with self.assertRaises(ValueError):
                self.start(mode,2,after)
        plan=self.start()
        self.s.settled("a",1,False)
        with self.assertRaises(ValueError):
            self.s.queue("a","owner","japan",plan)

    def test_durable_progress_no_autostart(self):
        with TemporaryDirectory() as d:
            path=Path(d)/"sessions.json"
            self.s=Sessions(path)
            self.start("continuous",after="continue",key="b")
            self.start("games",2)
            self.s.settled("a",1,True)
            self.s=Sessions(path)
            self.assertEqual(self.row()["status"],"paused")
            self.assertEqual(self.row("b")["status"],"interrupted")
            self.assertEqual(self.row("b")["after"],"continue")
            resume=dict(resume=True,revisions={"a":self.row()["revision"]})
            with self.assertRaises(ValueError):
                self.s.queue("a","changed","japan",resume)
            self.s.queue("a","owner","japan",resume)
            self.s.release("a",cancelled=True)
            self.assertEqual(self.row()["status"],"paused")
            self.resume()
            self.s.settled("a",2,False)
            self.assertEqual(self.row()["status"],"complete")

    @patch("client.admin.local")
    def test_no_cross_source_start(self,local):
        for source in ("service","paired"):
            with self.assertRaises(ValueError):
                dispatch(dict(method="POST",url="/api/afk/batch-start",source=source,
                              body=json.dumps({"jj":{"mode":"single"}})),None)
        local.assert_not_called()
