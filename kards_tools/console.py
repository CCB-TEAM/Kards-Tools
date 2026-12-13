"""Durable console metadata. Never store login credentials here."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from contextlib import contextmanager
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from .coordination import guarded, occupied
from .kards_api import (
    PERMANENT_REDEEM_CODES,
    KardsApiError,
    redeem_code,
    run_with_session,
    set_player_name,
)
from .models import CamelModel
from .session_store import update_saved_profile
from .task_manager import submit_multi_account_task
from .vault import get_data_dir, load_vault

router = APIRouter(prefix="/api/console")
log = logging.getLogger(__name__)


@contextmanager
def database():
    root = get_data_dir()
    root.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(root / "console.sqlite3", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def initialize():
    with database() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS folders(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS members(account TEXT PRIMARY KEY, folder TEXT);
        CREATE TABLE IF NOT EXISTS coupons(code TEXT PRIMARY KEY, expiry TEXT, auto INTEGER);
        CREATE TABLE IF NOT EXISTS claimed(account TEXT, code TEXT, PRIMARY KEY(account,code));
        CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY, spec TEXT, due INTEGER, enabled INTEGER, result TEXT);
        CREATE TABLE IF NOT EXISTS queue(account TEXT, code TEXT, active INTEGER DEFAULT 0, PRIMARY KEY(account,code));
        """)
        db.executemany(
            "INSERT OR IGNORE INTO coupons VALUES(?,NULL,0)", [(c,) for c in PERMANENT_REDEEM_CODES]
        )
        db.execute("UPDATE queue SET active=0")


def enqueue(db, ids, codes):
    pairs = [(i, c) for i in set(ids) for c in set(codes)]
    return db.executemany(
        """INSERT OR IGNORE INTO queue(account,code)
        SELECT ?,? WHERE NOT EXISTS(SELECT 1 FROM claimed WHERE account=? AND code=?)""",
        [(i, c, i, c) for i, c in pairs],
    ).rowcount


def eligible_code(code):
    with database() as db:
        rule = db.execute("SELECT expiry FROM coupons WHERE code=?", (code,)).fetchone()
        return not rule or not rule[0] or rule[0] >= date.today().isoformat()


def remember(account_id, code):
    with database() as db:
        db.execute("INSERT OR IGNORE INTO claimed VALUES(?,?)", (account_id, code))


def created(account, folder="", redeemed=()):
    with database() as db:
        if folder:
            db.execute("INSERT OR IGNORE INTO folders VALUES(?)", (folder,))
            db.execute("INSERT OR REPLACE INTO members VALUES(?,?)", (account.id, folder))
        db.executemany("INSERT OR IGNORE INTO claimed VALUES(?,?)", [(account.id, c) for c in redeemed])
        if account.profile:
            eligible = db.execute(
                "SELECT code FROM coupons WHERE auto=1 AND (expiry IS NULL OR expiry>=?)",
                (date.today().isoformat(),),
            )
            enqueue(db, [account.id], [row[0] for row in eligible])


class Move(CamelModel):
    name: str = Field(max_length=64)
    account_ids: list[str] = Field(default_factory=list)


@router.post("/group")
def move(body: Move):
    name = body.name.strip()
    if not name and not body.account_ids:
        raise HTTPException(400, "请输入分组名")
    with database() as db:
        if name:
            db.execute("INSERT OR IGNORE INTO folders VALUES(?)", (name,))
            db.executemany(
                "INSERT OR REPLACE INTO members VALUES(?,?)", [(i, name) for i in body.account_ids]
            )
        else:
            db.executemany("DELETE FROM members WHERE account=?", [(i,) for i in body.account_ids])
    return {"ok": True}


class Plan(CamelModel):
    scope: Literal["all", "fixed", "groups"]
    account_ids: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    hours: int = Field(ge=1, le=8760)
    immediate: bool = False
    wait: bool = True


@router.post("/plans")
def new_plan(body: Plan):
    if (body.scope == "fixed" and not body.account_ids) or (body.scope == "groups" and not body.groups):
        raise HTTPException(400, "未选择账号或分组")
    due = int(time.time()) + (0 if body.immediate else body.hours * 3600)
    with database() as db:
        db.execute(
            "INSERT INTO plans(spec,due,enabled) VALUES(?,?,1)", (body.model_dump_json(by_alias=True), due)
        )
    return {"ok": True}


@router.post("/plans/{plan_id}/{action}")
def change_plan(plan_id: int, action: Literal["pause", "resume", "delete"]):
    with database() as db:
        if action == "delete":
            db.execute("DELETE FROM plans WHERE id=?", (plan_id,))
        elif action == "pause":
            db.execute("UPDATE plans SET enabled=0 WHERE id=?", (plan_id,))
        else:
            row = db.execute("SELECT spec FROM plans WHERE id=?", (plan_id,)).fetchone()
            if not row:
                raise HTTPException(404, "计划不存在")
            db.execute(
                "UPDATE plans SET enabled=1,due=? WHERE id=?",
                (int(time.time()) + json.loads(row[0])["hours"] * 3600, plan_id),
            )
    return {"ok": True}


class Codes(CamelModel):
    codes: list[str] = Field(min_length=1, max_length=100)
    expiry: date | None = None
    auto: bool = False
    edit: bool = False
    save: bool = True
    account_ids: list[str] = Field(default_factory=list)


@router.post("/codes")
def coupons(body: Codes):
    codes = list(dict.fromkeys(c.strip() for c in body.codes if c.strip()))
    today = date.today()
    if not codes or any(len(c) > 200 for c in codes) or (body.expiry and body.expiry < today):
        raise HTTPException(400, "兑换码为空、过长或已过期")
    with database() as db:
        saved = 0
        if body.save:
            sql = "INSERT INTO coupons VALUES(?,?,?) ON CONFLICT(code) DO "
            sql += "UPDATE SET expiry=excluded.expiry,auto=excluded.auto" if body.edit else "NOTHING"
            saved = db.executemany(
                sql, [(c, body.expiry.isoformat() if body.expiry else None, body.auto) for c in codes]
            ).rowcount
        allowed = {
            r[0]
            for r in db.execute(
                "SELECT code FROM coupons WHERE expiry IS NULL OR expiry>=?", (today.isoformat(),)
            )
        }
        queued = enqueue(db, body.account_ids, allowed.intersection(codes))
        return {"saved": saved, "queued": queued}


class Rename(CamelModel):
    name: str = Field(min_length=1, max_length=128)


@router.post("/rename/{account_id}")
@guarded
async def rename(account_id: str, body: Rename):
    from .routes import _persist_profile_updates

    vault = load_vault()
    a = next((a for a in vault.accounts if a.id == account_id), None)
    if not a or not body.name.strip():
        raise HTTPException(400, "未找到账号或呼号为空")

    async def change(jwt, profile):
        result = await set_player_name(jwt, profile.player_id, body.name.strip(), vault.settings)
        profile.player_name = result.get("player_name") or result.get("name") or body.name.strip()
        if isinstance(result.get("player_tag"), int):
            profile.player_tag = result["player_tag"]
        update_saved_profile(a.device_id, profile)
        _persist_profile_updates({a.device_id: profile})
        return {"name": profile.player_name}

    try:
        return await run_with_session(a.device_id, a.device_password, vault.settings, change)
    except KardsApiError as err:
        raise HTTPException(err.status or 502, str(err)) from err


@router.get("")
def snapshot():
    with database() as db:
        return {
            "groups": [r[0] for r in db.execute("SELECT name FROM folders ORDER BY rowid")],
            "members": dict(db.execute("SELECT account,folder FROM members")),
            "codes": [
                dict(r)
                for r in db.execute("""SELECT c.*,
                (SELECT count(*) FROM claimed a WHERE a.code=c.code) AS total,
                (SELECT count(*) FROM queue q WHERE q.code=c.code) AS pending
                FROM coupons c ORDER BY rowid DESC""")
            ],
            "plans": [
                {**dict(r), "spec": json.loads(r["spec"])}
                for r in db.execute("SELECT * FROM plans ORDER BY id DESC")
            ],
            "waiting": dict(db.execute("SELECT account,count(*) FROM queue GROUP BY account")),
            "busy": occupied(),
            "today": date.today().isoformat(),
        }


@router.get("/claims/{account_id}")
def claims(account_id: str):
    with database() as db:
        return [r[0] for r in db.execute("SELECT code FROM claimed WHERE account=?", (account_id,))]


def schedule_due(db, vault, now):
    busy = occupied()
    members = dict(db.execute("SELECT account,folder FROM members"))
    for row in db.execute("SELECT * FROM plans WHERE enabled=1 AND due<=?", (now,)).fetchall():
        plan = Plan.model_validate_json(row["spec"])
        ids = set(plan.account_ids)
        targets = [
            a.id
            for a in vault.accounts
            if plan.scope == "all"
            or (plan.scope == "fixed" and a.id in ids)
            or (plan.scope == "groups" and members.get(a.id) in plan.groups)
        ]
        count = enqueue(db, [i for i in targets if plan.wait or busy.get(i) != "挂机"], [""])
        period = plan.hours * 3600
        due = row["due"] + ((now - row["due"]) // period + 1) * period
        result = f"入队 {count} · 合并或跳过 {len(targets) - count}"
        db.execute("UPDATE plans SET due=?,result=? WHERE id=?", (due, result, row["id"]))


async def process(target, settings, work):
    from .routes import _run_daily_routine_for_account

    alias, did, pw, account = target
    items = work[account.id]
    details = []
    success = True
    response = {}
    try:
        if "" in items:
            try:
                daily = await _run_daily_routine_for_account(
                    alias=alias, device_id=did, device_password=pw, settings=settings
                )
                details.extend(daily["steps"])
                response.update(_deviceId=did, _profile=daily["profile"])
            except Exception as err:
                success = False
                details.append(f"日常收菜失败 · {err}")
        for code in filter(bool, items):
            with database() as db:
                valid = db.execute(
                    """SELECT 1 FROM coupons WHERE code=? AND (expiry IS NULL OR expiry>=?)
                    AND NOT EXISTS (SELECT 1 FROM claimed WHERE account=? AND code=?)""",
                    (code, date.today().isoformat(), account.id, code),
                ).fetchone()
            if not valid:
                details.append(f"{code} · 已过期或已领取")
                continue

            async def claim(jwt, profile):
                return await redeem_code(jwt, code, settings)

            try:
                result = await run_with_session(did, pw, settings, claim)
                status = result.get("status")
                if status in ("redeemCodeClaimed", "redeemCodeAlreadyClaimed"):
                    with database() as db:
                        db.execute("INSERT OR IGNORE INTO claimed VALUES(?,?)", (account.id, code))
                    details.append(code + (" · 成功" if status == "redeemCodeClaimed" else " · 已领取"))
                else:
                    details.append(f"{code} · {status}")
                    success = False
            except Exception as err:
                success = False
                details.append(f"{code} · {err}")
            await asyncio.sleep(0.08)
        return dict(response, ok=success, summary=" · ".join(details), details=details)
    finally:
        with database() as db:
            db.executemany("DELETE FROM queue WHERE account=? AND code=?", [(account.id, c) for c in items])


def tick():
    from .routes import _persist_profile_updates

    now = int(time.time())
    with database() as db:
        if (
            not db.execute("SELECT 1 FROM plans WHERE enabled AND due<=?", (now,)).fetchone()
            and not db.execute("SELECT 1 FROM queue WHERE active=0").fetchone()
        ):
            return
        # Avoid repeatedly decrypting the vault while every target is in a match.
        busy = occupied()
        if not db.execute("SELECT 1 FROM plans WHERE enabled AND due<=?", (now,)).fetchone():
            if all(r[0] in busy for r in db.execute("SELECT DISTINCT account FROM queue WHERE active=0")):
                return
    vault = load_vault()
    accounts = {a.id: a for a in vault.accounts}
    with database() as db:
        schedule_due(db, vault, now)
        work = {}
        busy = occupied()
        for account, code in db.execute("SELECT account,code FROM queue WHERE active=0").fetchall():
            if account not in accounts:
                db.execute("DELETE FROM queue WHERE account=?", (account,))
            elif account not in busy:
                work.setdefault(account, []).append(code)
        if not work:
            return
        db.executemany("UPDATE queue SET active=1 WHERE account=?", [(i,) for i in work])
    targets = [(a.alias, a.device_id, a.device_password, a) for i in work if (a := accounts[i])]

    def completed(items):
        _persist_profile_updates({x["_deviceId"]: x["_profile"] for x in items if "_profile" in x})

    try:
        submit_multi_account_task(
            task_type="automation",
            title=f"日常 / 兑换 · {len(targets)} 个账号",
            targets=targets,
            worker_coro_factory=lambda t: process(t, vault.settings, work),
            on_all_complete=completed,
        )
    except Exception:
        with database() as db:
            db.executemany("UPDATE queue SET active=0 WHERE account=?", [(i,) for i in work])
        raise


async def scheduler():
    while True:
        try:
            await asyncio.to_thread(tick)
        except Exception:
            log.exception("定时任务调度失败")
        await asyncio.sleep(3)
