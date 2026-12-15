"""In-process handover for the paired Kards-Tools worker. No independent game transport."""
import asyncio
from contextlib import contextmanager
from hashlib import sha256
import secrets
import threading

from .. import offline
from ..record import require


def handle(account):
    return sha256(account.encode()).hexdigest()[:16]


def options(plays,offers,state,viewer):
    """The UI sees descriptions only. Keep engine commands inside the worker."""
    result=[]
    hq="1" if viewer=="left" else "41"
    choices={}
    for play in plays:
        cid=play["cmd"].get("card_id")
        choices[cid]=max(choices.get(cid,0),play.get("choice",0)+1)
    for play in plays:
        cmd=play["cmd"]
        opt=offline.describe(play,state,own_hq=hq,choice_count=choices[cmd.get("card_id")])
        if opt["type"]=="select":
            idx=cmd["target_id"]
            if 0<=idx<len(offers):
                entry=offline.catalog().get(offers[idx],{})
                opt["label"]+=" · "+(entry.get("title_zh") or entry.get("title") or "选项 "+str(idx+1))
        result.append(opt)
    return result


class Pilot:
    """One live match, one uncommitted choice, one outstanding acknowledgement."""
    def __init__(self,match):
        self.match=match
        self.lock=threading.Lock()
        self.mode="ai"
        self.ownership=secrets.token_hex(12)
        self.ticket=secrets.token_hex(12)
        self.seen=None
        self.cursor=None
        self.inflight=None
        self.menu=None
        self.pick=None
        self.error=""
        self.closed=False

    def invalidate(self):
        self.ticket=secrets.token_hex(12)
        self.menu=None
        self.pick=None

    def observed(self,seq):
        with self.lock:
            if self.closed:
                return
            self.seen=seq
            self.cursor=None
            if self.inflight is not None and seq>=self.inflight:
                self.inflight=None
            self.error=""
            self.invalidate()

    def reconnect(self):
        with self.lock:
            self.seen=self.cursor=None
            self.invalidate()

    def status(self,revision,state,viewer):
        with self.lock:
            if self.closed:
                return None
            ready=(self.mode=="manual" and self.menu is not None and self.seen==revision
                   and self.cursor==revision+1 and self.pick is None and self.inflight is None)
            actions=options(self.menu["plays"],self.menu.get("offers",[]),state,viewer) if ready else []
            return dict(mode=self.mode,ownership=self.ownership,ticket=self.ticket,options=actions,error=self.error,
                        pending=self.inflight is not None or self.pick is not None)

    def command(self,args):
        with self.lock:
            require(not self.closed and args.get("match")==self.match and args.get("ownership")==self.ownership,
                    "当前操作已过期，请核对最新战场")
            op=args.get("command")
            if op in ("manual","ai"):
                require(self.mode!=op,"控制权已切换")
                self.mode=op
                self.ownership=secrets.token_hex(12)
                self.invalidate()
            elif op=="play":
                index=args.get("index")
                require(self.mode=="manual" and self.menu is not None and self.inflight is None and args.get("ticket")==self.ticket and
                        type(args.get("revision")) is int and self.seen==args.get("revision") and self.cursor==self.seen+1 and
                        type(index) is int and 0<=index<len(self.menu["plays"]),"该行动已经失效")
                chosen=self.menu["plays"][index]
                self.invalidate()
                self.pick=chosen
            else:
                raise ValueError("未知控制操作")
            self.error=""
            return {"ok":True}

    async def decide(self,engine,cursor):
        with self.lock:
            if self.closed or self.inflight is not None:
                return None,None
            if self.cursor!=cursor:
                self.cursor=cursor
                self.invalidate()
            ticket=self.ticket
            manual=self.mode=="manual"
            chosen=self.pick
            waiting=self.menu is not None
        if not manual:
            return await engine.call("plan",action_id=cursor),ticket
        if chosen is not None:
            try:
                return await engine.call("plan",action_id=cursor,pick=chosen),ticket
            except RuntimeError:
                with self.lock:
                    if self.ticket==ticket:
                        self.invalidate()
                        self.error="该行动未通过内核复验，请重新选择"
                return None,None
        if waiting:
            return None,None
        try:
            menu=await engine.call("options")
        except RuntimeError:
            # A manual menu error is not a request to stop (which would surrender the game).
            with self.lock:
                if self.ticket==ticket:
                    self.error="暂时无法列出行动，正在重试，可交还 AI"
            return None,None
        if menu is None:
            # Turn-opening bookkeeping, opponent polls and settlement stay in the original loop.
            plan=await engine.call("plan",action_id=cursor)
            if plan.get("action") and plan["action"].get("action_type")!="XActionStartOfTurn":
                with self.lock:
                    if self.ticket==ticket:
                        self.error="当前局面未能生成手动选项，已暂停出牌"
                return None,None
            return plan,ticket
        with self.lock:
            if self.ticket==ticket and self.seen==cursor-1:
                self.menu=menu
                self.error="" if menu["plays"] else "本局面暂无手动选项，可交还 AI"
                self.ticket=secrets.token_hex(12)
        return None,None

    async def delay(self,ticket,seconds):
        loop=asyncio.get_running_loop()
        end=loop.time()+seconds
        while loop.time()<end:
            with self.lock:
                if self.ticket!=ticket or self.pick is not None:
                    return
            await asyncio.sleep(min(.08,max(0,end-loop.time())))

    def commit(self,ticket,cursor):
        # Last synchronous check immediately before the original worker's sole POST.
        with self.lock:
            if self.closed or ticket!=self.ticket or cursor!=self.cursor or self.inflight is not None:
                return False
            self.inflight=cursor
            self.invalidate()
            return True

    def close(self):
        with self.lock:
            self.closed=True
            self.invalidate()


class Hub:
    def __init__(self):
        self.lock=threading.Lock()
        self.sessions={}

    @contextmanager
    def attach(self,account,match,bridge):
        key=handle(account)
        pilot=Pilot(match)
        with self.lock:
            require(key not in self.sessions,"此账号已有进行中的对局")
            self.sessions[key]=pilot
        bridge.pilot=pilot
        try:
            yield pilot
        finally:
            pilot.close()
            with self.lock:
                self.sessions.pop(key,None)

    def lookup(self,seat,match):
        with self.lock:
            pilot=self.sessions.get(seat)
        return pilot if pilot and pilot.match==match else None

    def command(self,args):
        pilot=self.lookup(args.get("seat"),args.get("match"))
        require(pilot is not None,"当前对局不支持接管或已经结束")
        return pilot.command(args)

hub=Hub()
