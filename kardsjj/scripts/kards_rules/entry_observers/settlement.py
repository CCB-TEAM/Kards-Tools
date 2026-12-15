"""Recompute a paid play, the exact recipient order and every subsequent visible state change."""
from copy import deepcopy

from ..bytecode import require
from ..damage_contexts.settlement import _hq
from ..deck_contexts.receipts import draw_movement,movement
from ..storage import digest
from ..turn_contexts.states import piece,zone
from ..veteran_contexts.verification import _template,_unit
from . import fixtures as fx,receipts


def _initial(row,data,seed):
    s=row["scene"]
    owner=s["owner"]
    cards=[dict(_hq(uid,who),variables={},is_suppressed=False,is_revealed=False,pinned_turns=0)
           for uid,who in ((1,owner),(41,3-owner))]
    templates={}
    front=0
    for e in s["entities"]:
        who=owner if e["player"]==1 else 3-owner
        loc={"deck":who,"hand":who+2,"support":who+4,"front":7,"discard":8}[e["zone"]]
        if loc==7:
            require(front in (0,who),"mixed_front")
            front=who
        d=data["definitions"][e["name"]]
        templates[e["name"]]=_template(d)
        obj=piece(d,e["id"],who,loc,e["slot"],5 if loc in (5,6,7) else -1)
        cards.append(dict(obj,is_suppressed=False,abilities=deepcopy(d["innate_abilities"])))
    state=dict(played=[],active=owner,front=front,turn=7,credits=s["slots"],opposing=10,max=s["cap"],opponent_max=12,
               hq=[20,20],cursor=0,seed=seed&0xFFFFFFFF,units=sorted(cards,key=lambda c:c["id"]),
               battle=[c["id"] for c in cards],effects=0,is_finished=False,winner=0,winner_reason="")
    for loc in range(1,9):
        z=zone(state,loc)
        require([c["slot"] for c in z]==list(range(len(z))) and len(z)<=(5 if loc>=5 else 9),
                "unknown_initial_slots")
    state.update(deck=[c["id"] for c in zone(state,owner)],enemy_deck=[])
    require(len(set(state["battle"]))==len(cards) and digest(state)==digest(row["initial"])
            and row["templates"]==[templates[k] for k in sorted(templates)],"different_initial_fixture")
    return state


class Check:
    def __init__(self,row,data,seed):
        self.row=row
        self.data=data
        self.state=_initial(row,data,seed)
        self.s=row["scene"]
        self.side=self.s["owner"]
        self.source=_unit(self.state,31)
        self.actor=_unit(self.state,self.s["dealer"])
        self.pred=data["predicates"][self.s["name"]]
        self.history=[]
        self.actions=[]
        self.effects=[]
        self.variables=[]
        self.draws=[]
        self.dispatch=[]
        self.upgrades=[]
        self.moves=[]
        self.subjects=receipts.board(self.s)
        self.summary=dict(cost=0,actor=self.actor["id"],price=self.actor["cost"],discount=self.s["discount"],
                          dependencies=sorted({e["name"] for e in self.s["entities"]}),upgraded=[],
                          suppressed=[],drawn=[],attack=0,defense=0,tag=self.s["tag"],giver=self.s["adjacent"])

    def log(self,name=None,**fields):
        label="ZAction"+name if name else None
        self.history.append(dict(name="SubAction" if name else "XActionPlayCardFromHand",actor=self.side,turn=7,
                                 parts=[label] if label else []))
        if fields:
            self.actions.append(movement(label,**fields))

    def prepare(self):
        row,s,actor=self.row,self.s,self.actor
        uid=actor["id"]
        if s["discount"]:
            actor["cost"]-=s["discount"]
            self.log("SetKreditCost",cardID=uid,kreditCost=actor["cost"])
        if s["adjacent"]:
            hq=1 if self.source["owner"]==self.side else 41
            _unit(self.state,hq)["abilities"][s["tag"]]=[s["adjacent"]]
            self.log("CustomAbilityAdd",cardID=hq,giverID=s["adjacent"],ability=s["tag"],skipText=0,skipAddToBattlelog=0)
        require(row["attached"] is (True if s["adjacent"] else None) and len(self.history)==row["actions"]
                and digest(self.state)==digest(row["before"]) and self.source["name"]==s["name"] and
                actor["zone"]==self.side+2 and actor["slot"]==0 and actor["name"]==s["witness"]
                and actor["owner"]==self.side and actor["cost"]==s["slots"]+int(not row["acted"])>0,
                "unconfirmed_setup_or_cost")
        if not row["acted"]:
            return
        slot=len(zone(self.state,self.side+4))
        require(slot<5,"full_support_line")
        self.summary["cost"]=actor["cost"]
        self.state.update(credits=0,played=[uid])
        self.moves.append(dict(pos=0,id=uid,to=self.side+4,slot=slot,reason="PlayCardPlayerMove",
                               **{"from":self.side+2}))
        self.log()
        self.log("PlayCardFromHand",instigatorID=uid,targetCardID=0,playedDirectly=1)
        actor.update(zone=self.side+4,entered_play_on_turn=7,slot=slot,cost=self.summary["price"])

    def assign(self,uid,key,value):
        _unit(self.state,uid)["variables"][key]=value
        self.variables.append([uid,key,value])

    def effect(self,uid,fn,args,out=None):
        self.effects.append([uid,fn,args,out])

    def promote(self,uid):
        old=_unit(self.state,uid)
        ref=self.data["veterans"][old["name"]]
        key=ref["variant"]
        template=self.data["definitions"][key]
        stats=template["stats"]
        before=deepcopy(old)
        self.effect(uid,fx.MAKE,[uid,None])
        action=self.row["dispatch"][len(self.dispatch)]
        pos=action["start"]
        require(self.row["trace"][pos-1]["fn"]==fx.MAKE and self.row["trace"][pos-1]["source"]==uid,
                "misplaced_promotion")
        if old["flag"]:
            require(self.pred["family"]=="low_cap" and self.summary["upgraded"]==[uid],"duplicate_upgrade")
        else:
            require(not old["is_suppressed"] and old["name"]==ref["id"] and old["cost"]==stats["cost"]
                    and not old["fields"] and not old["abilities"] and not template["innate_abilities"]
                    and stats["operation_cost"]==old["operation"] and stats["kind"]==
                    self.data["definitions"][old["name"]]["stats"]["kind"], "uncertain_upgrade_shape")
            if old["attack"]!=stats["attack"]:
                self.log("GainAttack")
            self.log("GainDefense")
            self.log("MakeVeteran",cardID=uid)
            old.update(attack=stats["attack"],defense=stats["defense"],max_defense=stats["defense"],
                       words=sorted(set(template["keywords"])|{"Veteran"}),flag=True,fields=dict(veteran="1"),
                       effect_type=template["effect_type"],heavy_armor=template["heavy_armor"])
            self.summary["upgraded"].append(uid)
            self.upgrades.append(dict(kind="upgrade",source=uid,variant=key,template=_template(template),unit=deepcopy(old)))
            require(self.row["trace"][pos]==self.upgrades[-1],"unknown_upgrade_template")
        self.dispatch.append(dict(source=uid,start=pos,end=pos+int(not before["flag"]),signature=True,
                                  original_null=True,candidate=key,before=before,after=deepcopy(old)))

    def companion(self,uid):
        obj=_unit(self.state,uid)
        wanted=self.pred["witness"] if uid==31 else self.source["name"]
        mates=[k for k in self.subjects if _unit(self.state,k)["owner"]==obj["owner"]
               and _unit(self.state,k)["name"]==wanted]
        self.assign(uid,"found",False)
        if mates:
            require(mates==[22 if uid==31 else 31],"ambiguous_partner")
            self.assign(uid,"found",True)
            self.promote(uid)

    def suppress(self):
        ids=[i for i in self.subjects if _unit(self.state,i)["owner"]==self.side
             and _unit(self.state,i)["name"]==self.source["name"]]
        for n in range(len(ids)+1):
            self.assign(31,"count",n)
        if len(ids)<=self.pred["cap"]:
            return
        self.summary["suppressed"]=ids
        self.source["variables"]["unitsToSuppress"]=ids
        self.effect(31,fx.SUPPRESS,[ids,31,None])
        for uid in ids:
            obj=_unit(self.state,uid)
            require(not obj["is_suppressed"] and not obj["words"] and not obj["fields"] and
                    obj["abilities"]=={"cantMove":[0],"cantAttack":[0]},"unconfirmed_suppressible_unit")
            obj.update(abilities={},effect_type=0,is_suppressed=True,words=["Suppressed"])
            self.log("SuppressUnit",cardID=uid)

    def defense_draw(self):
        if "Mobilize" not in self.actor["words"] or self.source["owner"]!=self.side:
            return
        gain=self.pred["gain"]
        self.log("GainDefense")
        self.effect(31,fx.CHANGE,[1,31,gain,1,False,None])
        self.summary["defense"]=gain
        for k in ("defense","max_defense"):
            _unit(self.state,1)[k]+=gain
        self.state["hq"][0]+=gain
        queue=self.state["deck"][:]
        uid=queue[0]
        draw=_unit(self.state,uid)
        require(draw["zone"]==self.side and not draw["slot"] and not draw["card_seen"]
                and not zone(self.state,self.side+2),"unknown_top_card")
        draw.update(zone=self.side+2,slot=0)
        self.state["deck"]=queue[1:]
        self.effect(31,fx.DRAW,[31,self.side,1,False,False,None,None],[uid])
        self.summary["drawn"]=[uid]
        self.log("DrawCardFromDeck")
        self.actions.append(draw_movement(self.side,uid,draw["name"],31,0))
        at,=[r["start"] for r in self.row["receipts"] if r["fn"]==fx.DRAW]
        self.draws.append(dict(start=at,end=at,side=self.side,requested=None,actual=uid,cause=31,auto=False,
                               seen=False,opposite=False,same=True,
                               before=dict(deck=queue,hand=[],location=self.side,slot=0,visible=False),
                               after=dict(deck=queue[1:],hand=[uid],location=self.side+2,slot=0,visible=False)))

    def bonus(self):
        uid=self.actor["id"]
        self.assign(31,"tempCard",uid)
        hq=_unit(self.state,1)
        if (31 not in hq["abilities"].get(self.pred["tag"],[]) or
                self.data["definitions"][self.actor["name"]]["stats"]["kind"]!="tank"):
            return
        gain=self.pred["gain"]
        self.summary.update(attack=gain,defense=gain)
        for fn in (fx.ATTACK,fx.CHANGE):
            self.effect(31,fn,[uid,31,gain,1,False,None])
        for prop in ("attack","defense","max_defense"):
            self.actor[prop]+=gain
        self.log("GainAttack")
        self.log("GainDefense")

    def verify(self,plan):
        self.prepare()
        family=self.pred["family"]
        for step in plan:
            w=step["window"]
            if w:
                require(digest(w["before"])==digest(self.state),"unknown_prewindow_change")
            if step["enabled"]:
                if family=="companion":
                    self.companion(step["source"])
                elif family=="low_cap":
                    if self.state["max"]<self.pred["limit"]:
                        self.promote(31)
                elif family=="same_name":
                    self.suppress()
                elif family=="mobilized":
                    self.defense_draw()
                elif family=="headquarters_tag":
                    self.bonus()
                else:
                    raise ValueError("unclassified_callback")
            if w:
                require(digest(w["after"])==digest(self.state),"unconfirmed_event_effect")
        row=self.row
        actions=[c for c in row["receipts"] if c["fn"] in fx.EFFECTS]
        require(digest([[c["source"],c["fn"],c["inputs"],c["result"]] for c in actions])==digest(self.effects)
                and all(c["subject"]==c["source"] for c in actions)
                and all(row["trace"][c["start"]-1]["pc"]==self.pred["pc"] for c in actions
                        if c["source"]==31 and c["fn"]==self.pred["effect"]), "wrong_write_parameter")
        require(digest(self.variables)==digest([[a["source"],a["slot"],a["value"]] for a in row["variables"]])
                and digest(self.dispatch)==digest(row["dispatch"]) and
                digest(self.upgrades)==digest([m for m in row["trace"] if m["kind"]=="upgrade"]),"wrong_promotion")
        require(digest(self.history)==digest(row["history"]) and digest(self.actions)==digest(row["movements"])
                and digest(self.moves)==digest(row["moved"]) and digest(self.draws)==digest(row["draw_checks"]),
                "incorrect_movement_or_action")
        require(digest(self.state)==digest(row["after"]), "different_final_state")
        return dict(self.summary,credits_before=row["before"]["credits"],credits_after=self.state["credits"],
                    effect_writes=self.effects,final_sha256=digest(self.state),
                    templates=[r["variant"] for r in self.upgrades],actions=len(self.history))
