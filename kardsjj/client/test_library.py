from tempfile import TemporaryDirectory
import unittest
from .library import Library
from .record import dump
from .samples import panel,return_event

class History(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.lib=Library(self.tmp.name)
        self.v=self.lib.request({})
    def tearDown(self):
        self.lib.close()
        self.tmp.cleanup()
    def do(self,op,**args):
        self.v=self.lib.request(dict(op=op,id=self.v["id"],rev=self.v["rev"],**args))
        return self.v
    def test_acceptance(self):
        for i,(mine,theirs,md,ed,mc,ec) in enumerate([(4,4,20,20,5,0),(5,4,19,20,5,0),(4,4,19,20,2,0),
                                             (4,4,19,20,2,5),(4,5,19,19,2,5),(4,4,19,19,2,1)]):
            s=self.do("seek",cursor=i)["state"]
            m,e=s["counts"]["my"],s["counts"]["enemy"]
            self.assertEqual((m["hand"],e["hand"],m["deck"],e["deck"],s["my"]["credits"],s["enemy"]["credits"]),
                             (mine,theirs,md,ed,mc,ec))
        self.do("return")
        self.assertIn("重复",self.do("return")["message"])
        self.assertEqual(len(self.v["rows"]),6)
        self.assertEqual([x["label"].split()[0] for x in self.v["rows"] if "my-5" in x["ids"]],["抽到","部署","回手"])
        self.assertEqual(self.v["state"]["counts"]["my"]["hand"],5)
        self.assertEqual(self.v["state"]["counts"]["enemy"]["support"],1)
        self.do("mode",mode="public")
        self.assertEqual(len(self.v["played"]),2)
        self.assertNotIn("黄蜂",dump(self.v))
        self.assertFalse(any(c["zone"]=="deck" for c in self.v["state"]["cards"]))
        self.lib.close()
        self.lib=Library(self.tmp.name)
        reopened=self.lib.request({})
        for view in (self.v,reopened):
            view["analysis"].pop("elapsedMs",None)
        self.assertEqual(self.v,reopened)
        e=return_event()
        e.update(id="next",label="下一回合",action="turn")
        e["state"].update(turn=6,active="my")
        self.assertEqual(self.do("append",event=e)["cursor"],7)
    def test_public_noninterference(self):
        self.do("mode",mode="public")
        self.do("seek",cursor=4)
        self.assertNotIn("三号坦克",dump(self.v))
        p=panel()
        for s in [p["initial"]]+[e["state"] for e in p["events"][:4]]:
            for c in s["cards"]:
                if c["zone"]=="deck" or c["side"]=="enemy":
                    c["name"]="不可见"
                    c["key"]="secret"
        old=self.v
        self.do("import",data=p)
        self.do("seek",cursor=4)
        for k in ("rows","state","played"):
            self.assertEqual(old[k],self.v[k])
    def test_import_and_branch(self):
        p=self.lib.request(dict(op="export",id=self.v["id"],rev=self.v["rev"]))
        p["events"][2]["state"]["enemy"]["hq"]=0
        self.do("import",data=p)
        self.assertEqual(self.v["issue"]["index"],3)
        self.assertEqual(len(self.v["rows"]),2)
        orig=self.v["id"]
        self.do("seek",cursor=1)
        self.do("fork")
        self.assertEqual(len(self.v["rows"]),1)
        self.assertEqual(len(self.do("open",key=orig)["rows"]),2)
    def test_dupes(self):
        p=panel()
        p["events"].insert(1,p["events"][0])
        p["events"].append(dict(p["events"][0],label="不同"))
        self.do("import",data=p)
        self.assertEqual(len(self.v["rows"]),5)
        self.assertEqual(self.v["issue"]["index"],6)
    def test_adapters(self):
        for key,steps in (("opening",5),("klink",16),("lethal",0)):
            d=self.do("sample",key=key)
            self.assertIsNone(d["issue"])
            self.assertEqual(len(d["rows"]),steps)
            self.do("seek",cursor=steps)
            if key=="klink":
                self.assertEqual(self.v["state"]["enemy"]["hq"],19)
