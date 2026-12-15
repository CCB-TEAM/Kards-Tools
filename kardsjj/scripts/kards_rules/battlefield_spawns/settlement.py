"""Rebuild the affected state from checked profiles and fixture actions, including both real handoffs."""
from ..bytecode import require
from ..storage import digest
from ..summon_contexts.states import initial
from ..turn_contexts.states import piece,zone
from ..veteran_contexts.verification import _template,_unit
from . import fixtures as fx
from .declarations import SPAWN,CIPHER
from .receipts import WRITE


def expected_effect(pred,pack):
    return not (pack in ("short","invalid","destroy","partial","other")
                or pack=="own" and pred["family"]=="opponent_turn")


def _signal(name,target,args,source=31):
    return dict(kind="event",source=source,target=target,name=name,args=args)


class Check:
    def __init__(self,row,data,seed):
        self.row=row
        self.scene=s=row["scene"]
        self.data=data
        self.owner=s["owner"]
        self.other=3-self.owner
        self.pred=p=data["predicates"][s["name"]]
        self.family=p["family"]
        self.enabled=s["enabled"]
        self.positive=self.enabled and expected_effect(p,s["pack"])
        self.event=p["event"]
        original=dict(row,initial=dict(row["initial"],active=self.owner))
        self.state=state=initial(original,data,seed)
        state["active"]=self.other if s["ending"]==2 else self.owner
        self.source=_unit(state,31)
        require(digest(state)==digest(row["initial"]),"wrong_active_side")
        if p["target"] and s["pack"]!="short":
            self.source["variables"]["targetOverride"]=None if row["acted"] else s["receiver"]
        require(digest(state)==digest(row["before"]) and not row["actions"],"unconfirmed_preparation")
        self.history=[]
        self.moves=[]
        self.actions=[]
        self.signals=[]
        self.created=[]
        self.writes=[]
        self.spawned=[]
        self.draws=[]
        self.fixed=[]
        self.cost=0
        self.fields={}
        self.callbacks=[]

    def part(self,*names):
        self.history.extend(dict(actor=self.state["active"],turn=self.state["turn"],name="SubAction",
                                 parts=["ZAction"+k]) for k in names)

    def action(self,name):
        self.history.append(dict(actor=self.state["active"],turn=self.state["turn"],name="XAction"+name,parts=[]))

    def move(self,card,place,slot,reason,pos=0):
        obj=_unit(self.state,card)
        self.moves.append({"id":card,"from":obj["zone"],"to":place,"slot":slot,"reason":reason,"pos":pos})
        obj.update(zone=place,slot=slot)

    def expect(self,fn,args,result=None,source=31):
        self.writes.append([source,fn,args,result])

    def add(self,entity):
        require(entity["id"] not in self.state["battle"],"duplicate_instance")
        self.state["units"].append(entity)
        self.state["battle"].append(entity["id"])

    def play(self):
        s=self.scene
        self.cost=self.source["cost"]
        require(self.cost==s["slots"] and 0<self.cost<=12 and self.source["zone"]==self.owner+2,"wrong_cost")
        self.state["credits"]-=self.cost
        self.source["entered_play_on_turn"]=7
        self.action("PlayCardFromHand")
        self.part("PlayOrderCardFromHand")
        self.actions.append(["ZActionPlayOrderCardFromHand",31,s["receiver"],1])
        pos=self.row["target_queries"][-1]["pos"] if s["receiver"] else 0
        self.move(31,8,0,"PlayCardPlayerMove",pos)
        if self.event not in fx.DELAY:
            return
        play,=[f for f in self.row["output_frames"] if f["body"]==fx.PLAY]
        require(play["start"]==pos and play["source"]==31 and play["end"]==self.row["windows"][0]["start"]-1,
                "unknown_delay_source")
        self.callbacks.append([31,fx.PLAY,None])
        target=_unit(self.state,22)
        if self.event==fx.END:
            self.fields=dict(unitRemoved=target["name"],salvage_faction="NotAvailable",myUnit=target["owner"]==self.owner)
            for key,v in self.fields.items():
                self.expect("JSON_SetBool" if type(v) is bool else "JSON_SetString",[31,key,v,None])
        self.expect("RemoveCardFromBoard",[22,31,None])
        remove,=[r for r in self.row["receipts"] if r["fn"]=="RemoveCardFromBoard"]
        require(play["start"]<remove["start"]<=play["end"],"remove_after_play")
        self.move(22,8,int(target["owner"]==self.owner),"Uncategorized",remove["start"])
        if self.event==fx.START:
            self.fields=dict(cardID=22)
            self.expect("JSON_SetInt",[31,"cardID",22,None])
        self.expect("PersistCustomFields",[31,False])
        self.part("PersistCustomFields")
        self.source["fields"]={k:str(int(v)) if type(v) is bool else str(v) for k,v in self.fields.items()}
        require(digest(self.state)==digest(self.row["checkpoints"][0]),"wrong_payment_or_stored_subject")

    def handoff(self,i):
        side,key,card=((self.other,"enemy_deck",45),(self.owner,"deck",46))[i]
        self.action("EndOfTurn")
        self.state.update(active=side,turn=8+i)
        self.state["credits" if i else "opposing"]=12
        self.action("StartOfTurn")
        require(self.state[key]==[card],"unknown_deck")
        self.state[key]=[]
        _unit(self.state,card)["zone"]=side+2
        self.draws.append(card)
        self.actions.append(["ZActionDrawCardFromDeck",0,-1,card,-1,0,0])
        self.part("DrawCardFromDeck")
        obs=self.row["draw_checks"][i]
        require(obs["start"]==obs["end"] and obs["same"] and obs["auto"] and obs["actual"]==card
                and obs["side"]==side and not obs["requested"] and not obs["cause"] and not obs["seen"]
                and not obs["opposite"] and obs["before"]==dict(deck=[card],hand=[],location=side,slot=0,visible=False)
                and obs["after"]==dict(deck=[],hand=[card],location=side+2,slot=0,visible=False),
                "wrong_natural_draw")
        if i==0:
            require(digest(self.state)==digest(self.row["checkpoints"][1]),"wrong_turn_8_state")

    def trigger(self):
        s=self.scene
        if self.event==fx.HEAL:
            self.source["defense"]+=s["dealer"]
            self.part("HealCard")
        elif self.event in (fx.LEAVE,fx.DESTROY):
            self.part("LeaveBoardOrOwner","PersistCustomFields")
            if self.event==fx.LEAVE and s["mode"]!="destroy":
                self.move(31,self.owner+2,0,"BoardToHand")
                self.part("MoveCardToNewLocation")
            else:
                self.move(31,8,1,"Destroyed")
                self.part("DestroyUnit")
            self.part("PersistCustomFields")
        elif self.event==fx.CONVERT:
            self.move(22,8,1,"Convert")
            p=self.data["definitions"][s["witness"]]
            entity=piece(p,7001,self.other,self.other+4,1)
            self.created.append(dict(pos=0,unit=dict(entity),template=_template(p)))
            entity["entered_play_on_turn"]=7
            self.add(entity)
            self.part("LeaveBoardOrOwner","PersistCustomFields","PersistCustomFields")

    def signal(self):
        s=self.scene
        if self.event==fx.PLAY:
            return None
        target=31 if self.event in (fx.HEAL,fx.LEAVE,fx.DESTROY) else None
        args={fx.HEAL:[31,s["dealer"]],fx.DESTROY:[42,False],fx.LEAVE:[self.source["zone"]],
              fx.CONVERT:[[22],[7001],s["witness"],42],fx.END:[self.state["turn"]],fx.START:[]}
        self.signals.append(_signal(self.event,target,args[self.event]))
        return target

    def generated(self,window):
        flags=self.pred["flags"]
        pcs=self.pred["pcs"]
        side=self.owner
        name=self.pred["literal"]
        if self.pred["target"]:
            target=_unit(self.state,22)
            name=target["name"]
            if self.event in fx.DELAY:
                side=target["owner"]
        if self.event==fx.END:
            flags=flags[:2]
            pcs=pcs[:2] if side==self.owner else pcs[2:]
            for key in ("unitRemoved","myUnit","salvage_faction"):
                self.expect("JSON_GetBool" if key=="myUnit" else "JSON_GetString",
                            [31,key,None,None],[self.fields[key],True])
        if self.event==fx.START:
            self.expect("JSON_GetInt",[31,"cardID",None,None],[22,True])
            self.expect("JSON_GetString",[31,"salvage_faction",None,None],["",False])
        p=self.data["definitions"][name]
        require(name in self.data["programs"] and not self.data["dormant"][name]
                and name not in self.data["opaque"] and "Covert" not in p["keywords"],
                "unknown_entry_branch")
        r=self.row
        for i,(pc,flag) in enumerate(zip(pcs,flags,strict=True)):
            check,ev=r["checks"][i],r["evidence"][i]
            method=6 if flag else 3
            uid=self.state["turn"]*1000+len(self.created)+1
            slot=len(zone(self.state,side+4))
            requested=slot if self.family in ("twins","recalled","cipher") else -1
            require(slot<5 and 0<=slot and requested in (-1,slot),"board_full_or_occupied")
            args=[side,False,name,31,None,False,requested,0,False,False,None,flag]
            self.expect(SPAWN,args,uid)
            self.part("SpawnCard")
            self.actions.append(["ZActionSpawnCard",uid,side+4])
            call,=[c for c in r["receipts"] if c["fn"]==SPAWN and c["result"]==uid]
            pos=call["start"]
            require(window["start"]<pos<=call["end"]<=window["end"] and check["start"]==pos
                    and check["end"]==call["end"] and call["subject"]==31 and check["fn"]==ev["fn"]==SPAWN
                    and ev["spawned"]==uid==check["result"] and ev["spawner"]==31 and
                    ev["flag"] is flag and ev["method"]==method and r["trace"][pos-1]["pc"]==pc
                    and check["previous_intact"] and check["is_integer"] and not check["is_object"],
                    "unconfirmed_spawn_identity")
            raw=piece(p,uid,side,side+4,0)
            self.created.append(dict(pos=pos,unit=raw,template=_template(p)))
            entity=piece(p,uid,side,side+4,slot,self.state["turn"])
            self.add(entity)
            require(digest(check["added"])==digest([dict(unit=entity,same=True,returned=True)]),"different_spawned_stats")
            self.spawned.append(dict(id=uid,name=name,side="owner" if side==self.owner else "opponent",
                                     slot=slot,method=method,pc=pc,turn=self.state["turn"]))
            if "OnEnterPlay" in self.data["staged"][name]["entrypoints"]:
                require(ev["trace"] and call["end"]>pos,"missing_child_entry")
                self.signals.append(_signal("OnEnterPlay",uid,[method],uid))
                self.callbacks.append([uid,"OnEnterPlay",uid])
            else:
                require(not ev["trace"] and call["end"]==pos,"unknown_child_entry")
            if self.pred.get("grants"):
                grant=self.pred["grants"][i]
                self.expect(grant,[uid,31]+([None] if grant=="GiveShock" else []))
                self.part(grant)
                entity["words"]=sorted(entity["words"]+[grant[4:]])
                if grant=="GiveGuard":
                    entity["abilities"]["guard"]=[31]
            if self.family=="countdown":
                self.source["variables"]["tmpCard"]=uid
                self.fixed.append(["tmpCard",uid])
                self.expect("SetCountdown",[uid,self.pred["turns"],None],True)
                self.expect("JSON_SetInt",[31,"forceDeath",uid,None])
                self.expect("PersistCustomFields",[31,False])
                self.part("PersistCustomFields","PersistCustomFields")
                entity["fields"]["countdown_timer"]=str(self.pred["turns"])
                self.source["fields"]["forceDeath"]=str(uid)
            if self.family=="cipher":
                self.source["variables"]["count"]=1
                self.fixed.append(["count",1])
                self.signals.append(_signal("OnIntelTriggered",31,[31,1],uid))
                self.callbacks.append([uid,"OnIntelTriggered",31])
                for key in ("Attack","Defense"):
                    self.expect("Change"+key,[uid,uid,1,1,False,None],None,uid)
                    self.part("Gain"+key)
                    entity[key.lower()]+=1
                entity["max_defense"]+=1
                self.expect(CIPHER,[1,31,side,None])
                if self.scene["pack"]=="intel":
                    subject=_unit(self.state,22)
                    require(subject["zone"]==self.other+2 and not subject["card_seen"],"unknown_reveal_pool")
                    subject["card_seen"]=True
                    self.state["cursor"]=1
                    self.state["seed"]=(self.state["seed"]*196314165+907633515)&0xffffffff
                    self.part("CardsSeen")
        if self.event in fx.DELAY:
            for key in self.fields:
                self.expect("JSON_Clear",[31,key,None],True)
            self.expect("PersistCustomFields",[31,False])
            self.expect("AddToBattleLog",[31,31,False,True])
            self.source["fields"]={}
            self.part("PersistCustomFields")

    def window(self,i,final):
        row=self.row
        w=row["windows"][i]
        target=self.signal()
        require(digest(self.state)==digest(w["before"]),"wrong_before_window")
        if self.event!=fx.PLAY:
            require(row["trace"][w["start"]-1]==self.signals[-1],"wrong_signal_subject")
        if self.enabled:
            frame,=[f for f in row["output_frames"] if f["start"]==w["start"] and f["body"]==self.event]
            require(frame["source"]==31 and frame["end"]==w["end"] and frame["subject"]==target,"wrong_source_event")
            if final and self.positive:
                self.generated(w)
            self.callbacks.append([31,self.event,target])
        else:
            require(w["start"]==w["end"],"suppressed_callback_ran")
        require(digest(self.state)==digest(w["after"]),"unexpected_window_effect")

    def settle(self):
        row=self.row
        count=0
        if row["acted"]:
            if self.pred["paid"]:
                self.play()
            else:
                self.trigger()
            if self.event in fx.DELAY:
                for i in (0,1):
                    if self.event==fx.START:
                        self.handoff(i)
                    self.window(i,i==1)
                    if self.event==fx.END:
                        self.handoff(i)
                count=2
            elif self.scene["pack"]!="partial":
                self.window(0,True)
                count=1
            if self.event==fx.LEAVE and self.scene["mode"]!="destroy":
                self.source["card_seen"]=True
                self.part("CardsSeen")
        require(len(row["windows"])==count and len(row["checkpoints"])==len(row["draw_checks"])==len(self.draws)
                and [m for m in row["trace"] if m["kind"]=="event"]==self.signals and
                [[f["source"],f["body"],f["subject"]] for f in row["output_frames"] if not f["local"]]==self.callbacks,
                "unexpected_callbacks")
        require(digest(row["history"])==digest(self.history) and digest(row["moved"])==digest(self.moves)
                and [[m["name"],*(v["value"] for v in m["values"])] for m in row["movements"]]==self.actions,
                "unexpected_engine_actions")
        require(digest(row["created"])==digest(self.created) and row["requested"]==[s["name"] for s in self.spawned]
                and len(row["checks"])==len(row["evidence"])==len(self.spawned),"unconfirmed_created_entity")
        require(digest(self.writes)==digest([[c["source"],c["fn"],c["inputs"],c["result"]]
                for c in row["receipts"] if c["fn"] in WRITE]) and
                [[m["slot"],m["value"]] for m in row["variables"]]==self.fixed,"additional_settlement")
        require(digest(self.state)==digest(row["after"]),"unverified_final_state")
        return dict(cost=self.cost,spawned=self.spawned,turn=self.state["turn"],drawn=self.draws,
                    removed=22 if self.fields else None,fields=self.fields,actions=[n for h in self.history for n in h["parts"]],
                    grants=self.pred.get("grants",[]) if self.positive else [],
                    revealed=[22] if self.state["cursor"] else [],candidate_dependencies=sorted({u["name"]
                    for u in self.state["units"] if u["id"] not in (1,41)}),effect_verified=False)
