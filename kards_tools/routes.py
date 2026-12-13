from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import httpx
from pathlib import Path
from typing import Any
import uuid

from fastapi import APIRouter, HTTPException, Depends

from .afk_manager import (
    clear_afk_matches,
    get_afk_dashboard,
    get_battle_view,
    start_afk_for_account,
    stop_afk_for_account,
    stop_all_afk,
)
from .coordination import guarded, occupied, exclusive
from .console import created, eligible_code, remember
from .batch_creator import (
    clear_finished_batch_items,
    get_batch_create_status,
    start_batch_create_job,
)
from .crypto import (
    decrypt_portable_json,
    encrypt_portable_json,
    hash_device_id,
    mask_device_id,
)
from .kards_api import (
    KardsApiError,
    claim_crate,
    claim_free_store_offer,
    claim_national_reward,
    claim_new_player_login_reward,
    complete_all_tutorials,
    extract_free_offers,
    fetch_daily_missions,
    fetch_decks,
    fetch_packs,
    fetch_player_stats,
    fetch_server_config,
    fetch_store_offers,
    finish_daily_mission,
    link_email_account,
    login_with_device,
    normalize_session_username,
    set_player_name,
    open_pack,
    redeem_code,
    refresh_profile_resources,
    run_with_session,
)
from .session_store import get_saved_session, update_saved_profile
from .models import (
    AccountProfile,
    AppSettings,
    BackupNowRequest,
    BatchAccountsRequest,
    BatchCreateAccountsRequest,
    ClaimNationRewardRequest,
    ClaimStoreFreeRequest,
    CreateAccountRequest,
    ExportVaultRequest,
    FinishMissionRequest,
    GenerateAccountRequest,
    ImportCurrentRequest,
    ImportVaultRequest,
    LinkEmailRequest,
    OpenPackRequest,
    RedeemBatchRequest,
    RedeemRequest,
    RunCustomScriptRequest,
    BatchStartAfkRequest,
    StartAfkRequest,
    StoredAccount,
    SwitchAccountRequest,
    UpdateAccountRequest,
    UpdateSettingsRequest,
    VaultData,
)
from .process import (
    detect_kards_exe_candidates,
    get_kards_process_status,
    launch_kards_game,
    stop_kards_processes,
)
from .registry import read_kards_registry, write_kards_registry
from .scripts_runner import ScriptContext, list_custom_scripts, run_custom_script
from .task_manager import (
    clear_finished_tasks,
    get_task,
    list_tasks,
    submit_multi_account_task,
)
from .vault import (
    add_backup_record,
    generate_device_credentials,
    get_data_dir,
    load_vault,
    save_vault,
    to_public_account,
    to_public_backup,
    vault_lock,
)

router = APIRouter(prefix="/api")

NATION_API_NAMES = {
    "britain": "Britain",
    "germany": "Germany",
    "japan": "Japan",
    "soviet": "Soviet",
    "usa": "USA",
}


def _parse_tags(raw: list[str] | str | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()][:10]
    parts = raw.replace("，", ",").split(",")
    return [p.strip() for p in parts if p.strip()][:10]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _raise_api_http_error(err: KardsApiError) -> None:
    status = err.status if 400 <= err.status < 600 else 502
    raise HTTPException(status_code=status, detail=err.message)


def _compute_claimable_nations(profile: AccountProfile) -> list[dict[str, Any]]:
    claimable: list[dict[str, Any]] = []
    for key, faction in NATION_API_NAMES.items():
        level = getattr(profile.nations, key)
        claimed = getattr(profile.nations_claimed, key)
        if level > claimed:
            claimable.append(
                {
                    "key": key,
                    "faction": faction,
                    "currentLevel": level,
                    "claimedLevel": claimed,
                    "nextLevel": claimed + 1,
                }
            )
    return claimable


def _require_current_credentials() -> tuple[str, str]:
    reg = read_kards_registry()
    if not reg.device_id or not reg.device_password:
        raise HTTPException(
            status_code=400,
            detail="本机注册表 HKCU\\SOFTWARE\\Kards 中未找到有效设备凭证",
        )
    return reg.device_id, reg.device_password


async def _run_daily_routine_for_account(
    *,
    alias: str,
    device_id: str,
    device_password: str,
    settings: AppSettings,
) -> dict[str, Any]:
    async def _execute(jwt: str, profile: AccountProfile) -> dict[str, Any]:
        # Probe/refresh resources first so an expired/revoked JWT triggers 401 auto-relogin
        try:
            profile = await refresh_profile_resources(device_id, jwt, profile, settings)
        except KardsApiError as err:
            if err.status == 401:
                raise

        steps: list[str] = []

        # 0. New player 8-day login reward
        if profile.new_player_login_reward and profile.new_player_login_reward.claimable:
            try:
                res_lr = await claim_new_player_login_reward(
                    jwt,
                    profile.player_id,
                    settings,
                    profile.new_player_login_reward,
                )
                if res_lr is not None:
                    profile.new_player_login_reward.day += 1
                    profile.new_player_login_reward.claimable = False
                    update_saved_profile(device_id, profile)
                    steps.append(f"8天登录奖励: 已领取第 {res_lr.get('day', profile.new_player_login_reward.day)} 天")
            except Exception as err:
                steps.append(f"8天登录奖励失败: {err}")

        # 1. Store free offers
        try:
            store_data = await fetch_store_offers(jwt, settings)
            free_offers = [o for o in extract_free_offers(store_data) if o["claimable"]]
            claimed_store = 0
            for offer in free_offers:
                await claim_free_store_offer(
                    jwt,
                    offer["offerId"],
                    offer["groupId"],
                    offer["group"],
                    settings,
                    free_currencies=offer.get("freeCurrencies"),
                )
                claimed_store += 1
            steps.append(f"商店免费: 领取 {claimed_store} 项")
        except Exception as err:
            steps.append(f"商店免费失败: {err}")

        # 2. Daily missions
        try:
            missions = await fetch_daily_missions(jwt, profile.player_id, settings)
            pending = [m for m in missions if not m.get("completed_date") and not m.get("canceled")]
            finished = 0
            for m in pending:
                try:
                    await finish_daily_mission(
                        jwt,
                        profile.player_id,
                        int(m["id"]),
                        int(m.get("counter") or 0),
                        settings,
                    )
                    finished += 1
                except Exception:
                    continue
            steps.append(f"每日任务: 完成 {finished}/{len(pending)} 个")
        except Exception as err:
            steps.append(f"每日任务失败: {err}")

        # 3. Crate claim
        if profile.claimable_crate_level > 0:
            try:
                await claim_crate(jwt, settings)
                steps.append(f"军需箱: 已领取 (Lv.{profile.claimable_crate_level})")
            except Exception as err:
                steps.append(f"军需箱失败: {err}")
        else:
            steps.append("军需箱: 暂无可领")

        # 4. Nation rewards (disabled in daily harvest per user preference)
        steps.append("国家奖励: 已跳过（日常收菜不领取）")

        # Refresh balances on the same session
        try:
            profile = await refresh_profile_resources(device_id, jwt, profile, settings)
        except Exception:
            update_saved_profile(device_id, profile)

        return {
            "alias": alias,
            "ok": True,
            "steps": steps,
            "profile": profile,
        }

    return await run_with_session(device_id, device_password, settings, _execute)


@router.get("/status")
async def get_status():
    reg = read_kards_registry()
    proc = get_kards_process_status()
    vault = load_vault()

    matched = (
        next(
            (
                a
                for a in vault.accounts
                if a.device_id == reg.device_id and a.device_password == reg.device_password
            ),
            None,
        )
        if reg.device_id and reg.device_password
        else None
    )

    return {
        "registry": {
            "exists": reg.exists,
            "hasCredentials": bool(reg.device_id and reg.device_password),
            "deviceIdMasked": mask_device_id(reg.device_id) if reg.device_id else None,
            "deviceIdHash": hash_device_id(reg.device_id) if reg.device_id else None,
            "matchedAccountId": matched.id if matched else None,
            "matchedAccountAlias": matched.alias if matched else None,
        },
        "process": proc.model_dump(by_alias=True),
        "accountCount": len(vault.accounts),
        "backupCount": len(vault.backups),
    }


@router.get("/server-config")
async def get_server_config():
    try:
        cfg = await fetch_server_config()
        return {"ok": True, "config": cfg}
    except KardsApiError as err:
        _raise_api_http_error(err)


# ============================================================================
# Current Machine Active Account Workspace
# ============================================================================


async def _reserve_current():
    reg = read_kards_registry()
    if not reg.device_id:
        yield
        return
    current = next((a for a in load_vault().accounts if a.device_id==reg.device_id),None)
    with exclusive(current.id if current else "local:"+reg.device_id):
        yield


@router.get("/current/overview", dependencies=[Depends(_reserve_current)])
async def get_current_overview(refresh: bool = False):
    reg = read_kards_registry()
    vault = load_vault()
    if not reg.device_id or not reg.device_password:
        return {
            "hasCredentials": False,
            "matchedAccountId": None,
            "matchedAccountAlias": None,
            "profile": None,
            "stats": [],
            "missions": [],
            "packs": [],
            "decks": [],
            "freeOffers": [],
            "claimableNations": [],
        }

    matched = next(
        (
            a
            for a in vault.accounts
            if a.device_id == reg.device_id and a.device_password == reg.device_password
        ),
        None,
    )

    async def _load_overview(jwt: str, profile: AccountProfile):
        if refresh:
            profile = await refresh_profile_resources(reg.device_id or "", jwt, profile, vault.settings)

        results = await asyncio.gather(
            fetch_player_stats(jwt, profile.player_id, vault.settings),
            fetch_daily_missions(jwt, profile.player_id, vault.settings),
            fetch_packs(jwt, profile.player_id, vault.settings),
            fetch_decks(jwt, profile.player_id, vault.settings),
            fetch_store_offers(jwt, vault.settings),
            return_exceptions=True,
        )
        for item in results:
            if isinstance(item, KardsApiError) and item.status == 401:
                raise item
        return profile, results

    try:
        profile, results = await run_with_session(
            reg.device_id,
            reg.device_password,
            vault.settings,
            _load_overview,
        )
    except KardsApiError as err:
        _raise_api_http_error(err)

    stats = results[0] if isinstance(results[0], list) else []
    missions = results[1] if isinstance(results[1], list) else []
    packs = results[2] if isinstance(results[2], list) else []
    decks = results[3] if isinstance(results[3], list) else []
    free_offers = extract_free_offers(results[4]) if isinstance(results[4], dict) else []

    pending_missions = [m for m in missions if not m.get("completed_date") and not m.get("canceled")]
    profile.unopened_packs_count = len(packs)
    profile.pending_missions_count = len(pending_missions)
    update_saved_profile(reg.device_id, profile)

    if matched is not None:
        matched.profile = profile
        matched.updated_at = _now_iso()
        save_vault(vault)

    return {
        "hasCredentials": True,
        "deviceIdMasked": mask_device_id(reg.device_id),
        "matchedAccountId": matched.id if matched else None,
        "matchedAccountAlias": matched.alias if matched else None,
        "profile": profile.model_dump(by_alias=True),
        "stats": stats,
        "missions": missions,
        "packs": packs,
        "decks": decks,
        "freeOffers": free_offers,
        "claimableNations": _compute_claimable_nations(profile),
    }


@router.post("/current/claim-crate", dependencies=[Depends(_reserve_current)])
async def current_claim_crate():
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        res = await claim_crate(jwt, vault.settings)
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            pass
        return res

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/claim-nation-reward", dependencies=[Depends(_reserve_current)])
async def current_claim_nation_reward(body: ClaimNationRewardRequest):
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        res = await claim_national_reward(jwt, body.faction, body.level, vault.settings)
        key = body.faction.strip().lower()
        if hasattr(profile.nations_claimed, key):
            current_claimed = getattr(profile.nations_claimed, key)
            if body.level > current_claimed:
                setattr(profile.nations_claimed, key, body.level)
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            update_saved_profile(device_id, profile)
        return res

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/missions/finish", dependencies=[Depends(_reserve_current)])
async def current_finish_mission(body: FinishMissionRequest):
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        res = await finish_daily_mission(
            jwt,
            profile.player_id,
            body.mission_id,
            body.counter,
            vault.settings,
        )
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            pass
        return res

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/store/claim-free", dependencies=[Depends(_reserve_current)])
async def current_claim_store_free(body: ClaimStoreFreeRequest | None = None):
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        if body and body.offer_id is not None:
            res = await claim_free_store_offer(
                jwt,
                body.offer_id,
                body.group_id,
                body.group,
                vault.settings,
                free_currencies=["gold", "diamonds"],
            )
            try:
                await refresh_profile_resources(device_id, jwt, profile, vault.settings)
            except Exception:
                pass
            return {"claimed": 1, "receipts": [res]}

        store_data = await fetch_store_offers(jwt, vault.settings)
        free_offers = [o for o in extract_free_offers(store_data) if o["claimable"]]
        receipts = []
        for offer in free_offers:
            receipt = await claim_free_store_offer(
                jwt,
                offer["offerId"],
                offer["groupId"],
                offer["group"],
                vault.settings,
                free_currencies=offer.get("freeCurrencies"),
            )
            receipts.append(receipt)
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            pass
        return {"claimed": len(receipts), "receipts": receipts}

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/packs/open", dependencies=[Depends(_reserve_current)])
async def current_open_pack(body: OpenPackRequest):
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        res = await open_pack(jwt, profile.player_id, body.pack_id, vault.settings)
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            pass
        return res

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/packs/open-all", dependencies=[Depends(_reserve_current)])
async def current_open_all_packs():
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        packs = await fetch_packs(jwt, profile.player_id, vault.settings)
        opened: list[dict[str, Any]] = []
        total_dust = 0
        for pack in packs:
            pack_id = pack.get("id")
            if pack_id is None:
                continue
            res = await open_pack(jwt, profile.player_id, int(pack_id), vault.settings)
            total_dust += int(res.get("total_dust") or 0)
            opened.append({"packId": pack_id, "cardSet": pack.get("card_set"), **res})
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            pass
        return {"openedCount": len(opened), "totalDust": total_dust, "results": opened}

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/redeem", dependencies=[Depends(_reserve_current)])
async def current_redeem_code(body: RedeemRequest):
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        if not eligible_code(body.code):
            raise HTTPException(400,"兑换码已过期")
        res = await redeem_code(jwt, body.code, vault.settings)
        matched = next((a for a in vault.accounts if a.device_id == device_id),None)
        if matched and res.get("status") in {"redeemCodeClaimed","redeemCodeAlreadyClaimed"}:
            remember(matched.id,body.code)
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            pass
        return res

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/tutorials/skip-all", dependencies=[Depends(_reserve_current)])
async def current_skip_all_tutorials():
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        res = await complete_all_tutorials(
            jwt,
            profile.player_id,
            vault.settings,
            show_eula=profile.show_eula,
            nations=profile.nations,
        )
        profile.tutorials_done = max(profile.tutorials_done, len(res["skippedFactions"]))
        update_saved_profile(device_id, profile)
        return {
            "ok": len(res["failedFactions"]) == 0,
            **res,
            "profile": profile.model_dump(by_alias=True),
        }

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


@router.post("/current/login-reward/claim", dependencies=[Depends(_reserve_current)])
async def current_claim_login_reward():
    device_id, device_password = _require_current_credentials()
    vault = load_vault()

    async def _action(jwt: str, profile: AccountProfile):
        if not profile.new_player_login_reward or not profile.new_player_login_reward.claimable:
            raise HTTPException(status_code=400, detail="当前没有可领取的新手 8 天登录奖励")
        res = await claim_new_player_login_reward(
            jwt,
            profile.player_id,
            vault.settings,
            profile.new_player_login_reward,
        )
        profile.new_player_login_reward.day += 1
        profile.new_player_login_reward.claimable = False
        try:
            await refresh_profile_resources(device_id, jwt, profile, vault.settings)
        except Exception:
            update_saved_profile(device_id, profile)
        return res or {}

    try:
        return await run_with_session(device_id, device_password, vault.settings, _action)
    except KardsApiError as err:
        _raise_api_http_error(err)


# ============================================================================
# Scripts & Multi-Account Batch Automation
# ============================================================================


def _resolve_target_accounts(
    vault: VaultData,
    account_ids: list[str] | None,
) -> list[tuple[str, str, str, StoredAccount | None]]:
    """Return list of (alias, device_id, device_password, stored_account)."""
    if account_ids is not None:
        ids = set(account_ids)
        selected = [a for a in vault.accounts if a.id in ids]
        return [(a.alias, a.device_id, a.device_password, a) for a in selected]

    did, dpw = _require_current_credentials()
    matched = next(
        (a for a in vault.accounts if a.device_id == did and a.device_password == dpw),
        None,
    )
    return [(matched.alias if matched else "当前本机账号", did, dpw, matched)]


def _persist_profile_updates(updates: dict[str, AccountProfile]) -> None:
    if not updates:
        return
    now = _now_iso()
    with vault_lock:
        vault = load_vault()
        changed = False
        for acc in vault.accounts:
            if acc.device_id in updates:
                acc.profile = updates[acc.device_id]
                acc.updated_at = now
                changed = True
        if changed:
            save_vault(vault)


@router.get("/tasks")
async def api_list_tasks():
    return list_tasks()


@router.get("/tasks/{task_id}")
async def api_get_task(task_id: str):
    task = get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="未找到指定任务")
    return {"task": task}


@router.delete("/tasks")
async def api_clear_tasks():
    clear_finished_tasks()
    return {"cleared": True}


@router.post("/scripts/builtin/claim-free-store")
async def script_claim_free_store(body: BatchAccountsRequest):
    vault = load_vault()
    settings = vault.settings
    targets = _resolve_target_accounts(vault, body.account_ids)

    async def worker(target: tuple[str, str, str, StoredAccount | None]) -> dict[str, Any]:
        _alias, did, dpw, _stored = target

        async def _act(jwt: str, profile: AccountProfile) -> dict[str, Any]:
            store_data = await fetch_store_offers(jwt, settings)
            free_offers = [o for o in extract_free_offers(store_data) if o["claimable"]]
            claimed_titles: list[str] = []
            for offer in free_offers:
                await claim_free_store_offer(
                    jwt,
                    offer["offerId"],
                    offer["groupId"],
                    offer["group"],
                    settings,
                    free_currencies=offer.get("freeCurrencies"),
                )
                claimed_titles.append(offer["title"])
            try:
                profile = await refresh_profile_resources(did, jwt, profile, settings)
            except Exception:
                pass
            return {
                "summary": f"领取 {len(claimed_titles)} 项免费商品" if claimed_titles else "暂无可领免费内容",
                "details": claimed_titles,
                "_deviceId": did,
                "_profile": profile,
            }

        return await run_with_session(did, dpw, settings, _act)

    def on_done(items: list[dict[str, Any]]) -> None:
        updates = {
            item["_deviceId"]: item["_profile"]
            for item in items
            if item.get("ok") and "_deviceId" in item and isinstance(item.get("_profile"), AccountProfile)
        }
        _persist_profile_updates(updates)

    task = submit_multi_account_task(
        task_type="claim-free-store",
        title=f"领取商店免费内容 ({len(targets)} 个账号)",
        targets=targets,
        worker_coro_factory=worker,
        on_all_complete=on_done,
    )
    return {"taskId": task["id"], "task": task}


@router.post("/scripts/builtin/daily-routine")
async def script_daily_routine(body: BatchAccountsRequest):
    vault = load_vault()
    settings = vault.settings
    targets = _resolve_target_accounts(vault, body.account_ids)

    async def worker(target: tuple[str, str, str, StoredAccount | None]) -> dict[str, Any]:
        alias, did, dpw, _stored = target
        res = await _run_daily_routine_for_account(
            alias=alias,
            device_id=did,
            device_password=dpw,
            settings=settings,
        )
        return {
            "summary": " · ".join(res["steps"]),
            "details": res["steps"],
            "_deviceId": did,
            "_profile": res["profile"],
        }

    def on_done(items: list[dict[str, Any]]) -> None:
        updates = {
            item["_deviceId"]: item["_profile"]
            for item in items
            if item.get("ok") and "_deviceId" in item and isinstance(item.get("_profile"), AccountProfile)
        }
        _persist_profile_updates(updates)

    task = submit_multi_account_task(
        task_type="daily-routine",
        title=f"一键日常收菜 ({len(targets)} 个账号)",
        targets=targets,
        worker_coro_factory=worker,
        on_all_complete=on_done,
    )
    return {"taskId": task["id"], "task": task}


@router.post("/scripts/builtin/redeem-batch")
async def script_redeem_batch(body: RedeemBatchRequest):
    codes = [c.strip() for c in body.codes if c.strip()]
    if not codes:
        raise HTTPException(status_code=400, detail="请至少输入一个兑换码")

    vault = load_vault()
    settings = vault.settings
    targets = _resolve_target_accounts(vault, body.account_ids)

    async def worker(target: tuple[str, str, str, StoredAccount | None]) -> dict[str, Any]:
        _alias, did, dpw, _stored = target

        async def _act(jwt: str, _profile: AccountProfile) -> dict[str, Any]:
            details: list[str] = []
            claimed = 0
            for code in dict.fromkeys(codes):
                if not eligible_code(code):
                    details.append(f"{code}: 过期跳过")
                    continue
                try:
                    resp = await redeem_code(jwt, code, settings)
                    st = resp.get("status", "unknown")
                    if _stored and st in {"redeemCodeClaimed","redeemCodeAlreadyClaimed"}:
                        remember(_stored.id,code)
                    if st == "redeemCodeClaimed":
                        claimed += 1
                        details.append(f"{code}: 成功领取")
                    elif st == "redeemCodeAlreadyClaimed":
                        details.append(f"{code}: 已领取过")
                    else:
                        details.append(f"{code}: {st}")
                except KardsApiError as err:
                    if err.status == 401:
                        raise
                    details.append(f"{code}: 失败 ({err})")
                except Exception as err:
                    details.append(f"{code}: 失败 ({err})")
                await asyncio.sleep(0.08)
            return {
                "summary": f"新领取 {claimed}/{len(codes)} 个兑换码",
                "details": details,
            }

        return await run_with_session(did, dpw, settings, _act)

    task = submit_multi_account_task(
        task_type="redeem-batch",
        title=f"批量兑换码 ({len(codes)} 码 · {len(targets)} 账号)",
        targets=targets,
        worker_coro_factory=worker,
    )
    return {"taskId": task["id"], "task": task}


@router.post("/scripts/builtin/skip-tutorials")
async def script_skip_tutorials(body: BatchAccountsRequest):
    vault = load_vault()
    settings = vault.settings
    targets = _resolve_target_accounts(vault, body.account_ids)

    async def worker(target: tuple[str, str, str, StoredAccount | None]) -> dict[str, Any]:
        _alias, did, dpw, _stored = target

        async def _act(jwt: str, profile: AccountProfile) -> dict[str, Any]:
            res = await complete_all_tutorials(
                jwt,
                profile.player_id,
                settings,
                show_eula=profile.show_eula,
                nations=profile.nations,
            )
            profile.tutorials_done = max(profile.tutorials_done, len(res["skippedFactions"]))
            update_saved_profile(did, profile)
            skipped = res["skippedFactions"]
            already = res["alreadyCompletedFactions"]
            failed = res["failedFactions"]
            details = [
                f"本次跳过: {', '.join(skipped) if skipped else '无'}",
                f"已达 Lv.≥7: {', '.join(already) if already else '无'}",
            ]
            if failed:
                details.append(f"失败: {', '.join(f['faction'] for f in failed)}")
            return {
                "ok": len(failed) == 0,
                "summary": f"跳过 {len(skipped)} 国，已通关 {len(already)} 国",
                "details": details,
                "_deviceId": did,
                "_profile": profile,
            }

        return await run_with_session(did, dpw, settings, _act)

    def on_done(items: list[dict[str, Any]]) -> None:
        updates = {
            item["_deviceId"]: item["_profile"]
            for item in items
            if item.get("ok") and "_deviceId" in item and isinstance(item.get("_profile"), AccountProfile)
        }
        _persist_profile_updates(updates)

    task = submit_multi_account_task(
        task_type="skip-tutorials",
        title=f"一键完成新手教程 ({len(targets)} 个账号)",
        targets=targets,
        worker_coro_factory=worker,
        on_all_complete=on_done,
    )
    return {"taskId": task["id"], "task": task}


@router.get("/scripts/custom")
async def get_custom_scripts():
    return {"scripts": list_custom_scripts()}


@router.post("/scripts/custom/run")
async def execute_custom_script(body: RunCustomScriptRequest):
    vault = load_vault()
    settings = vault.settings
    account_ids = body.account_ids if body.target == "selected" else None
    targets = _resolve_target_accounts(vault, account_ids)

    async def worker(target: tuple[str, str, str, StoredAccount | None]) -> dict[str, Any]:
        alias, did, dpw, _stored = target

        async def _act(jwt: str, profile: AccountProfile) -> dict[str, Any]:
            ctx = ScriptContext(
                alias=alias,
                player_id=profile.player_id,
                jwt=jwt,
                profile=profile,
                settings=settings,
            )
            run_res = await run_custom_script(body.script_name, ctx)
            if not run_res["ok"] and run_res["error"] and "401" in str(run_res["error"]):
                raise KardsApiError(str(run_res["error"]), 401)
            return {
                "ok": run_res["ok"],
                "summary": "执行成功" if run_res["ok"] else f"执行失败: {run_res['error']}",
                "details": run_res["logs"],
                "result": run_res["result"],
                "error": run_res["error"],
            }

        return await run_with_session(did, dpw, settings, _act)

    task = submit_multi_account_task(
        task_type="custom-script",
        title=f"脚本 {body.script_name} ({len(targets)} 个账号)",
        targets=targets,
        worker_coro_factory=worker,
    )
    return {"taskId": task["id"], "task": task}


# ============================================================================
# Multi-Account Management & One-Click Switch
# ============================================================================


@router.get("/accounts")
async def list_accounts():
    reg = read_kards_registry()
    vault = load_vault()
    return {
        "accounts": [
            to_public_account(a, reg.device_id, reg.device_password).model_dump(by_alias=True)
            for a in vault.accounts
        ]
    }


@router.post("/accounts/import-current")
async def import_current_account(body: ImportCurrentRequest):
    did, dpw = _require_current_credentials()
    vault = load_vault()
    now = _now_iso()
    alias_input = body.alias.strip()
    note_input = body.note.strip()
    tags = _parse_tags(body.tags)

    profile = None
    warning: str | None = None
    if body.verify:
        try:
            _, profile = await login_with_device(
                did,
                dpw,
                vault.settings,
                automatic_account_creation=False,
            )
        except Exception as err:
            warning = str(err) or "在线拉取账号信息失败，已仅导入本地凭证"

    existing = next((a for a in vault.accounts if a.device_id == did), None)
    if existing:
        existing.device_password = dpw
        if alias_input:
            existing.alias = alias_input
        if note_input:
            existing.note = note_input
        if tags:
            existing.tags = tags
        if profile is not None:
            existing.profile = profile
        existing.updated_at = now
        save_vault(vault)
        return {
            "account": to_public_account(existing, did, dpw).model_dump(by_alias=True),
            "updated": True,
            "warning": warning,
        }

    default_alias = alias_input or (
        profile.player_name
        if profile and profile.player_name and profile.player_name != "<anon>"
        else f"本机账号 {len(vault.accounts) + 1}"
    )

    account = StoredAccount(
        id=str(uuid.uuid4()),
        alias=default_alias,
        note=note_input,
        tags=tags,
        device_id=did,
        device_password=dpw,
        created_at=now,
        updated_at=now,
        last_switched_at=now,
        profile=profile,
    )
    vault.accounts.insert(0, account)
    save_vault(vault)
    return {
        "account": to_public_account(account, did, dpw).model_dump(by_alias=True),
        "updated": False,
        "warning": warning,
    }


@router.post("/accounts", status_code=201)
async def create_account(body: CreateAccountRequest):
    if not body.device_id.strip() or not body.device_password:
        raise HTTPException(status_code=400, detail="device_id 与 device_password 不能为空")

    normalized_id = normalize_session_username(body.device_id)
    vault = load_vault()
    reg = read_kards_registry()

    if any(a.device_id == normalized_id for a in vault.accounts):
        raise HTTPException(status_code=409, detail="该 device_id 已存在于账号库中")

    profile = None
    warning: str | None = None
    if body.verify:
        try:
            _, profile = await login_with_device(
                normalized_id,
                body.device_password,
                vault.settings,
                automatic_account_creation=False,
            )
        except Exception as err:
            warning = str(err) or "在线验证失败"

    now = _now_iso()
    alias = body.alias.strip() or (
        profile.player_name
        if profile and profile.player_name and profile.player_name != "<anon>"
        else f"账号 {len(vault.accounts) + 1}"
    )

    account = StoredAccount(
        id=str(uuid.uuid4()),
        alias=alias,
        note=body.note.strip(),
        tags=_parse_tags(body.tags),
        device_id=normalized_id,
        device_password=body.device_password,
        created_at=now,
        updated_at=now,
        last_switched_at=None,
        profile=profile,
    )
    vault.accounts.insert(0, account)
    save_vault(vault)
    return {
        "account": to_public_account(account, reg.device_id, reg.device_password).model_dump(
            by_alias=True
        ),
        "warning": warning,
    }


@router.post("/accounts/batch-create")
async def batch_create_accounts(body: BatchCreateAccountsRequest):
    return start_batch_create_job(body)


@router.get("/accounts/batch-create/status")
async def batch_create_accounts_status():
    return get_batch_create_status()


@router.post("/accounts/batch-create/clear")
async def batch_create_accounts_clear():
    clear_finished_batch_items()
    return {"cleared": True}


@router.post("/accounts/generate", status_code=201)
async def generate_account(body: GenerateAccountRequest):
    vault = load_vault()
    reg = read_kards_registry()
    device_id, device_password = generate_device_credentials()

    profile = None
    warning: str | None = None
    if body.create_on_server:
        try:
            jwt, profile = await login_with_device(
                device_id,
                device_password,
                vault.settings,
                automatic_account_creation=True,
            )
        except Exception as err:
            warning = str(err) or "云端初始化匿名账号失败，已保存本地凭证"

    if profile is not None and body.player_name.strip():
        try:
            result = await set_player_name(jwt,profile.player_id,body.player_name.strip(),vault.settings)
            profile.player_name = result.get("player_name") or result.get("name") or body.player_name.strip()
            if isinstance(result.get("player_tag"),int):
                profile.player_tag = result["player_tag"]
            update_saved_profile(device_id,profile)
        except Exception as err:
            warning = f"账号已创建，设置呼号失败：{err}"

    now = _now_iso()
    account = StoredAccount(
        id=str(uuid.uuid4()),
        alias=body.alias.strip() or f"新设备账号 {len(vault.accounts) + 1}",
        note=body.note.strip(),
        tags=_parse_tags(body.tags),
        device_id=device_id,
        device_password=device_password,
        created_at=now,
        updated_at=now,
        last_switched_at=None,
        profile=profile,
    )
    vault.accounts.insert(0, account)
    save_vault(vault)
    created(account,body.group)
    return {
        "account": to_public_account(account, reg.device_id, reg.device_password).model_dump(
            by_alias=True
        ),
        "warning": warning,
    }


@router.patch("/accounts/{account_id}")
async def update_account(account_id: str, body: UpdateAccountRequest):
    vault = load_vault()
    account = next((a for a in vault.accounts if a.id == account_id), None)
    if not account:
        raise HTTPException(status_code=404, detail="未找到指定账号")

    if body.alias is not None:
        trimmed = body.alias.strip()
        if not trimmed:
            raise HTTPException(status_code=400, detail="账号别名不能为空")
        account.alias = trimmed
    if body.note is not None:
        account.note = body.note.strip()
    if body.tags is not None:
        account.tags = _parse_tags(body.tags)

    account.updated_at = _now_iso()
    save_vault(vault)
    reg = read_kards_registry()
    return {
        "account": to_public_account(account, reg.device_id, reg.device_password).model_dump(
            by_alias=True
        )
    }


@router.delete("/accounts/{account_id}")
@guarded
async def delete_account(account_id: str):
    vault = load_vault()
    idx = next((i for i, a in enumerate(vault.accounts) if a.id == account_id), -1)
    if idx == -1:
        raise HTTPException(status_code=404, detail="未找到指定账号")
    vault.accounts.pop(idx)
    save_vault(vault)
    return {"deleted": True}


@router.post("/accounts/{account_id}/refresh")
async def refresh_account(account_id: str):
    if occupied().get(account_id) == "挂机":
        return await api_afk_refresh_account_resources(account_id)
    return await _refresh_idle(account_id)


@guarded
async def _refresh_idle(account_id: str):
    vault = load_vault()
    account = next((a for a in vault.accounts if a.id == account_id), None)
    if not account:
        raise HTTPException(status_code=404, detail="未找到指定账号")

    async def _act(jwt: str, profile: AccountProfile) -> AccountProfile:
        profile = await refresh_profile_resources(account.device_id, jwt, profile, vault.settings)
        packs, missions = await asyncio.gather(
            fetch_packs(jwt, profile.player_id, vault.settings),
            fetch_daily_missions(jwt, profile.player_id, vault.settings),
            return_exceptions=True,
        )
        for item in (packs, missions):
            if isinstance(item, KardsApiError) and item.status == 401:
                raise item
        if isinstance(packs, list):
            profile.unopened_packs_count = len(packs)
        if isinstance(missions, list):
            profile.pending_missions_count = len(
                [m for m in missions if not m.get("completed_date") and not m.get("canceled")]
            )
        update_saved_profile(account.device_id, profile)
        return profile

    try:
        profile = await run_with_session(
            account.device_id,
            account.device_password,
            vault.settings,
            _act,
        )
    except KardsApiError as err:
        _raise_api_http_error(err)

    account.profile = profile
    account.updated_at = _now_iso()
    save_vault(vault)
    reg = read_kards_registry()
    return {
        "account": to_public_account(account, reg.device_id, reg.device_password).model_dump(
            by_alias=True
        )
    }


@router.post("/accounts/refresh-all")
async def refresh_all_accounts(body: BatchAccountsRequest | None = None):
    vault = load_vault()
    settings = vault.settings
    ids = set(body.account_ids) if body and body.account_ids is not None else None
    targets = [(a.alias, a.device_id, a.device_password, a) for a in vault.accounts if ids is None or a.id in ids]

    async def worker(target: tuple[str, str, str, StoredAccount | None]) -> dict[str, Any]:
        _alias, did, dpw, _stored = target

        async def _act(jwt: str, profile: AccountProfile) -> dict[str, Any]:
            profile = await refresh_profile_resources(did, jwt, profile, settings)
            packs = await fetch_packs(jwt, profile.player_id, settings)
            profile.unopened_packs_count = len(packs)
            update_saved_profile(did, profile)
            return {
                "summary": f"金币 {profile.gold:,} · 钻石 {profile.diamonds:,} · 卡包 {len(packs)}",
                "details": [f"PID: {profile.player_id}", f"赛季胜场: {profile.season_wins}"],
                "_deviceId": did,
                "_profile": profile,
            }

        return await run_with_session(did, dpw, settings, _act)

    def on_done(items: list[dict[str, Any]]) -> None:
        updates = {
            item["_deviceId"]: item["_profile"]
            for item in items
            if item.get("ok") and "_deviceId" in item and isinstance(item.get("_profile"), AccountProfile)
        }
        _persist_profile_updates(updates)

    task = submit_multi_account_task(
        task_type="refresh-all",
        title=f"全部刷新账号档案 ({len(targets)} 个账号)",
        targets=targets,
        worker_coro_factory=worker,
        on_all_complete=on_done,
    )
    return {"taskId": task["id"], "task": task}


@router.post("/accounts/{account_id}/switch")
@guarded
async def switch_account(account_id: str, body: SwitchAccountRequest | None = None):
    vault = load_vault()
    target = next((a for a in vault.accounts if a.id == account_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="未找到指定账号")

    should_restart = (
        body.restart_game
        if body and body.restart_game is not None
        else vault.settings.auto_restart_on_switch
    )

    stopped = 0
    if should_restart:
        stopped = stop_kards_processes()
        if stopped > 0:
            await asyncio.sleep(0.5)

    current_reg = read_kards_registry()
    if (
        vault.settings.auto_backup_on_switch
        and current_reg.device_id
        and current_reg.device_password
    ):
        same = (
            current_reg.device_id == target.device_id
            and current_reg.device_password == target.device_password
        )
        if not same:
            add_backup_record(
                vault,
                current_reg.device_id,
                current_reg.device_password,
                f"切换至「{target.alias}」前自动备份",
            )

    write_kards_registry(target.device_id, target.device_password)
    now = _now_iso()
    target.last_switched_at = now
    target.updated_at = now
    save_vault(vault)

    launched_pid: int | None = None
    warning: str | None = None
    if should_restart:
        try:
            launched_pid = launch_kards_game(
                vault.settings.game_exe_path,
                vault.settings.game_launch_args,
            )
        except Exception as err:
            warning = str(err)

    return {
        "switched": True,
        "stoppedProcesses": stopped,
        "launchedPid": launched_pid,
        "warning": warning,
        "account": to_public_account(target, target.device_id, target.device_password).model_dump(
            by_alias=True
        ),
    }


@router.post("/accounts/{account_id}/link-email")
@guarded
async def link_email(account_id: str, body: LinkEmailRequest):
    if not body.email.strip() or not body.password:
        raise HTTPException(status_code=400, detail="邮箱与密码不能为空")

    vault = load_vault()
    account = next((a for a in vault.accounts if a.id == account_id), None)
    if not account:
        raise HTTPException(status_code=404, detail="未找到指定账号")

    try:
        jwt, _ = await login_with_device(
            account.device_id,
            account.device_password,
            vault.settings,
            automatic_account_creation=body.allow_auto_create,
        )
        result_text = await link_email_account(
            jwt,
            body.action,
            body.email,
            body.password,
            vault.settings,
        )
        _, refreshed_profile = await login_with_device(
            account.device_id,
            account.device_password,
            vault.settings,
            automatic_account_creation=False,
        )
    except KardsApiError as err:
        _raise_api_http_error(err)

    account.profile = refreshed_profile
    account.updated_at = _now_iso()
    save_vault(vault)
    reg = read_kards_registry()
    return {
        "resultText": result_text,
        "account": to_public_account(account, reg.device_id, reg.device_password).model_dump(
            by_alias=True
        ),
    }


# ============================================================================
# Backups, Portable Migration, Process Control & Settings
# ============================================================================


@router.get("/backups")
async def list_backups():
    vault = load_vault()
    return {"backups": [to_public_backup(b).model_dump(by_alias=True) for b in vault.backups]}


@router.post("/backups/now", status_code=201)
async def create_backup_now(body: BackupNowRequest | None = None):
    did, dpw = _require_current_credentials()
    reason = body.reason.strip() if body and body.reason.strip() else "手动快照"
    vault = load_vault()
    record = add_backup_record(vault, did, dpw, reason)
    save_vault(vault)
    return {"backup": to_public_backup(record).model_dump(by_alias=True)}


@router.post("/backups/{backup_id}/restore")
async def restore_backup(backup_id: str):
    vault = load_vault()
    backup = next((b for b in vault.backups if b.id == backup_id), None)
    if not backup:
        raise HTTPException(status_code=404, detail="未找到指定备份")

    current_reg = read_kards_registry()
    if current_reg.device_id and current_reg.device_password:
        add_backup_record(
            vault,
            current_reg.device_id,
            current_reg.device_password,
            "还原历史快照前自动备份",
        )

    write_kards_registry(backup.device_id, backup.device_password)
    save_vault(vault)
    return {"restored": True, "backup": to_public_backup(backup).model_dump(by_alias=True)}


@router.delete("/backups/{backup_id}")
async def delete_backup(backup_id: str):
    vault = load_vault()
    idx = next((i for i, b in enumerate(vault.backups) if b.id == backup_id), -1)
    if idx == -1:
        raise HTTPException(status_code=404, detail="未找到指定备份")
    vault.backups.pop(idx)
    save_vault(vault)
    return {"deleted": True}


@router.post("/vault/export")
async def export_portable_vault(body: ExportVaultRequest):
    vault = load_vault()
    try:
        bundle = encrypt_portable_json(
            {
                "exportedAt": _now_iso(),
                "accounts": [a.model_dump(by_alias=False) for a in vault.accounts],
                "settings": vault.settings.model_dump(by_alias=False),
            },
            body.passphrase,
        )
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))
    return {"bundle": bundle, "accountCount": len(vault.accounts)}


@router.post("/vault/import")
async def import_portable_vault(body: ImportVaultRequest):
    try:
        data = decrypt_portable_json(body.bundle, body.passphrase)
    except Exception:
        raise HTTPException(status_code=400, detail="解密失败：密码错误或迁移文件已损坏")

    raw_accounts = data.get("accounts")
    if not isinstance(raw_accounts, list):
        raise HTTPException(status_code=400, detail="迁移文件缺少账号数据")

    imported_accounts = [StoredAccount.model_validate(item) for item in raw_accounts]
    vault = load_vault()

    added = 0
    updated = 0
    if not body.merge:
        vault.accounts = imported_accounts
        added = len(imported_accounts)
    else:
        by_device = {a.device_id: a for a in vault.accounts}
        for acc in imported_accounts:
            existing = by_device.get(acc.device_id)
            if existing:
                existing.alias = acc.alias
                existing.note = acc.note
                existing.tags = acc.tags
                existing.device_password = acc.device_password
                if acc.profile is not None:
                    existing.profile = acc.profile
                existing.updated_at = _now_iso()
                updated += 1
            else:
                vault.accounts.append(acc)
                added += 1

    save_vault(vault)
    return {"added": added, "updated": updated, "total": len(vault.accounts)}


@router.get("/process/detect-exe")
async def detect_game_exe():
    return {"candidates": detect_kards_exe_candidates()}


@router.post("/process/stop")
async def stop_process():
    stopped = stop_kards_processes()
    return {"stopped": stopped}


@router.post("/process/launch")
async def launch_process():
    vault = load_vault()
    try:
        pid = launch_kards_game(vault.settings.game_exe_path, vault.settings.game_launch_args)
        return {"launched": True, "pid": pid}
    except (ValueError, FileNotFoundError) as err:
        raise HTTPException(status_code=400, detail=str(err))


@router.get("/settings")
async def get_settings():
    vault = load_vault()
    return {"settings": vault.settings.model_dump(by_alias=True)}


@router.patch("/settings")
async def update_settings(body: UpdateSettingsRequest):
    vault = load_vault()
    if body.build is not None and body.build.strip():
        vault.settings.build = body.build.strip()
    if body.language is not None and body.language.strip():
        vault.settings.language = body.language.strip()
    if body.api_key is not None:
        vault.settings.api_key = body.api_key.strip()
    if body.auto_backup_on_switch is not None:
        vault.settings.auto_backup_on_switch = body.auto_backup_on_switch
    if body.game_exe_path is not None:
        vault.settings.game_exe_path = body.game_exe_path.strip().strip('"')
    if body.game_launch_args is not None:
        vault.settings.game_launch_args = body.game_launch_args.strip()
    if body.auto_restart_on_switch is not None:
        vault.settings.auto_restart_on_switch = body.auto_restart_on_switch
    if body.afk_match_interval_seconds is not None:
        vault.settings.afk_match_interval_seconds = max(1, min(600, body.afk_match_interval_seconds))
    save_vault(vault)
    return {"settings": vault.settings.model_dump(by_alias=True)}


# ============================================================================
# Single-Player AI AFK Battle Manager
# ============================================================================


@router.get("/afk/dashboard")
async def api_afk_dashboard():
    return get_afk_dashboard()


@router.get("/afk/accounts/{account_id}/battle")
async def api_afk_battle(account_id: str):
    from fastapi.responses import JSONResponse
    view = get_battle_view(account_id)
    if view is None:
        raise HTTPException(status_code=404, detail="该账号不在挂机池中")
    return JSONResponse(view, headers={"Cache-Control": "no-store"})


@router.post("/afk/accounts/{account_id}/start")
async def api_afk_start_account(account_id: str, body: StartAfkRequest | None = None):
    try:
        faction = body.faction if body else "germany"
        worker = start_afk_for_account(account_id, faction, body.minutes if body else 0, body.finish_match if body else True)
        return {"worker": worker}
    except ValueError as err:
        raise HTTPException(409, str(err))
    except KeyError:
        raise HTTPException(status_code=404, detail="未找到指定账号")


@router.post("/afk/batch-start")
async def api_afk_batch_start(body: BatchStartAfkRequest):
    started = []
    errors = []
    vault = load_vault()
    for account_id in dict.fromkeys(body.account_ids):
        try:
            started.append(start_afk_for_account(account_id, body.faction, body.minutes, body.finish_match, vault))
        except ValueError as err:
            errors.append({"accountId":account_id,"error":str(err)})
        except KeyError:
            errors.append({"accountId": account_id, "error": "未找到指定账号"})
    return {"started": started, "count": len(started), "errors": errors}


@router.post("/afk/accounts/{account_id}/stop")
async def api_afk_stop_account(account_id: str):
    worker = stop_afk_for_account(account_id)
    if worker is None:
        raise HTTPException(status_code=404, detail="该账号当前未在挂机")
    return {"worker": worker}


@router.post("/afk/batch-stop")
async def stop_selected(body: BatchAccountsRequest):
    return {"workers":[stop_afk_for_account(i) for i in set(body.account_ids or [])]}


@router.post("/afk/stop-all")
async def api_afk_stop_all():
    stopped = stop_all_afk()
    return {"stopped": stopped}


@router.delete("/afk/matches")
async def api_afk_clear_matches():
    clear_afk_matches()
    return {"cleared": True}


@router.get("/afk/logs/{log_file}")
async def api_afk_get_log(log_file: str, tail: int = 80):
    safe_name = Path(log_file).name
    if not safe_name or safe_name != log_file or not safe_name.endswith(".jsonl"):
        raise HTTPException(status_code=400, detail="无效的日志文件名")
    log_path = get_data_dir() / "afk_logs" / safe_name
    if not log_path.is_file():
        raise HTTPException(status_code=404, detail="未找到指定日志文件")
    limit = max(10, min(400, tail))
    raw_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    entries = []
    for line in raw_lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            entries.append({"raw": line})
    return {
        "logFile": safe_name,
        "totalLines": len(raw_lines),
        "entries": entries,
    }


@router.post("/afk/accounts/{account_id}/refresh-resources")
async def api_afk_refresh_account_resources(account_id: str):
    vault = load_vault()
    account = next((a for a in vault.accounts if a.id == account_id), None)
    if account is None:
        raise HTTPException(status_code=404, detail="未找到指定账号")

    saved = get_saved_session(account.device_id)
    if saved is None:
        raise HTTPException(
            status_code=409,
            detail="该账号当前没有已缓存的活跃会话，为避免影响挂机进程，未新建登录会话",
        )
    jwt, profile = saved
    try:
        refreshed_profile = await refresh_profile_resources(
            account.device_id,
            jwt,
            profile,
            vault.settings,
        )
    except KardsApiError as err:
        raise HTTPException(status_code=err.status or 502, detail=str(err))
    except httpx.HTTPError as err:
        raise HTTPException(status_code=502, detail=f"刷新资源失败: {err}")

    with vault_lock:
        latest = load_vault()
        target = next((a for a in latest.accounts if a.id == account_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="未找到指定账号")
        target.profile = refreshed_profile
        save_vault(latest)
        reg = read_kards_registry()
        public_acc = to_public_account(target, reg.device_id, reg.device_password)
    return {"account": public_acc}
