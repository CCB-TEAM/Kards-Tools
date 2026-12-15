"""Local ownership and deck rules. The fixtures are isolated from the user's records."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import collection as c
from .library import Library

CODE = "%%35|;;bO;5B5P5v5yEtFNjNtQzm"


class CollectionTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.lib = Library(self.folder.name)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(lambda:self.lib.close())

    def call(self, op, **values):
        return self.lib.request(dict(op="collection-"+op,**values))

    def proof(self, **data):
        with patch("client.ownership.recognize",return_value=data):
            receipt=self.call("preview",image="AA==",kind="cards")
        return self.call("accept",token=receipt["token"])

    def save(self, cards, deck=None):
        old = dict(key=deck["key"],version=deck["version"]) if deck else {}
        return self.call("save",main=3,ally=5,title="测试",cards=cards,**old)["decks"][0]

    def test_public_catalog_excludes_generated_and_unowned_emotes(self):
        from .ownership import references
        view = self.call("read")
        self.assertNotIn("phrases",view)
        self.assertEqual(view["choices"],{})
        self.assertEqual(view["owned"]["data"],{})
        self.assertEqual(len(view["cards"]),1612)
        self.assertNotIn("z",view["cards"])
        self.assertEqual(len(references()),1610)
        for card in view["cards"].values():
            self.assertNotIn(card["pack"],["OnlySpawnable","Special"])
            if card["art"]:
                file=Path(card["art"])
                base=c.ART if str(file.parent.name)=="collection-art" else c.ROOT.parent/"replay-ui/public/cards"
                self.assertTrue((base/file.name).is_file(),file.name)

    def test_unknown_is_never_a_grant_and_updates_are_not_editable(self):
        with self.assertRaisesRegex(ValueError,"持有"):
            self.save({"5P":1})
        with self.assertRaises(ValueError):
            self.call("owned",changes={"5P":[4,4]})
        with self.assertRaises(ValueError):
            self.call("accept",token="unverified",cards={"5P":[4,4]})
        with patch("client.ownership.recognize",return_value={"cards":{"5P":[1,None]}}):
            token=self.call("preview",kind="cards",image="AA==")["token"]
        self.assertEqual(self.call("read")["owned"]["data"],{})
        self.call("accept",token=token,cards={"5P":[4,0]})
        with self.assertRaises(ValueError):
            self.call("accept",token=token)
        with self.assertRaisesRegex(ValueError,"持有"):
            self.save({"5P":2})

    def test_non_additive_ordinary_and_gold_honor_rarity(self):
        self.proof(cards={"5P":[1,None]})
        self.proof(cards={"5P":[1,1]})
        self.proof(cards={"5P":[None,1]})
        self.assertEqual(self.save({"5P":2})["cards"]["5P"],2)
        with self.assertRaisesRegex(ValueError,"持有"):
            self.save({"5P":3})
        self.proof(cards={"5P":[4,1]})
        with self.assertRaisesRegex(ValueError,"稀有度"):
            self.save({"5P":5})

    def test_missing_cards_may_only_be_kept_or_removed(self):
        self.proof(cards={"5P":[1,None]})
        deck=self.call("import",title="导入",code="名称\n（"+CODE+"）\n由 KARDS 导出")["decks"][0]
        self.assertEqual(deck["missing"]["5P"],3)
        self.assertEqual(deck["code"],"")
        original=deck["cards"]
        with self.assertRaises(ValueError):
            self.save(original)
        saved=self.save({**original,"5P":2},deck)
        with self.assertRaisesRegex(ValueError,"持有"):
            self.save({**original,"5P":3},saved)
        with self.assertRaisesRegex(ValueError,"新版"):
            self.save(original,deck)
        with self.assertRaises(ValueError):
            self.call("import",title="恢复",code=CODE,key=deck["key"],version=saved["version"])
        empty=self.save({},saved)
        with self.assertRaisesRegex(ValueError,"持有"):
            self.save({"FN":1},empty)
        with self.assertRaisesRegex(ValueError,"持有"):
            self.save({"5P":2},empty)
        self.save({"5P":1},empty)
        old=self.call("history",key=deck["key"])["decks"]
        self.assertEqual([x["version"] for x in old],[4,3,2,1])
        self.assertTrue(all(not x["code"] for x in old))

    def test_full_deck_rechecked_after_collection_change_and_restart(self):
        state=self.lib.request({"op":"read"})
        data=self.call("decode",code=CODE)
        self.assertEqual(c.encode(**data),CODE)
        self.proof(cards={k:[n,None] for k,n in data["cards"].items()})
        saved=self.save(data["cards"])
        self.assertEqual(saved["code"],CODE)
        self.assertEqual(self.call("copy",key=saved["key"],version=1)["code"],CODE)
        self.proof(cards={"5P":[0,None]})
        with self.assertRaises(ValueError):
            self.call("copy",key=saved["key"],version=1)
        self.lib.close()
        self.lib=Library(self.folder.name)
        restored=self.call("read")["decks"][0]
        self.assertEqual(restored["code"],"")
        self.assertEqual(restored["missing"],{"5P":4})
        self.assertEqual(self.lib.request({"op":"read"})["rev"],state["rev"])
        self.assertEqual(self.lib.request({"op":"read"})["id"],state["id"])

    def test_emotes_scoped_to_nation_slot_and_evidence(self):
        one="我们在逆境中绽放"
        saved=self.proof(nation=3,slots=[one]+[""]*7)
        self.assertEqual(saved["choices"]["3"][0],[one])
        self.assertEqual(list(saved["emotes"]["data"]),["3"])
        v=saved["emotes"]["version"]
        for country,slot,text in [(1,0,one),(3,1,one),(3,0,"未核实"),(3,1,"我心牵挂后方")]:
            values=[""]*8
            values[slot]=text
            with self.assertRaises(ValueError):
                self.call("emotes",version=v,nation=country,slots=values)
        self.call("emotes",version=v,nation=3,slots=[""]*8)
        self.call("emotes",version=v+1,nation=3,slots=[one]+[""]*7)

    def test_extended_code_keeps_only_the_validated_deck(self):
        base=c.decode(CODE)
        for extra in (";;;", "5P;;;", ";;bO;5P"):
            with self.subTest(extra=extra):
                item=c.decode(CODE+"~"+extra+"|aB02")
                self.assertEqual(item,base)
                self.assertEqual(c.encode(**item),c.encode(**base))

    def test_extended_code_rejects_unrelated_cards_bad_counts_and_malformed_tails(self):
        for extra in ("xx;;;|aB02",";;;bO|aB02","5P;5P;;|aB02","5;;;|aB02",
                      ";;;|aB",";;|aB02",";;;|aB02|more",";;;~;;;|aB02",";;;|aB0!",";;;"):
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                c.decode(CODE+"~"+extra)
        with self.assertRaises(ValueError):
            c.decode(CODE[:-2]+"~zm;;;|aB02")

    def test_deck_code_invalid_shapes_factions_and_ally_limit(self):
        for code in (CODE+CODE,"%%35|5P;5P;;","%%35|FN","%%35|;;bO;5B5P5v5yEtFNjNtQz","%%33|;;;;","%%15|;;bO;5B5P5v5yEtFNjNtQzm"):
            with self.subTest(code=code),self.assertRaises(ValueError):
                c.decode(code)
        ids=[k for k,card in c.catalog()["cards"].items() if card["nation"]==5 and card["limit"]==4]
        with self.assertRaisesRegex(ValueError,"盟国最多"):
            c.validate(3,5,{k:4 for k in ids[:4]})
        self.assertEqual(c.validate(3,5,{k:4 for k in ids[:3]}),12)
        with self.assertRaises(ValueError):
            c.validate(3,5,{"5P":True})
        self.assertEqual(c.validate(2,5,{"iF":1}),1)
