import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from .__main__ import serve
from .samples import example
from .follow import Follow
from .library import Library

class LocalFeed(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"active.json"
        self.p=example("klink")
        self.write(1)
        self.lib=Library(self.tmp.name)
        self.watch=Follow(self.lib,self.path)

    def tearDown(self):
        self.lib.close()
        self.tmp.cleanup()

    def write(self,n):
        self.path.write_text(json.dumps(dict(self.p,events=self.p["events"][:n])),"utf-8")

    def do(self,op="read",**kw):
        s=self.lib.request({})
        return self.lib.request(dict(op=op,id=s["id"],rev=s["rev"],**kw))

    def test_follow_resume_and_conflict(self):
        self.assertEqual(self.do()["cursor"],1)
        self.write(9)
        self.assertFalse(self.watch.poll())
        seen=self.do()
        self.assertEqual(seen["state"]["counts"]["my"]["armed"],1)
        self.write(9)
        self.assertFalse(self.watch.poll())
        self.assertEqual(seen["rev"],self.do()["rev"])
        self.path.write_text('{"version":1',"utf-8")
        self.assertTrue(self.watch.poll())
        self.assertEqual(self.do()["cursor"],9)
        self.write(2)
        self.assertIn("第 3 步",self.watch.poll())
        self.do("seek",cursor=6)
        self.write(12)
        self.assertFalse(self.watch.poll())
        self.assertEqual(self.do()["cursor"],6)
        self.assertEqual(len(self.do()["rows"]),12)
        self.do("seek",cursor=12)
        self.lib.close()
        self.lib=Library(self.tmp.name)
        restarted=Follow(self.lib,self.path)
        self.assertEqual(restarted.game,seen["id"])
        self.p["events"][5]["label"]="changed"
        self.write(16)
        self.assertIn("第 6 步",restarted.poll())
        self.assertEqual(self.do()["cursor"],12)
        self.p=example("klink")
        self.write(16)
        self.assertFalse(restarted.poll())
        current=self.do()
        self.assertEqual(current["cursor"],16)
        self.assertEqual(current["state"]["enemy"]["hq"],19)
        self.assertEqual(len(current["played"]),5)
        with self.assertRaises(ValueError):
            self.do("append",event=self.p["events"][1])

    def test_loopback_only(self):
        with serve(Path(self.tmp.name)/"second",follow=self.path) as srv:
            t=threading.Thread(target=srv.serve_forever,daemon=True)
            t.start()
            try:
                def req(path,headers=None,post=None):
                    c=HTTPConnection(srv.host,timeout=3)
                    c.request("POST" if post else "GET",path,json.dumps(post) if post else None,headers or {})
                    r=c.getresponse()
                    data=r.read()
                    c.close()
                    return r.status,data
                if (Path(__file__).parent/"dist/tracker.html").exists():
                    _,html=req("/")
                    self.assertIn(srv.token.encode(),html)
                self.assertEqual(req("/../PROJECT-STATE.md")[0],404)
                self.assertEqual(req("/",{"Host":"example.invalid"})[0],403)
                auth={"X-Tracker":srv.token}
                self.assertEqual(req("/record",post={"op":"read"})[0],403)
                self.assertEqual(req("/record",{**auth,"Origin":"https://example.invalid"},{"op":"read"})[0],403)
                self.write(15)
                code,body=req("/record",auth,{"op":"poll"})
                self.assertEqual(code,200)
                self.assertEqual(json.loads(body)["cursor"],15)
            finally:
                srv.shutdown()
                srv.library.close()

    def test_independent_route_and_manual_branch(self):
        self.do("sample",key="match")
        original=self.do("seek",cursor=27)
        self.assertEqual(original["review"]["missed"],[{"cursor":23,"turn":3,"damage":5}])
        self.do("seek",cursor=23)
        shadow=self.do("mode",mode="public")
        self.assertEqual(shadow["analysis"]["status"],"conditional")
        self.assertNotIn("review",shadow)
        with self.assertRaises(ValueError):
            self.do("route")
        self.do("mode",mode="full")
        branch=self.do("route")
        self.assertEqual(branch["cursor"],23)
        self.assertEqual(self.do("seek",cursor=27)["state"]["winner"],"my")
        self.do("open",key=original["id"])
        self.assertEqual(self.do("seek",cursor=27)["state"]["winner"],"enemy")
        self.do("sample",key="attack")
        d=self.do("fork")
        for _ in range(3):
            a=d["analysis"]["steps"][0]
            i=next(i for i,c in enumerate(d["options"]) if all(c.get(k)==a.get(k) for k in ("type","card","target","slot")))
            d=self.do("act",index=i)
        self.assertEqual(d["state"]["winner"],"my")
        self.assertEqual(d["analysis"]["status"],"unknown")
