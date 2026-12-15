"""Local-only artwork never changes the stored game or the contents of a replay."""
import http.client
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from . import artwork
from .__main__ import serve
from .library import Library


class ArtworkTest(unittest.TestCase):
    def setUp(self):
        root=TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder=Path(root.name)/"art"
        self.db=Path(root.name)/"data"

    def test_import_only_listed_images_keep_custom_icons(self):
        source=self.folder.parent/"supplied"
        raw=b"\x89PNG\r\n\x1a\n"+"样例".encode()
        guard=source/artwork.SOURCES["guard"]
        guard.parent.mkdir(parents=True)
        guard.write_bytes(raw)
        (source/artwork.SOURCES["fury"]).write_bytes(b"invalid")
        (source/"not-configured.png").write_bytes(raw)
        new,_,missing=artwork.import_pngs(source,self.folder)
        self.assertEqual(new,["guard"])
        self.assertIn("fury",missing)
        self.assertEqual((self.folder/"guard.png").read_bytes(),raw)
        (self.folder/"警戒.webp").write_bytes(b"custom")
        self.assertEqual(artwork.import_pngs(source,self.folder)[:2],([],["guard"]))
        self.assertEqual(artwork.available(self.folder)["guard"].name,"警戒.webp")

    def test_only_named_art_slots_are_served(self):
        self.assertEqual(artwork.available(self.folder),{})
        self.folder.mkdir()
        (self.folder/"back-de.png").write_bytes(b"back")
        (self.folder/"private.png").write_bytes(b"private")
        with serve(self.db,art_folder=self.folder) as server:
            self.addCleanup(server.library.close)
            t=threading.Thread(target=server.serve_forever,daemon=True)
            t.start()
            try:
                def get(url):
                    c=http.client.HTTPConnection(server.host,timeout=4)
                    c.request("GET",url)
                    r=c.getresponse()
                    body=r.read()
                    c.close()
                    return r.status,body
                if (Path(__file__).parent/"dist/tracker.html").exists():
                    page=get("/")[1]
                    self.assertIn(b'content="back-de"',page)
                    self.assertNotIn(b'__TABLE_ART__',page)
                self.assertEqual(get("/table-art/back-de"),(200,b"back"))
                for key in ("abcd_encirclement","brotherhood_of_the_fbi"):
                    status,body=get("/cards/"+key+".avif")
                    self.assertEqual(status,200)
                    self.assertTrue(body.startswith(b"\x89PNG"))
                for path in ("private","private.png","../private.png","../../README.md","guard"):
                    self.assertEqual(get("/table-art/"+path)[0],404)
            finally:
                server.shutdown()
                t.join()

    def test_theme_survives_server_restart_without_changing_export(self):
        theme={"board":"board-wood","hq":"crete","back":"regiment"}
        lib=Library(self.db,first="table")
        try:
            v=lib.request({})
            key=dict(id=v["id"],rev=v["rev"])
            original=lib.request(dict(op="export",**key))
            after=lib.request(dict(op="theme",theme=theme,**key))
            self.assertEqual(after["state"],v["state"])
            self.assertEqual(after["cursor"],v["cursor"])
            self.assertEqual(lib.request(dict(op="export",**key)),original)
            for value in (dict(theme,hq="../private"),dict(theme,other="file"),{}):
                with self.assertRaises(ValueError):
                    lib.request(dict(op="theme",theme=value,**key))
        finally:
            lib.close()
        lib=Library(self.db)
        try:
            self.assertEqual(lib.request({})["theme"],theme)
        finally:
            lib.close()
