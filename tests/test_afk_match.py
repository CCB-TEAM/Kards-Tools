import json
import threading
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
from websockets.asyncio.server import serve as ws_serve
from websockets.typing import Subprotocol

from kards_tools.afk_match import (
    EngineBridge,
    KardsWsKeepalive,
    MatchError,
    check_response,
    encode_client_action,
    engine_path,
    parse_opening,
    play_match,
    wait_for_opening,
)
from kards_tools.afk_manager import _pick_random_deck_for_faction


def snapshot():
    opening = {"is_ai_match": True}
    for side, first in (("left", 1), ("right", 41)):
        for key, zone, offset in (("location_card", "board_hq", 0), ("starting_hand", "hand_", 1), ("deck", "deck_", 2)):
            card = {"card_id": first + offset, "location": zone + side, "location_number": offset}
            opening[f"{key}_{side}"] = card if offset == 0 else [card]
    return {"match": {"match_id": 123456, "match_type": "battle", "start_side": "left",
                      "player_id_left": 101, "player_id_right": -2140}, "starting_data": opening}


class Engine:
    def __init__(self):
        self.applied = []

    async def call(self, op, **data):
        if op == "plan":
            if self.applied:
                return {"turn": 1, "finished": False}
            assert data["action_id"] == 1
            return {"turn": 1, "action": {"action_type": "XActionStartOfTurn", "action_id": 1}, "packet": "test-packet"}
        if op == "decode":
            return {"action_type": "XActionStartOfTurn", "action_id": 1, "turn_number": 1, "player_id": 101}
        if op == "apply":
            self.applied.append(data["action"])


class AfkMatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_reconnect_rebuild_and_failure_boundaries(self):
        for scenario in ("gap", "corrected", "unchanged", "wrong_match", "truncated", "null"):
            with self.subTest(scenario=scenario):
                await self._check_reconnect(scenario)

    async def _check_reconnect(self, scenario):
        start = snapshot()
        events, requests, inits = [], [], []
        actions = [dict(action_id=i, player_id=-2140, turn_number=1, action_type="AC",
                        action_data={"0": str(i)}) for i in (1, 2)]
        bad = dict(actions[1], action_data={"0": "invalid"})

        class RebuildEngine(Engine):
            async def call(self, op, **data):
                if op == "init":
                    inits.append(data)
                    self.applied.clear()
                if op == "decode":
                    return data["packet"]
                if op == "apply" and data["action"] == bad:
                    raise MatchError("引擎 apply：Illegal action")
                if op == "plan":
                    raise AssertionError("must poll before resuming")
                return await super().call(op, **data)

        def respond(request):
            path = request.url.path
            requests.append((request.method, path))
            if path.endswith("/reconnect"):
                if scenario == "null":
                    return httpx.Response(200, text="null")
                payload = {**start, "actions": actions, "match": {**start["match"], "current_action_id": 3}}
                if scenario == "wrong_match":
                    payload["match"]["match_id"] += 1
                if scenario == "truncated":
                    payload["actions"] = actions[:1]
                if scenario == "unchanged":
                    payload["actions"] = [actions[0], bad]
                payload["mulligan_right"] = {"deck": start["starting_data"]["deck_right"],
                    "replacement_cards": [dict(start["starting_data"]["starting_hand_right"][0], name="replacement")]}
                return httpx.Response(200, json=payload)
            if path.endswith("/actions"):
                if not inits:
                    return httpx.Response(200, json={})
                if len(inits) == 2:
                    self.assertEqual(json.loads(request.content)["min_action_id"], 3)
                    return httpx.Response(200, json={"match": {"status": "finished"}})
                return httpx.Response(200, json={"actions": actions[1:] if scenario == "gap" else [actions[0], bad]})
            if "/mulligan" in path:
                side = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{side}"], "replacement_cards": []})
            if request.method == "GET":
                return httpx.Response(200, text="running")
            return httpx.Response(200, json={"otherPlayerReady": 1})

        engine = RebuildEngine()
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            run = play_match(client, engine, base_url="http://localhost", headers={}, snapshot=start,
                             player_id=101, stop=threading.Event(), report=lambda phase, **kw: events.append(phase))
            if scenario in ("gap", "corrected"):
                self.assertTrue(await run)
                self.assertIn("reconnect_success", events)
                self.assertEqual(engine.applied, actions)
                self.assertEqual(inits[1]["starting_data"]["starting_hand_right"][0]["name"], "replacement")
            else:
                with self.assertRaisesRegex(MatchError, "Illegal action"):
                    await run
                self.assertIn("reconnect_failed", events)
                self.assertEqual(len(inits), 2 if scenario == "unchanged" else 1)
        self.assertEqual(requests.count(("GET", "/matches/v2/reconnect")), 1)
        self.assertEqual([path for method, path in requests if method == "POST"], ["/matches/v2/123456/mulligan"])

    async def test_peer_start_before_submit_or_after_duplicate_response(self):
        class RelayEngine(Engine):
            async def call(self, op, **data):
                if op == "decode":
                    return data["packet"]
                if op == "plan":
                    if data["action_id"] == 3:
                        return {"turn": 2, "finished": False}
                    return {"turn": 2, "packet": "start", "action": {
                        "action_id": 2, "action_type": "XActionStartOfTurn",
                        "player_id": 101, "action_data": {"side": "left"},
                    }}
                return await super().call(op, **data)

        for conflict in (False, True):
            with self.subTest(conflict=conflict):
                opening = snapshot()
                opening["match"].update(player_id_right=202, start_side="right")
                engine = RelayEngine()
                posts = 0
                checks = 0

                def respond(request):
                    nonlocal posts, checks
                    path = request.url.path
                    if path.endswith("/actions"):
                        if request.method == "POST":
                            posts += 1
                            self.assertEqual(posts, 1)
                            return httpx.Response(405, json={"error": {"code": "user_error",
                                "description": "player 101 sending startTurn action after invalid action: XActionStartOfTurn"}})
                        cursor = json.loads(request.content)["min_action_id"]
                        if cursor == 1:
                            return httpx.Response(200, json={"actions": [{"action_id": 1, "turn_number": 1,
                                "player_id": 202, "action_type": "XActionEndOfTurn", "action_data": {"side": "right"}}]})
                        if cursor == 2:
                            checks += 1
                            if conflict and checks <= 2:
                                return httpx.Response(200, json={"actions": []})
                            return httpx.Response(200, json={"actions": [{"action_id": 2, "turn_number": 2,
                                "player_id": 202, "action_type": "XActionStartOfTurn", "action_data": {"side": "left"}}]})
                        return httpx.Response(200, json={"match": {"status": "finished"}})
                    if "/mulligan" in path:
                        side = "right" if path.endswith("/right") else "left"
                        return httpx.Response(200, json={"deck": opening["starting_data"][f"deck_{side}"], "replacement_cards": []})
                    if request.method == "GET":
                        return httpx.Response(200, text="running")
                    return httpx.Response(200, json={"otherPlayerReady": 1})

                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    with patch("kards_tools.afk_match.asyncio.sleep"):
                        self.assertTrue(await play_match(client, engine, base_url="http://localhost", headers={},
                            snapshot=opening, player_id=101, stop=threading.Event(), report=lambda *a, **kw: None))
                self.assertEqual(posts, int(conflict))
                self.assertEqual([a["action_id"] for a in engine.applied], [1, 2])

    def test_bad_request_logs_server_reason_without_credentials_or_action_packet(self):
        request = httpx.Request("POST", "http://localhost/matches/v2/123456/actions",
                                headers={"Authorization": "JWT fixture-auth", "X-Api-Key": "fixture-key"})
        response = httpx.Response(400, request=request, headers={"x-request-id": "local-request-42"}, json={
            "error": {"code": "INVALID_ACTION", "description": "Unexpected first action fixture-auth fixture-key fixture-packet"},
        })
        with self.assertRaisesRegex(MatchError, "HTTP 400.*INVALID_ACTION.*Unexpected first action") as error:
            check_response(response, "提交引擎动作", packet="fixture-packet")
        diagnostics = error.exception.diagnostics
        self.assertEqual(diagnostics["response_request_id"], "local-request-42")
        self.assertEqual(diagnostics["response_http_status"], 400)
        serialized = json.dumps(diagnostics)
        for secret in ("fixture-auth", "fixture-key", "fixture-packet"):
            self.assertNotIn(secret, serialized)

    async def test_queue_timeout_reports_last_status_and_attempt(self):
        events = []
        transport = httpx.MockTransport(lambda _: httpx.Response(200, content=b"null"))
        async with httpx.AsyncClient(transport=transport) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                with self.assertRaisesRegex(MatchError, "120 次.*HTTP 200.*未分配") as error:
                    await wait_for_opening(client, base_url="http://localhost", headers={}, stop=threading.Event(),
                                           report=lambda _, **data: events.append(data))
        self.assertEqual([x["queue_attempt"] for x in events if "queue_attempt" in x], list(range(1, 121)))
        self.assertTrue(error.exception.diagnostics["queue_timed_out"])

    async def test_queue_timeout_identifies_active_match_in_reconnect(self):
        def respond(request):
            if request.url.path.endswith("/reconnect"):
                return httpx.Response(200, json={"match": {"match_id": 456789}})
            return httpx.Response(200, content=b"null")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                with self.assertRaisesRegex(MatchError, "重连接口已有对局 #456789"):
                    await wait_for_opening(client, base_url="http://localhost", headers={}, stop=threading.Event(),
                                           report=lambda *a, **kw: None)

    def test_deck_with_repeated_queue_timeouts_yields_to_same_faction_deck(self):
        decks = [{"id": n, "main_faction": "germany", "name": name} for n, name in [(1, "Starter"), (2, "Other")]]
        timeout = {"accountId": "account", "deckId": 1, "queueTimedOut": True,
                   "finishedAt": datetime.now(timezone.utc).isoformat()}
        with patch("kards_tools.afk_manager._load_matches_unlocked", return_value=[timeout, dict(timeout)]):
            self.assertEqual(_pick_random_deck_for_faction(decks, "germany", "account"), (2, "Other"))
            self.assertEqual(_pick_random_deck_for_faction(decks[:1], "germany", "account"), (1, "Starter"))

    async def test_queue_accepts_snapshot_with_decimal_match_id(self):
        start = snapshot()
        start["match"]["match_id"] = "123456"
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"match_and_starting_data": start}))
        async with httpx.AsyncClient(transport=transport) as client:
            match_id, opening = await wait_for_opening(client, base_url="http://localhost", headers={},
                stop=threading.Event(), report=lambda *a, **kw: None)
        self.assertEqual(match_id, 123456)
        self.assertEqual(opening["match"]["match_id"], match_id)

    def test_opening_normalizes_presence_flags_for_rust(self):
        start = snapshot()
        start["match"].update(left_is_online=True, right_is_online=False)
        match, _, _, _, _ = parse_opening(start, 101)
        self.assertEqual(json.dumps([match["left_is_online"], match["right_is_online"]]), "[1, 0]")

    async def test_only_submits_planned_game_actions_and_waits_for_server_result(self):
        await self._check_action_echo(timeout=False)

    async def test_lost_submit_response_and_poll_timeout_do_not_duplicate_action(self):
        await self._check_action_echo(timeout=True)

    async def test_lost_submit_response_rejects_different_attack_target(self):
        with self.assertRaisesRegex(MatchError, "与原提交内容不符"):
            await self._check_action_echo(timeout=True, mismatch=True)

    async def test_reconnect_confirms_pending_attack_without_resubmitting(self):
        await self._check_action_echo(timeout=True, reconnect=True)

    async def _check_action_echo(self, timeout, mismatch=False, reconnect=False):
        class AttackEngine(Engine):
            async def call(self, op, **data):
                result = await super().call(op, **data)
                if op == "plan" and result.get("action"):
                    result["action"].update(action_type="AC", action_data={"0": "66", "1": "22"})
                if op == "decode":
                    result.update(action_type="AC", action_data={"0": "66", "1": "23" if mismatch else "22"})
                return result

        events = []
        start = snapshot()
        engine = AttackEngine() if timeout else Engine()
        submits = []
        polls = 0
        mulligan_done = False

        def respond(request):
            nonlocal polls, mulligan_done
            path = request.url.path
            if path.endswith("/reconnect") and reconnect:
                return httpx.Response(200, json={**start, "actions": ["echo"]})
            if path.endswith("/actions") and request.method == "POST":
                submits.append(json.loads(request.content))
                if timeout:
                    raise httpx.ReadTimeout("lost response")
                return httpx.Response(201)
            if path.endswith("/actions"):
                if not mulligan_done:
                    return httpx.Response(200, json={"match": {"status": "running"}})
                polls += 1
                if polls == 1:
                    return httpx.Response(200, json={"match": {"status": "running"}})
                if polls == 2:
                    if reconnect:
                        if "reconnect_success" in events:
                            self.assertEqual(json.loads(request.content)["min_action_id"], 2)
                            return httpx.Response(200, json={"match": {"status": "finished"}})
                        polls -= 1
                        raise httpx.ReadTimeout("lost poll")
                    if timeout and "poll_timeout" not in events:
                        polls -= 1
                        raise httpx.ReadTimeout("lost poll")
                    return httpx.Response(200, json={"match": {"status": "running"}, "actions": ["echo"]})
                self.assertEqual(polls, 3)
                return httpx.Response(200, json={"match": {"status": "finished"}})
            if path.endswith("/mulligan") or path.endswith("/mulligan/right"):
                if request.method == "POST":
                    mulligan_done = True
                side = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{side}"], "replacement_cards": []})
            if request.method == "GET":
                return httpx.Response(200, text="running")
            if mismatch and request.method == "PUT":
                return httpx.Response(200, text="OK")
            self.assertEqual(json.loads(request.content), {"action": "lvl-loaded"})
            return httpx.Response(200, json={"otherPlayerReady": 1})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.random.uniform", return_value=0):
                self.assertTrue(await play_match(client, engine, base_url="http://localhost", headers={},
                    snapshot=start, player_id=101, stop=threading.Event(), report=lambda phase, **kw: events.append(phase)))
        if reconnect:
            self.assertEqual(events.count("poll_timeout"), 3)
            self.assertEqual(events.count("reconnect_success"), 1)
            self.assertEqual(events.count("submit_recovered"), 1)
        elif timeout:
            self.assertEqual([x for x in events if x.endswith(("_timeout", "_recovered"))],
                             ["submit_timeout", "poll_timeout", "submit_recovered"])
        self.assertEqual(submits, [{"a": "test-packet"}])
        self.assertEqual([action["action_id"] for action in engine.applied], [1])

    async def test_rejects_unsupported_match_type_before_network_calls(self):
        start = snapshot()
        start["match"]["match_type"] = "unsupported"

        def unexpected_request(_):
            self.fail("unsupported match type generated an HTTP request")

        async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected_request)) as client:
            with self.assertRaises(MatchError):
                await play_match(client, Engine(), base_url="http://localhost", headers={}, snapshot=start,
                                 player_id=101, stop=threading.Event(), report=lambda *a, **kw: None)

    async def test_accepts_ranked_pvp_match_and_polls_opponent_mulligan(self):
        start = snapshot()
        start["starting_data"]["is_ai_match"] = False
        start["match"]["player_id_right"] = 102
        start["match"]["player_status_right"] = "not_done"
        mulligan_polls = 0
        status_polls = 0

        def respond(request):
            nonlocal mulligan_polls, status_polls
            path = request.url.path
            if path.endswith("/actions") and request.method == "POST":
                return httpx.Response(201)
            if path.endswith("/actions"):
                status_polls += 1
                if status_polls == 1:
                    return httpx.Response(200, json={"match": {"status": "running", "player_status_right": "not_done"}})
                if status_polls == 2:
                    return httpx.Response(200, json={"match": {"status": "running", "player_status_right": "mulligan_done"}})
                return httpx.Response(200, json={"match": {"status": "finished"}})
            if path.endswith("/mulligan/right"):
                mulligan_polls += 1
                if mulligan_polls == 1:
                    return httpx.Response(200, content=b"null")
                return httpx.Response(200, json={"deck": start["starting_data"]["deck_right"], "replacement_cards": []})
            if path.endswith("/mulligan"):
                return httpx.Response(200, json={"deck": start["starting_data"]["deck_left"], "replacement_cards": []})
            if request.method == "GET":
                return httpx.Response(200, text="finished")
            return httpx.Response(200, json={"otherPlayerReady": 1})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                self.assertTrue(await play_match(client, Engine(), base_url="http://localhost", headers={},
                    snapshot=start, player_id=101, stop=threading.Event(), report=lambda *a, **kw: None))
        self.assertGreaterEqual(status_polls, 2)
        self.assertEqual(mulligan_polls, 2)

    async def test_opening_preserves_first_action_and_handles_stale_mulligan_status(self):
        for first_packet_at in (1, 2, 12):
            with self.subTest(first_packet_at=first_packet_at):
                start = snapshot()
                start["match"]["player_status_right"] = "not_done"
                engine = Engine()
                polls = 0

                def respond(request):
                    nonlocal polls
                    path = request.url.path
                    if path.endswith("/actions"):
                        self.assertEqual(request.method, "PUT")
                        polls += 1
                        if polls >= first_packet_at + (2 if first_packet_at < 12 else 1):
                            return httpx.Response(200, json={"match": {"status": "finished"}})
                        packets = ["first"] if polls == first_packet_at or (first_packet_at == 2 and polls == 3) else []
                        return httpx.Response(200, json={"actions": packets, "match": {"player_status_right": "not_done"}})
                    if "/mulligan" in path:
                        side = "right" if request.method == "GET" else "left"
                        return httpx.Response(200, json={"deck": start["starting_data"]["deck_" + side], "replacement_cards": []})
                    return httpx.Response(200, json={"otherPlayerReady": False})

                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    with patch("kards_tools.afk_match.asyncio.sleep"):
                        self.assertTrue(await play_match(client, engine, base_url="http://localhost", headers={},
                            snapshot=start, player_id=101, stop=threading.Event(), report=lambda *a, **kw: None))
                self.assertEqual([a["action_id"] for a in engine.applied], [1])

    async def test_idle_first_turn_reconnect(self):
        import asyncio
        for mode in ("missed", "empty", "finished", "wrong"):
            with self.subTest(mode=mode):
                await self._check_idle_history(mode, asyncio)

    async def _check_idle_history(self, mode, asyncio):
        start = snapshot()
        start["match"].update(start_side="right", player_id_right=102, player_status_right="mulligan_done")
        start["starting_data"]["is_ai_match"] = False
        history = [dict(action_type="XActionStartOfTurn", action_id=1, turn_number=1,
                        player_id=102, action_data={"side": "right"})]
        attempts = []
        now = 0

        class Idle(Engine):
            async def call(self, op, **kw):
                if op == "plan":
                    return {"turn": 1, "finished": False}
                if op == "decode":
                    return kw["packet"]
                return await super().call(op, **kw)

        async def tick(seconds):
            nonlocal now
            now += 121

        def respond(request):
            path = request.url.path
            if path.endswith("/reconnect"):
                attempts.append(now)
                remote = dict(start["match"], status="finished" if mode == "finished" else "running")
                if mode == "wrong":
                    remote["match_id"] += 1
                return httpx.Response(200, json={**start, "match": remote,
                                                "actions": [] if mode == "empty" else history})
            if path.endswith("/actions"):
                self.assertEqual(request.method, "PUT")
                if attempts:
                    self.assertEqual(json.loads(request.content)["min_action_id"], 2)
                    return httpx.Response(200, json={"match": {"status": "finished"}})
                return httpx.Response(200, json={"match": {"status": "running", "player_status_right": "mulligan_done"}})
            if "/mulligan" in path:
                side = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"]["deck_"+side], "replacement_cards": []})
            if request.method == "GET":
                return httpx.Response(200, text="running")
            return httpx.Response(200, json={"otherPlayerReady": 1})

        engine = Idle()
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch.object(asyncio.get_running_loop(), "time", lambda: now), patch("asyncio.sleep", tick):
                run = play_match(client, engine, base_url="http://localhost", headers={}, snapshot=start,
                                 player_id=101, stop=threading.Event(), report=lambda *args, **kw: None)
                if mode in ("empty", "wrong"):
                    with self.assertRaisesRegex(MatchError, "120 秒"):
                        await run
                else:
                    self.assertTrue(await run)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(engine.applied, history if mode == "missed" else [])

    async def test_idle_opponent_turn_uses_match_status_when_action_poll_omits_finish(self):
        start = snapshot()
        start["match"]["start_side"] = "right"
        events = []

        class IdleEngine(Engine):
            async def call(self, op, **data):
                if op == "plan":
                    return {"turn": 1, "finished": False}
                return await super().call(op, **data)

        def respond(request):
            if request.url.path.endswith("/actions"):
                self.assertEqual(request.method, "PUT")
                return httpx.Response(200, json={"match": {"status": "running"}})
            if request.url.path.endswith("/mulligan") or request.url.path.endswith("/mulligan/right"):
                side = "right" if request.url.path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{side}"], "replacement_cards": []})
            if request.method == "GET":
                return httpx.Response(200, text="finished")
            self.assertEqual(json.loads(request.content), {"action": "lvl-loaded"})
            return httpx.Response(200, json={"otherPlayerReady": 1})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            self.assertTrue(await play_match(client, IdleEngine(), base_url="http://localhost", headers={},
                snapshot=start, player_id=101, stop=threading.Event(), report=lambda name, **data: events.append((name, data))))
        self.assertIn(("waiting_for_opponent", {"turn": 1, "next_action": 1}), events)
        self.assertEqual(events[-1][1]["confirmed_by"], "match_status")

    async def test_ws_keepalive_connects_with_raw_jwt_and_sends_ping(self):
        received = []
        seen_headers = {}

        async def handler(ws):
            seen_headers["auth"] = ws.request.headers.get("Authorization")
            seen_headers["origin"] = ws.request.headers.get("Origin")
            seen_headers["subprotocol"] = ws.subprotocol
            msg = await ws.recv()
            received.append(json.loads(msg))

        stop = threading.Event()
        async with ws_serve(handler, "127.0.0.1", 0, subprotocols=[Subprotocol("wss")]) as server:
            port = server.sockets[0].getsockname()[1]
            async with KardsWsKeepalive(jwt="raw-jwt-token", stop=stop, ws_url=f"ws://127.0.0.1:{port}") as ws_ka:
                ws_ka.set_match(987654)
                ping_with_match = json.loads(ws_ka._build_ping())

        self.assertEqual(seen_headers["auth"], "raw-jwt-token")
        self.assertEqual(seen_headers["origin"], "http://ws.live.1939api.com")
        self.assertEqual(seen_headers["subprotocol"], "wss")
        self.assertEqual(received[0]["channel"], "ping")
        self.assertEqual(received[0]["message"], "ping")
        self.assertEqual(ping_with_match["match_id"], "987654")

    async def test_encode_client_action_matches_live_wire_header_and_roundtrips_with_engine(self):
        action = {
            "action_id": 1,
            "action_type": "XActionStartOfTurn",
            "player_id": 12697159,
            "action_data": {"side": "left", "88": "20"},
            "sub_actions": None,
            "turn_number": 1,
            "send_action_id": 1,
        }
        packet = encode_client_action(action, 1368266888)
        async with EngineBridge(engine_path()) as bridge:
            decoded = await bridge.call("decode", packet=packet)
        self.assertEqual(decoded["send_action_id"], 9312473)
        self.assertEqual(decoded["action_type"], "XActionStartOfTurn")
        self.assertEqual(decoded["player_id"], 12697159)
        self.assertEqual(decoded["action_data"], {"side": "left", "88": "20"})
        self.assertEqual(decoded["action_id"], 1)

    async def test_sends_encrypted_end_match_when_local_engine_finishes(self):
        start = snapshot()
        events = []
        end_puts = []

        class FinishingEngine(Engine):
            async def call(self, op, **data):
                if op == "plan":
                    return {"turn": 17, "finished": True, "winner_side": "left"}
                return await super().call(op, **data)

        def respond(request):
            path = request.url.path
            if path.endswith("/actions"):
                return httpx.Response(200, json={"match": {"status": "finished" if end_puts else "running"}})
            if path.endswith("/mulligan") or path.endswith("/mulligan/right"):
                s = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{s}"], "replacement_cards": []})
            if request.method == "PUT" and path == "/matches/v2/123456":
                payload = json.loads(request.content)
                if payload.get("action") == "lvl-loaded":
                    return httpx.Response(200, json={"otherPlayerReady": 1})
                end_puts.append(payload)
                return httpx.Response(200, text="OK")
            return httpx.Response(200, text="finished")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                self.assertTrue(await play_match(client, FinishingEngine(), base_url="http://localhost", headers={},
                    snapshot=start, player_id=101, stop=threading.Event(), report=lambda name, **d: events.append((name, d))))
        self.assertEqual(len(end_puts), 1)
        async with EngineBridge(engine_path()) as bridge:
            decoded = await bridge.call("decode", packet=end_puts[0]["a"])
        self.assertEqual(decoded["send_action_id"], 123456)
        self.assertEqual(decoded["action"], "end-match")
        self.assertEqual(decoded["value"], {"winner_id": 101, "winner_side": "left", "result": "Victory_DestroyHQ"})

    async def test_play_match_uses_per_player_client_action_id_across_opponent_turns(self):
        start = snapshot()
        submitted_packets: list[str] = []
        poll_calls = 0

        class MultiTurnEngine(Engine):
            async def call(self, op, **data):
                if op == "decode":
                    return data["packet"]
                if op == "apply":
                    return {"ok": True}
                if op == "plan":
                    aid = data["action_id"]
                    if aid == 1:
                        return {
                            "turn": 1,
                            "finished": False,
                            "action": {
                                "action_id": 1,
                                "action_type": "XActionStartOfTurn",
                                "player_id": 101,
                                "action_data": {"side": "left"},
                            },
                            "packet": "unused",
                        }
                    if aid == 2:
                        return {
                            "turn": 1,
                            "finished": False,
                            "action": {
                                "action_id": 2,
                                "action_type": "XActionEndOfTurn",
                                "player_id": 101,
                                "action_data": {"side": "left", "reason": "endTurnButton"},
                            },
                            "packet": "unused",
                        }
                    if aid == 5:
                        return {
                            "turn": 3,
                            "finished": False,
                            "action": {
                                "action_id": 5,
                                "action_type": "XActionStartOfTurn",
                                "player_id": 101,
                                "action_data": {"side": "left"},
                            },
                            "packet": "unused",
                        }
                    return {"turn": 3, "finished": True, "winner_side": "left"}
                return await super().call(op, **data)

        end_sent = False

        def respond(request):
            nonlocal poll_calls, end_sent
            path = request.url.path
            if path.endswith("/actions") and request.method == "POST":
                submitted_packets.append(json.loads(request.content)["a"])
                return httpx.Response(201, text="OK")
            if path.endswith("/actions") and request.method == "PUT":
                poll_calls += 1
                if end_sent:
                    return httpx.Response(200, json={"match": {"status": "finished"}})
                if len(submitted_packets) == 0:
                    return httpx.Response(200, json={"actions": []})
                if len(submitted_packets) == 1:
                    return httpx.Response(200, json={"actions": [{"action_id": 1, "action_type": "XActionStartOfTurn", "player_id": 101, "turn_number": 1}]})
                if len(submitted_packets) == 2:
                    return httpx.Response(200, json={"actions": [
                        {"action_id": 2, "action_type": "XActionEndOfTurn", "player_id": 101, "turn_number": 1},
                        {"action_id": 3, "action_type": "XActionStartOfTurn", "player_id": 202, "turn_number": 2},
                        {"action_id": 4, "action_type": "XActionEndOfTurn", "player_id": 202, "turn_number": 2},
                    ]})
                if len(submitted_packets) == 3:
                    return httpx.Response(200, json={"actions": [{"action_id": 5, "action_type": "XActionStartOfTurn", "player_id": 101, "turn_number": 3}]})
                return httpx.Response(200, json={"actions": []})
            if path.endswith("/mulligan") or path.endswith("/mulligan/right"):
                s = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{s}"], "replacement_cards": []})
            if request.method == "PUT" and path == "/matches/v2/123456":
                payload = json.loads(request.content)
                if payload.get("action") == "lvl-loaded":
                    return httpx.Response(200, json={"otherPlayerReady": 1})
                end_sent = True
                return httpx.Response(200, text="OK")
            return httpx.Response(200, text="finished")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                self.assertTrue(await play_match(client, MultiTurnEngine(), base_url="http://localhost", headers={},
                    snapshot=start, player_id=101, stop=threading.Event(), report=lambda *a, **k: None))
        self.assertEqual(len(submitted_packets), 3)
        async with EngineBridge(engine_path()) as bridge:
            decoded = [await bridge.call("decode", packet=p) for p in submitted_packets]
        self.assertEqual([d["action_id"] for d in decoded], [1, 2, 3])

    async def test_surrenders_match_on_error_before_end_match(self):
        start = snapshot()
        end_puts: list[dict] = []
        events: list[tuple[str, dict]] = []

        class ErroringEngine(Engine):
            async def call(self, op, **data):
                if op == "plan":
                    raise MatchError("模拟对局超时")
                return await super().call(op, **data)

        def respond(request):
            path = request.url.path
            if path.endswith("/actions"):
                return httpx.Response(200, json={"actions": []})
            if path.endswith("/mulligan") or path.endswith("/mulligan/right"):
                s = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{s}"], "replacement_cards": []})
            if request.method == "PUT" and path == "/matches/v2/123456":
                payload = json.loads(request.content)
                if payload.get("action") == "lvl-loaded":
                    return httpx.Response(200, json={"otherPlayerReady": 1})
                end_puts.append(payload)
                return httpx.Response(200, text="OK")
            return httpx.Response(200, text="running")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                with self.assertRaises(MatchError):
                    await play_match(
                        client,
                        ErroringEngine(),
                        base_url="http://localhost",
                        headers={},
                        snapshot=start,
                        player_id=101,
                        stop=threading.Event(),
                        report=lambda name, **d: events.append((name, d)),
                    )
        self.assertEqual(len(end_puts), 1)
        async with EngineBridge(engine_path()) as bridge:
            decoded = await bridge.call("decode", packet=end_puts[0]["a"])
        self.assertEqual(decoded["action"], "end-match")
        self.assertEqual(decoded["value"], {"winner_id": -2140, "winner_side": "right", "result": "surrender"})
        self.assertTrue(any(name == "surrender" for name, _ in events))

    async def test_play_match_sends_heartbeat_after_25_seconds(self):
        start = snapshot()
        heartbeats: list[str] = []
        now = [0.0]

        class FakeLoop:
            def time(self):
                now[0] += 13.0
                return now[0]

        class QuickFinishEngine(Engine):
            async def call(self, op, **data):
                if op == "plan":
                    if now[0] < 40.0:
                        return {"turn": 1, "finished": False, "action": None}
                    return {"turn": 1, "finished": True, "winner_side": "left"}
                return await super().call(op, **data)

        def respond(request):
            path = request.url.path
            if path == "/players/101/heartbeat" and request.method == "PUT":
                heartbeats.append(path)
                return httpx.Response(200, text="OK")
            if path.endswith("/actions"):
                return httpx.Response(200, json={"match": {"status": "finished" if heartbeats else "running"}})
            if path.endswith("/mulligan") or path.endswith("/mulligan/right"):
                s = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{s}"], "replacement_cards": []})
            if request.method == "PUT" and path == "/matches/v2/123456":
                payload = json.loads(request.content)
                if payload.get("action") == "lvl-loaded":
                    return httpx.Response(200, json={"otherPlayerReady": 1})
                return httpx.Response(200, text="OK")
            return httpx.Response(200, text="finished")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"), \
                 patch("kards_tools.afk_match.asyncio.get_running_loop", return_value=FakeLoop()):
                self.assertTrue(await play_match(
                    client,
                    QuickFinishEngine(),
                    base_url="http://localhost",
                    headers={},
                    snapshot=start,
                    player_id=101,
                    stop=threading.Event(),
                    report=lambda *a, **k: None,
                ))
        self.assertGreaterEqual(len(heartbeats), 1)

    async def test_surrenders_match_when_stopped_mid_match(self):
        start = snapshot()
        stop = threading.Event()
        end_puts: list[dict] = []
        events: list[tuple[str, dict]] = []

        class StoppingEngine(Engine):
            async def call(self, op, **data):
                if op == "plan":
                    stop.set()
                    return {"turn": 1, "finished": False, "action": None}
                return await super().call(op, **data)

        def respond(request):
            path = request.url.path
            if path.endswith("/actions"):
                return httpx.Response(200, json={"actions": []})
            if path.endswith("/mulligan") or path.endswith("/mulligan/right"):
                s = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{s}"], "replacement_cards": []})
            if request.method == "PUT" and path == "/matches/v2/123456":
                payload = json.loads(request.content)
                if payload.get("action") == "lvl-loaded":
                    return httpx.Response(200, json={"otherPlayerReady": 1})
                end_puts.append(payload)
                return httpx.Response(200, text="OK")
            return httpx.Response(200, text="running")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                self.assertFalse(await play_match(
                    client,
                    StoppingEngine(),
                    base_url="http://localhost",
                    headers={},
                    snapshot=start,
                    player_id=101,
                    stop=stop,
                    report=lambda name, **d: events.append((name, d)),
                ))
        self.assertEqual(len(end_puts), 1)
        async with EngineBridge(engine_path()) as bridge:
            decoded = await bridge.call("decode", packet=end_puts[0]["a"])
        self.assertEqual(decoded["action"], "end-match")
        self.assertEqual(decoded["value"], {"winner_id": -2140, "winner_side": "right", "result": "surrender"})
        self.assertTrue(any(name == "surrender" and d.get("reason") == "stopped" for name, d in events))

    async def test_apply_error_records_failed_action_data_in_diagnostics(self):
        start = snapshot()
        accepted_action = {
            "action_id": 1,
            "action_type": "XActionAttackCard",
            "player_id": -2140,
            "turn_number": 1,
            "action_data": {"attackerCardID": 5, "defenderCardID": 6},
            "sub_actions": [{"name": "ZActionAttackCard"}],
        }
        sample_action = {
            "action_id": 2,
            "action_type": "XActionPlayCardFromHand",
            "player_id": -2140,
            "turn_number": 1,
            "action_data": {"cardID": "77", "card_name": "card_unit_test", "locationNumber": "0"},
            "sub_actions": [{"name": "ZActionTest"}],
        }

        class ApplyFailEngine(Engine):
            async def call(self, op, **data):
                if op == "decode":
                    return accepted_action if data["packet"] == "accepted" else sample_action
                if op == "apply" and data["action"] == sample_action:
                    raise MatchError("引擎 apply：Illegal action", failed_rng_trace={"status": "rejected"})
                if op == "apply":
                    return {"rng_trace": {"before": [0, 123], "after": [20, 456]},
                            "offer_difference": {"source": 5, "code": "vX"}}
                return await super().call(op, **data)

        def respond(request):
            path = request.url.path
            if path.endswith("/actions"):
                return httpx.Response(200, json={"actions": ["accepted", "failed"]})
            if path.endswith("/mulligan") or path.endswith("/mulligan/right"):
                s = "right" if path.endswith("/right") else "left"
                return httpx.Response(200, json={"deck": start["starting_data"][f"deck_{s}"], "replacement_cards": []})
            if request.method == "PUT" and path == "/matches/v2/123456":
                payload = json.loads(request.content)
                if payload.get("action") == "lvl-loaded":
                    return httpx.Response(200, json={"otherPlayerReady": 1})
                return httpx.Response(200, text="OK")
            return httpx.Response(200, text="running")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("kards_tools.afk_match.asyncio.sleep"):
                with self.assertRaises(MatchError) as ctx:
                    await play_match(
                        client,
                        ApplyFailEngine(),
                        base_url="http://localhost",
                        headers={},
                        snapshot=start,
                        player_id=101,
                        stop=threading.Event(),
                        report=lambda *a, **k: None,
                    )
        self.assertEqual(ctx.exception.diagnostics["failed_action_data"], sample_action["action_data"])
        self.assertEqual(ctx.exception.diagnostics["failed_sub_actions"], sample_action["sub_actions"])
        diag = ctx.exception.diagnostics
        self.assertEqual(diag["failed_rng_trace"]["status"], "rejected")
        self.assertEqual(diag["recent_rng_actions"][0]["after"], [20, 456])
        self.assertEqual(diag["first_engine_difference"]["action_id"], 1)
        self.assertEqual(diag["first_engine_difference"]["last_rng_action"]["before"], [0, 123])
        expected = {key: value for key, value in accepted_action.items() if key != "player_id"}
        self.assertEqual(ctx.exception.diagnostics["recent_engine_actions"], [dict(expected, actor_side="right")])
        replay = ctx.exception.diagnostics["engine_replay"]
        self.assertEqual(replay["init"]["player_id"], 1)
        self.assertEqual(replay["init"]["match_data"]["player_id_right"], -2)
        self.assertEqual([action["action_id"] for action in replay["actions"]], [1, 2])
        self.assertEqual(replay["actions"][-1]["action_data"], sample_action["action_data"])
