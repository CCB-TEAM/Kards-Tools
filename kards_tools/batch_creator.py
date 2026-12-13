from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import random
import threading
from typing import Any
import uuid

from .kards_api import (
    PERMANENT_REDEEM_CODES,
    claim_new_player_login_reward,
    complete_all_tutorials,
    fetch_daily_missions,
    fetch_packs,
    finish_daily_mission,
    generate_random_platform_info,
    generate_random_platform_version,
    login_with_device,
    redeem_code,
    refresh_profile_resources,
    set_player_name,
)
from .models import AppSettings, BatchCreateAccountsRequest, StoredAccount
from .console import created, eligible_code
from .vault import generate_device_credentials, load_vault, save_vault, vault_lock

MAX_MISSION_BATCHES = 12

_state_lock = threading.Lock()
_vault_lock = vault_lock
_job_items: list[dict[str, Any]] = []


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_tags(raw: list[str] | str | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()][:10]
    parts = raw.replace("，", ",").split(",")
    return [p.strip() for p in parts if p.strip()][:10]


def _update_item(item_id: str, **fields: Any) -> None:
    with _state_lock:
        for item in _job_items:
            if item["id"] == item_id:
                item.update(fields)
                break


async def _run_single_account_pipeline(
    *,
    item_id: str,
    alias: str,
    tags: list[str],
    note: str,
    req: BatchCreateAccountsRequest,
    settings: AppSettings,
) -> None:
    # Step 1: Generate credentials & random hardware fingerprint
    _update_item(item_id, status="running", percent=12, stageText="生成随机设备凭证与指纹...")
    device_id, device_password = generate_device_credentials()
    platform_info = generate_random_platform_info()
    platform_version = generate_random_platform_version()

    # Step 2: Register / login on server
    _update_item(item_id, percent=25, stageText="正在创建 KARDS 账号...")
    jwt, profile = await login_with_device(
        device_id,
        device_password,
        settings,
        automatic_account_creation=True,
        platform_info=platform_info,
        platform_version=platform_version,
    )

    # Step 3: Set random 6-digit name
    if req.random_six_digit_name:
        _update_item(item_id, percent=40, stageText="设置随机 6 位数字呼号...")
        for _ in range(3):
            candidate = str(random.randint(100000, 999999))
            try:
                name_res = await set_player_name(jwt, profile.player_id, candidate, settings)
                profile.player_name = str(name_res.get("player_name") or name_res.get("name") or candidate)
                if isinstance(name_res.get("player_tag"), int):
                    profile.player_tag = name_res["player_tag"]
                break
            except Exception:
                continue

    # Step 4: Complete 5-nation tutorials
    if req.skip_tutorials:
        _update_item(item_id, percent=52, stageText="跳过五国新手教程...")
        await complete_all_tutorials(
            jwt,
            profile.player_id,
            settings,
            show_eula=profile.show_eula,
            nations=profile.nations,
        )

    # Step 4.5: Claim 8-day new-player login reward if available
    if req.claim_login_reward and profile.new_player_login_reward and profile.new_player_login_reward.claimable:
        _update_item(item_id, percent=62, stageText="领取新手 8 天登录奖励...")
        try:
            await claim_new_player_login_reward(
                jwt,
                profile.player_id,
                settings,
                profile.new_player_login_reward,
            )
        except Exception:
            pass

    # Step 5: Redeem all 4 permanent codes
    redeemed = []
    if req.redeem_permanent:
        _update_item(item_id, percent=70, stageText="兑换 4 个永久兑换码...")
        for code in PERMANENT_REDEEM_CODES:
            if not eligible_code(code):
                continue
            try:
                result = await redeem_code(jwt, code, settings)
                if result.get("status") in ("redeemCodeClaimed", "redeemCodeAlreadyClaimed"):
                    redeemed.append(code)
            except Exception:
                pass
            await asyncio.sleep(0.08)

    # Step 6: Loop and complete all batches of missions until empty
    if req.complete_missions:
        for batch_idx in range(1, MAX_MISSION_BATCHES + 1):
            _update_item(
                item_id,
                percent=min(88, 72 + batch_idx * 4),
                stageText=f"完成新手任务（第 {batch_idx} 批）...",
            )
            missions = await fetch_daily_missions(jwt, profile.player_id, settings)
            pending = [m for m in missions if not m.get("completed_date") and not m.get("canceled")]
            if not pending:
                break
            progressed = 0
            for m in pending:
                try:
                    await finish_daily_mission(
                        jwt,
                        profile.player_id,
                        int(m["id"]),
                        int(m.get("counter") or 0),
                        settings,
                    )
                    progressed += 1
                except Exception:
                    continue
            if progressed == 0:
                break
            await asyncio.sleep(0.15)

    # Step 7: Final refresh on the same JWT & save to encrypted vault
    _update_item(item_id, percent=94, stageText="刷新档案并保存至加密账号库...")
    final_profile = await refresh_profile_resources(device_id, jwt, profile, settings)
    packs = await fetch_packs(jwt, final_profile.player_id, settings)
    missions_after = await fetch_daily_missions(jwt, final_profile.player_id, settings)
    final_profile.unopened_packs_count = len(packs)
    final_profile.pending_missions_count = len(
        [m for m in missions_after if not m.get("completed_date") and not m.get("canceled")]
    )

    now = _now_iso()
    account_id = str(uuid.uuid4())
    stored = StoredAccount(
        id=account_id,
        alias=alias,
        note=note,
        tags=tags,
        device_id=device_id,
        device_password=device_password,
        created_at=now,
        updated_at=now,
        last_switched_at=None,
        profile=final_profile,
    )
    with _vault_lock:
        vault = load_vault()
        vault.accounts.insert(0, stored)
        save_vault(vault)
    created(stored,req.group,redeemed)

    display_name = (
        f"{final_profile.player_name}#{final_profile.player_tag}"
        if final_profile.player_tag > 0
        else final_profile.player_name
    )
    _update_item(
        item_id,
        status="done",
        percent=100,
        stageText=f"创建完成 ({display_name})",
        accountId=account_id,
    )


def _worker_thread_entry(
    *,
    item_id: str,
    alias: str,
    tags: list[str],
    note: str,
    req: BatchCreateAccountsRequest,
    settings: AppSettings,
) -> None:
    try:
        asyncio.run(
            _run_single_account_pipeline(
                item_id=item_id,
                alias=alias,
                tags=tags,
                note=note,
                req=req,
                settings=settings,
            )
        )
    except Exception as err:
        _update_item(
            item_id,
            status="error",
            stageText=f"失败: {err}",
            error=str(err),
        )


def start_batch_create_job(req: BatchCreateAccountsRequest) -> dict[str, Any]:
    with _vault_lock:
        vault = load_vault()
        settings = vault.settings
        base_num = len(vault.accounts)

    prefix = req.alias_prefix.strip() or "小号"
    tags = _parse_tags(req.tags)
    note = req.note.strip()
    job_id = str(uuid.uuid4())[:8]

    new_items: list[dict[str, Any]] = []
    for idx in range(req.count):
        item_id = str(uuid.uuid4())
        alias = f"{prefix} {base_num + idx + 1}"
        item = {
            "id": item_id,
            "jobId": job_id,
            "tempAlias": alias,
            "status": "queued",
            "percent": 0,
            "stageText": "等待并发线程启动...",
            "accountId": None,
            "error": None,
        }
        new_items.append(item)

    with _state_lock:
        _job_items[:0] = new_items
        if len(_job_items) > 100:
            del _job_items[100:]

    # Spawn one dedicated daemon thread per account so the main FastAPI loop
    # stays completely free for the user's primary machine account and UI.
    for item in new_items:
        t = threading.Thread(
            target=_worker_thread_entry,
            kwargs={
                "item_id": item["id"],
                "alias": item["tempAlias"],
                "tags": tags,
                "note": note,
                "req": req,
                "settings": settings,
            },
            daemon=True,
        )
        t.start()

    return {"jobId": job_id, "items": new_items}


def get_batch_create_status() -> dict[str, Any]:
    with _state_lock:
        items = [dict(item) for item in _job_items]
    active = any(item["status"] in ("queued", "running") for item in items)
    return {"active": active, "items": items}


def clear_finished_batch_items() -> None:
    with _state_lock:
        _job_items[:] = [item for item in _job_items if item["status"] in ("queued", "running")]
