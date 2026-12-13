from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import hashlib
import json
import os
import platform
import random
from typing import Any, Literal, TypeVar

import httpx
import psutil

from .models import AccountProfile, AppSettings, NationLevels, NewPlayerLoginReward
from .session_store import (
    clear_saved_session,
    get_saved_session,
    save_session,
    update_saved_profile,
)

BASE_URL = "https://kards.live.1939api.com"
DEFAULT_USER_AGENT = "kards/++UE5+Release-5.6-Fork-CL-0 (http-eventloop) Windows/10.0.19045.1.256.64bit"

T = TypeVar("T")


class KardsApiError(Exception):
    def __init__(
        self,
        message: str,
        status: int = 502,
        code: str | None = None,
        description: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.description = description


def normalize_session_username(device_id: str) -> str:
    trimmed = device_id.strip()
    if trimmed.startswith("device:"):
        return trimmed
    if trimmed.startswith("Windows-"):
        return f"device:{trimmed}"
    return f"device:Windows-{trimmed}"


def _build_headers(settings: AppSettings, jwt: str | None = None) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": DEFAULT_USER_AGENT,
    }
    if settings.api_key.strip():
        headers["X-Api-Key"] = settings.api_key.strip()
    if jwt:
        headers["Authorization"] = f"JWT {jwt}"
    return headers


def invalidate_session_cache(device_id: str | None = None) -> None:
    clear_saved_session(device_id)


async def fetch_server_config() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"{BASE_URL}/config",
            headers={"Accept": "application/json", "User-Agent": DEFAULT_USER_AGENT},
        )
    if resp.status_code >= 400:
        raise KardsApiError(f"获取服务端配置失败 (HTTP {resp.status_code})", resp.status_code)
    return dict(resp.json())


def _to_profile(raw: dict[str, Any]) -> AccountProfile:
    nlr_raw = raw.get("new_player_login_reward")
    nlr: NewPlayerLoginReward | None = None
    if isinstance(nlr_raw, dict):
        day = int(nlr_raw.get("day") or 0)
        seconds = int(nlr_raw.get("seconds") or 0)
        nlr = NewPlayerLoginReward(
            day=day,
            reset=str(nlr_raw.get("reset") or ""),
            seconds=seconds,
            claimable=(day < 8 and seconds <= 0),
        )

    return AccountProfile(
        user_id=int(raw.get("user_id", 0)),
        player_id=int(raw.get("player_id", 0)),
        player_name=str(raw.get("player_name") or "<anon>"),
        player_tag=int(raw.get("player_tag") or 0),
        email=raw.get("email"),
        linker_account=raw.get("linker_account"),
        email_verified=bool(raw.get("email_verified", False)),
        gold=int(raw.get("gold") or 0),
        diamonds=int(raw.get("diamonds") or 0),
        dust=int(raw.get("dust") or 0),
        draft_admissions=int(raw.get("draft_admissions") or 0),
        stars=int(raw.get("stars") or 0),
        is_officer=bool(raw.get("is_officer", False)),
        season_id=int(raw.get("season_id") or 0),
        season_wins=int(raw.get("season_wins") or 0),
        claimable_crate_level=int(raw.get("claimable_crate_level") or 0),
        tutorials_done=int(raw.get("tutorials_done") or 0),
        tutorials_finished=[str(x) for x in (raw.get("tutorials_finished") or [])],
        show_eula=bool(raw.get("show_eula", False)),
        new_player_login_reward=nlr,
        nations=NationLevels(
            britain=int(raw.get("britain_level") or 0),
            germany=int(raw.get("germany_level") or 0),
            japan=int(raw.get("japan_level") or 0),
            soviet=int(raw.get("soviet_level") or 0),
            usa=int(raw.get("usa_level") or 0),
        ),
        nations_claimed=NationLevels(
            britain=int(raw.get("britain_level_claimed") or 0),
            germany=int(raw.get("germany_level_claimed") or 0),
            japan=int(raw.get("japan_level_claimed") or 0),
            soviet=int(raw.get("soviet_level_claimed") or 0),
            usa=int(raw.get("usa_level_claimed") or 0),
        ),
        nations_xp=NationLevels(
            britain=int(raw.get("britain_xp") or 0),
            germany=int(raw.get("germany_xp") or 0),
            japan=int(raw.get("japan_xp") or 0),
            soviet=int(raw.get("soviet_xp") or 0),
            usa=int(raw.get("usa_xp") or 0),
        ),
        last_logon_date=raw.get("last_logon_date"),
        refreshed_at=datetime.now(timezone.utc).isoformat(),
    )


def _raise_for_response(resp: httpx.Response, fallback: str) -> None:
    if resp.status_code < 400:
        return
    code: str | None = None
    description: str | None = None
    msg = f"{fallback} (HTTP {resp.status_code})"
    try:
        err_json = resp.json()
        err_obj = err_json.get("error") or {}
        code = err_obj.get("code")
        description = err_obj.get("description") or err_json.get("message")
        if description == "USER_NOT_FOUND":
            msg = "该设备凭证未绑定任何 KARDS 账号 (USER_NOT_FOUND)"
        elif description:
            msg = f"{msg}: {description}"
    except Exception:
        if resp.text.strip():
            msg = f"{msg}: {resp.text.strip()[:160]}"
    raise KardsApiError(msg, resp.status_code, code, description)


def _build_platform_info(device_id: str) -> str:
    return json.dumps(
        {
            "device_profile": "Windows",
            "cpu_vendor": "GenuineIntel",
            "cpu_brand": platform.processor() or "Windows CPU",
            "gpu_brand": "Windows GPU",
            "num_cores_physical": psutil.cpu_count(logical=False) or 4,
            "num_cores_logical": psutil.cpu_count(logical=True) or 8,
            "physical_memory_gb": max(4, round(psutil.virtual_memory().total / (1024**3))),
            "hash": hashlib.sha256(device_id.strip().encode("utf-8")).hexdigest()[:32],
            "locale": "zh-CN",
        },
        separators=(",", ":"),
    )


def _build_platform_version() -> str:
    return f"Windows {platform.release()} [{platform.version()}] "


_CPU_PRESETS = [
    ("GenuineIntel", "Intel(R) Core(TM) i5-12400F"),
    ("GenuineIntel", "Intel(R) Core(TM) i7-13700K"),
    ("GenuineIntel", "Intel(R) Core(TM) i5-10400"),
    ("AuthenticAMD", "AMD Ryzen 5 5600X 6-Core Processor"),
    ("AuthenticAMD", "AMD Ryzen 7 7800X3D 8-Core Processor"),
]
_GPU_PRESETS = [
    "NVIDIA GeForce GTX 1060 6GB",
    "NVIDIA GeForce RTX 3060",
    "NVIDIA GeForce RTX 4060 Ti",
    "AMD Radeon RX 6600 XT",
    "Intel(R) UHD Graphics 770",
]
_WIN_VERSIONS = [
    "Windows 10 (22H2) [10.0.19045.6466] ",
    "Windows 11 (23H2) [10.0.22631.4169] ",
    "Windows 11 (24H2) [10.0.26100.2033] ",
]
PERMANENT_REDEEM_CODES = (
    "KARDS-665A-444D-SSR",
    "KARDS-203C-40D9-SSR",
    "DOUYIN-9C2E-4E6A-SSR",
    "THREADS-EE3D-4B63-SSR",
)


def generate_random_platform_info() -> str:
    cpu_vendor, cpu_brand = random.choice(_CPU_PRESETS)
    physical_cores = random.choice((4, 6, 8, 12))
    logical_cores = physical_cores * 2
    memory_gb = random.choice((8, 16, 32))
    hw_hash = os.urandom(16).hex()
    return json.dumps(
        {
            "device_profile": "Windows",
            "cpu_vendor": cpu_vendor,
            "cpu_brand": cpu_brand,
            "gpu_brand": random.choice(_GPU_PRESETS),
            "num_cores_physical": physical_cores,
            "num_cores_logical": logical_cores,
            "physical_memory_gb": memory_gb,
            "hash": hw_hash,
            "locale": random.choice(("zh-CN", "en-US")),
        },
        separators=(",", ":"),
    )


def generate_random_platform_version() -> str:
    return random.choice(_WIN_VERSIONS)


async def login_with_device(
    device_id: str,
    device_password: str,
    settings: AppSettings,
    *,
    automatic_account_creation: bool = False,
    platform_info: str | None = None,
    platform_version: str | None = None,
) -> tuple[str, AccountProfile]:
    payload = {
        "provider": "device_id",
        "provider_details": {"payment_provider": "XSOLLA"},
        "client_type": "UE5",
        "build": settings.build,
        "platform_type": "Windows",
        "app_guid": "Kards",
        "version": settings.build,
        "platform_info": platform_info or _build_platform_info(device_id),
        "platform_version": platform_version or _build_platform_version(),
        "account_linking": "",
        "language": settings.language,
        "automatic_account_creation": automatic_account_creation,
        "username": normalize_session_username(device_id),
        "password": device_password,
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{BASE_URL}/session",
            headers=_build_headers(settings),
            json=payload,
        )

    if resp.status_code == 401 and not settings.api_key.strip():
        raise KardsApiError(
            "KARDS 登录失败 (HTTP 401): 未配置 X-Api-Key，请先在「设置」中填入有效的 X-Api-Key",
            401,
            "user_error",
            "MISSING_API_KEY",
        )

    _raise_for_response(resp, "KARDS 登录失败")
    data = resp.json()
    jwt = data.get("jwt")
    if not jwt:
        raise KardsApiError("服务端未返回有效 JWT", 502)

    profile = _to_profile(data)
    save_session(device_id, str(jwt), profile)
    return str(jwt), profile


async def get_or_login_session(
    device_id: str,
    device_password: str,
    settings: AppSettings,
    *,
    force_refresh: bool = False,
) -> tuple[str, AccountProfile]:
    if not force_refresh:
        saved = get_saved_session(device_id)
        if saved is not None:
            return saved
    return await login_with_device(
        device_id,
        device_password,
        settings,
        automatic_account_creation=False,
    )


async def run_with_session(
    device_id: str,
    device_password: str,
    settings: AppSettings,
    action: Callable[[str, AccountProfile], Awaitable[T]],
) -> T:
    """Execute an async action with a persisted session; auto re-login once on HTTP 401."""
    jwt, profile = await get_or_login_session(
        device_id,
        device_password,
        settings,
        force_refresh=False,
    )
    try:
        return await action(jwt, profile)
    except KardsApiError as err:
        if err.status != 401:
            raise
    except httpx.HTTPStatusError as err:
        if err.response.status_code != 401:
            raise

    clear_saved_session(device_id)
    jwt, profile = await login_with_device(
        device_id,
        device_password,
        settings,
        automatic_account_creation=False,
    )
    return await action(jwt, profile)


async def refresh_profile_resources(
    device_id: str,
    jwt: str,
    profile: AccountProfile,
    settings: AppSettings,
) -> AccountProfile:
    """Refresh resource balances on the existing session without creating a new JWT."""
    res = await fetch_resources(jwt, profile.player_id, settings)
    profile.gold = int(res.get("gold", profile.gold))
    profile.diamonds = int(res.get("diamonds", profile.diamonds))
    profile.dust = int(res.get("dust", profile.dust))
    profile.draft_admissions = int(res.get("draft_admissions", profile.draft_admissions))
    profile.claimable_crate_level = int(
        res.get("claimable_crate_level", profile.claimable_crate_level)
    )
    profile.refreshed_at = datetime.now(timezone.utc).isoformat()
    update_saved_profile(device_id, profile)
    return profile


async def link_email_account(
    jwt: str,
    action: Literal["link_two_accounts", "create_new_link"],
    email: str,
    password: str,
    settings: AppSettings,
) -> str:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.put(
            f"{BASE_URL}/session",
            headers=_build_headers(settings, jwt=jwt),
            json={
                "action": action,
                "linker_username": email.trim() if hasattr(email, "trim") else email.strip(),
                "linker_password": password,
            },
        )

    _raise_for_response(resp, "账号绑定/切换失败")
    return resp.text.strip()


async def fetch_player_stats(jwt: str, player_id: int, settings: AppSettings) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            f"{BASE_URL}/playerstats/{player_id}",
            headers=_build_headers(settings, jwt=jwt),
        )
    _raise_for_response(resp, "获取生涯统计失败")
    data = resp.json()
    return data if isinstance(data, list) else []


async def fetch_daily_missions(jwt: str, player_id: int, settings: AppSettings) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            f"{BASE_URL}/players/{player_id}/dailymissions",
            headers=_build_headers(settings, jwt=jwt),
        )
    _raise_for_response(resp, "获取每日任务失败")
    data = resp.json()
    missions = data.get("missions") if isinstance(data, dict) else []
    return missions if isinstance(missions, list) else []


async def finish_daily_mission(
    jwt: str,
    player_id: int,
    mission_id: int,
    counter: int,
    settings: AppSettings,
) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.put(
            f"{BASE_URL}/players/{player_id}/dailymissions",
            headers=_build_headers(settings, jwt=jwt),
            json={"id": mission_id, "action": "finish", "counter": counter},
        )
    _raise_for_response(resp, "完成每日任务失败")
    return dict(resp.json())


async def fetch_resources(jwt: str, player_id: int, settings: AppSettings) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            f"{BASE_URL}/players/{player_id}/resources",
            headers=_build_headers(settings, jwt=jwt),
        )
    _raise_for_response(resp, "获取资源余额失败")
    return dict(resp.json())


async def claim_crate(jwt: str, settings: AppSettings) -> dict[str, Any]:
    headers = _build_headers(settings, jwt=jwt)
    headers["Content-Length"] = "0"
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.put(f"{BASE_URL}/crate/claim", headers=headers)
    _raise_for_response(resp, "领取军需箱失败")
    return dict(resp.json())


async def claim_national_reward(
    jwt: str,
    faction: str,
    level: int,
    settings: AppSettings,
) -> dict[str, Any]:
    headers = _build_headers(settings, jwt=jwt)
    headers["Content-Length"] = "0"
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.put(
            f"{BASE_URL}/nationalrewards/{faction}/{level}?new",
            headers=headers,
        )
    _raise_for_response(resp, f"领取 {faction} Lv.{level} 奖励失败")
    return dict(resp.json())


async def fetch_store_offers(jwt: str, settings: AppSettings) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{BASE_URL}/store/v2/",
            params={"provider": "xsolla"},
            headers=_build_headers(settings, jwt=jwt),
        )
    _raise_for_response(resp, "获取商店列表失败")
    return dict(resp.json())


def _is_zero_price(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and val == 0


def _parse_store_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _is_within_window(now: datetime, start_raw: Any, end_raw: Any) -> bool:
    start_dt = _parse_store_dt(start_raw)
    if start_dt is not None and now < start_dt:
        return False
    end_dt = _parse_store_dt(end_raw)
    if end_dt is not None and now >= end_dt:
        return False
    return True


def extract_free_offers(store_data: dict[str, Any]) -> list[dict[str, Any]]:
    raw_ts = store_data.get("ts")
    now = (
        datetime.fromtimestamp(float(raw_ts), tz=timezone.utc)
        if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool)
        else datetime.now(timezone.utc)
    )

    groups: list[dict[str, Any]] = []
    always_featured = store_data.get("alwaysFeatured")
    if isinstance(always_featured, dict):
        groups.append(always_featured)
    raw_groups = store_data.get("groups")
    if isinstance(raw_groups, list):
        groups.extend(g for g in raw_groups if isinstance(g, dict))

    free_offers: list[dict[str, Any]] = []
    seen_offer_ids: set[int] = set()

    for grp in groups:
        if grp.get("hidden") is True:
            continue
        if not _is_within_window(now, grp.get("startDate"), grp.get("endDate")):
            continue
        group_id = grp.get("groupId")
        group_num = grp.get("group")
        offers = grp.get("offers")
        if not isinstance(offers, list):
            continue
        for offer in offers:
            if not isinstance(offer, dict):
                continue
            if not _is_within_window(now, offer.get("startDate"), offer.get("endDate")):
                continue
            offer_id = offer.get("offerId")
            if not isinstance(offer_id, int) or offer_id in seen_offer_ids:
                continue

            items = offer.get("items")
            if not isinstance(items, list) or len(items) == 0:
                continue

            gold = offer.get("gold")
            diamonds = offer.get("diamonds")
            real = offer.get("real")
            zero_currencies = [
                name
                for name, val in (("gold", gold), ("diamonds", diamonds), ("real", real))
                if _is_zero_price(val)
            ]
            all_null_price = gold is None and diamonds is None and real is None
            if not zero_currencies and not all_null_price:
                continue

            free_currencies = zero_currencies if zero_currencies else ["free"]
            limit = offer.get("limit")
            purchased = offer.get("purchased") or 0
            claimable = (purchased < limit) if limit is not None else (purchased == 0)
            seen_offer_ids.add(offer_id)
            free_offers.append(
                {
                    "offerId": offer_id,
                    "groupId": group_id,
                    "group": group_num,
                    "offerName": offer.get("offerName") or "",
                    "title": offer.get("title") or offer.get("offerName") or f"商品 #{offer_id}",
                    "description": offer.get("description") or "",
                    "purchased": purchased,
                    "limit": limit,
                    "claimable": claimable,
                    "freeCurrencies": free_currencies,
                    "endDate": offer.get("endDate") or grp.get("endDate"),
                    "items": items,
                }
            )

    return free_offers


async def purchase_store_offer(
    jwt: str,
    offer_id: int,
    group_id: int | None,
    group: int | None,
    transaction_type: int,
    settings: AppSettings,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "offerId": offer_id,
        "transactionType": transaction_type,
        "language": settings.language.lower(),
        "provider": "xsolla",
    }
    if group_id is not None:
        body["groupId"] = group_id
    if group is not None:
        body["group"] = group

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{BASE_URL}/store/v2/txn",
            headers=_build_headers(settings, jwt=jwt),
            json=body,
        )
    _raise_for_response(resp, "商店交易失败")
    return dict(resp.json())


async def claim_free_store_offer(
    jwt: str,
    offer_id: int,
    group_id: int | None,
    group: int | None,
    settings: AppSettings,
    *,
    free_currencies: list[str] | None = None,
) -> dict[str, Any]:
    """Claim a zero-price store offer, trying transactionType=4 then currency-specific fallbacks."""
    try:
        return await purchase_store_offer(jwt, offer_id, group_id, group, 4, settings)
    except KardsApiError as err:
        if err.status != 400 or not free_currencies:
            raise
        fallbacks: list[int] = []
        if "gold" in free_currencies:
            fallbacks.append(1)
        if "diamonds" in free_currencies:
            fallbacks.append(3)
        last_err: KardsApiError = err
        for txn_type in fallbacks:
            try:
                return await purchase_store_offer(jwt, offer_id, group_id, group, txn_type, settings)
            except KardsApiError as fallback_err:
                last_err = fallback_err
        raise last_err


async def redeem_code(jwt: str, code: str, settings: AppSettings) -> dict[str, Any]:
    clean_code = code.strip()
    if not clean_code:
        raise KardsApiError("兑换码不能为空", 400)
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            f"{BASE_URL}/redeem/{clean_code}?new",
            headers=_build_headers(settings, jwt=jwt),
        )
    _raise_for_response(resp, "兑换码请求失败")
    return dict(resp.json())


async def fetch_packs(jwt: str, player_id: int, settings: AppSettings) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            f"{BASE_URL}/players/{player_id}/packs",
            headers=_build_headers(settings, jwt=jwt),
        )
    _raise_for_response(resp, "获取卡包列表失败")
    data = resp.json()
    return data if isinstance(data, list) else []


async def open_pack(jwt: str, player_id: int, pack_id: int, settings: AppSettings) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.put(
            f"{BASE_URL}/players/{player_id}/packs",
            headers=_build_headers(settings, jwt=jwt),
            json={"id": pack_id},
        )
    _raise_for_response(resp, f"开启卡包 #{pack_id} 失败")
    return dict(resp.json())


async def fetch_decks(jwt: str, player_id: int, settings: AppSettings) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            f"{BASE_URL}/players/{player_id}/decks",
            headers=_build_headers(settings, jwt=jwt),
        )
    _raise_for_response(resp, "获取卡组列表失败")
    data = resp.json()
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("headers"), list):
        return data["headers"]
    return []


TUTORIAL_FACTIONS = (
    ("germany", "Germany"),
    ("britain", "Britain"),
    ("soviet", "Soviet"),
    ("usa", "USA"),
    ("japan", "Japan"),
)
TUTORIAL_COMPLETE_MIN_LEVEL = 7


async def update_player_action(
    jwt: str,
    player_id: int,
    action: str,
    value: str,
    settings: AppSettings,
    *,
    query: str = "",
) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.put(
            f"{BASE_URL}/players/{player_id}{query}",
            headers=_build_headers(settings, jwt=jwt),
            json={"action": action, "value": value},
        )
    _raise_for_response(resp, f"更新玩家状态 ({action}) 失败")
    if not resp.text.strip():
        return {}
    return dict(resp.json())


async def claim_new_player_login_reward(
    jwt: str,
    player_id: int,
    settings: AppSettings,
    login_reward: NewPlayerLoginReward | None,
) -> dict[str, Any] | None:
    """Claim the next available day of the 8-day new-player login reward."""
    if login_reward is None or not login_reward.claimable:
        return None
    next_day = login_reward.day + 1
    return await update_player_action(
        jwt,
        player_id,
        "login-reward",
        f"{next_day};55425",
        settings,
        query="?new",
    )


async def complete_all_tutorials(
    jwt: str,
    player_id: int,
    settings: AppSettings,
    *,
    show_eula: bool = False,
    nations: NationLevels | None = None,
) -> dict[str, Any]:
    """Accept EULA (if needed) and skip tutorials for main factions below level 7."""
    if show_eula:
        try:
            await update_player_action(jwt, player_id, "accept-eula", "accepted", settings)
        except Exception:
            pass

    skipped: list[str] = []
    already_completed: list[str] = []
    failed: list[dict[str, str]] = []
    for key, faction in TUTORIAL_FACTIONS:
        if nations is not None and getattr(nations, key) >= TUTORIAL_COMPLETE_MIN_LEVEL:
            already_completed.append(faction)
            continue
        try:
            await update_player_action(jwt, player_id, "skip-tutorial", faction, settings)
            skipped.append(faction)
        except Exception as err:
            failed.append({"faction": faction, "error": str(err)})

    if skipped:
        try:
            await update_player_action(jwt, player_id, "set-tutorials-seen", "tutorial_skip", settings)
        except Exception:
            pass

    return {
        "skippedFactions": skipped,
        "alreadyCompletedFactions": already_completed,
        "failedFactions": failed,
    }


async def set_player_name(
    jwt: str,
    player_id: int,
    name: str,
    settings: AppSettings,
) -> dict[str, Any]:
    return await update_player_action(jwt, player_id, "set-name", name, settings)
