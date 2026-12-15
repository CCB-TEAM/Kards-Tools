"""Model only the observed paths. Every physical card, action and reply boundary must agree."""
from ..bytecode import require
from ..deck_contexts.receipts import draw_movement, movement
from ..storage import digest
from ..summon_contexts.states import initial as initial_cards
from ..turn_contexts.states import piece, zone
from ..veteran_contexts.verification import _template, _unit
from . import choices, fixtures as fx, receipts


def _initial(row,data,seed):
    clean={k:v for k,v in row["initial"].items() if k!="queued"}
    state=initial_cards(dict(row,initial=clean),data,seed)
    state["queued"]=[]
    require(digest(row["initial"])==digest(state),"invalid_initial_queue")
    if row["scene"]["receiver"] and row["scene"]["pack"]!="short":
        _unit(state,31)["variables"]["targetOverride"]=None if row["legal"] else 22
    require(digest(row["before"])==digest(state),"preplay_mutation")
    return state


def _cards(state,place):
    return [c["id"] for c in zone(state,place)]


class Check:
    def __init__(self,row,data,seed):
        self.row=row
        self.scene=row["scene"]
        self.data=data
        self.pred=data["predicates"][self.scene["name"]]
        self.family=self.pred["family"]
        self.state=_initial(row,data,seed)
        self.actor=self.scene["owner"]
        self.source=_unit(self.state,31)
        self.calls=sorted([r for r in row["receipts"] if r["fn"] in receipts.NESTED|receipts.WRITE],
                          key=lambda r:r["start"])
        self.signals=[]
        self.parts=[]
        self.moves=[]
        self.locations=[]
        self.draws=[]
        self.discards=[]
        self.generated=[]
        self.dependencies={c["name"] for c in self.scene["entities"]}
        self.price=[]
        self.replies=[]
        self.reads=[]
        self.board=False

    def _call(self,name,inputs,output=None,source=31):
        a=self.calls.pop(0)
        require(a["fn"]==name and a["subject"]==a["source"]==source and digest(inputs)==digest(a["inputs"])
                and digest(output)==digest(a["result"]) and a["cursor"]==self.state["cursor"],
                "wrong_settlement_call_"+name)
        return a

    def _pay(self):
        side=self.actor
        src=self.source
        require(src["zone"]==side+2 and src["owner"]==side and src["cost"]==self.state["credits"]>0
                and src["slot"]==len(zone(self.state,side+2))-1,"invalid_payment")
        unit=self.family=="cheap_copy"
        require(unit==(self.data["definitions"][src["name"]]["stats"]["kind"]!="order"),"wrong_actor_kind")
        self.state["credits"]-=src["cost"]
        src.update(zone=side+4 if unit else 8,slot=int(unit),entered_play_on_turn=7)
        start=self.row["target_queries"][-1]["pos"] if self.scene["receiver"] else self.row["setup"]
        self.locations.append(dict(pos=start,id=31,to=src["zone"],slot=src["slot"],reason="PlayCardPlayerMove",
                                   **{"from":side+2}))
        label="ZActionPlayCardFromHand" if unit else "ZActionPlayOrderCardFromHand"
        self.parts.append(label)
        self.moves.append(movement(label,instigatorID=31,targetCardID=self.scene["receiver"],playedDirectly=1))
        if self.family=="draw_discard":
            self._draw()
        return src["cost"]

    def _draw(self):
        side=self.actor
        s=self.state
        top=s["deck"][:2]
        call=self._call("DrawCardsFromDeckBySide",[31,side,2,False,False,None,None],top)
        require(len(top)==2,"short_deck")
        for uid in top:
            card=_unit(s,uid)

            def snap():
                return dict(deck=list(s["deck"]),hand=_cards(s,side+2),location=card["zone"],slot=card["slot"],
                            visible=card["card_seen"])

            before=snap()
            require(s["deck"].pop(0)==uid and len(before["hand"])<9,"wrong_deck_order")
            card.update(zone=side+2,slot=len(before["hand"]))
            self.draws.append(dict(start=call["start"],end=call["end"],side=side,actual=uid,requested=None,
                                   cause=31,auto=False,seen=False,opposite=False,before=before,after=snap(),same=True))
            self.moves.append(draw_movement(side,uid,card["name"],31,card["slot"]))
            self.parts.append("ZActionDrawCardFromDeck")

    def _discard(self,uid,side):
        s=self.state
        item=_unit(s,uid)
        require(item["zone"]==side+2 and item["owner"]==side,"discard_not_in_hand")
        self._call("DiscardCardFromHand",[uid,31,False,False,None],True)
        item["zone"]=8
        for k,c in enumerate(zone(s,side+2)):
            c["slot"]=k
        self.discards.append(uid)
        self.parts.append("ZActionDiscardCard")
        self.moves.append(movement("ZActionDiscardCard",cardID=uid,discarderID=31,
                                   oldLocation="Hand_Left" if side==1 else "Hand_Right"))

    def _create(self,key,uid,pos,board):
        s=self.state
        require(key in self.data["programs"] and key not in self.data["opaque"] and not self.data["dormant"][key]
                and not self.data["profiles"][key]["differing_fields"]
                and not self.data["profiles"][key]["suppression_trigger_count"]
                and uid not in s["battle"],"unconfirmed_creation")
        self.dependencies.add(key)
        profile=self.data["definitions"][key]
        place=self.actor+(4 if board else 2)
        slot=len(zone(s,place))
        require(slot<(5 if board else 9),"over_capacity")
        c=piece(profile,uid,self.actor,place,0 if board else slot)
        actual=self.row["created"][len(self.generated)]
        require(digest(actual)==digest(dict(pos=pos,unit=c,template=_template(profile))),"unbound_template")
        if board:
            c.update(slot=slot,entered_play_on_turn=7)
        s["units"].append(c)
        s["battle"].append(uid)
        self.generated.append(dict(key=key,id=uid,zone=place,slot=slot,position=pos,board=board))
        return c

    def _board(self,key):
        self.board=True
        call=self._call(fx.BOARD,[self.actor,False,key,31,None,False,-1,0,False,False,None,True],7001)
        item=self._create(key,7001,call["start"],True)
        site=self.pred["spawn"]
        proof,=self.row["evidence"]
        require(self.row["requested"]==[key] and proof["fn"]==fx.BOARD and proof["spawner"]==31
                and proof["flag"] and proof["spawned"]==7001 and proof["method"]==6
                and self.row["trace"][call["start"]-1]["pc"]==site["pc"], "unknown_spawn_method")
        if self.family=="tag_discard":
            self.signals.append(dict(kind="event",source=7001,target=7001,name="OnEnterPlay",args=[6]))
            require([c["inputs"]["cardToCheck"] for c in self.row["private_calls"]]==self.state["battle"]
                    and proof["trace"] and call["end"]>call["start"], "unconfirmed_child_scan")
            hand=zone(self.state,self.actor+2)
            tag=self.pred["tag"]
            tests=[r for r in self.row["receipts"] if r["source"]==7001 and r["fn"]=="getHasGameplayTag"]
            for c,test in zip(hand,tests,strict=True):
                applies=tag in self.data["labels"][c["name"]]
                require(test["subject"]==c["id"] and test["result"] is applies and test["inputs"]==[[tag],None],
                        "unverified_cost_condition")
                if applies:
                    self._call("ChangeKreditCost",[c["id"],7001,-2,0,False,None],source=7001)
                    old=c["cost"]
                    c["cost"]=max(0,old-2)
                    self.price.append(dict(id=c["id"],old=old,new=c["cost"]))
                    item["variables"]["tempCard"]=c["id"]
                    self.parts.append("ZActionSetKreditCost")
        else:
            require(not proof["trace"] and call["start"]==call["end"],"unknown_child_callback")
        require(self.row["checks"]==[dict(fn=fx.BOARD,start=call["start"],end=call["end"],result=7001,
                is_object=False,is_integer=True,previous_intact=True,added=[dict(unit=item,same=True,returned=True)])],
                "wrong_generated_identity")
        self.generated[-1].update(method=6,integer_readback=True,**site)
        self.parts.append("ZActionSpawnCard")
        self.moves.append(movement("ZActionSpawnCard",cardID=7001,location=self.actor+4))

    def _persist(self,fn,value):
        key=self.pred["field"]
        self._call(fn,[31,key,value,None])
        self.source["fields"][key]=str(int(value))
        self._call("PersistCustomFields",[31,False])
        self.parts.append("ZActionPersistCustomFields")

    def _seen(self,uid):
        self._call("SetCardSeen",[uid,31,None],0)
        _unit(self.state,uid)["card_seen"]=True

    def _reply_effect(self,response,i):
        uid=response["event_target"]
        family=self.family
        if family in ("air_discard","tag_discard","draw_discard"):
            self._discard(uid,self.actor)
            if family=="air_discard":
                self.reads.append(("JSON_GetInt",[31,self.pred["field"],None,None],[22,True]))
                self.reads.append(("GetCardFromID",[22,None],22))
                action=self._call("DestroyCard",[22,31])
                old=_unit(self.state,22)
                require(old["attack"]<=5 and old["owner"]==3-self.actor and old["zone"]==old["owner"]+4,
                        "invalid_initial_target")
                self.locations.append(dict(pos=action["start"],id=22,to=8,slot=old["slot"],reason="Destroyed",
                                           **{"from":old["zone"]}))
                old["zone"]=8
                self.parts.extend(["ZActionLeaveBoardOrOwner","ZActionPersistCustomFields",
                                   "ZActionDestroyUnit","ZActionPersistCustomFields"])
            elif family=="tag_discard":
                self._board(self.pred["template"])
        elif family=="cheap_copy":
            source=uid or 31
            require(uid or self.scene["pack"]=="empty","unknown_zero_reply")
            self._seen(source)
            self.reads.append(("GetCardFromID",[source,None],source))
            self._board(_unit(self.state,source)["name"])
        elif family=="enemy_hand":
            enemy=3-self.actor
            originals=zone(self.state,enemy+2)
            card=next(c for c in originals if c["name"]==response["name"])
            self.reads.extend([("GetCardFromID",[uid,None],uid)]*(1+card["slot"]))
            self._discard(card["id"],enemy)
            self._seen(uid)
        elif family=="own_deck":
            self._call("LoseKreditSlot",[self.actor])
            self.state["max"]-=1
            self.parts.append("ZActionChangeKredits")
        else:
            require(family=="both_decks","unknown_reply_effect")
            self.reads.append(("JSON_GetBool",[31,self.pred["field"],None,None],[bool(i)]*2))
            if not i:
                self._persist("JSON_SetBool",True)
                self._call("AddToTriggerQueue",[31])
                self.state["queued"]=[31]

    def _round(self,i):
        if i:
            require(self.state["queued"]==[31],"unconfirmed_reentry")
            self.state["queued"]=[]
        if self.family=="both_decks":
            self.reads.append(("JSON_GetBool",[31,self.pred["field"],None,None],[bool(i)]*2))
        call=self.calls.pop(0)
        if self.family=="air_discard":
            self._persist("JSON_SetInt",22)
        response=choices.request(self.row,self.state,self.data,self.pred,i,call)
        self.replies.append(response)
        if response["declined"]:
            return
        target=response["event_target"]
        if self.pred["selector"]==fx.OFFER:
            self._create(response["name"],target,response["position"],False)
        # The legacy dispatcher resolves a zero argument to the source. This case is quarantined.
        self.signals.append(dict(kind="event",source=31,target=target or 31,name=fx.ANSWER,args=[target,31]))
        win=self.row["windows"][i]
        require(digest(win["before"])==digest(self.state),"wrong_reply_entry_state")
        if self.scene["enabled"]:
            self._reply_effect(response,i)
        require(digest(win["after"])==digest(self.state),"wrong_reply_effect")

    def verify(self):
        row=self.row
        history=[]
        cost=0
        if row["acted"]:
            cost=self._pay()
            for i in range(len(row["replies"])):
                self._round(i)
            history=[dict(name="XActionPlayCardFromHand",actor=self.actor,turn=7,parts=[])]
            history.extend(dict(name="SubAction",actor=self.actor,turn=7,parts=[p]) for p in self.parts)
        observed=[(r["fn"],r["inputs"],r["result"]) for r in row["receipts"]
                  if r["fn"] in {"GetCardFromID","JSON_GetBool","JSON_GetInt"}]
        require(not self.calls and digest(self.reads)==digest(observed)
                and self.signals==[m for m in row["trace"] if m["kind"]=="event"],"unbound_followup")
        require(history==row["history"] and self.locations==row["moved"] and self.moves==row["movements"]
                and self.draws==row["draw_checks"],"unconfirmed_history")
        hand=self.pred["selector"]==fx.HAND
        last=None
        if hand and self.replies and not self.replies[0]["declined"]:
            last=dict(selecting_card_id=31,chosen_card_id=self.replies[0]["selected"])
        require(row["last_hand_target"]==last and len(row["offers"])==(0 if hand else 2*len(self.replies))
                and len(row["created"])==len(self.generated) and len(row["variables"])==len(self.price)
                and (self.board or not (row["requested"] or row["evidence"] or row["checks"] or row["private_calls"])),
                "unbound_reply_or_creation")
        require(digest(row["after"])==digest(self.state),"unexpected_final_state")
        windows=row["windows"]
        return dict(cost=cost,slots=self.scene["slots"],replies=self.replies,drawn=[r["actual"] for r in self.draws],
                    discarded=self.discards,generated=self.generated,price=self.price,
                    target=self.scene["receiver"],dependencies=sorted(self.dependencies),
                    rng=self.state["cursor"],pending=row["awaiting"],last=last,
                    window_before=digest(windows[0]["before"]) if windows else None,
                    window_after=digest(windows[0]["after"]) if windows else None,
                    before_sha256=digest(row["before"]),final_sha256=digest(row["after"]),
                    steps=len(row["trace"]))
