"""One resumable assignment per paired account. Never start a worker on restore."""
from hashlib import sha256
import json
from math import ceil
from threading import RLock
import time
from uuid import uuid4
from . import matching

ACTIVE = {"queued", "running", "draining"}
AFTER = {"pause", "continue", "end"}
MODES = {"single", "continuous", "games", "minutes"}


def identity(account):
    return sha256(account.device_id.encode()).hexdigest()


class Sessions:
    def __init__(self, path=None, clock=time.monotonic):
        self.path, self.clock = path, clock
        self.lock = RLock()
        self.rows = {}
        self.deadlines = {}
        self._codes = {}
        if path and path.exists():
            self.rows = json.loads(path.read_text("utf8"))
            for key, row in list(self.rows.items()):
                if row["status"] in ACTIVE:
                    self._save(key, status="interrupted")

    def _save(self, key, **changes):
        row = dict(self.rows.get(key, {}), **changes, revision=uuid4().hex)
        if self.path:
            self.path.parent.mkdir(exist_ok=True, parents=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({**self.rows, key:row}), encoding="utf8")
            tmp.replace(self.path)
        self.rows[key] = row
        if row["status"] not in ACTIVE:
            self._codes.pop(key,None)
        return row

    def _remaining(self, key):
        if key in self.deadlines:
            return max(0, self.deadlines[key] - self.clock())
        return self.rows[key]["seconds"]

    def view(self):
        with self.lock:
            return {k:dict({field:value for field,value in r.items() if field != "owner"},
                           seconds=ceil(self._remaining(k))) for k,r in self.rows.items()}

    def queue(self, key, owner, faction, plan=None):
        with self.lock:
            prev = self.rows.get(key, {})
            if prev.get("status") in ACTIVE:
                raise ValueError("该账号已有托管任务")
            if not isinstance(plan, dict) or not isinstance(plan.get("revisions"), dict) or faction not in matching.FACTION:
                raise ValueError("请重新打开托管设置并选择卡组")
            if plan["revisions"].get(key) != prev.get("revision",""):
                raise ValueError("托管进度已更新，请刷新后重试")
            same = prev.get("owner") == owner
            queue,picks,code = matching.validate(key,plan,prev)
            if plan.get("resume") is True:
                if not same or prev.get("status") != "paused" or faction != prev["faction"]:
                    raise ValueError("当前账号没有可恢复的任务")
                self._save(key, status="queued", resumed=True)
                self._codes[key] = code
                return
            if same and prev.get("status") == "paused":
                raise ValueError("请先在挂机中心继续或结束已暂停的任务")
            mode = plan.get("mode")
            limit = plan.get("limit", 0)
            afters = plan.get("after", {})
            if not isinstance(afters, dict) or not isinstance(mode, str) or mode not in MODES:
                raise ValueError("托管方式无效")
            after = afters.get(key, prev["after"] if same else "pause")
            if not isinstance(after, str) or after not in AFTER:
                raise ValueError("接管后策略无效")
            if mode in ("games", "minutes") and (type(limit) is not int or not 1 <= limit <= 525600):
                raise ValueError("请填写有效的正整数上限")
            self._save(key, owner=owner, faction=faction, status="queued", mode=mode, after=after,
                       target=1 if mode=="single" else limit if mode=="games" else 0,
                       seconds=limit*60 if mode=="minutes" else 0, completed=0,
                       lastMatch=None, manual=None, resumed=False, queue=queue, picks=picks,
                       deckName=None, effectiveQueue=None, reserve=0, skipped=0, confirmedQueue=None)
            self._codes[key] = code

    def draw(self,key,options):
        with self.lock:
            row = self.rows[key]
            if row["status"]!="running":
                raise ValueError("托管已停止")
            deck,mode,extra,skipped = matching.choose(row,options,self._codes.get(key))
            self._save(key,deckName=deck["name"],effectiveQueue=mode,reserve=deck["reserve"],
                       skipped=skipped,confirmedQueue=None)
            return deck["id"],deck["name"],mode,extra

    def confirm(self,key,queue):
        with self.lock:
            self._save(key,confirmedQueue=queue)

    def grant(self, key):
        with self.lock:
            r = self.rows[key]
            if r["status"] != "queued":
                raise ValueError("托管排队已结束")
            if r["mode"] == "minutes":
                self.deadlines[key] = self.clock()+r["seconds"]
            self._save(key, status="running")

    def done(self, key):
        """Only tested between games and before entering a queue. Never interrupt play."""
        with self.lock:
            row = self.rows.get(key)
            return bool(row and (row["status"] != "running" or
                        (row["mode"] == "minutes" and self._remaining(key) <= 0)))

    def settled(self, key, match, manual):
        with self.lock:
            row = self.rows.get(key)
            if not row or row["status"] not in ("running","draining"):
                return False
            if not match or row["lastMatch"] == match:
                raise ValueError("对局编号缺失或重复，已停止托管")
            count = row["completed"]+1
            remaining = self._remaining(key)
            if row["status"] == "draining":
                state = "ended"
            elif (row["target"] and count >= row["target"]) or (row["mode"]=="minutes" and remaining<=0):
                state = "complete"
            elif manual and row["after"] != "continue":
                state = "paused" if row["after"]=="pause" else "ended"
            else:
                state = "running"
            self._save(key, status=state, completed=count, lastMatch=match, manual=manual,
                       seconds=remaining, resumed=False)
            if state != "running":
                self.deadlines.pop(key, None)
            return state == "running"

    def release(self, key, *, error=False, cancelled=False):
        with self.lock:
            row = self.rows.get(key)
            if not row or row["status"] not in ACTIVE:
                return
            remaining = self._remaining(key)
            if error:
                state = "error"
            elif cancelled and row["status"]=="queued" and row["resumed"]:
                state = "paused"
            elif cancelled or row["status"]=="draining":
                state = "ended"
            elif row["mode"]=="minutes" and remaining<=0:
                state = "complete"
            else:
                state = "interrupted"
            self._save(key, status=state, seconds=remaining)
            self.deadlines.pop(key, None)

    def change(self, key, revision, action, after=None):
        with self.lock:
            row = self.rows.get(key)
            if not row or row["revision"] != revision:
                raise ValueError("托管状态已变化，请刷新")
            if action=="after" and isinstance(after,str) and after in AFTER and row["status"] in ("running","paused","queued"):
                self._save(key, after=after)
            elif action=="end" and row["status"] in ("running","paused"):
                self._save(key, status="ended" if row["status"]=="paused" else "draining")
            else:
                raise ValueError("当前托管状态不支持该操作")
            return self.view()[key]
