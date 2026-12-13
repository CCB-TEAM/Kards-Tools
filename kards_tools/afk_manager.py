from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from .coordination import reserve, release
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import threading
from typing import Any
import uuid

import httpx

from .afk_match import EngineBridge, KardsWsKeepalive, MatchError, encode_end_match, engine_path, play_match, wait_for_opening
from .kards_api import (
    BASE_URL,
    KardsApiError,
    _build_headers,
    fetch_decks,
    get_or_login_session,
    invalidate_session_cache,
    login_with_device,
)
from .models import AccountProfile, AppSettings, StoredAccount
from .national_levels import NATION_NAMES_ZH, get_level_progress, get_xp_required
from .session_store import update_saved_profile
from .vault import get_data_dir, load_vault, save_vault, vault_lock

MAX_AFK_MATCHES = 200

_afk_lock = threading.Lock()
_pending = OrderedDict()
_active_count = 0
MAX_ACTIVE = 24


def _dispatch_unlocked():
    global _active_count
    while _pending and _active_count < MAX_ACTIVE:
        account_id, thread = _pending.popitem(last=False)
        _active_count += 1
        try:
            thread.start()
        except RuntimeError as err:
            _active_count -= 1
            _workers[account_id].update(status="error", phase="无法启动", lastError=str(err))
            release(account_id)

_workers: dict[str, dict[str, Any]] = {}
_boards: dict[str, dict[str, Any]] = {}


def get_battle_view(account_id: str) -> dict[str, Any] | None:
    """Snapshots are replaced atomically. Keep them out of dashboard polls and disk logs."""
    with _afk_lock:
        worker = _workers.get(account_id)
        if worker is None:
            return None
        match_id = worker.get("currentMatchId")
        snapshot = _boards.get(account_id)
        return {"matchId": match_id, "phase": worker.get("phase"), "status": worker.get("status"),
                "elapsed": worker.get("elapsedSeconds", 0),
                "snapshot": snapshot if snapshot and snapshot["matchId"] == match_id else None}


def _publish_board(account_id: str, match_id: int, *, board: dict, action_id: int, actor: str,
                   kind: str, source: Any, target: Any, code: Any) -> None:
    with _afk_lock:
        if not match_id or _workers.get(account_id, {}).get("currentMatchId") != match_id:
            return
        old = _boards.get(account_id)
        previous = old if old and old["matchId"] == match_id else {}
        if previous.get("revision", -1) >= action_id:
            return
        event = {"id": action_id, "actor": actor, "kind": kind, "turn": board["turn"]}
        if kind in ("PC", "AC", "ML", "XActionPlayCardFromHand", "XActionAttackCard", "XActionMoveCardToLine"):
            visible = {str(c["id"]): c for c in previous.get("cards", []) + board["cards"]}
            card = visible.get(str(source), {})
            event["source"] = card.get("id")
            event["card"] = card.get("key")
            if kind in ("AC", "XActionAttackCard"):
                victim = visible.get(str(target), {})
                event.update(target=victim.get("id"), victim=victim.get("key"))
            if kind in ("PC", "XActionPlayCardFromHand") and not card and isinstance(code, str):
                # Only orders with a public definition are mapped by the viewer.
                event["order"] = code
        _boards[account_id] = {**board, "matchId": match_id, "revision": action_id,
                               "events": [event, *previous.get("events", [])[:19]]}
_stop_events: dict[str, threading.Event] = {}
_matches_cache: list[dict[str, Any]] | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _matches_path() -> Path:
    return get_data_dir() / "afk_matches.json"


def _load_matches_unlocked() -> list[dict[str, Any]]:
    global _matches_cache
    if _matches_cache is not None:
        return _matches_cache
    path = _matches_path()
    if not path.exists():
        _matches_cache = []
        return _matches_cache
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        _matches_cache = raw[:MAX_AFK_MATCHES] if isinstance(raw, list) else []
    except Exception:
        _matches_cache = []
    return _matches_cache


def _save_matches_unlocked(matches: list[dict[str, Any]]) -> None:
    path = _matches_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(matches[:MAX_AFK_MATCHES], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _update_worker(account_id: str, **fields: Any) -> None:
    with _afk_lock:
        w = _workers.get(account_id)
        if w is not None:
            if "currentMatchId" in fields and fields["currentMatchId"] != w.get("currentMatchId"):
                _boards.pop(account_id, None)
            w.update(fields)


def _record_match(record: dict[str, Any]) -> None:
    with _afk_lock:
        matches = _load_matches_unlocked()
        matches.insert(0, record)
        if len(matches) > MAX_AFK_MATCHES:
            del matches[MAX_AFK_MATCHES:]
        _save_matches_unlocked(matches)


def _pick_random_deck_for_faction(decks: list[dict[str, Any]], faction: str, account_id: str) -> tuple[int, str]:
    norm = faction.lower()
    matching = [
        d
        for d in decks
        if isinstance(d, dict)
        and str(d.get("main_faction", "")).lower() == norm
        and d.get("id")
    ]
    if not matching:
        zh = NATION_NAMES_ZH.get(norm, norm)
        raise MatchError(f"账号没有「{zh}」主阵营的卡组，请先创建对应国家卡组")
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    with _afk_lock:
        history = [row for row in _load_matches_unlocked() if row.get("accountId") == account_id]
    timed_out: dict[int, int] = {}
    recently_matched: set[int] = set()
    for row in history:
        deck_id = row.get("deckId")
        if type(deck_id) is not int or str(row.get("finishedAt") or "") < cutoff:
            continue
        if row.get("matchId") is not None:
            recently_matched.add(deck_id)
        elif deck_id not in recently_matched and (row.get("queueTimedOut") or
                str(row.get("error") or "").startswith("queue_poll · 等待人机对局超时")):
            timed_out[deck_id] = timed_out.get(deck_id, 0) + 1
    preferred = [deck for deck in matching if timed_out.get(int(deck["id"]), 0) < 2]
    chosen = random.choice(preferred or matching)
    deck_id = int(chosen["id"])
    deck_name = str(chosen.get("name") or f"卡组 #{deck_id}")
    return deck_id, deck_name


def _build_nation_progress(profile: AccountProfile | None, faction: str) -> dict[str, Any]:
    norm = faction.lower()
    if profile is None:
        return get_level_progress(norm, 0, 0, 0)
    lvl = int(getattr(profile.nations, norm, 0) or 0)
    xp = int(getattr(profile.nations_xp, norm, 0) or 0)
    claimed = int(getattr(profile.nations_claimed, norm, 0) or 0)
    return get_level_progress(norm, lvl, xp, claimed)


def _compute_xp_gain(old_level: int, old_xp: int, new_level: int, new_xp: int) -> int:
    """Compute total XP gained across optional level-ups using national_levels thresholds."""
    if new_level < old_level:
        return 0
    if new_level == old_level:
        return max(0, new_xp - old_xp)
    total = max(0, get_xp_required(old_level) - old_xp)
    for lvl in range(old_level + 1, new_level):
        total += max(0, get_xp_required(lvl))
    total += max(0, new_xp)
    return total


def _apply_post_progress_to_profile(
    device_id: str,
    account_id: str,
    profile: AccountProfile,
    faction: str,
    new_level: int | None,
    new_xp: int | None,
) -> dict[str, Any]:
    norm = faction.lower()
    if new_level is not None and new_xp is not None:
        setattr(profile.nations, norm, max(0, int(new_level)))
        setattr(profile.nations_xp, norm, max(0, int(new_xp)))
        update_saved_profile(device_id, profile)
        try:
            with vault_lock:
                vault = load_vault()
                acc = next((a for a in vault.accounts if a.id == account_id), None)
                if acc is not None:
                    acc.profile = profile
                    save_vault(vault)
        except Exception:
            pass
    return _build_nation_progress(profile, norm)


MAX_CONSECUTIVE_MATCH_FAILURES = 15


def _build_failure_record(error: Exception, context: dict[str, Any], log_path: Path | None) -> dict[str, Any]:
    failure = {**context, "errorType": type(error).__name__, "logFile": log_path.name if log_path else None}
    if isinstance(error, MatchError):
        failure["error"] = str(error)
        failure.update(error.diagnostics)
    elif isinstance(error, KardsApiError):
        failure["httpStatus"] = error.status
    return failure


def _format_failure_message(failure: dict[str, Any], fallback_type: str = "Error") -> str:
    details = failure.get("error") or fallback_type
    if failure.get("httpStatus") is not None:
        details += f" HTTP {failure['httpStatus']}"
    location = f"{failure.get('phase', 'startup')}"
    if failure.get("action_id") is not None:
        location += f" · 动作 {failure['action_id']}"
    err_msg = f"{location} · {details}"
    first = failure.get("first_engine_difference")
    if isinstance(first, dict) and first.get("action_id") is not None:
        label = "首次候选差异" if first.get("kind") == "offer_difference" else "首次回放恢复"
        err_msg += f" · {label} #{first['action_id']}"
    if failure.get("logFile"):
        err_msg += f" · 日志 {failure['logFile']}"
    return err_msg


def _append_error_log(log_path: Path | None, account_id: str, failure: dict[str, Any]) -> None:
    if log_path is None:
        return
    try:
        with log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"time": _now_iso(), "accountId": account_id, "event": "error", **failure}, ensure_ascii=False) + "\n")
    except OSError:
        pass


async def _afk_loop_for_account(
    *,
    account: StoredAccount,
    settings: AppSettings,
    faction: str,
    stop_event: threading.Event,
) -> None:
    account_id = account.id
    alias = account.alias
    norm_faction = faction.lower()
    faction_zh = NATION_NAMES_ZH.get(norm_faction, norm_faction)
    last_headers: dict[str, str] | None = None
    last_player_id: int | None = None
    context: dict[str, Any] = {}
    log_path: Path | None = None
    match_index = 0
    consecutive_failures = 0

    def report(phase: str, **details: Any) -> None:
        nonlocal context
        if phase == "battle_view":
            _publish_board(account_id, context.get("matchId"), **details)
            return
        if phase in {"post_match", "finished", "stopped"}:
            with _afk_lock:
                _boards.pop(account_id, None)
        if phase.startswith("reconnect_") or phase in {"engine_recovered", "submit_timeout", "submit_recovered", "poll_timeout"}:
            if phase == "reconnect_start":
                _update_worker(account_id, phase=f"正在重连对局 · 动作 {details.get('required_action')}")
            elif phase == "reconnect_success":
                _update_worker(account_id, phase=f"已恢复对局 · 动作 {details.get('last_action')}")
            elif phase == "reconnect_failed" and details.get("failed_action"):
                context["action_id"] = details["failed_action"]
            if log_path is not None:
                entry = {"time": _now_iso(), "accountId": account_id, **context, "phase": phase, **details}
                with log_path.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return
        context.update(details)
        context["phase"] = phase
        if log_path is not None and phase not in {"poll", "queue_poll"}:
            entry = {"time": _now_iso(), "accountId": account_id, **context}
            with log_path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if phase == "poll":
            _update_worker(account_id, elapsedSeconds=context.get("elapsed", 0))
        elif phase == "queue_poll" and context.get("queue_attempt"):
            _update_worker(account_id, phase=f"等待匹配对局 ({context.get('queue_attempt')}/120s)...")
        elif phase in {"waiting_for_opponent", "waiting_for_result"}:
            label = "等待对手动作" if phase == "waiting_for_opponent" else "等待服务器确认结束"
            _update_worker(account_id, elapsedSeconds=context.get("elapsed", 0),
                           phase=f"第 {context.get('turn') or '—'} 回合 · {label}")
        elif phase in {"loading", "mulligan", "initialize", "observe", "submit"}:
            _update_worker(account_id, elapsedSeconds=context.get("elapsed", 0),
                           phase=f"对局中 (#{context.get('matchId')}) · 回合 {context.get('turn', '—')}")

    try:
        engine = engine_path()
        async with EngineBridge(engine) as bridge:
            await bridge.call("ready")
        while not stop_event.is_set() and not deadline_reached(account_id):
            context = {}
            log_dir = get_data_dir() / "afk_logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / f"{uuid.uuid4().hex}.jsonl"
            report("login")
            # Reload the account settings before each match.
            current_settings = load_vault().settings
            interval_seconds = max(1, int(current_settings.afk_match_interval_seconds or 5))

            _update_worker(
                account_id,
                status="running",
                phase=f"正在登录并获取{faction_zh}卡组...",
                elapsedSeconds=0,
                currentMatchId=None,
                currentLogFile=log_path.name,
                lastError=None,
            )

            jwt, profile = await get_or_login_session(
                account.device_id,
                account.device_password,
                current_settings,
                force_refresh=(match_index == 0),
            )
            match_index += 1
            player_id = profile.player_id
            _update_worker(
                account_id,
                nationProgress=_build_nation_progress(profile, norm_faction),
            )
            report("fetch_decks")
            try:
                decks = await fetch_decks(jwt, player_id, current_settings)
            except KardsApiError as err:
                if err.status == 401:
                    invalidate_session_cache(account.device_id)
                    jwt, profile = await login_with_device(
                        account.device_id,
                        account.device_password,
                        current_settings,
                        automatic_account_creation=False,
                    )
                    player_id = profile.player_id
                    _update_worker(
                        account_id,
                        nationProgress=_build_nation_progress(profile, norm_faction),
                    )
                    decks = await fetch_decks(jwt, player_id, current_settings)
                else:
                    raise
            deck_id, deck_name = _pick_random_deck_for_faction(decks, norm_faction, account_id)
            _update_worker(
                account_id,
                currentDeckId=deck_id,
                currentDeckName=deck_name,
            )

            headers = _build_headers(current_settings, jwt=jwt)
            last_headers = headers
            last_player_id = player_id
            match_started_at = _now_iso()
            match_id: int | None = None
            snapshot: dict[str, Any] | None = None
            match_completed = False

            try:
                async with (
                    KardsWsKeepalive(jwt=jwt, stop=stop_event, report=report) as ws_keepalive,
                    httpx.AsyncClient(timeout=15.0) as client,
                ):
                    # Initial heartbeat
                    try:
                        await client.put(f"{BASE_URL}/players/{player_id}/heartbeat", headers={**headers, "Content-Length": "0"})
                    except Exception:
                        pass
                    await asyncio.sleep(0.5)

                    if stop_event.is_set():
                        break

                    report("reconnect")
                    rec_resp = await client.get(f"{BASE_URL}/matches/v2/reconnect", headers=headers)
                    if rec_resp.status_code == 200 and rec_resp.text.strip() != "null":
                        rec_json = rec_resp.json()
                        if isinstance(rec_json, dict):
                            rec_match = (rec_json.get("match_and_starting_data") or {}).get("match") or rec_json.get("match") or rec_json
                            if isinstance(rec_match, dict) and rec_match.get("match_id"):
                                rec_match_id = int(rec_match["match_id"])
                                left_id = rec_match.get("player_id_left")
                                right_id = rec_match.get("player_id_right")
                                report("reconnect_surrender", matchId=rec_match_id)
                                if isinstance(left_id, int) and isinstance(right_id, int):
                                    if left_id == player_id:
                                        rec_winner_id, rec_winner_side = right_id, "right"
                                    else:
                                        rec_winner_id, rec_winner_side = left_id, "left"
                                    try:
                                        surrender_pkt = encode_end_match(
                                            winner_id=rec_winner_id,
                                            winner_side=rec_winner_side,
                                            match_id=rec_match_id,
                                            result="surrender",
                                        )
                                        await client.put(
                                            f"{BASE_URL}/matches/v2/{rec_match_id}",
                                            headers=headers,
                                            json={"a": surrender_pkt},
                                        )
                                        await asyncio.sleep(1.0)
                                    except Exception as rec_err:
                                        raise MatchError(f"清理残留对局 #{rec_match_id} 失败：{type(rec_err).__name__}") from rec_err
                                else:
                                    raise MatchError("账号已有进行中的对局，无法从开局验证动作历史")
                    elif rec_resp.status_code not in {200, 204, 404}:
                        raise MatchError(f"检查现有对局失败：HTTP {rec_resp.status_code}")

                    # 1. Join ranked matchmaking queue (/lobbyplayers) if not reconnecting
                    if match_id is None:
                        if deadline_reached(account_id):
                            break
                        report("queue", deckId=deck_id, deckName=deck_name)
                        _update_worker(account_id, phase=f"加入排行匹配 ({deck_name})...")
                        lobby_payload = {
                            "player_id": player_id,
                            "deck_id": deck_id,
                            "extra_data": " validate_turn_switches:1 ",
                        }
                        lobby_resp = await client.post(
                            f"{BASE_URL}/lobbyplayers",
                            headers=headers,
                            json=lobby_payload,
                        )
                        if lobby_resp.status_code == 401:
                            invalidate_session_cache(account.device_id)
                            jwt, profile = await login_with_device(
                                account.device_id,
                                account.device_password,
                                current_settings,
                                automatic_account_creation=False,
                            )
                            headers = _build_headers(current_settings, jwt=jwt)
                            last_headers = headers
                            ws_keepalive.update_jwt(jwt)
                            lobby_resp = await client.post(
                                f"{BASE_URL}/lobbyplayers",
                                headers=headers,
                                json=lobby_payload,
                            )
                        report("queue_join", lobby_http_status=lobby_resp.status_code)
                        if not lobby_resp.is_success:
                            raise MatchError(f"加入排行匹配失败：HTTP {lobby_resp.status_code}")

                        # 2. Poll for match_id
                        _update_worker(account_id, phase="等待匹配对局...")
                        try:
                            starting = await wait_for_opening(
                                client,
                                base_url=BASE_URL,
                                headers=headers,
                                stop=stop_event,
                                report=report,
                                player_id=player_id,
                            )
                        except Exception:
                            try:
                                await client.request("DELETE", f"{BASE_URL}/lobbyplayers", headers=headers, json={"player_id": player_id})
                            except Exception:
                                pass
                            raise
                        if starting is None:
                            try:
                                await client.request("DELETE", f"{BASE_URL}/lobbyplayers", headers=headers, json={"player_id": player_id})
                            except Exception:
                                pass
                            break
                        match_id, snapshot = starting

                    ws_keepalive.set_match(match_id)
                    _update_worker(account_id, currentMatchId=match_id, phase=f"对局中 (#{match_id})")
                    report("opening", matchId=match_id)
                    async with EngineBridge(engine) as bridge:
                        finished = await play_match(client, bridge, base_url=BASE_URL, headers=headers,
                            snapshot=snapshot, player_id=player_id,
                            stop=stop_event, report=report)
                    if not finished:
                        report("stopped")
                        break
                    report("post_match")
                    post_summary = "已结束，等待战绩更新"
                    xp_gain_num = 0
                    new_level: int | None = None
                    new_xp: int | None = None
                    try:
                        post_data: dict[str, Any] | None = None
                        for _ in range(4):
                            post_resp = await client.get(f"{BASE_URL}/matches/v2/{match_id}/post", headers=headers)
                            if post_resp.status_code == 200:
                                parsed = post_resp.json()
                                if isinstance(parsed, dict) and ("winner" in parsed or "new_xp" in parsed):
                                    post_data = parsed
                                    break
                            await asyncio.sleep(1.0)

                        if post_data:
                            old_level: int | None = None
                            keys = ("old_level", "old_xp", "new_level", "new_xp")
                            if all(key in post_data for key in keys):
                                old_level, old_xp, new_level, new_xp = (int(post_data[key]) for key in keys)
                                xp_gain_num = _compute_xp_gain(old_level, old_xp, new_level, new_xp)
                            gold_first_win = int(post_data.get("gold_first_win_of_the_day") or 0)
                            is_winner = post_data.get("winner")

                            extras = []
                            if xp_gain_num > 0:
                                extras.append(f"XP +{xp_gain_num}")
                            if new_level is not None and old_level is not None and new_level > old_level:
                                extras.append(f"Lv.{old_level}→Lv.{new_level}")
                            if gold_first_win > 0:
                                extras.append(f"首胜金币 +{gold_first_win}")
                            prefix = "胜利" if is_winner is True else "战败" if is_winner is False else "结算完成"
                            if extras:
                                post_summary = f"{prefix} ({', '.join(extras)})"
                            else:
                                post_summary = prefix
                    except (httpx.HTTPError, TypeError, ValueError) as error:
                        report("post_match_error", post_error=type(error).__name__)

                    updated_progress = _apply_post_progress_to_profile(
                        account.device_id,
                        account_id,
                        profile,
                        norm_faction,
                        new_level,
                        new_xp,
                    )
                    match_completed = True
            except (MatchError, httpx.HTTPError) as error:
                if stop_event.is_set():
                    break
                failure = _build_failure_record(error, context, log_path)
                _append_error_log(log_path, account_id, failure)
                consecutive_failures += 1
                if (
                    consecutive_failures >= MAX_CONSECUTIVE_MATCH_FAILURES
                    or failure.get("response_http_status") in {401, 403}
                ):
                    error.afk_context = failure
                    raise
                err_msg = _format_failure_message(failure, type(error).__name__)
                _record_match(
                    {
                        "id": str(uuid.uuid4())[:8],
                        "accountId": account_id,
                        "alias": alias,
                        "faction": norm_faction,
                        "factionName": faction_zh,
                        "matchId": failure.get("matchId") or match_id,
                        "deckId": failure.get("deckId") or deck_id,
                        "deckName": deck_name,
                        "xpGained": 0,
                        "startedAt": match_started_at,
                        "finishedAt": _now_iso(),
                        "durationSeconds": failure.get("elapsed", 0),
                        "queueTimedOut": failure.get("queue_timed_out", False),
                        "ok": False,
                        "result": "异常已投降重开" if (failure.get("matchId") or match_id) else "匹配失败重开",
                        "error": err_msg,
                        "logFile": failure.get("logFile") or (log_path.name if log_path else None),
                    }
                )
                _update_worker(
                    account_id,
                    currentMatchId=None,
                    lastError=err_msg,
                    phase=f"本局异常 ({consecutive_failures}/{MAX_CONSECUTIVE_MATCH_FAILURES})，等待 {interval_seconds}s 后重开...",
                )
                for _ in range(interval_seconds):
                    if stop_event.is_set() or deadline_reached(account_id):
                        break
                    await asyncio.sleep(1.0)
                continue

            if not match_completed:
                break
            consecutive_failures = 0

            report("recorded", result=post_summary, xp_gained=xp_gain_num)
            _record_match(
                {
                    "id": str(uuid.uuid4())[:8],
                    "accountId": account_id,
                    "alias": alias,
                    "faction": norm_faction,
                    "factionName": faction_zh,
                    "matchId": match_id,
                    "deckId": deck_id,
                    "deckName": deck_name,
                    "xpGained": xp_gain_num,
                    "startedAt": match_started_at,
                    "finishedAt": _now_iso(),
                    "durationSeconds": context.get("elapsed", 0),
                    "ok": True,
                    "result": post_summary,
                    "error": None,
                    "logFile": log_path.name if log_path else None,
                }
            )

            with _afk_lock:
                w = _workers.get(account_id)
                if w is not None:
                    w["matchesCompleted"] = int(w.get("matchesCompleted") or 0) + 1
                    w["totalXpGained"] = int(w.get("totalXpGained") or 0) + xp_gain_num
                    w["nationProgress"] = updated_progress
                    w["lastMatchAt"] = _now_iso()

            if stop_event.is_set():
                break

            _update_worker(account_id, phase=f"等待 {interval_seconds}s 后开始下一局...")
            for _ in range(interval_seconds):
                if stop_event.is_set() or deadline_reached(account_id):
                    break
                await asyncio.sleep(1.0)
    except Exception as error:
        if not hasattr(error, "afk_context"):
            failure = _build_failure_record(error, context, log_path)
            _append_error_log(log_path, account_id, failure)
            error.afk_context = failure
        raise
    finally:
        if last_headers and last_player_id:
            try:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    await client.delete(f"{BASE_URL}/players/{last_player_id}/heartbeat", headers=last_headers)
            except Exception:
                pass


def _afk_thread_entry(
    *,
    account: StoredAccount,
    settings: AppSettings,
    faction: str,
    stop_event: threading.Event,
) -> None:
    account_id = account.id
    norm_faction = faction.lower()
    faction_zh = NATION_NAMES_ZH.get(norm_faction, norm_faction)
    try:
        asyncio.run(
            _afk_loop_for_account(
                account=account,
                settings=settings,
                faction=norm_faction,
                stop_event=stop_event,
            )
        )
        _update_worker(account_id, status="stopped", phase="已停止挂机", currentMatchId=None)
    except Exception as err:
        failure = getattr(err, "afk_context", {})
        err_msg = _format_failure_message(failure, type(err).__name__)
        _update_worker(
            account_id,
            status="error",
            phase=f"异常停止: {err_msg}",
            lastError=err_msg,
            currentMatchId=None,
        )
        _record_match(
            {
                "id": str(uuid.uuid4())[:8],
                "accountId": account_id,
                "alias": account.alias,
                "faction": norm_faction,
                "factionName": faction_zh,
                "matchId": failure.get("matchId"),
                "deckId": failure.get("deckId"),
                "deckName": None,
                "xpGained": 0,
                "startedAt": _now_iso(),
                "finishedAt": _now_iso(),
                "durationSeconds": failure.get("elapsed", 0),
                "queueTimedOut": failure.get("queue_timed_out", False),
                "ok": False,
                "result": "对局失败",
                "error": err_msg,
                "logFile": failure.get("logFile"),
            }
        )


def deadline_reached(account_id):
    with _afk_lock:
        deadline = _workers.get(account_id, {}).get("deadline")
    return bool(deadline and time.time() >= deadline)


def start_afk_for_account(account_id: str, faction: str = "germany", minutes=0, finish_match=True, vault=None) -> dict[str, Any]:
    vault = vault or load_vault()
    account = next((a for a in vault.accounts if a.id == account_id), None)
    if account is None:
        raise KeyError("未找到指定账号")

    norm_faction = faction.lower()
    faction_zh = NATION_NAMES_ZH.get(norm_faction, norm_faction)
    initial_progress = _build_nation_progress(account.profile, norm_faction)

    with _afk_lock:
        existing = _workers.get(account_id)
        if existing and existing.get("status") in {"running", "stopping"}:
            raise ValueError("账号已经在挂机")

        if not reserve(account_id, "挂机"):
            raise ValueError("账号正在执行其他任务")
        stop_event = threading.Event()
        _stop_events[account_id] = stop_event
        worker_state: dict[str, Any] = {
            "accountId": account_id,
            "alias": account.alias,
            "faction": norm_faction,
            "factionName": faction_zh,
            "status": "running",
            "matchesCompleted": existing.get("matchesCompleted", 0) if existing else 0,
            "totalXpGained": existing.get("totalXpGained", 0) if existing else 0,
            "currentMatchId": None,
            "currentDeckId": None,
            "currentDeckName": None,
            "nationProgress": initial_progress,
            "phase": f"正在启动{faction_zh}挂机线程...",
            "elapsedSeconds": 0,
            "startedAt": _now_iso(),
            "lastMatchAt": existing.get("lastMatchAt") if existing else None,
            "lastError": None,
        }
        worker_state.update(deadline=time.time() + minutes * 60 if minutes else None,
                            finishMatch=finish_match)
        _workers[account_id] = worker_state

    def run(**kwargs):
        timer = None
        global _active_count
        try:
            if stop_event.is_set():
                _update_worker(account_id,status="stopped",phase="已停止")
                return
            _update_worker(account_id,startedAt=_now_iso(),deadline=time.time()+minutes*60 if minutes else None)
            if minutes and not finish_match:
                timer = threading.Timer(minutes * 60, stop_event.set)
                timer.daemon = True
                timer.start()
            _afk_thread_entry(**kwargs)
        finally:
            if timer:
                timer.cancel()
            release(account_id)
            with _afk_lock:
                _active_count -= 1
                _dispatch_unlocked()

    t = threading.Thread(
        target=run,
        kwargs={
            "account": account,
            "settings": vault.settings,
            "faction": norm_faction,
            "stop_event": stop_event,
        },
        daemon=True,
    )
    with _afk_lock:
        if _active_count >= MAX_ACTIVE:
            worker_state.update(phase="等待挂机名额",deadline=None)
        _pending[account_id] = t
        _dispatch_unlocked()
        return dict(worker_state)


def stop_afk_for_account(account_id: str) -> dict[str, Any] | None:
    with _afk_lock:
        if _pending.pop(account_id, None) is not None:
            release(account_id)
            _workers[account_id].update(status="stopped",phase="排队已取消")
            return dict(_workers[account_id])
        ev = _stop_events.get(account_id)
        if ev is not None:
            ev.set()
        w = _workers.get(account_id)
        if w is not None and w.get("status") == "running":
            w["status"] = "stopping"
            w["phase"] = "正在停止..."
            return dict(w)
        return dict(w) if w is not None else None


def stop_all_afk() -> int:
    count = 0
    with _afk_lock:
        for account_id in _pending:
            release(account_id)
            _workers[account_id].update(status="stopped",phase="排队已取消")
            count += 1
        _pending.clear()
        for acc_id, ev in _stop_events.items():
            ev.set()
            w = _workers.get(acc_id)
            if w is not None and w.get("status") == "running":
                w["status"] = "stopping"
                w["phase"] = "正在停止..."
                count += 1
    return count


def get_afk_dashboard() -> dict[str, Any]:
    with _afk_lock:
        workers = [dict(w) for w in _workers.values()]
        matches = [dict(m) for m in _load_matches_unlocked()]
    running_count = sum(1 for w in workers if w.get("status") in ("running", "stopping"))
    return {
        "runningCount": running_count,
        "workers": workers,
        "matches": matches,
    }


def clear_afk_matches() -> None:
    with _afk_lock:
        matches = _load_matches_unlocked()
        matches.clear()
        _save_matches_unlocked(matches)
