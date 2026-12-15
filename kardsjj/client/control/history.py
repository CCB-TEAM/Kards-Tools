"""Keep only the viewer projection of each acknowledged action. No raw protocol data."""
import gzip
import json
import re
from uuid import uuid4

from ..record import require
from ..spectate import board
from . import handle


class PublicReplay:
    def __init__(self):
        self.frames = []
        self.lost = False

    def observe(self, packet):
        # Recording is secondary. A malformed observation must not stop a game.
        try:
            frame = board(packet)
            n = frame["revision"]
            if self.frames:
                prev = self.frames[-1]
                if frame["id"] != prev["id"] or n < prev["revision"]:
                    self.lost = True
                    return
                if n == prev["revision"]:
                    return
                if n != prev["revision"]+1:
                    self.lost = True
            elif n > 1:
                self.lost = True
            frame["rows"] = [r for r in frame["rows"] if r["eventId"] == n]
            if not frame["rows"]:
                self.lost = True
            self.frames.append(frame)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, RuntimeError):
            self.lost = True

    def save(self, folder, account, match):
        if not self.frames or self.frames[0]["id"] != str(match):
            return None
        key = uuid4().hex
        data = dict(seat=handle(account), match=match, frames=self.frames, gaps=self.lost)
        try:
            directory = folder / "jj-replays"
            directory.mkdir(parents=True,exist_ok=True)
            target = directory / (key+".json.gz")
            tmp = target.with_suffix(".tmp")
            with gzip.open(tmp,"wt",encoding="utf8",compresslevel=2) as f:
                json.dump(data,f,ensure_ascii=False,separators=(",",":"))
            tmp.replace(target)
            return dict(key=key,count=len(self.frames),gaps=self.lost)
        except (OSError,TypeError,ValueError):
            return None


def read_replay(folder, matches, key):
    require(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"回放编号无效")
    match = next((m for m in matches if (m.get("jjReplay") or {}).get("key")==key),None)
    require(match is not None,"此后台没有对应的对局记录")
    try:
        with gzip.open(folder / "jj-replays" / (key+".json.gz"),"rt",encoding="utf8") as f:
            data = json.load(f)
        frames = data["frames"]
        require(data["match"]==match["matchId"] and data["seat"]==handle(match["accountId"])
                and frames and len(frames)==match["jjReplay"]["count"]
                and all(frame["id"]==str(data["match"]) for frame in frames),
                "回放与所选账号或对局不一致")
        return dict(frames=frames, gaps=data["gaps"], result=match["result"], manual=match.get("jjManual"))
    except (OSError,EOFError,KeyError,TypeError,json.JSONDecodeError,UnicodeError):
        raise ValueError("回放文件缺失或已损坏，仍可单独查看对局日志") from None
