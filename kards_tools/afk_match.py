from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
import json
import os
from pathlib import Path
import random
import re
import secrets
import subprocess
import threading
from typing import Any

import httpx
from websockets.asyncio.client import connect as ws_connect
from websockets.typing import Subprotocol

WS_URL = "wss://ws.live.1939api.com/ws"
DEFAULT_WS_USER_AGENT = "kards/++UE5+Release-5.6-Fork-CL-0 (http-eventloop) Windows/10.0.19045.1.256.64bit"

_CODEC_SALT_LENGTHS = (
    47, 53, 73, 55, 61, 103, 47, 103, 33, 45, 73, 37, 97, 71, 39, 71, 31, 61, 83, 101, 53, 97, 79, 75, 37, 31,
    33, 69, 43, 63, 39, 43, 79, 55, 49, 73, 83, 67, 59, 69, 103, 39, 47, 37, 41, 71, 89, 55, 49, 45, 33, 45, 69,
    49, 43, 53, 59, 31, 59, 101, 61, 41, 79, 75, 83, 89, 75, 67, 41, 89, 63, 101, 67, 63, 97,
)
_CODEC_B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _encode_packet(wire_obj: dict[str, Any], match_id: int) -> str:
    """Encode a match payload in KARDS live client wire format with match_id 24-bit header."""
    plain = json.dumps(wire_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    send_id = ((int(match_id) - 1) % 0xFFFFFF) + 1 if int(match_id) > 0 else 0
    table_index = secrets.randbelow(len(_CODEC_SALT_LENGTHS))
    key_len = _CODEC_SALT_LENGTHS[table_index]
    key_str = "".join(secrets.choice(_CODEC_B64_CHARS) for _ in range(key_len))
    key = key_str.encode("ascii")
    id_bytes = bytes((
        ((send_id >> 16) & 0xFF) ^ key[0],
        ((send_id >> 8) & 0xFF) ^ key[1 % key_len],
        (send_id & 0xFF) ^ key[2 % key_len],
    ))
    cipher = bytes(b ^ key[i % key_len] for i, b in enumerate(plain))
    return (
        f"{table_index:02d}{len(plain):06d}"
        f"{base64.b64encode(id_bytes).decode('ascii')}"
        f"{key_str}"
        f"{base64.b64encode(cipher).decode('ascii')}"
    )


def encode_client_action(
    action: dict[str, Any],
    match_id: int,
    match_data: dict[str, Any] | None = None,
) -> str:
    """Encode an action in KARDS live client wire format with match_id 24-bit header."""
    wire_obj: dict[str, Any] = {
        "action_type": action["action_type"],
        "player_id": action["player_id"],
        "action_data": action["action_data"],
        "action_id": action["action_id"],
    }
    if match_data is not None:
        wire_obj["match_data"] = match_data
    return _encode_packet(wire_obj, match_id)


def encode_end_match(
    *,
    winner_id: int,
    winner_side: str,
    match_id: int,
    result: str = "Victory_DestroyHQ",
) -> str:
    """Encode an encrypted `end-match` confirmation packet for `PUT /matches/v2/{match_id}`."""
    wire_obj = {
        "side": "",
        "action": "end-match",
        "value": {
            "winner_id": winner_id,
            "winner_side": winner_side,
            "result": result,
        },
    }
    return _encode_packet(wire_obj, match_id)


class MatchError(RuntimeError):
    def __init__(self, message: str, **diagnostics: Any):
        super().__init__(message)
        self.diagnostics = diagnostics


def engine_path() -> Path:
    env_path = os.environ.get("KARDS_AFK_ENGINE")
    if env_path:
        path = Path(env_path)
    else:
        bin_dir = Path(__file__).resolve().parents[1] / "bin"
        exe_name = "kards-afk-engine.exe" if os.name == "nt" else "kards-afk-engine"
        path = bin_dir / exe_name
        if not path.is_file():
            alt = bin_dir / ("kards-afk-engine" if os.name == "nt" else "kards-afk-engine.exe")
            if alt.is_file():
                path = alt
    if not path.is_file():
        raise MatchError(f"找不到挂机引擎：{path}")
    return path.resolve()


class EngineBridge:
    def __init__(self, executable: Path):
        self.executable = executable

    async def __aenter__(self):
        self.process = await asyncio.create_subprocess_exec(
            str(self.executable), "--afk-bridge", stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return self

    async def __aexit__(self, *_):
        if self.process.returncode is None:
            self.process.stdin.close()
            try:
                await asyncio.wait_for(self.process.wait(), 3)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()

    async def call(self, op: str, **data: Any) -> Any:
        if op == "apply":
            data["observe"] = True
        try:
            self.process.stdin.write(json.dumps({"op": op, **data}, separators=(",", ":")).encode() + b"\n")
            await asyncio.wait_for(self.process.stdin.drain(), 20)
            line = await asyncio.wait_for(self.process.stdout.readline(), 20)
        except (OSError, TimeoutError, ValueError) as error:
            raise MatchError(f"引擎通信失败 ({op}, {type(error).__name__})") from error
        if not line:
            stderr = await self.process.stderr.read(2048)
            message = stderr.decode(errors="replace").strip()
            raise MatchError(f"引擎已退出 ({op})" + (f"：{message}" if message else ""))
        try:
            reply = json.loads(line)
        except ValueError as error:
            raise MatchError(f"引擎响应不是有效 JSON ({op})") from error
        if not isinstance(reply, dict) or not reply.get("ok"):
            message = reply.get("error", "未知错误") if isinstance(reply, dict) else "响应结构无效"
            trace = reply.get("rng_trace") if isinstance(reply, dict) else None
            diagnostics = {"failed_rng_trace": trace} if isinstance(trace, dict) else {}
            raise MatchError(f"引擎 {op}：{message}", **diagnostics)
        return reply.get("result")


def parse_opening(snapshot: dict[str, Any], player_id: int) -> tuple[dict, dict, str, int, list[int]]:
    match = dict(snapshot["match"])
    opening = dict(snapshot["starting_data"])
    players = {side: match.get(f"player_id_{side}") for side in ("left", "right")}
    own = next((side for side, actor in players.items() if actor == player_id), None)
    if own is None or not all(type(actor) is int for actor in players.values()) or players["left"] == players["right"]:
        raise MatchError("开局玩家与当前账号不符")
    other = "right" if own == "left" else "left"
    if match.get("match_type") not in {"battle", "training"}:
        raise MatchError("该对局无法确认为有效对战")
    opening["is_ai_match"] = True
    start_side = match.get("start_side") or opening.get("starting_side")
    if start_side not in players:
        raise MatchError("缺少已确认的开局先手")
    match["start_side"] = start_side
    # The public API represents presence as a boolean, while fyserver uses 0/1.
    for key in ("left_is_online", "right_is_online"):
        online = match.get(key, 0)
        match[key] = int(online) if isinstance(online, bool) else online
    for side in players:
        for key in (f"starting_hand_{side}", f"deck_{side}", f"location_card_{side}"):
            if not opening.get(key):
                raise MatchError(f"开局缺少 {key}")
            cards = opening[key] if isinstance(opening[key], list) else [opening[key]]
            for card in cards:
                card["location"] = str(card.get("location", "")).lower()
    order = [card["card_id"] for side in players for card in opening[f"starting_hand_{side}"]]
    order.extend(opening[f"location_card_{side}"]["card_id"] for side in players)
    order.extend(card["card_id"] for side in players for card in opening[f"deck_{side}"])
    return match, opening, own, players[other], order


def _engine_replay(match: dict, opening: dict, order: list[int], side: str, actions: list[dict]) -> dict:
    """Keep only the engine inputs, replacing real player IDs with local IDs."""
    players = {s: (i if match[f"player_id_{s}"] > 0 else -i) for i, s in enumerate(("left", "right"), 1)}
    fields = ("card_id", "is_gold", "location", "location_number", "name", "faction")

    def card_data(card: dict) -> dict:
        return {k: card[k] for k in fields if k in card}

    cards = {"is_ai_match": True}
    for s in players:
        cards[f"ally_faction_{s}"] = opening.get(f"ally_faction_{s}", "")
        cards[f"location_card_{s}"] = card_data(opening[f"location_card_{s}"])
        for zone in ("starting_hand", "deck"):
            key = f"{zone}_{s}"
            cards[key] = [card_data(c) for c in opening[key]]
    return {
        "init": {
            "op": "init", "creation_order": order, "player_id": players[side],
            "match_data": {
                "match_id": match["match_id"], "match_type": match["match_type"], "start_side": match["start_side"],
                "player_id_left": players["left"], "player_id_right": players["right"],
            },
            "starting_data": cards,
        },
        "actions": [
            {**{key: value for key, value in action.items() if key != "actor_side"},
             "player_id": players[action["actor_side"]]}
            for action in actions
        ],
    }


def apply_mulligan(opening: dict, side: str, response: dict) -> None:
    hand_key = f"starting_hand_{side}"
    by_position = {card["location_number"]: card for card in opening[hand_key]}
    deck = response.get("deck")
    replacements = response.get("replacement_cards")
    if not isinstance(deck, list) or len(deck) != len(opening[f"deck_{side}"]) or not isinstance(replacements, list):
        raise MatchError(f"{side} 方调度响应不完整")
    for replacement in replacements:
        position = replacement["location_number"]
        if position not in by_position:
            raise MatchError(f"{side} 方调度手牌位置无效")
        by_position[position] = replacement
    opening[hand_key] = list(by_position.values())
    opening[f"deck_{side}"] = deck
    for card in [*opening[hand_key], *deck]:
        card["location"] = str(card.get("location", "")).lower()


def check_response(response: httpx.Response, phase: str, *, packet: str = "") -> None:
    if response.is_success:
        return

    media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    headers = response.request.headers
    authorization = headers.get("authorization", "")
    secrets = tuple(filter(None, (packet, authorization, authorization.partition(" ")[2], headers.get("x-api-key"))))
    details: dict[str, Any] = {"response_http_status": response.status_code}
    if media_type in {"application/json", "application/problem+json", "text/plain", "text/html"}:
        details["response_content_type"] = media_type
    request_id = response.headers.get("x-request-id", "")
    if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", request_id) and not any(s in request_id for s in secrets):
        details["response_request_id"] = request_id

    code = description = None
    if len(response.content) <= 8192:
        if media_type in {"application/json", "application/problem+json"}:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, dict):
                    code, description = error.get("code"), error.get("description")
                if isinstance(error, str):
                    description = error
                code = code or payload.get("code")
                description = description or payload.get("message") or payload.get("detail")
        elif media_type == "text/plain":
            description = response.text
        elif media_type == "text/html":
            description = re.sub(r"<[^>]+>", " ", response.text)

    if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", code) and not any(s in code for s in secrets):
        details["response_error_code"] = code
    if isinstance(description, str):
        for secret in secrets:
            description = description.replace(secret, "[已隐藏]")
        description = re.sub(r"(?i)\b(?:authorization|[\w-]*(?:password|token|api[_-]?key|jwt|secret|cookie))\s*[:=]\s*[^,\s;]+", "[已隐藏]", description)
        description = re.sub(r"[A-Za-z0-9_+/.=-]{32,}", "[已隐藏]", description)
        description = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[已隐藏]", description)
        if description := " ".join(description.split())[:240]:
            details["response_error_description"] = description

    summary = " · ".join(details[key] for key in ("response_error_code", "response_error_description") if key in details)
    raise MatchError(f"{phase}：HTTP {response.status_code}" + (f" · {summary}" if summary else ""), **details)


async def wait_for_opening(
    client: httpx.AsyncClient, *, base_url: str, headers: dict[str, str],
    stop: threading.Event, report: Callable[..., None],
    player_id: int | None = None,
) -> tuple[int, dict] | None:
    max_attempts = 120
    clock = asyncio.get_running_loop().time
    last_heartbeat = clock()
    for attempt in range(1, max_attempts + 1):
        if stop.is_set():
            return None
        if player_id is not None and clock() - last_heartbeat >= 25:
            try:
                await client.put(f"{base_url}/players/{player_id}/heartbeat", headers={**headers, "Content-Length": "0"})
            except httpx.RequestError:
                pass
            last_heartbeat = clock()
        report("queue_poll", queue_attempt=attempt, queue_http_status=None)
        try:
            response = await client.get(f"{base_url}/matches/v2/", headers=headers)
        except httpx.RequestError as error:
            raise MatchError(f"第 {attempt} 次轮询匹配失败：{type(error).__name__}") from error
        status = response.status_code
        report("queue_poll", queue_http_status=status)
        if 400 <= status < 500:
            raise MatchError(f"第 {attempt} 次轮询匹配失败：HTTP {status}")
        result = "服务器未返回开局数据"
        if status == 200:
            try:
                payload = response.json()
            except ValueError as error:
                raise MatchError(f"第 {attempt} 次轮询匹配返回了无效 JSON（HTTP 200）") from error
            if payload is None:
                result = "服务器仍未分配对局"
            else:
                candidate = payload.get("match_and_starting_data") if isinstance(payload, dict) else None
                match = candidate.get("match") if isinstance(candidate, dict) else None
                match_id = match.get("match_id") if isinstance(match, dict) else None
                if isinstance(match_id, str) and len(match_id) <= 10 and match_id.isascii() and match_id.isdecimal():
                    match_id = int(match_id)
                if type(match_id) is int and 0 < match_id <= 2147483647:
                    opening = candidate.get("starting_data")
                    if isinstance(opening, dict) and opening:
                        match["match_id"] = match_id
                        report("queue_poll", queue_result="已获得开局数据")
                        return match_id, candidate
                result = "响应缺少有效的对局 ID 或开局数据"
        elif status == 204:
            result = "服务器仍未分配对局"
        report("queue_poll", queue_result=result)
        if attempt == max_attempts:
            if stop.is_set():
                return None
            no_match = False
            try:
                reconnect = await client.get(f"{base_url}/matches/v2/reconnect", headers=headers)
                report("queue_poll", reconnect_http_status=reconnect.status_code)
                payload = reconnect.json() if reconnect.is_success and reconnect.content else None
                no_match = reconnect.status_code == 200 and payload is None
                if isinstance(payload, dict):
                    envelope = payload.get("match_and_starting_data")
                    match = envelope.get("match") if isinstance(envelope, dict) else payload.get("match", payload)
                    if isinstance(match, dict) and match.get("match_id"):
                        raise MatchError(f"匹配列表未返回开局，但重连接口已有对局 #{match['match_id']}。当前无法验证其开局历史")
            except (httpx.RequestError, ValueError) as error:
                report("queue_poll", reconnect_error=type(error).__name__)
            raise MatchError(f"等待匹配对局超时，已轮询 {attempt} 次。最后响应 HTTP {status}，{result}",
                             queue_timed_out=no_match and result == "服务器仍未分配对局")
        await asyncio.sleep(1.0)
    return None


async def _surrender_match(
    client: httpx.AsyncClient,
    *,
    match_url: str,
    headers: dict[str, str],
    match_id: int,
    opponent: int,
    other_side: str,
    report: Callable[..., None],
    reason: str,
) -> None:
    """Best-effort surrender so an aborted match does not remain stuck on the server."""
    try:
        surrender_packet = encode_end_match(
            winner_id=opponent,
            winner_side=other_side,
            match_id=match_id,
            result="surrender",
        )
        await client.put(match_url, headers=headers, json={"a": surrender_packet})
        report("surrender", winner_side=other_side, winner_id=opponent, reason=reason)
    except Exception as error:
        report("surrender_failed", surrender_error=type(error).__name__)


async def _fetch_other_mulligan(
    client: httpx.AsyncClient,
    *,
    match_url: str,
    other_side: str,
    headers: dict[str, str],
    stop: threading.Event,
) -> dict[str, Any] | None:
    """Poll GET /mulligan/{other_side} until the opponent's mulligan payload is available."""
    for _ in range(45):
        if stop.is_set():
            return None
        response = await client.get(f"{match_url}/mulligan/{other_side}", headers=headers)
        if response.status_code in (204, 404):
            await asyncio.sleep(1.0)
            continue
        check_response(response, "获取对手调度")
        parsed_mulligan = response.json() if response.content else None
        if isinstance(parsed_mulligan, dict):
            return parsed_mulligan
        await asyncio.sleep(1.0)
    raise MatchError("服务器未提供对手调度结果")


def _check_echo(planned: dict, action: dict, player_id: int) -> None:
    if action.get("player_id") != player_id:
        raise MatchError("服务器确认的动作玩家与提交的动作不符")
    expected = planned.get("action_data") or {}
    actual = action.get("action_data") or {}
    if planned["action_type"] != action["action_type"] or any(
        key in expected and (key not in actual or str(expected[key]) != str(actual[key]))
        for key in ("0", "1", "2", "3", "4", "5", "side")
    ):
        raise MatchError(f"服务器动作 {action['action_id']} 与原提交内容不符")


async def _read_reconnect(client, engine, base_url, headers, match, player_id, mulligans, required, stop):
    response = await client.get(f"{base_url}/matches/v2/reconnect", headers=headers)
    check_response(response, "重连对局")
    payload = response.json()
    if not isinstance(payload, dict):
        raise MatchError("没有可重连的对局")
    remote, opening, _, _, order = parse_opening(payload, player_id)
    for key in ("match_id", "player_id_left", "player_id_right", "start_side", "match_type"):
        if remote[key] != match[key]:
            raise MatchError(f"重连对局不匹配 ({key})")
    if remote.get("status") == "finished":
        return None
    for side, previous in mulligans.items():
        data = payload.get(f"mulligan_{side}")
        apply_mulligan(opening, side, previous if data is None else data)
    # fyserver sends the entire encoded history. Never mix it with a partial poll.
    actions = []
    for packet in payload.get("actions") or []:
        if stop.is_set():
            raise MatchError("已停止重连")
        action = await engine.call("decode", packet=packet)
        index = action["action_id"]
        if not actions and index == 0 and action["action_type"] == "XStartOfGame":
            continue
        if index != len(actions) + 1:
            raise MatchError(f"重连动作不连续，等待 {len(actions)+1}，收到 {index}")
        if not isinstance(action.get("action_type"), str) or not isinstance(action.get("turn_number"), int):
            raise MatchError(f"重连动作 {index} 缺少类型或回合")
        actions.append(action)
    if len(actions) < required or (remote.get("current_action_id") or 0) > len(actions) + 1:
        raise MatchError(f"重连历史不完整，至少需要 {required}，收到 {len(actions)}")
    return opening, order, actions


async def play_match(
    client: httpx.AsyncClient, engine: EngineBridge, *, base_url: str, headers: dict[str, str],
    snapshot: dict, player_id: int, stop: threading.Event,
    report: Callable[..., None],
) -> bool:
    match, opening, side, opponent, order = parse_opening(snapshot, player_id)
    other_side = "right" if side == "left" else "left"
    match_url = f"{base_url}/matches/v2/{match['match_id']}"
    end_state = {"sent": False}
    try:
        finished = await _play_match_inner(
            client,
            engine,
            match=match,
            opening=opening,
            side=side,
            other_side=other_side,
            opponent=opponent,
            order=order,
            base_url=base_url,
            match_url=match_url,
            headers=headers,
            player_id=player_id,
            stop=stop,
            report=report,
            end_state=end_state,
        )
        if not finished and not end_state["sent"]:
            await _surrender_match(
                client,
                match_url=match_url,
                headers=headers,
                match_id=match["match_id"],
                opponent=opponent,
                other_side=other_side,
                report=report,
                reason="stopped",
            )
            end_state["sent"] = True
        return finished
    except Exception as error:
        if not end_state["sent"]:
            await _surrender_match(
                client,
                match_url=match_url,
                headers=headers,
                match_id=match["match_id"],
                opponent=opponent,
                other_side=other_side,
                report=report,
                reason=type(error).__name__,
            )
            end_state["sent"] = True
        raise


async def _play_match_inner(
    client: httpx.AsyncClient,
    engine: EngineBridge,
    *,
    match: dict[str, Any],
    opening: dict[str, Any],
    side: str,
    other_side: str,
    opponent: int,
    order: Any,
    base_url: str,
    match_url: str,
    headers: dict[str, str],
    player_id: int,
    stop: threading.Event,
    report: Callable[..., None],
    end_state: dict[str, bool],
) -> bool:
    report("loading", side=side, start_side=match["start_side"])
    response = await client.put(match_url, headers=headers, json={"action": "lvl-loaded"})
    check_response(response, "加载对局")
    load_ready = None
    try:
        loaded = response.json()
    except ValueError:
        loaded = None
    if isinstance(loaded, dict):
        ready = loaded.get("otherPlayerReady", loaded.get("other_player_ready"))
        if isinstance(ready, (bool, int)) and ready in (0, 1):
            load_ready = bool(ready)
    if stop.is_set():
        return False
    for _ in range(15):
        if stop.is_set():
            return False
        state_resp = await client.get(match_url, headers=headers)
        check_response(state_resp, "检查对局启动状态")
        if state_resp.text.strip().strip('"').lower() != "loading":
            break
        await asyncio.sleep(0.5)
    pre_mulligan_resp = await client.put(
        f"{match_url}/actions",
        headers=headers,
        json={"min_action_id": 1, "opponent_id": opponent, "time_since_opponent_ping": 0},
    )
    check_response(pre_mulligan_resp, "调度前同步状态")
    other_mulligan: dict[str, Any] | None = None
    pre = (pre_mulligan_resp.json() if pre_mulligan_resp.content else None) or {}
    latest = pre.get("match") or {}
    if latest.get("status") == "finished":
        report("finished", elapsed=0, confirmed_by="pre_mulligan")
        return True
    # The server can send turn one together with either synchronization response.
    # Keep the first batch. The normal action cursor deduplicates redelivery.
    early_packets = pre.get("actions") or []
    other_key = f"player_status_{other_side}"
    if latest.get(other_key, match.get(other_key)) != "not_done" or early_packets:
        other_mulligan = await _fetch_other_mulligan(
            client,
            match_url=match_url,
            other_side=other_side,
            headers=headers,
            stop=stop,
        )
        if other_mulligan is None:
            return False
    report("mulligan", side=side, other_player_ready_on_load=load_ready)
    hand_loc = "Hand_Left" if side == "left" else "Hand_Right"
    mulligan_cards = [
        {
            "name": c.get("name", ""),
            "card_id": c["card_id"],
            "side": side,
            "location": hand_loc,
            "originalSide": side,
            **({"location_number": c["location_number"]} if "location_number" in c else {}),
        }
        for c in opening.get(f"starting_hand_{side}", [])
        if isinstance(c, dict) and "card_id" in c
    ]
    response = await client.post(f"{match_url}/mulligan", headers=headers, json={
        "discarded_card_ids": [],
        "cards": mulligan_cards,
    })
    check_response(response, "确认起手")
    own_mulligan = response.json()
    apply_mulligan(opening, side, own_mulligan)
    if other_mulligan is None:
        for attempt in range(1, 61):
            if stop.is_set():
                return False
            status_resp = await client.put(
                f"{match_url}/actions",
                headers=headers,
                json={"min_action_id": 1, "opponent_id": opponent, "time_since_opponent_ping": 0},
            )
            check_response(status_resp, "等待对手调度")
            status_payload = status_resp.json()
            match_state = status_payload.get("match") or {}
            if match_state.get("status") == "finished":
                report("finished", elapsed=0, confirmed_by="mulligan_wait")
                return True
            early_packets = status_payload.get("actions") or []
            if match_state.get(other_key) == "mulligan_done" or early_packets:
                break
            if attempt % 20 == 0:
                heartbeat_resp = await client.put(f"{base_url}/players/{player_id}/heartbeat", headers=headers, content=b"")
                check_response(heartbeat_resp, "调度心跳")
            if attempt % 10 == 0:
                # A stale status flag alone should not block an available opening.
                probe = await client.get(f"{match_url}/mulligan/{other_side}", headers=headers)
                if probe.status_code == 200 and probe.content:
                    result = probe.json()
                    if isinstance(result, dict) and isinstance(result.get("deck"), list) and isinstance(result.get("replacement_cards"), list):
                        other_mulligan = result
                        break
            await asyncio.sleep(1.0)
        else:
            raise MatchError("等待对手完成起手调度超时", polls=attempt, match_status=match_state.get("status"),
                             opponent_status=match_state.get(other_key), other_player_ready_on_load=load_ready,
                             mulligan_http=probe.status_code)
        if other_mulligan is None:
            other_mulligan = await _fetch_other_mulligan(
                client,
                match_url=match_url,
                other_side=other_side,
                headers=headers,
                stop=stop,
            )
        if other_mulligan is None:
            return False
    apply_mulligan(opening, other_side, other_mulligan)
    report("initialize", side=side)
    await engine.call("init", match_data=match, starting_data=opening, player_id=player_id, creation_order=order)

    clock = asyncio.get_running_loop().time
    started = clock()
    heartbeat = started
    cursor = 1
    next_client_action_id: int | None = None
    planned: dict | None = None
    submit_uncertain = False
    poll_timeouts = 0
    start_checked_at: int | None = None
    start_conflict: MatchError | None = None
    conflict_deadline = 0.0
    sent_at = started
    waiting: str | None = None
    wait_started = started
    last_status_check = started
    last_actor_id = player_id
    engine_actions: list[dict] = []
    rng_history: list[dict] = []
    first_difference = None
    reconnect_batch = None
    reconnect_attempts = 0
    reconnect_info = {}

    async def reconnect(reason: str, required: int, failed: dict | None = None) -> bool:
        nonlocal reconnect_batch, reconnect_attempts, reconnect_info, cursor, opening, order
        nonlocal first_difference, poll_timeouts, early_packets
        if replaying or reconnect_attempts >= 2 or end_state["sent"] or stop.is_set() or start_conflict:
            return False
        reconnect_attempts += 1
        reconnect_info = dict(trigger=reason, required_action=required, attempt=reconnect_attempts)
        report("reconnect_start", **reconnect_info)
        try:
            async with asyncio.timeout(15):
                restored = await _read_reconnect(
                    client, engine, base_url, headers, match, player_id,
                    {side: own_mulligan, other_side: other_mulligan}, required, stop,
                )
                if restored is None:
                    reconnect_batch = {"match": {"status": "finished"}}
                    return True
                new_opening, new_order, actions = restored
                if planned:
                    _check_echo(planned, actions[planned["action_id"] - 1], player_id)
                if stop.is_set():
                    return False
                await engine.call("init", match_data=match, starting_data=new_opening,
                                  player_id=player_id, creation_order=new_order)
        except (MatchError, httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            report("reconnect_failed", **reconnect_info,
                   failure=str(exc)[:300] if isinstance(exc, MatchError) else type(exc).__name__)
            return False
        reconnect_info.update(history_size=len(actions), opening_changed=opening != new_opening or order != new_order)
        # Compare only the engine inputs. Do not log the reconnect payload or private hands.
        for old in engine_actions + ([failed] if failed else []):
            remote = actions[old["action_id"] - 1]
            if (remote.get("player_id") != match[f"player_id_{old['actor_side']}"]
                    or remote["action_type"] != old["action_type"] or remote["turn_number"] != old["turn_number"]
                    or (remote.get("action_data") or {}) != old["action_data"]
                    or (remote.get("sub_actions") or []) != old["sub_actions"]):
                reconnect_info["first_changed_action"] = old["action_id"]
                break
        opening, order = new_opening, new_order
        # Preserve the per-player submission counter and pending echo. Rebuild only the global cursor.
        cursor = 1
        poll_timeouts = 0
        early_packets = []
        engine_actions.clear()
        rng_history.clear()
        first_difference = None
        reconnect_batch = {"actions": actions}
        return True

    while not stop.is_set():
        elapsed = clock() - started
        report("poll", next_action=cursor, elapsed=int(elapsed))
        if clock() - heartbeat >= 25:
            response = await client.put(f"{base_url}/players/{player_id}/heartbeat", headers=headers, content=b"")
            check_response(response, "对局心跳")
            heartbeat = clock()
        replaying = reconnect_batch is not None
        if replaying:
            poll, reconnect_batch = reconnect_batch, None
        else:
            try:
                response = await client.put(f"{match_url}/actions", headers=headers, json={
                    "min_action_id": cursor, "opponent_id": opponent, "time_since_opponent_ping": 0,
                })
            except httpx.ReadTimeout as exc:
                poll_timeouts += 1
                report("poll_timeout", endpoint="PUT /actions", next_action=cursor, attempt=poll_timeouts)
                if poll_timeouts >= 3:
                    if await reconnect("poll_timeout", cursor if planned else cursor - 1):
                        continue
                    raise MatchError(f"拉取动作连续 3 次读取超时，等待动作 {cursor}") from exc
                await asyncio.sleep(0.5 * poll_timeouts)
                continue
            poll_timeouts = 0
            check_response(response, "拉取动作")
            poll = response.json()
        if (poll.get("match") or {}).get("status") == "finished":
            report("finished", elapsed=int(elapsed))
            return True
        packets = poll.get("actions") or []
        if early_packets:
            packets = [*early_packets, *packets]
            early_packets = []
        for packet in packets:
            if stop.is_set():
                return False
            try:
                action = packet if replaying else await engine.call("decode", packet=packet)
            except MatchError:
                if await reconnect("decode", cursor):
                    break
                raise
            action_id = action["action_id"]
            if action_id < cursor:
                continue
            kind = action["action_type"]
            action_data = action.get("action_data") if isinstance(action.get("action_data"), dict) else {}
            if not replaying:
                report(
                    "observe",
                    action_id=action_id,
                    turn=action["turn_number"],
                    action_type=kind,
                    actor_id=action.get("player_id"),
                    action_data_keys=sorted(action_data.keys()),
                )
            if action_id != cursor:
                if await reconnect("action_gap", action_id):
                    break
                raise MatchError(f"动作序号不连续：等待 {cursor}，收到 {action_id}")
            if start_conflict is not None and (kind != "XActionStartOfTurn" or action_data.get("side") != side):
                raise start_conflict
            confirms_plan = planned is not None and action_id == planned["action_id"]
            if confirms_plan:
                if action.get("player_id") != player_id:
                    raise MatchError("服务器确认的动作玩家与提交的动作不符")
                if submit_uncertain:
                    _check_echo(planned, action, player_id)
            if kind not in {"XStartOfGame", "XActionEndMatch", ""}:
                if isinstance(action.get("player_id"), int):
                    last_actor_id = action["player_id"]
                replay_action = {
                    "action_id": action_id,
                    "action_type": kind,
                    "turn_number": action["turn_number"],
                    "actor_side": side if action.get("player_id") == player_id else other_side,
                    "action_data": action_data,
                    "sub_actions": action.get("sub_actions") or [],
                }
                try:
                    applied = await engine.call("apply", action=action)
                    if isinstance(applied, dict):
                        if isinstance(applied.get("board"), dict) and (not replaying or action_id == len(packets)):
                            report("battle_view", board=applied["board"], action_id=action_id,
                                   actor=replay_action["actor_side"], kind=kind,
                                   source=action_data.get("0", action_data.get("cardID", action_data.get("attackerCardID"))),
                                   target=action_data.get("1", action_data.get("defenderCardID")),
                                   code=action_data.get("4", action_data.get("card_name")))
                        trace = applied.get("rng_trace")
                        if isinstance(trace, dict):
                            rng_history.append({"action_id": action_id, "turn": action["turn_number"],
                                                "action_type": kind, "actor_side": replay_action["actor_side"], **trace})
                            del rng_history[:-12]
                        for key in ("effect_replay", "pams_replay", "offer_difference"):
                            if key in applied:
                                if first_difference is None:
                                    first_difference = {"action_id": action_id, "turn": action["turn_number"],
                                                        "kind": key, "detail": applied[key]}
                                    if rng_history:
                                        first_difference["last_rng_action"] = rng_history[-1]
                                report("engine_recovered", action_id=action_id, recovery=key, detail=applied[key],
                                       last_rng_action=rng_history[-1] if rng_history else None)
                except MatchError as err:
                    if replaying:
                        report("reconnect_failed", **reconnect_info, failed_action=action_id, failure=str(err)[:300])
                        err.diagnostics["reconnect"] = reconnect_info
                    elif await reconnect("apply", action_id, replay_action):
                        report("reconnect_rebuild", **reconnect_info, original_error=str(err)[:300])
                        break
                    if first_difference:
                        err.diagnostics["first_engine_difference"] = first_difference
                    if rng_history:
                        err.diagnostics["recent_rng_actions"] = rng_history
                    err.diagnostics.setdefault("failed_action_data", action_data)
                    if action.get("sub_actions"):
                        err.diagnostics.setdefault("failed_sub_actions", action["sub_actions"])
                    err.diagnostics.setdefault("recent_engine_actions", engine_actions[-12:])
                    err.diagnostics["engine_replay"] = _engine_replay(match, opening, order, side, [*engine_actions, replay_action])
                    raise
                if start_conflict is not None:
                    report("start_turn_recovered", action_id=action_id)
                    start_conflict = None
                engine_actions.append(replay_action)
            if confirms_plan:
                if submit_uncertain:
                    report("submit_recovered", action_id=cursor, action_type=kind)
                    submit_uncertain = False
                planned = None
            cursor += 1
            waiting = None
            if not replaying:
                report("accepted", last_action=action_id)
        if reconnect_batch is not None:
            continue
        if replaying:
            report("reconnect_success", **reconnect_info, last_action=cursor - 1)
            report("accepted", last_action=cursor - 1)
            # Poll once more before planning. The opponent may have acted during replay.
            continue
        if start_conflict is not None:
            if clock() >= conflict_deadline:
                raise start_conflict
            await asyncio.sleep(0.5)
            continue
        if planned:
            if clock() - sent_at >= 15:
                if await reconnect("missing_echo", cursor):
                    continue
                if submit_uncertain:
                    raise MatchError(f"动作 {cursor} 提交读取超时，15 秒内未收到回执，未重复提交")
                raise MatchError("提交的动作未得到服务器确认")
            await asyncio.sleep(0.5)
            continue
        plan = await engine.call("plan", action_id=cursor)
        action = plan.get("action")
        if not action:
            if plan.get("finished") and not end_state["sent"]:
                raw_winner = plan.get("winner_side")
                if raw_winner in ("left", "right"):
                    winner_side = str(raw_winner)
                    winner_id = player_id if winner_side == side else opponent
                elif raw_winner == "draw":
                    winner_side = ""
                    winner_id = 0
                else:
                    winner_side = side if last_actor_id == player_id else other_side
                    winner_id = player_id if winner_side == side else opponent
                end_packet = encode_end_match(
                    winner_id=winner_id,
                    winner_side=winner_side,
                    match_id=match["match_id"],
                )
                end_resp = await client.put(match_url, headers=headers, json={"a": end_packet})
                check_response(end_resp, "提交结束对局", packet=end_packet)
                end_state["sent"] = True
                report("end_match", winner_side=winner_side, winner_id=winner_id)
                await asyncio.sleep(0.5)
                continue
            reason = "waiting_for_result" if plan.get("finished") else "waiting_for_opponent"
            now = clock()
            if waiting != reason:
                waiting = reason
                wait_started = now
                last_status_check = now - 10
                report(reason, turn=plan.get("turn"), next_action=cursor)
            if now - last_status_check >= 10:
                status_response = await client.get(match_url, headers=headers)
                check_response(status_response, "查询对局状态")
                status = status_response.text.strip().strip('"').lower()
                if status == "finished":
                    report("finished", elapsed=int(elapsed), confirmed_by="match_status")
                    return True
                last_status_check = now
            wait_limit = 20 if (reason == "waiting_for_opponent" and opponent < 0 and cursor == 1) else 120
            if now - wait_started >= wait_limit:
                report(reason, turn=plan.get("turn"), next_action=cursor, waited_seconds=int(now - wait_started))
                if reason == "waiting_for_result":
                    raise MatchError("本地引擎已结束，120 秒内未收到服务器的结束确认")
                # A live match can have an empty incremental poll despite a recorded
                # opening move. Require genuine progress, never reset an idle timer.
                if (cursor == 1 and opponent > 0 and match["start_side"] == other_side
                        and status == "running" and await reconnect("idle_opening", cursor)):
                    continue
                if stop.is_set():
                    return False
                raise MatchError(f"第 {plan.get('turn', '未知')} 回合等待对手动作超过 {wait_limit} 秒",
                                 next_action=cursor, match_status=status, opponent_status=(poll.get("match") or {}).get(other_key),
                                 other_player_ready_on_load=load_ready, start_side=match["start_side"])
            await asyncio.sleep(0.5)
            continue
        waiting = None
        start_turn = action["action_type"] == "XActionStartOfTurn"
        # A peer can publish our start during the animation delay. Poll again
        # at the same cursor before sending it, without sleeping a second time.
        if start_checked_at != cursor:
            delay = random.uniform(2, 3) if action["action_type"] == "XActionEndOfTurn" else random.uniform(1, 2)
            await asyncio.sleep(delay)
            if start_turn and opponent > 0 and engine_actions and engine_actions[-1]["action_type"] == "XActionEndOfTurn":
                start_checked_at = cursor
                continue
        if stop.is_set():
            continue
        match_status = (poll.get("match") or {}).get("status")
        client_action_id = cursor if next_client_action_id is None else next_client_action_id
        packet = plan["packet"]
        if isinstance(action.get("player_id"), int) and isinstance(action.get("action_data"), dict):
            end_match_data = None
            if (
                opponent < 0
                and action.get("action_type") == "XActionEndOfTurn"
                and isinstance(plan.get("match_data"), dict)
            ):
                end_match_data = {**plan["match_data"], "match_type": match.get("match_type", "battle")}
            wire_action = {**action, "action_id": client_action_id}
            packet = encode_client_action(wire_action, match["match_id"], match_data=end_match_data)
        report("submit", action_id=cursor, client_action_id=client_action_id, turn=plan["turn"], action_type=action["action_type"],
               server_match_status=match_status if match_status in ("pending", "running", "finished") else None,
               action_data_keys=sorted((action.get("action_data") or {}).keys()))
        try:
            response = await client.post(f"{match_url}/actions", headers=headers, json={"a": packet})
            check_response(response, "提交引擎动作", packet=packet)
        except httpx.ReadTimeout:
            # The server may have committed this POST. Only poll the same cursor for its echo.
            submit_uncertain = True
            report("submit_timeout", endpoint="POST /actions", action_id=cursor, client_action_id=client_action_id)
        except MatchError as error:
            description = error.diagnostics.get("response_error_description", "")
            if not (start_turn and response.status_code == 405
                    and description.endswith("sending startTurn action after invalid action: XActionStartOfTurn")):
                raise
            start_conflict = error
            conflict_deadline = clock() + 8
            report("start_turn_conflict", action_id=cursor)
            continue
        next_client_action_id = client_action_id + 1
        planned = action
        sent_at = clock()
    return False


class KardsWsKeepalive:
    """Maintains a KARDS lobby/match WebSocket connection with periodic ping frames."""

    def __init__(
        self,
        *,
        jwt: str,
        stop: threading.Event,
        ws_url: str = WS_URL,
        user_agent: str = DEFAULT_WS_USER_AGENT,
        report: Callable[..., None] | None = None,
    ) -> None:
        self._jwt = jwt
        self._stop = stop
        self._ws_url = ws_url
        self._user_agent = user_agent
        self._report = report
        self._match_id: int | None = None
        self._closed = False
        self._ready_event = asyncio.Event()
        self._ping_requested = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None

    def set_match(self, match_id: int | None) -> None:
        self._match_id = match_id
        if match_id is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self._ping_requested.set)

    def update_jwt(self, jwt: str) -> None:
        if jwt and jwt != self._jwt:
            self._jwt = jwt
            if self._task is not None and not self._task.done():
                self._task.cancel()
                self._ready_event.clear()
                self._task = asyncio.create_task(self._run())

    async def __aenter__(self) -> KardsWsKeepalive:
        self._closed = False
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run())
        try:
            await asyncio.wait_for(self._ready_event.wait(), timeout=5.0)
        except TimeoutError:
            pass
        return self

    async def __aexit__(self, *_: Any) -> None:
        self._closed = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    def _build_ping(self) -> str:
        payload: dict[str, str] = {
            "sender": "",
            "timestamp": "",
            "receiver": "",
            "channel": "ping",
            "message": "ping",
            "context": "",
        }
        if self._match_id is not None:
            payload["match_id"] = str(self._match_id)
        return json.dumps(payload, separators=(",", ":"))

    async def _run(self) -> None:
        while not self._closed and not self._stop.is_set():
            try:
                async with ws_connect(
                    self._ws_url,
                    origin="http://ws.live.1939api.com",
                    subprotocols=[Subprotocol("wss")],
                    additional_headers={
                        "Authorization": self._jwt,
                        "User-Agent": self._user_agent,
                    },
                    open_timeout=10.0,
                    close_timeout=3.0,
                ) as ws:
                    if self._report:
                        self._report("ws_connected")
                    self._ready_event.set()
                    await ws.send(self._build_ping())
                    last_ping = asyncio.get_running_loop().time()
                    while not self._closed and not self._stop.is_set():
                        now = asyncio.get_running_loop().time()
                        if self._ping_requested.is_set() or now - last_ping >= 20.0:
                            self._ping_requested.clear()
                            await ws.send(self._build_ping())
                            last_ping = now
                        recv_task = asyncio.create_task(ws.recv())
                        wake_task = asyncio.create_task(self._ping_requested.wait())
                        try:
                            done, pending = await asyncio.wait(
                                (recv_task, wake_task),
                                timeout=2.0,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            for d in done:
                                if d is recv_task:
                                    d.result()
                                else:
                                    d.exception()
                        finally:
                            for t in (recv_task, wake_task):
                                if not t.done():
                                    t.cancel()
                                try:
                                    await t
                                except (asyncio.CancelledError, Exception):
                                    pass
            except asyncio.CancelledError:
                raise
            except Exception as err:
                if self._report:
                    self._report("ws_error", ws_error=type(err).__name__)
                self._ready_event.set()
                if self._closed or self._stop.is_set():
                    break
                await asyncio.sleep(2.0)
