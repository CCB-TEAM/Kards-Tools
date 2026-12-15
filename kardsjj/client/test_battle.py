"""Regression tests for HQ placement, reversible offline decisions and display scope."""
import unittest
from copy import deepcopy
from tempfile import TemporaryDirectory

from .analysis import options,simulate,solve
from .library import Library
from .record import normalize,display,validate
from .samples import table,example,panel


class TableTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib=Library(self.tmp.name,first="table")
        self.addCleanup(lambda:self.lib.close())
        self.v=self.lib.request({})
        self.initial=table()["initial"]

    def do(self,op,**kw):
        self.v=self.lib.request(dict(op=op,id=self.v["id"],rev=self.v["rev"],**kw))
        return self.v

    def act(self,kind,**details):
        index=next(i for i,a in enumerate(self.v["options"]) if a["type"]==kind and
                   all(a.get(k)==value for k,value in details.items()))
        return self.do("try",index=index)

    def test_four_places_and_hq_counted(self):
        s=self.initial
        deploy=[a for a in options(s) if a["type"]=="deploy" and a["card"]=="my-7"]
        self.assertEqual(len(deploy),4)
        places=[]
        for choice in deploy:
            state=simulate(s,choice)
            validate(state,s)
            hq=state["my"]["hqSlot"]
            idx=next(c["slot"] for c in state["cards"] if c["id"]=="my-7")
            places.append((idx+int(idx>=hq),hq))
        self.assertEqual(places,[(0,2),(1,2),(2,1),(3,1)])
        full=simulate(s,deploy[0])
        full=simulate(full,next(a for a in options(full) if a["card"]=="my-8"))
        full["my"]["credits"]=10
        self.assertFalse(any(a["type"]=="deploy" for a in options(full)))

    def test_moving_shifts_hq_back(self):
        self.act("deploy",card="my-7",beforeHq=True)
        self.assertEqual(self.v["state"]["my"]["hqSlot"],2)
        self.act("move",card="my-1",slot=0)
        self.assertEqual(self.v["state"]["my"]["hqSlot"],1)
        self.assertEqual(self.v["state"]["counts"]["my"]["front"],2)
        self.assertEqual(self.v["state"]["my"]["credits"],3)
        self.assertEqual(self.v["played"][0]["id"],"my-7")

    def test_fork_safe_across_restart(self):
        original=self.v
        self.do("seek",cursor=1)
        self.act("move",card="my-1",slot=0)
        first=self.v
        self.assertNotEqual(first["id"],original["id"])
        self.assertEqual(first["origin"],1)
        self.do("undo")
        self.assertEqual(self.v["cursor"],1)
        with self.assertRaises(ValueError):
            self.do("undo")
        self.assertEqual(self.do("redo")["state"],first["state"])
        self.do("restart")
        self.act("attack",card="my-3",target="hq")
        self.assertNotEqual(self.v["id"],first["id"])
        self.assertEqual(self.v["state"]["enemy"]["hq"],2)
        self.lib.close()
        self.lib=Library(self.tmp.name)
        self.assertEqual(self.do("back")["id"],original["id"])
        self.assertEqual(self.v["cursor"],1)
        self.assertEqual(self.v["rows"],original["rows"])
        self.assertEqual(self.v["state"]["enemy"]["hq"],7)
        self.assertEqual(len(self.v["games"]),3)

    def test_manual_and_unsupported(self):
        self.do("fork")
        key=self.v["id"]
        self.act("attack",card="my-3",target="enemy-4")
        self.assertEqual(self.v["state"]["counts"]["enemy"]["discard"],1)
        self.assertEqual(self.v["id"],key)
        self.do("back")
        self.do("sample",key="klink")
        self.assertFalse(self.v["options"])
        with self.assertRaises(ValueError): self.do("try",index=0)
        self.assertEqual(self.lib.request({})["id"],self.v["id"])

    def test_order_persists_and_public_has_no_moves(self):
        self.do("sort",sort="position")
        self.lib.close()
        self.lib=Library(self.tmp.name)
        self.assertEqual(self.lib.request({})["deckSort"],"position")
        d=self.do("mode",mode="public")
        self.assertEqual(d["deckSort"],"cost")
        self.assertNotIn("options",d)
        self.assertFalse(any(c["zone"]=="deck" for c in d["state"]["cards"]))
        self.assertFalse(any(c["side"]=="enemy" and c["zone"]=="hand" for c in d["state"]["cards"]))
        with self.assertRaises(ValueError): self.do("try",index=0)
        with self.assertRaises(ValueError): self.do("sort",sort="position")
        self.assertEqual(self.do("mode",mode="full")["deckSort"],"position")

    def test_created_and_copied(self):
        p=normalize(example("match"))
        for public in (False,True):
            def extras(step):
                return [c for c in display(p,step,public)["state"]["cards"] if c.get("extra")]
            self.assertFalse(extras(0))
            self.assertEqual(len(extras(6)),1)
            self.assertEqual(len(extras(7)),2)
        self.assertNotIn("extra",p["events"][5]["state"]["cards"][-1])

    def test_images_are_from_event_and_skip_shifted_neighbours(self):
        rows=display(normalize(table()),5)["rows"]
        self.assertEqual(rows[0]["affected"],[])
        self.assertEqual(rows[1]["affected"],[])
        attack=rows[2]
        self.assertEqual(attack["actor"]["amount"],-1)
        self.assertEqual(len(attack["affected"]),1)
        self.assertTrue(attack["affected"][0]["destroyed"])
        self.assertEqual(attack["affected"][0]["name"],"第 1 步兵团")
        self.assertEqual([(r["affected"][0]["amount"],r["affected"][0]["hq"]) for r in rows[3:]],
                         [(-2,5),(-2,3)])

    def test_event_art_does_not_reveal_unknown_draw_or_future_card(self):
        pack=normalize(panel())
        early=display(pack,4,True)["rows"]
        self.assertIsNone(early[3]["actor"])
        self.assertFalse(early[3]["affected"])
        self.assertNotIn("actor",early[4])
        self.assertNotIn("affected",early[4])
        late=display(pack,5,True)["rows"]
        self.assertEqual(early[3],late[3])
        self.assertTrue(late[4]["actor"]["name"])

    def test_unknown_hq_placement_rejected(self):
        s=deepcopy(self.initial)
        s["my"]["hqSlot"]=3
        with self.assertRaisesRegex(ValueError,"总部位置"):validate(s)
        self.assertEqual(solve(s)["status"],"unknown")
