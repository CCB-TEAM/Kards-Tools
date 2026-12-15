"""Verify management integration without access to either live service."""
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock

from . import admin
from .admin.build import routes,BACKEND
from .library import Library


def query(url="/api/accounts",method="GET",source="service",body=None):
    return dict(op="admin",url=url,method=method,source=source,body=body)


@unittest.skipUnless((admin.DIST/"routes.json").is_file(),"先构建原版管理界面")
class AdminTests(unittest.TestCase):
    def test_parity_table_in_sync(self):
        table=(Path(__file__).parents[1]/"docs/KardsJJ-console-parity.md").read_text("utf8")
        found=re.findall(r"\x60(GET|POST|DELETE|PATCH) (/api/[^\x60]+)\x60",table)
        self.assertEqual(len(set(found)),63)
        self.assertCountEqual(found,[tuple(x) for x in json.loads((admin.DIST/"routes.json").read_text("utf8"))])
        if (BACKEND/"routes.py").is_file():
            self.assertCountEqual(found,[tuple(x) for x in routes()])
        for method,url in found:
            admin.validate(query(re.sub(r"\{\w+\}","example_1",url),method))

    def test_fixed_endpoint_and_method(self):
        for invalid in (query("https://example.org"),query("/api/afk/logs/../settings"),
                        query("/api/status?url=bad"),query("/api/accounts/a/switch","GET"),
                        query("/api/settings","PATCH",body="[]"),query(source="other")):
            with self.assertRaises(ValueError):
                admin.validate(invalid)
        admin.validate(query("/api/current/overview?refresh=false"))
        admin.validate(query("/api/afk/logs/demo.jsonl?tail=10"))

    @patch("client.admin.local")
    def test_disconnect_never_falls_back(self,local):
        local.side_effect=ConnectionRefusedError()
        with self.assertRaises(ValueError):
            admin.dispatch(query(),SimpleNamespace(port=3940))
        local.assert_called_once_with(3939,"GET","/api/version",None)
        with self.assertRaises(ValueError):
            admin.dispatch(query(source="paired"),None)
        self.assertEqual(local.call_count,1)

    @patch("client.admin.local")
    def test_mismatch_never_submits(self,local):
        local.return_value={"version":"1.0.0"}
        with self.assertRaisesRegex(ValueError,"2.0.0"):
            admin.dispatch(query("/api/console/group","POST","paired","{}"),SimpleNamespace(port=7123))
        local.assert_called_once_with(7123,"GET","/api/version",None)

    @patch("client.admin.local")
    def test_private_settings_not_echoed_or_cleared(self,local):
        local.side_effect=[{"version":"2.0.0"},{"settings":{"apiKey":"test-placeholder"}}]
        r=admin.dispatch(query("/api/settings","PATCH","paired",'{"apiKey":"","language":"zh"}'),SimpleNamespace(port=7123))
        self.assertEqual(r["settings"]["apiKey"],"")
        self.assertEqual(json.loads(local.call_args.args[3]),{"language":"zh"})
        self.assertEqual(local.call_args.args[0],7123)

    def test_legacy_seat_never_inherits_manual_authority(self):
        with TemporaryDirectory() as directory:
            library=Library(directory)
            try:
                library.paired=Mock()
                with patch("client.spectate._get",return_value={"workers":[]}) as public:
                    view=library.request(dict(op="watch",source="service"))
                    self.assertFalse(view["paired"])
                    public.assert_called_once_with("dashboard")
                with self.assertRaises(ValueError):
                    library.request(dict(op="watch-control",source="service",command="manual"))
                library.paired.fetch.assert_not_called()
                library.paired.command.assert_not_called()
            finally:
                library.close()

    @patch("client.admin.local")
    def test_preview_cannot_reach_live_backend(self,local):
        from .admin.preview import Preview
        demo=Preview(None,{"snapshot":{}})
        with self.assertRaises(ValueError):
            admin.dispatch(query("/api/afk/batch-start","POST"),None,demo)
        admin.dispatch(query("/api/console/group","POST",body='{"name":"demo","accountIds":["alpha"]}'),None,demo)
        self.assertIn("demo",demo.groups["service"])
        self.assertNotIn("demo",demo.groups["paired"])
        local.assert_not_called()

    def test_player_inventory_is_resolved_by_identity(self):
        from .admin.preview import Preview,demo_book
        with TemporaryDirectory() as directory:
            library=Library(directory)
            try:
                library.preview=Preview(None,{"snapshot":{}})
                demo_book(library)
                path="/api/current/overview?refresh=false"
                old=library.request(query(path,source="service"))
                self.assertNotIn("jjBook",old)
                own=library.request(query(path,source="paired"))
                saved=library.request(dict(op="collection-read",scope=own["jjBook"]))
                self.assertEqual(saved["archiveName"],"独立练习席")
                self.assertEqual(saved["inventory"]["types"],2)
                self.assertEqual(saved["inventory"]["wildcards"],3)
                self.assertEqual(saved["inventory"]["locations"],1)
                self.assertEqual(saved["inventory"]["emotes"],2)
                self.assertNotIn("jjBook",library.request(query(path,source="service")))
            finally:
                library.close()
