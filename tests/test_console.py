import asyncio
import os
import tempfile
import time
import unittest
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from kards_tools import afk_manager, coordination, routes, task_manager
from kards_tools import console as c
from kards_tools.models import (
    AccountProfile,
    BatchAccountsRequest,
    StoredAccount,
    GenerateAccountRequest,
    RegistrySnapshot,
)
from kards_tools.vault import load_vault, save_vault


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, KARDS_TOOLS_DATA_DIR=tmp.name))
        c.initialize()
        self.v = load_vault()
        for i in range(4):
            self.v.accounts.append(
                StoredAccount(
                    id=str(i),
                    alias="A" + str(i),
                    created_at="now",
                    updated_at="now",
                    device_id="dev" + str(i),
                    device_password="test",
                    profile=AccountProfile(player_id=i, user_id=i, refreshed_at="now"),
                )
            )
        save_vault(self.v)

    def test_no_lost_writes(self):
        a, b, d = load_vault(), load_vault(), load_vault()
        a.accounts[0].alias = "edited"
        a.settings.game_exe_path = "custom"
        save_vault(a)
        b.accounts[0].profile.gold = 123
        save_vault(b)
        d.accounts.pop()
        save_vault(d)
        a.accounts[1].note = "new"
        save_vault(a)
        saved = load_vault()
        self.assertEqual(
            (
                saved.accounts[0].profile.gold,
                saved.accounts[0].alias,
                saved.settings.game_exe_path,
                len(saved.accounts),
                saved.accounts[1].note,
            ),
            (123, "edited", "custom", 3, "new"),
        )

    def test_multi_group_restart(self):
        c.move(c.Move(name="a", account_ids=["0", "1"]))
        c.move(c.Move(name="b", account_ids=["2"]))
        c.new_plan(c.Plan(scope="groups", groups=["a", "b"], hours=4))
        p = c.snapshot()["plans"][0]
        now = p["due"] + 3600 * 9
        with c.database() as db:
            c.schedule_due(db, self.v, now)
        self.assertEqual(c.snapshot()["waiting"], {"0": 1, "1": 1, "2": 1})
        self.assertEqual(c.snapshot()["plans"][0]["due"], p["due"] + 3600 * 12)
        with c.database() as db:
            db.execute("UPDATE queue SET active=1")
        c.initialize()
        c.move(c.Move(name="b", account_ids=["3"]))
        with c.database() as db:
            c.schedule_due(db, self.v, now + 3600 * 4)
            self.assertEqual(db.execute("SELECT count(*) FROM queue WHERE active=0").fetchone()[0], 4)
        c.change_plan(p["id"], "pause")
        self.assertFalse(c.snapshot()["plans"][0]["enabled"])
        with self.assertRaises(HTTPException):
            c.new_plan(c.Plan(scope="fixed", hours=1))

    def test_coupon_dedup_dates(self):
        with self.assertRaises(HTTPException):
            c.coupons(c.Codes(codes=["old"], expiry=date.today() - timedelta(days=1)))
        c.coupons(c.Codes(codes=["ok", "ok"], auto=True, expiry=date.today()))
        c.coupons(c.Codes(codes=["forever"], auto=True))
        c.created(self.v.accounts[0], "a", ["ok"])
        c.created(self.v.accounts[1], "a")
        c.created(self.v.accounts[1], "a")
        self.assertEqual(c.snapshot()["waiting"], {"0": 1, "1": 2})
        self.assertEqual(c.claims("0"), ["ok"])
        with c.database() as db:
            db.execute("UPDATE coupons SET expiry='2000-01-01' WHERE code='ok'")

        async def session(did, pw, settings, fn):
            return await fn("token", None)

        with (
            patch.object(c, "run_with_session", session),
            patch.object(
                c, "redeem_code", AsyncMock(return_value={"status": "redeemCodeAlreadyClaimed"})
            ) as claim,
        ):
            asyncio.run(
                c.process(
                    ("test", "dev", "pw", self.v.accounts[1]), self.v.settings, {"1": ["ok", "forever"]}
                )
            )
            self.assertEqual(claim.await_count, 1)
        self.assertEqual(c.claims("1"), ["forever"])
        self.assertEqual(c.coupons(c.Codes(codes=["forever"], account_ids=["1"]))["queued"], 0)

    def test_schedule_wait_and_skip(self):
        with coordination.exclusive("0"):
            c.new_plan(c.Plan(scope="all", hours=1, immediate=True, wait=True))
            with patch.object(c, "submit_multi_account_task") as submit:
                c.tick()
                self.assertEqual(len(submit.call_args.kwargs["targets"]), 3)
            with self.assertRaises(HTTPException):
                asyncio.run(routes.delete_account("0"))
        with patch.object(c, "submit_multi_account_task") as submit:
            c.tick()
            self.assertEqual(submit.call_args.kwargs["targets"][0][3].id, "0")
        self.assertEqual(routes._resolve_target_accounts(self.v, []), [])

    def test_rename_and_cached_profile(self):
        async def session(did, pw, settings, fn):
            return await fn("token", self.v.accounts[0].profile)

        with (
            patch.object(c, "run_with_session", session),
            patch.object(c, "update_saved_profile"),
            patch.object(c, "set_player_name", AsyncMock(return_value={"player_name": "new"})),
        ):
            asyncio.run(c.rename("0", c.Rename(name="new")))
        saved = load_vault().accounts[0]
        self.assertEqual((saved.alias, saved.profile.player_name), ("A0", "new"))

    def test_afk_queue_cancel(self):
        with (
            patch.object(afk_manager, "MAX_ACTIVE", 0),
            patch.object(afk_manager, "_workers", {}),
            patch.object(afk_manager, "_stop_events", {}),
        ):
            afk_manager.start_afk_for_account("0", minutes=60)
            self.assertEqual(afk_manager._workers["0"]["phase"], "等待挂机名额")
            with self.assertRaises(ValueError):
                afk_manager.start_afk_for_account("0")
            asyncio.run(routes.stop_selected(BatchAccountsRequest(account_ids=["0"])))
            self.assertNotIn("0", coordination.occupied())

    def test_timed_afk(self):
        with (
            patch.object(afk_manager, "_workers", {"0": {"deadline": 10}}),
            patch.object(afk_manager.time, "time", return_value=10),
        ):
            self.assertTrue(afk_manager.deadline_reached("0"))
            self.assertFalse(afk_manager.deadline_reached("1"))

    def test_new_account_and_offline_scheduler(self):
        c.coupons(c.Codes(codes=["AUTO"], auto=True))
        with (
            patch.object(
                routes,
                "read_kards_registry",
                return_value=RegistrySnapshot(exists=False, device_id=None, device_password=None),
            ),
            patch.object(
                routes, "login_with_device", AsyncMock(return_value=("token", self.v.accounts[0].profile))
            ),
        ):
            offline = asyncio.run(routes.generate_account(GenerateAccountRequest(alias="local")))
            created = asyncio.run(
                routes.generate_account(GenerateAccountRequest(alias="new", group="g", create_on_server=True))
            )
        key = created["account"]["id"]
        self.assertNotIn(offline["account"]["id"], c.snapshot()["waiting"])
        self.assertEqual(c.snapshot()["members"][key], "g")
        c.new_plan(c.Plan(scope="groups", groups=["g"], hours=4, immediate=True))

        async def session(did, pw, settings, fn):
            return await fn("token", None)

        async def routine(**kwargs):
            return {"steps": ["ok"], "profile": self.v.accounts[0].profile}

        with (
            patch.object(routes, "_run_daily_routine_for_account", routine),
            patch.object(c, "run_with_session", session),
            patch.object(c, "redeem_code", AsyncMock(return_value={"status": "redeemCodeClaimed"})) as claim,
            patch.object(task_manager, "_tasks_cache", []),
        ):
            c.tick()
            for _ in range(100):
                if not task_manager.list_tasks()["active"] and key not in coordination.occupied():
                    break
                time.sleep(0.03)
            self.assertEqual(task_manager.list_tasks()["tasks"][0]["status"], "done")
            self.assertEqual(c.claims(key), ["AUTO"])
            c.tick()
            self.assertEqual(claim.await_count, 1)
            self.assertFalse(c.snapshot()["waiting"])

    def test_busy_plan_can_skip(self):
        self.assertTrue(coordination.reserve("2", "挂机"))
        try:
            c.new_plan(c.Plan(scope="all", hours=4, immediate=True, wait=False))
            with c.database() as db:
                c.schedule_due(db, self.v, int(time.time()))
            self.assertNotIn("2", c.snapshot()["waiting"])
            self.assertEqual(len(c.snapshot()["waiting"]), 3)
        finally:
            coordination.release("2")
