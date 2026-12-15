"""All fixtures are generated. No live login or game network."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from . import admin
from .control.matching import options, reported_mode
from .control.policy import Sessions
from .control.sample_decks import samples


class MatchTests(TestCase):
    def setUp(self):
        self.decks=samples("japan")
        self.opts=options("a",11,"japan",self.decks)
        self.keys=[d["key"] for d in self.opts]
        self.s=Sessions()

    def start(self,queue="casual",indices=(0,1),code=""):
        self.s.queue("a","owner","japan",dict(mode="continuous",revisions={"a":""},queue=queue,
                     picks={"a":[self.keys[i] for i in indices]},battleCode=code))
        self.s.grant("a")

    def test_rotation_is_per_game_and_never_draws_other_decks(self):
        for queue in ("ranked","casual"):
            self.s=Sessions()
            self.start(queue)
            with patch("client.control.matching.random.choice",side_effect=lambda pool:pool.pop()) as choose:
                self.assertEqual(self.s.draw("a",self.opts)[2],"classic")
                self.assertTrue(self.s.settled("a",1,False))
                self.assertEqual(self.s.draw("a",self.opts[::-1])[2],queue)
                self.assertEqual(choose.call_count,2)
                self.assertEqual(self.s.view()["a"]["queue"],queue)

    def test_changed_missing_or_foreign_cards_never_substitute(self):
        self.start()
        changed=[dict(self.decks[0],deck_code=self.decks[2]["deck_code"]),self.decks[1],self.decks[2]]
        self.assertEqual(self.s.draw("a",options("a",11,"japan",changed))[0],2)
        self.assertEqual(self.s.view()["a"]["skipped"],1)
        for choices in (options("a",11,"japan",[changed[0],changed[2]]),
                        options("a",11,"japan",[dict(d,is_valid=False) for d in self.decks]),
                        options("a",11,"japan",self.decks*2),
                        options("b",11,"japan",self.decks),
                        options("a",22,"japan",self.decks),
                        options("a",11,"germany",self.decks),
                        options("a",11,"japan",[dict(d,deck_code="") for d in self.decks])):
            with self.assertRaisesRegex(ValueError,"失效"):
                self.s.draw("a",choices)

    def test_fixed_one_and_reserve_is_exact_not_faction_wide(self):
        self.start("ranked",[2])
        for n in range(1,7):
            self.assertEqual(self.s.draw("a",self.opts)[::2],(3,"ranked"))
            self.s.settled("a",n,False)
        self.assertEqual(self.s.view()["a"]["reserve"],0)

    def test_no_invalid_queue_code_or_empty_selection(self):
        for queue,picks,code in [("code",[1],"123"),("code",[1],"abc def"),("code",[1],""),
                                 ("code",[1],"1234:2"),("ranked",[0],"Test123"),("ranked",[],""),
                                 ("casual",[1,1],""),("bad",[1],""),("classic",[1],"")]:
            with self.assertRaises(ValueError):
                self.start(queue,picks,code)
            self.assertFalse(self.s.view())

    def test_code_room_does_not_assume_missing_cards_are_playable(self):
        self.start("code",[0],"Test123")
        incomplete=options("a",11,"japan",[dict(self.decks[0],missing_cards=1)])
        with self.assertRaisesRegex(ValueError,"失效"):
            self.s.draw("a",incomplete)
        self.assertEqual(self.s.view()["a"]["queue"],"code")

    def test_code_room_resume_after_restart(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"progress.json"
            self.s=Sessions(path)
            self.start("code",[1],"TemProom7")
            self.assertEqual(self.s.draw("a",self.opts)[2:],("code","battle_code:TemProom7 validate_turn_switches:1 "))
            self.assertNotIn("TemProom7",path.read_text("utf8")+str(self.s.view()))
            self.assertFalse(self.s.settled("a",6,True))
            self.assertFalse(self.s._codes)
            self.s=Sessions(path)
            old=self.s.view()["a"]
            resume=dict(resume=True,revisions={"a":old["revision"]})
            with self.assertRaisesRegex(ValueError,"对战模式"):
                self.s.queue("a","owner","japan",dict(resume,queue="casual"))
            with self.assertRaisesRegex(ValueError,"战斗代码"):
                self.s.queue("a","owner","japan",resume)
            self.s.queue("a","owner","japan",dict(resume,battleCode="TemProom7"))
            self.s.grant("a")
            self.assertEqual(self.s.draw("a",self.opts)[::2],(2,"code"))
            self.assertEqual(self.s.view()["a"]["completed"],1)

    @patch("client.admin.local")
    def test_legacy_cannot_fall_through_to_ranked(self,local):
        for path in ("/api/afk/accounts/a/start","/api/afk/batch-start"):
            for data in ({},{"jj":{"queue":"code"}}):
                with self.assertRaisesRegex(ValueError,"独立后台"):
                    admin.dispatch(dict(source="service",url=path,method="POST",body=json.dumps(data)),None)
        local.assert_not_called()

    def test_generic_match_type_is_not_proof_of_queue(self):
        self.assertIsNone(reported_mode({"match":{"match_type":"battle"}}))
        self.assertEqual(reported_mode({"match":{"match_type":"unranked"}}),"casual")
