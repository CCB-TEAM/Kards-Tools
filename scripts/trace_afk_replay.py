"""Offline RNG trace for an AFK failure log or saved init/apply replay.

Run from the tool directory with the project Python interpreter.
Only normalized engine commands are sent to the local bridge.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kards_tools.afk_match import EngineBridge, MatchError, engine_path


def read_replay(path: Path) -> tuple[dict, list[dict]]:
    opening = None
    actions = []
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("engine_replay"):
                replay = row["engine_replay"]
                opening, actions = replay["init"], replay["actions"]
            elif row.get("op") == "init":
                opening, actions = row, []
            elif row.get("op") == "apply":
                actions.append(row["action"])
    if not opening or opening.get("op") != "init" or not actions:
        raise ValueError("日志没有可回放的引擎开局和动作")
    return opening, actions


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False, separators=(",", ":")))


async def trace(path: Path, engine: Path) -> int:
    opening, actions = read_replay(path)
    first = None
    async with EngineBridge(engine) as bridge:
        await bridge.call(**opening)
        for action in actions:
            index = action["action_id"]
            try:
                result = await bridge.call("apply", action=action)
            except MatchError as exc:
                emit(action_id=index, status="rejected", error=str(exc),
                     first_difference=first, rng_trace=exc.diagnostics.get("failed_rng_trace"))
                return 1
            detail = {k: result[k] for k in ("effect_replay", "pams_replay", "offer_difference") if k in result}
            if detail and first is None:
                first = index
            if detail or result.get("rng_trace"):
                emit(action_id=index, turn=action["turn_number"], action_type=action["action_type"],
                     rng_trace=result.get("rng_trace"), **detail)
    emit(status="passed", actions=len(actions), first_difference=first)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线回放挂机异常日志，输出 JSONL 格式的本地随机数记录")
    parser.add_argument("log", type=Path)
    parser.add_argument("--engine", type=Path, help="指定本地引擎，默认使用当前挂机引擎")
    args = parser.parse_args()
    try:
        sys.exit(asyncio.run(trace(args.log, args.engine or engine_path())))
    except (OSError, ValueError, KeyError, MatchError) as exc:
        parser.error(str(exc))
