from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from . import collection
from .library import Library
from .tools_console import PYTHON,parse_decks
from .tools_worker import permitted,restrict_offers

CODE="%%35|;;bO;5B5P5v5yEtFNjNtQzm"


class StandIn:
    def __init__(self):
        self.device="isolated"
        self.player=100
        self.seen=[]
        self.crate=3
        self.name="测试卡组"
        self.code=CODE
        self.fail=None
        self.inventory=None

    def __call__(self,source,path,body=None,**kwargs):
        self.seen.append(path)
        if path==self.fail:
            raise ValueError("timeout")
        if path=="/status":
            return {"registry":dict(hasCredentials=bool(self.device),deviceIdHash=self.device)}
        if path=="/current/inventory":
            if self.inventory is None:
                raise ValueError("unavailable")
            return {"scope":kwargs["scope"],**self.inventory}
        if path=="/current/overview":
            return dict(hasCredentials=True,profile=dict(playerName="甲",playerId=self.player,claimableCrateLevel=self.crate,
                        email="hidden@example.invalid",newPlayerLoginReward=dict(claimable=True,day=1)),
                        decks=[dict(id=20,name=self.name,deck_code=self.code),dict(id=23,name="错误记录",deck_code="invalid")],
                        freeOffers=[dict(offerId=4,title="商店",claimable=True,freeCurrencies=["gold"])])
        if path=="/accounts":
            return dict(accounts=[dict(id=x,alias=x,note="secret",deviceIdHash="secret") for x in ["a","b","c","../other"]])
        if path.endswith("/refresh"):
            return dict(account=dict(id=path.split("/")[2],alias="角色",profile={"diamonds":10}))
        return {"ok":True}


class ToolsTest(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder=Path(scratch.name)
        self.lib=Library(self.folder)
        self.addCleanup(lambda:self.lib.close())
        self.fake=StandIn()
        self.lib.tools.transport=self.fake
        self.token=""

    def call(self,op,**data):
        r=self.lib.request({"op":"tools-"+op,"token":self.token,**data})
        self.token=r.get("token",self.token)
        return r

    def login(self,source="local"):
        self.call("connect",source=source)
        return self.call("login")

    def personal(self,op,**args):
        return self.lib.request(dict(op="collection-"+op,scope=self.scope,**args))

    def setup_inventory(self):
        self.fake.inventory=dict(cards=[["5P",1,1],["0N",1,0],["hh",3,0]],
            items=["emote_hello","emote_duty","emote_gg","emote_duty","emote_unknown"],
            equipped=[["Japan","emote_1","emote_duty"],["USA","emote_1","emote_hello"],
                      ["Britain","emote_1","emote_gg"],["Japan","emote_3","emote_thanks"]])
        view=self.login()
        self.scope=view["scope"]
        return view

    def test_real_inventory_rules_editor_and_missing_copies(self):
        v=self.setup_inventory()
        info=v["inventory"]
        self.assertEqual([info[k] for k in ("types","plain","gold","locations","wildcards")],[1,1,1,1,3])
        self.assertEqual(v["decks"][0]["missing"],37)
        self.assertFalse(self.lib.request({"op":"collection-read"})["owned"]["data"])
        self.assertEqual(self.personal("read")["owned"]["data"],{"5P":[1,1]})
        self.personal("save",title="可用份数",main=3,ally=5,cards={"5P":2})
        for cards in ({"5P":3},{"5B":1}):
            with self.assertRaisesRegex(ValueError,"持有"):
                self.personal("save",title="拒绝超量",main=3,ally=5,cards=cards)
        self.call("import",keys=[v["decks"][0]["key"]])
        deck=self.personal("read")["decks"][0]
        self.assertEqual(deck["code"],"")
        identity=dict(key=deck["key"],version=1)
        with self.assertRaises(ValueError):
            self.personal("copy",**identity)
        item=dict(main=3,ally=5,title="减一份",**identity)
        self.personal("save",**item,cards={**deck["cards"],"5P":3})
        item["version"]=2
        with self.assertRaisesRegex(ValueError,"持有"):
            self.personal("save",**item,cards=deck["cards"])
        with self.assertRaisesRegex(ValueError,"截图"):
            self.personal("preview",kind="cards",image="AA==")

    def test_ownership_refresh_recalculates_missing_and_blocks_copy(self):
        self.setup_inventory()
        self.fake.inventory["cards"]=[[k,n,0] for k,n in collection.decode(CODE)["cards"].items()]
        v=self.call("login")
        self.assertEqual(v["decks"][0]["missing"],0)
        self.call("import",keys=[v["decks"][0]["key"]])
        d=self.personal("read")["decks"][0]
        self.assertTrue(self.personal("copy",key=d["key"],version=1)["code"])
        self.fake.inventory["cards"]=[["5P",1,0]]
        self.assertEqual(self.call("login")["decks"][0]["missing"],38)
        self.assertEqual(self.personal("read")["owned"]["data"],{"5P":[1,0]})
        with self.assertRaises(ValueError):
            self.personal("copy",key=d["key"],version=1)

    def test_emote_entitlements_by_slot_and_local_overrides(self):
        info=self.setup_inventory()["inventory"]
        self.assertEqual((info["emotes"],info["equipped"],info["unknownEmotes"]),(3,2,1))
        state=self.personal("read")
        self.assertEqual(state["emotes"]["data"]["3"][0],"义重如山岳，死轻如鸿毛")
        self.assertEqual(state["emotes"]["data"]["5"][0],"哈喽")
        self.assertEqual(state["emotes"]["data"]["2"][0],"")
        self.assertEqual(state["choices"]["3"][2],[])
        for slot,value in [(2,"谢谢"),(1,"哈喽")]:
            slots=[""]*8
            slots[slot]=value
            with self.assertRaisesRegex(ValueError,"持有"):
                self.personal("emotes",nation=3,version=1,slots=slots)
        self.personal("emotes",nation=3,version=1,slots=["哈喽"]+[""]*7)
        self.call("login")
        local=self.personal("read")
        self.assertEqual(local["emotes"]["data"]["3"][0],"哈喽")
        self.assertNotEqual(local["equipped"]["3"][0],"哈喽")
        self.fake.inventory["items"].remove("emote_hello")
        self.call("login")
        latest=self.personal("read")
        self.assertEqual(latest["emotes"]["data"]["3"],latest["equipped"]["3"])
        self.assertFalse(latest["emotes"]["data"]["5"][0])
        self.assertNotIn("哈喽",str(latest["choices"]))
        self.assertNotIn("哈喽",str(latest["emotes"]))

    def test_incomplete_updates_never_merge_or_cross_profiles(self):
        self.setup_inventory()
        valid=self.fake.inventory["cards"]
        for invalid in ([["5P",True,0]],[["5P",-1,0]],[["5P",1,0],["5P",2,0]]):
            self.fake.inventory["cards"]=invalid
            self.assertTrue(self.call("login")["inventoryWarning"])
            blocked=self.personal("read")
            self.assertTrue(blocked["unavailable"])
            self.assertFalse(blocked["owned"]["data"] or blocked["choices"])
            with self.assertRaisesRegex(ValueError,"持有"):
                self.personal("save",title="读取失败",main=3,ally=5,cards={"5P":1})
            with self.lib.tools.ledger(self.scope) as db:
                self.assertEqual(collection.read_note(db,"inventory")["data"]["owned"],{"5P":[1,1]})
        self.fake.inventory["cards"]=valid
        self.assertFalse(self.call("login")["unavailable"])
        self.fake.inventory["scope"]="a"*32
        with self.assertRaisesRegex(ValueError,"身份"):
            self.call("login")
        self.assertIsNone(self.lib.tools.token)
        self.fake.player=101
        self.fake.inventory=dict(cards=[],items=[],equipped=[])
        other=self.login()
        self.assertNotEqual(other["scope"],self.scope)
        self.assertEqual(other["inventory"]["types"],0)
        self.assertEqual(self.personal("read")["owned"]["data"],{"5P":[1,1]})
        self.fake.seen.clear()
        self.login("service")
        self.assertNotIn("/current/inventory",self.fake.seen)
        self.assertFalse(permitted("POST","/current/inventory"))

    def test_connection_explicit_allowlist_and_privacy(self):
        self.assertEqual(self.call("books")["books"],[])
        self.assertFalse(self.fake.seen)
        with self.assertRaises(ValueError):
            self.call("connect",source="https://example.invalid/")
        connected=self.call("connect",source="local")
        self.assertNotIn("secret",str(connected))
        self.assertEqual(len(connected["accounts"]),3)
        self.assertNotIn("/current/overview",self.fake.seen)
        view=self.call("login")
        self.assertNotIn("hidden@",str(view))
        self.assertNotIn(CODE,str(view))
        for p in ["/accounts/../refresh","/accounts/generate","/current/packs/open-all","/current/missions/finish",
                  "/scripts/builtin/daily-routine","/afk/start","/accounts/a/link-email"]:
            self.assertFalse(permitted("POST",p))
        with self.assertRaises(ValueError):
            self.lib.request({"op":"collection-read","scope":"../../"})
        self.call("disconnect")
        with self.assertRaises(ValueError):
            self.call("login")

    def test_extended_deck_does_not_grant_cards_or_duplicate_versions(self):
        for suffix in ("~5P;;;|aB02","~;;;|cD03",""):
            self.fake.code=CODE+suffix
            view=self.login()
            deck=view["decks"][0]
            self.assertEqual((deck["issue"],deck["missing"]),("",39))
            self.assertNotIn(CODE,str(view))
            self.call("import",keys=[deck["key"]])
        saved=self.lib.request({"op":"collection-read","scope":view["scope"]})
        self.assertEqual(saved["owned"]["data"],{})
        self.assertEqual(len(saved["decks"]),1)
        recorded=saved["decks"][0]
        self.assertEqual((recorded["version"],recorded["code"],sum(recorded["missing"].values())),(1,"",39))

    def test_known_preset_names_only_for_the_matching_factions(self):
        cards=[k for k,c in collection.catalog()["cards"].items() if c["nation"]==3 and c["limit"]==4]
        counts={k:4 for k in cards[:9]}
        counts[cards[9]]=3
        def label(name,ally):
            row=dict(id=3,name=name,deck_code=collection.encode(3,ally,counts))
            view=next(iter(parse_decks({"decks":[row]}).values()))[0]
            self.assertFalse(view["issue"])
            return view["title"]
        self.assertEqual(label("__deck_japan_level_12",9),"空中优势")
        self.assertEqual(label("Japan Starter",1),"日本初始")
        self.assertEqual(label("Japan Starter",5),"Japan Starter")
        self.assertEqual(label("Japan Starter 2",1),"Japan Starter 2")

    def test_import_keeps_deck_rules_versions_and_separate_books(self):
        # External service mode retains the manual screenshot-only notebook.
        v=self.login("service")
        good,bad=v["decks"]
        self.assertEqual(good["missing"],39)
        self.assertTrue(bad["issue"])
        key=good["key"]
        def read(scope):
            return self.lib.request({"op":"collection-read","scope":scope})
        with self.assertRaises(ValueError):
            self.call("import",keys=[key,bad["key"]])
        self.assertFalse(read(v["scope"])["decks"])
        self.call("import",keys=[key])
        self.call("import",keys=[key])
        deck=read(v["scope"])["decks"][0]
        self.assertEqual((deck["code"],deck["version"]),("",1))
        self.assertFalse(read(None)["decks"])
        self.fake.name="新标题"
        changed=self.call("login")
        self.call("import",keys=[changed["decks"][0]["key"]])
        self.assertEqual(read(v["scope"])["decks"][0]["version"],2)
        self.fake.player=200
        other=self.login("service")
        self.assertNotEqual(other["scope"],v["scope"])
        self.assertFalse(read(other["scope"])["decks"])
        with patch("client.ownership.recognize",return_value={"cards":{"5P":[4,0]}}):
            preview=self.lib.request(dict(op="collection-preview",scope=v["scope"],image="AA==",kind="cards"))
        with self.assertRaises(ValueError):
            self.lib.request(dict(op="collection-accept",scope=other["scope"],token=preview["token"]))
        self.lib.close()
        self.lib=Library(self.folder)
        self.assertEqual(len(self.call("books")["books"]),2)
        self.assertEqual(read(v["scope"])["decks"][0]["title"],"新标题")

    def test_selection_never_expands_and_failure_is_per_account(self):
        self.call("connect",source="service")
        for keys in ([],["a","a"],["d"],["../other"],["a","../refresh"],"a"):
            with self.assertRaises(ValueError):
                self.call("refresh",keys=keys)
        self.fake.fail="/accounts/a/refresh"
        res=self.call("refresh",keys=["a","c"])
        self.assertEqual([p for p in self.fake.seen if p.endswith("/refresh")],
                         ["/accounts/a/refresh","/accounts/c/refresh"])
        self.assertIn("失败",res["results"][0]["state"])
        self.assertEqual(res["results"][1]["state"],"已刷新")

    def test_no_session_or_changed_player_blocks_claim(self):
        self.fake.device=None
        with self.assertRaises(ValueError):
            self.login()
        self.assertNotIn("/current/overview",self.fake.seen)
        self.fake.device="first"
        self.login()
        self.fake.device="second"
        with self.assertRaises(ValueError):
            self.call("claim",keys=["crate"],confirm=True)
        self.login()
        self.fake.player=201
        with self.assertRaises(ValueError):
            self.call("claim",keys=["crate"],confirm=True)
        self.assertNotIn("/current/claim-crate",self.fake.seen)

    def test_changed_reward_confirmation_service_and_expiry(self):
        self.login("service")
        with self.assertRaises(ValueError):
            self.call("claim",keys=["crate"])
        with self.assertRaises(ValueError):
            self.call("claim",keys=["free-4"],confirm=True)
        self.fake.crate=4
        with self.assertRaises(ValueError):
            self.call("claim",keys=["crate"],confirm=True)
        self.assertNotIn("/current/claim-crate",self.fake.seen)
        self.lib.tools.started-=901
        with self.assertRaises(ValueError):
            self.call("login")

    def test_ambiguous_claim_stops_and_consumes_preview(self):
        self.login()
        self.fake.fail="/current/claim-crate"
        res=self.call("claim",keys=["crate","login"],confirm=True)
        self.assertEqual(res["results"][1]["state"],"未执行")
        with self.assertRaises(ValueError):
            self.call("claim",keys=["crate"],confirm=True)
        self.assertEqual(self.fake.seen.count("/current/claim-crate"),1)
        self.assertNotIn("/current/login-reward/claim",self.fake.seen)

    def test_refuse_mixed_null_duplicate_and_bool_prices(self):
        for prices in ({"diamonds":7},{"gold":0,"real":5},{"real":False},{"gold":None},{}, {"real":"0"}):
            row={"offerId":1,"claimable":True,**prices}
            self.assertFalse(restrict_offers(lambda d:[row],1)({"groups":[{"offers":[row]}]}))
        row={"offerId":1,"gold":0,"claimable":True,"freeCurrencies":["gold"]}
        fn=restrict_offers(lambda d:[row],1)
        self.assertEqual(fn({"groups":[{"offers":[row]}]})[0]["freeCurrencies"],[])
        self.assertFalse(fn({"groups":[{"offers":[row,row]}]}))

    @unittest.skipUnless(PYTHON.exists(),"Kards-Tools 2.0 environment not installed")
    def test_actual_offline_router(self):
        script=Path(__file__).with_name("fixtures")/"tools_contract.py"
        test=subprocess.run([str(PYTHON),"-I","-B","-X","utf8",str(script)],capture_output=True,timeout=45)
        self.assertEqual(test.returncode,0,test.stderr.decode("utf8",errors="replace")[-1200:])
        self.assertIn(b"isolated route contract OK",test.stdout)
