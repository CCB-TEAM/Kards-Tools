"""Convert a pair of authorized local KLink snapshot/action files to tracker v1."""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
DEFAULT_HOME = Path.home() / "Documents/KardsTest/KLink-offline-27198077"
SOURCE = "89515569c036b295e14aeaa4d759d50891192b20"
KERNEL = "609443a911414695c234a7f6cb41a9500cdccb4f4dcf56d8e6e07458fab5ea0c"
START = "XActionStartOfTurn"
END = "XActionEndOfTurn"
LABEL = {START: "回合开始", END: "结束回合，交给对方", "ML": "移动至前线",
         "PC": "出牌", "AC": "攻击", "HT": "选择手牌", "CS": "完成选牌"}
VERBS = {START: "turn", END: "end", "ML": "move", "AC": "attack", "HT": "change", "CS": "change"}
FACTIONS = {"Germany": "德国", "Britain": "英国", "USA": "美国", "Soviet": "苏联", "Japan": "日本",
            "France": "法国", "Italy": "意大利", "Poland": "波兰", "Finland": "芬兰", "Anzac": "澳新军团"}


def demo():
    """A short, synthetic duel. No player data or post-action state."""
    opening = {}
    for side, first, hq, hand, deck in (
        ("left", 1, "berlin", ["unit_4_pioneer", "event_careless_talk",
                               "event_buzz_bomb", "unit_4_pioneer"],
         ["unit_1st_infantry_regiment", "unit_4_pioneer", "event_dive_bombing", "unit_54_jager_regiment"]),
        ("right", 41, "london", ["unit_111th_indian_brigade", "unit_111th_indian_brigade",
                                 "unit_2nd_parachute", "unit_10th_para_battalion", "unit_welsh_guards"],
         ["unit_no_9_commando", "unit_2nd_parachute", "unit_middlesex_regiment", "unit_welsh_guards"])
    ):
        opening[f"location_card_{side}"] = dict(card_id=first, name=f"card_location_{hq}",
                                               location=f"board_hq{side}", location_number=0)
        start = first + 1
        for field, zone, keys in (("starting_hand", "hand", hand), ("deck", "deck", deck)):
            opening[f"{field}_{side}"] = [
                dict(card_id=start + slot, name="card_" + key,
                     location=f"{zone}_{side}", location_number=slot)
                for slot, key in enumerate(keys)]
            start += len(keys)
    turns = [
        [("PC", 2, 1)],
        [("PC", 42, 1)],
        [("ML", 2, 0), ("PC", 3, 0)],
        [("PC", 43, 2)],
        [("AC", 2, 41), ("PC", 5, 1)]
    ]
    actions = []
    for turn, plays in enumerate(turns, 1):
        for kind, *params in [(START,), *plays, *([(END,)] if turn < len(turns) else [])]:
            actions.append(dict(action_id=len(actions) + 1, turn_number=turn, player_id=1 if turn % 2 else 2,
                                action_type=kind, action_data={str(i): str(n) for i, n in enumerate(params)}))
    summary = dict(match_id=177, turns=len(turns), left_player_id=1, right_player_id=2)
    return (dict(summary=summary, starting_info=dict(match_and_starting_data=dict(starting_data=opening))),
            dict(actions=actions))


def invoke(cwd, *args, stdin=None):
    proc = subprocess.run(["dotnet", *args], cwd=cwd, capture_output=True, timeout=120, input=stdin,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
                               "DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE": "1"})
    if proc.returncode:
        raise RuntimeError((proc.stdout + proc.stderr).decode("utf-8", "replace")[-2500:])
    return proc.stdout


def compile_driver(root, home):
    # Use a copy of the pinned library. Both build output and input copies are private.
    library = home / "Trial/bin/Release/net10.0/KLink.Bot.dll"
    src = home / "BotData"
    lock = json.loads((src / "upstream.lock.json").read_bytes())
    if lock["commit"] != SOURCE:
        raise ValueError("请先复核新版 KLink 数据版本")
    for path, digest in [(library, KERNEL)] + [(src / f, lock["data"][f]) for f in
            ["cards.live.json", "deck_code_ids.live.json", "card-effects.json", "card-ir.json"]]:
        data = path.read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"{path.name} 指纹不符，停止导出")
        (root / path.name.replace(".live.", ".")).write_bytes(data)
    invoke(root, "build", str(HERE / "Frames.csproj"), "-c", "Release", "--nologo",
           "-v:q", "--artifacts-path", str(root), f"-p:KernelDir={root}")
    return root / "bin/Frames/release/Frames.dll"


def check_input(snapshot, actions):
    info = snapshot["summary"]
    players = [info["left_player_id"], info["right_player_id"]]
    if 0 in players or len(set(players)) != 2:
        raise ValueError("需要两个不同的玩家编号")
    opening = snapshot["starting_info"]["match_and_starting_data"]["starting_data"]
    ids = set()
    for side in ("left", "right"):
        for key, zone in (("location_card", "board_hq"), ("starting_hand", "hand_"), ("deck", "deck_")):
            group = opening[f"{key}_{side}"]
            slots = set()
            for c in [group] if key == "location_card" else group:
                if (c["card_id"] <= 0 or c["card_id"] in ids or c["location"] != zone + side
                        or c["location_number"] < 0 or c["location_number"] in slots):
                    raise ValueError("开局卡牌编号、区域或顺序冲突")
                ids.add(c["card_id"])
                slots.add(c["location_number"])
    if not actions or actions[0]["action_type"] != START:
        raise ValueError("动作缺少首回合开始")
    last = 0
    need_start = True
    for a in actions:
        if (a["action_id"] <= last or a["player_id"] not in players
                or a["action_type"] not in LABEL or a.get("sub_actions")):
            raise ValueError(f"动作 {a['action_id']} 顺序、行动方或类型不受支持")
        if (a["action_type"] == START) != need_start:
            raise ValueError(f"动作 {a['action_id']} 缺少或重复回合开始")
        data, side = a["action_data"], ("left" if players[0] == a["player_id"] else "right")
        if data.get("side", side) != side:
            raise ValueError(f"动作 {a['action_id']} 行动方矛盾")
        if a["action_type"] in {"PC", "ML", "AC"}:
            if any(not str(data.get(k, "")).isascii() or not str(data[k]).isdecimal() for k in ("0", "1")):
                raise ValueError(f"动作 {a['action_id']} 缺少来源、位置或目标")
        need_start = a["action_type"] == END
        last = a["action_id"]


def catalog_lookup():
    catalog = HERE.parents[1] / "replay-ui/src/domain/official-cards.data.json"
    rows = json.loads(catalog.read_bytes()) if catalog.exists() else []
    titles = defaultdict(list)
    for c in rows:
        titles[c["nameEn"]].append(c)
    return ({c["cardId"]: c for c in rows}, {k: v[0] for k, v in titles.items() if len(v) == 1})


def normalize(state, lookup):
    for side in ("my", "enemy"):
        p = state[side]
        p["nation"] = FACTIONS.get(p["nation"], p["nation"])
    by_id, by_title = lookup
    groups = defaultdict(list)
    for c in state["cards"]:
        short = c["key"].removeprefix("card_unit_").removeprefix("card_event_")
        entry = by_id.get(short) or by_title.get(c["name"])
        if entry:
            c["name"] = entry["name"]
            c["catalogId"] = entry["cardId"]
        groups[c["side"], c["zone"]].append(c)
    for group in groups.values():
        for slot, c in enumerate(sorted(group, key=lambda c: (c["slot"], int(c["id"])))):
            c["slot"] = slot
    return state


def digest(state):
    canonical = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode()).hexdigest()


def export(root, driver, snapshot, raw, perspective="left", *, is_demo=False):
    actions = raw["actions"]
    check_input(snapshot, actions)
    for filename, obj in (("snapshot.json", snapshot), ("actions.json", raw)):
        (root / filename).write_text(json.dumps(obj), encoding="utf-8")
    report = json.loads(invoke(root, str(driver), str(root), "snapshot.json", "actions.json", perspective))
    names = catalog_lookup()
    initial = normalize(report["initial"], names)
    previous = initial
    last_digest = digest(initial)
    events = []
    target_errors = {x["ActionId"] for x in report["TargetGateEvents"]}
    for a, step, frame in zip(actions, report["steps"], report["frames"], strict=True):
        uid, kind = a["action_id"], a["action_type"]
        side = "my" if step["PlayerSide"] == perspective else "enemy"
        if step["InjectedToHand"]:
            raise ValueError(f"动作 {uid} 补入手牌，无法证明开局或抽牌顺序")
        if (not step["Applied"] or step["Duplicate"] or not step["HqMatches"]
                or uid in target_errors or frame["unimplemented"] or frame["untrusted"]):
            raise ValueError(f"动作 {uid} 发生偏差。{step['Failure'] or frame['unimplemented'] or frame['untrusted'] or '总部或目标不符'}")
        if previous["winner"] or previous["active"] != side or previous["turn"] != a["turn_number"]:
            raise ValueError(f"动作 {uid} 回合或行动方不符")
        state = normalize(frame["state"], names)
        current_digest = digest(state)
        before = {c["id"]: c for c in previous["cards"]}
        after = {c["id"]: c for c in state["cards"]}
        if any(k not in after or after[k]["owner"] != c["owner"] for k, c in before.items()):
            raise ValueError(f"动作 {uid} 出现实例丢失或原归属变化")
        # KLink's normal play history excludes arming and firing a countermeasure.
        # EnteredPlayOnTurn distinguishes its trigger from an ordinary hand discard.
        triggered = [k for k, c in before.items() if c["armed"] and after[k]["zone"] == "discard"
                     and after[k]["enteredTurn"] in (previous["turn"], state["turn"])
                     and after[k]["enteredTurn"] != c["enteredTurn"]]
        played = frame["played"] + sorted(triggered, key=lambda k: before[k]["armedOrder"])
        event = dict(id=f"e{uid}", type="frame", side=side, label=LABEL[kind], state=state,
                     action=VERBS.get(kind, "order"), played=played,
                     beforeHash=last_digest, afterHash=current_digest)
        if kind in {"PC", "ML", "AC"}:
            cid = str(a["action_data"]["0"])
            if cid not in before or before[cid]["side"] != side:
                raise ValueError(f"动作 {uid} 缺失来源卡")
            event["card"] = cid
            if kind == "PC":
                if before[cid]["kind"] == "counter":
                    if before[cid]["armed"] == after[cid]["armed"]:
                        raise ValueError(f"动作 {uid} 反制状态没有变化")
                    event.update(action="arm", label="布置反制" if after[cid]["armed"] else "解除反制")
                else:
                    if cid not in played:
                        raise ValueError(f"动作 {uid} 缺少内核出牌记录")
                    if before[cid]["kind"] == "unit":
                        event.update(action="deploy", label="部署单位")
                        # This ReplayRunner appends deployed units. Do not pretend
                        # that a requested non-default slot was respected.
                        c = after[cid]
                        if c["zone"] == "support":
                            slot = c["slot"] + (c["slot"] >= state[side]["hqSlot"])
                            if slot != int(a["action_data"]["1"]):
                                raise ValueError(f"动作 {uid} 部署位置与内核不符")
                    else:
                        event.update(action="order", label="使用指令")
            if kind == "AC" and str(a["action_data"]["1"]) not in before:
                event["label"] = "攻击总部"
            event["label"] += " · " + before[cid]["name"]
            if triggered:
                event["label"] += " · 触发反制"
        events.append(event)
        previous = state
        last_digest = current_digest
    if report["UnknownCodes"] or report["IdentityConflicts"]:
        raise ValueError("存在未知码或卡牌身份冲突，停止导出")
    return dict(version=1, title="KLink 离线构造局 · 德英" if is_demo else "KLink 离线重演",
                source="klink", build=f"KLink {KERNEL[:8]} / data {SOURCE[:7]}",
                initial=initial, events=events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", nargs=2, type=Path, metavar=("SNAPSHOT", "ACTIONS"))
    parser.add_argument("--side", choices=["left", "right"], default="left")
    parser.add_argument("--home", type=Path, default=os.environ.get("KARDS_KLINK_HOME", DEFAULT_HOME))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    pair = [json.loads(p.read_bytes()) for p in args.pair] if args.pair else demo()
    with TemporaryDirectory(prefix="KardsJJ-Frames-") as work:
        root = Path(work)
        driver = compile_driver(root, args.home)
        result = export(root, driver, *pair, args.side, is_demo=not args.pair)
    with args.output.open("x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"已导出 {len(result['events'])} 个动作。{args.output}")


if __name__ == "__main__":
    main()
