"""Reconstruct setup, admission, payment and one target change without using the VM's answer."""
from ..bytecode import require
from ..damage_contexts.settlement import _hq
from ..deck_contexts.receipts import draw_movement,movement
from ..storage import digest
from ..turn_contexts.states import piece,zone
from ..veteran_contexts.verification import _template,_unit
from . import fixtures as fx,receipts as rc


def _initial(row,data,seed):
    scene=row["scene"]
    owner=scene["owner"]
    prior=scene["prior"]
    staged=bool(prior or scene["move"])
    hq=[scene["own_hq"],scene["enemy_hq"]]
    cards=[dict(_hq(uid,who),defense=hq[i],variables={},is_revealed=False,pinned_turns=0)
           for i,(uid,who) in enumerate(((1,owner),(41,3-owner)))]
    templates={}
    front=0
    for e in scene["entities"]:
        if staged and e["id"]==31:
            continue
        who=owner if e["player"]==1 else 3-owner
        place={"support":who+4,"front":7,"hand":who+2,"deck":who}[e["zone"]]
        if place==7:
            require(front in (0,who),"mixed_front")
            front=who
        p=data["definitions"][e["name"]]
        templates[e["name"]]=_template(p)
        c=piece(p,e["id"],who,place,e["slot"],5 if place>=5 else -1)
        if e["id"]==scene["receiver"]:
            c["defense"]-=scene["amount"]
            require(0<c["defense"]<=c["max_defense"],"invalid_wound")
        cards.append(c)
    require(row["templates"]==[templates[k] for k in sorted(templates)],"different_templates")
    credits=scene["slots"]-int(bool(prior))
    state=dict(spent=0,previous=[],played=[],active=3-owner if prior else owner,front=front,turn=6 if prior else 7,
               credits=credits,max=credits if prior else 12,opposing=10,opponent_max=12,hq=hq,
               cursor=0,seed=seed&0xFFFFFFFF,units=sorted(cards,key=lambda c:c["id"]),
               battle=[c["id"] for c in cards],effects=0,is_finished=False,winner=0,winner_reason="")
    for place in range(1,8):
        z=zone(state,place)
        require([c["slot"] for c in z]==list(range(len(z))) and
                len(z)<=(5 if place>=5 else 9 if place>=3 else 40),"different_initial_slots")
    state.update(deck=[c["id"] for c in zone(state,owner)],enemy_deck=[c["id"] for c in zone(state,3-owner)])
    require(0<=credits<=state["max"]<=12 and digest(state)==digest(row["initial"])
            and len(set(state["battle"]))==len(cards),"different_initial_state")
    return state


class Check:
    def __init__(self,row,data,seed):
        self.row=row
        self.data=data
        self.scene=row["scene"]
        self.owner=self.scene["owner"]
        self.uid=self.scene["receiver"]
        self.pred=data["predicates"][self.scene["name"]]
        self.state=_initial(row,data,seed)
        self.history=[]
        self.moves=[]
        self.actions=[]
        self.applied=[]
        self.locals=[]
        self.writes=[]
        self.fields=[]
        self.summary=dict(cost=0,target=self.uid,value=0,destroyed=False,contributors=[],
                          dependencies=sorted({e["name"] for e in self.scene["entities"]}),
                          prior=self.scene["prior"],move=self.scene["move"],spent=0)

    def log(self,kind,part=None):
        self.history.append(dict(name=kind,actor=self.state["active"],turn=self.state["turn"],
                                 parts=[part] if part else []))

    def sub(self,kind):
        self.log("SubAction","ZAction"+kind)

    def move(self,uid,place,slot,why,pos):
        state=self.state
        c=_unit(state,uid)
        require(slot==len(zone(state,place)) and (place==8 or slot<5),"unsafe_move")
        self.moves.append(dict(id=uid,pos=pos,to=place,slot=slot,reason=why,**{"from":c["zone"]}))
        c.update(zone=place,slot=slot)

    def play(self,uid,receiver,at):
        state=self.state
        c=_unit(state,uid)
        side=state["active"]
        credit="credits" if side==self.owner else "opposing"
        require(c["owner"]==side and c["zone"]==side+2 and c["slot"]==len(zone(state,side+2))-1
                and 0<c["cost"]<=state[credit],"invalid_payment")
        state[credit]-=c["cost"]
        state["played"].append(uid)
        c["entered_play_on_turn"]=state["turn"]
        order=rc.stats(state,self.data,uid)["kind"]=="order"
        play="PlayOrderCardFromHand" if order else "PlayCardFromHand"
        place=8 if order else side+4
        self.move(uid,place,len(zone(state,place)),"PlayCardPlayerMove",at)
        self.log("XActionPlayCardFromHand")
        self.sub(play)
        self.actions.append(movement("ZAction"+play,instigatorID=uid,targetCardID=receiver,playedDirectly=1))

    def prepare(self,override):
        row,state,s,owner=self.row,self.state,self.scene,self.owner
        prior,move=s["prior"],s["move"]
        staged=bool(prior or move)
        require(row["prior_position"]==0 and row["prior_acted"] is staged and row["prior_legal"] is bool(prior)
                and not (prior and move),"unconfirmed_prelude")
        if prior:
            self.play(prior,0,0)
            require(digest(row["prepared"])==digest(state) and state["deck"]==[61],"unconfirmed_prior_play")
            self.log("XActionEndOfTurn")
            state.update(played=[],previous=[prior],active=owner,turn=7,credits=s["slots"],max=s["slots"],deck=[])
            self.log("XActionStartOfTurn")
            draw=_unit(state,61)
            require(draw["owner"]==owner and draw["zone"]==owner and draw["slot"]==0,"missing_turn_draw")
            draw["zone"]=owner+2
            self.sub("DrawCardFromDeck")
            self.actions.append(draw_movement(owner,61,draw["name"],0,0))
            require(row["draw_checks"]==[dict(start=0,end=0,side=owner,requested=None,actual=61,cause=0,
                    auto=True,seen=False,opposite=False,same=True,
                    before=dict(deck=[61],hand=[],location=owner,slot=0,visible=False),
                    after=dict(deck=[],hand=[61],location=owner+2,slot=0,visible=False))],"unverified_turn_draw")
        elif move:
            c=_unit(state,move)
            require(c["owner"]==owner and c["zone"]==owner+4 and c["slot"]==1 and not state["front"]
                    and 0<c["operation"]<=state["credits"],"impossible_advance")
            self.log("XActionMoveCardToLine")
            self.move(move,7,0,"AdvancePlayerMove",0)
            self.sub("MoveCardToNewLocation")
            c["has_moved_this_turn"]=True
            state.update(front=owner,spent=c["operation"],credits=state["credits"]-c["operation"])
            require(digest(row["prepared"])==digest(state),"unconfirmed_advance")
        if staged:
            require(digest(row["preparation"])==digest(state),"unknown_setup_mutation")
            p=self.data["definitions"][s["name"]]
            c=piece(p,31,owner,owner+2,len(zone(state,owner+2)))
            require(row["created"]==[dict(pos=0,unit=c,template=_template(p))],"unknown_source_creation")
            state["units"].append(c)
            state["units"].sort(key=lambda u:u["id"])
            state["battle"].append(31)
        else:
            require(not row["created"] and row["prepared"] is row["preparation"] is None, "unplanned_setup")
        require((prior or not row["draw_checks"]) and row["actions"]==len(self.history),"unplanned_history")
        source=_unit(state,31)
        source["variables"].update(override or {})
        require(source["name"]==s["name"] and source["cost"]==state["credits"]+int(s["pack"]=="short")
                and digest(row["before"])==digest(state),"admission_side_effect")
        self.summary["spent"]=state["spent"]

    def set_field(self,name,value):
        _unit(self.state,31)["variables"][name]=value
        self.fields.append((name,value))

    def kill(self,at):
        target=_unit(self.state,self.uid)
        require(self.uid not in (1,41) and target["zone"] in (5,6,7),"unknown_destroy_region")
        self.move(self.uid,8,len(zone(self.state,8)),"Destroyed",at)
        for kind in ("LeaveBoardOrOwner","PersistCustomFields","DestroyUnit","PersistCustomFields"):
            self.sub(kind)
        self.summary.update(destroyed=True)

    def hit(self,value,actions):
        uid=self.uid
        target=_unit(self.state,uid)
        require(type(value) is int and value>=0 and len(actions)==1,"unknown_damage")
        self.locals.append((fx.LOCAL,dict(targetCard=31 if self.pred["target_is_source"] else uid),dict(damage=value)))
        self.writes.append((fx.HIT,[uid,value,31,False,False,False,None]))
        self.summary.update(value=value)
        if not value:
            return
        old=target["defense"]
        target["defense"]-=value
        if uid in (1,41):
            require(target["defense"]>0,"unverified_winner")
            self.state["hq"][int(uid==41)]=target["defense"]
        self.sub("DamageCard")
        at=actions[0]["start"]
        dead=target["defense"]<=0
        self.applied.append(dict(source=31,target=uid,amount=value,value=value,before=old,after=old-value,
                                 combat=False,counter=False,redirected=False,destroyed=dead,pos=at))
        if dead:
            self.kill(at)

    def effect(self,actions):
        s,state,p,uid,owner=self.scene,self.state,self.pred,self.uid,self.owner
        friendly=rc.board(state,owner)
        enemy=rc.board(state,3-owner)
        family=p["family"]
        def info(i):
            return rc.stats(state,self.data,i)
        if family=="unit_margin":
            for k in ("myUnitCount","enemyUnitCount"):
                self.set_field(k,0)
            for k,units in (("myUnitCount",friendly),("enemyUnitCount",enemy)):
                for n in range(len(units)):
                    self.set_field(k,n+1)
            self.summary.update(contributors=friendly,opponents=enemy)
            self.hit(len(friendly)-len(enemy),actions)
        elif family=="operation":
            self.summary["contributors"]=[s["move"]] if s["move"] else []
            self.hit(state["spent"],actions)
        elif family=="front_cost":
            tanks=[i for i in friendly if info(i)["faction"]==p["faction"] and info(i)["kind"]=="tank" and
                   _unit(state,i)["zone"]==p["zone"]]
            self.summary["contributors"]=tanks
            self.hit(sum(_unit(state,i)["cost"] for i in tanks),actions)
        elif family=="prior_infantry":
            eligible=[i for i in state["previous"] if info(i)["kind"]=="infantry" and info(i)["faction"]==p["faction"]]
            self.locals.append((fx.PRIOR,{},dict(didSo=bool(eligible))))
            self.summary["contributors"]=eligible
            if eligible:
                self.hit(p["base"],actions)
        elif family in ("covert","hq_margin"):
            self.set_field("tempCard",uid)
            if family=="covert":
                contributors=[i for i in friendly if "Covert" in _unit(state,i)["words"]]
                value=len(contributors)*p["factor"]
                for n in range(len(contributors)+1):
                    self.set_field("count",n)
            else:
                contributors=[1,41]
                value=max(state["hq"][0]-state["hq"][1],0)
                self.set_field("buffAmount",value)
            self.summary.update(contributors=contributors,value=value)
            if value or family=="hq_margin":
                self.writes.extend((fn,[uid,31,value,1,False,None]) for fn in fx.CHANGE)
            if value:
                for k in ("attack","defense","max_defense"):
                    _unit(state,uid)[k]+=value
                self.sub("GainAttack")
                self.sub("GainDefense")
        elif family in ("mobilize","undamaged"):
            self.writes.append((fx.DESTROY,[uid,31]))
            self.kill(actions[0]["start"])
            if family=="mobilize":
                self.summary["contributors"]=[i for i in friendly if "Mobilize" in _unit(state,i)["words"]]
                require(self.summary["contributors"], "missing_friendly_witness")
            else:
                require(not rc.board(state,3-owner), "additional_move_unknown")
                self.locals.append(("MoveCards",dict(EnemyUnits=[]),{}))
        else:
            raise ValueError("unconfirmed_effect")

    def verify(self,w,override):
        row,state=self.row,self.state
        self.prepare(override)
        calls=[c for c in row["receipts"] if c["fn"] in rc.WRITES]
        if w:
            self.play(31,self.uid,w["start"])
            self.summary["cost"]=_unit(state,31)["cost"]
            require(state["credits"]==0 and digest(state)==digest(w["before"]),"unconfirmed_payment")
            if self.scene["enabled"]:
                self.effect(calls)
            require(digest(w["after"])==digest(state),"different_target_settlement")
        require(digest([(c["fn"],c["inputs"]) for c in calls])==digest(self.writes) and
                all(c["subject"]==31 and c["result"] is None and c["start"]>w["start"] for c in calls)
                and (not calls or row["trace"][calls[0]["start"]-1]["pc"]==self.pred["pc"]),
                "different_effect_arguments")
        local=[(c["fn"],c["inputs"],c["outputs"]) for c in row["private_calls"]]
        require(digest(local)==digest(self.locals),"different_local_result")
        assignments=[(a["slot"],a["value"]) for a in row["variables"] if w and a["pos"]>w["start"]]
        require(digest(assignments)==digest(self.fields),"different_member_writes")
        require(digest(self.history)==digest(row["history"]) and digest(self.actions)==digest(row["movements"])
                and digest(self.moves)==digest(row["moved"]) and digest(row["applied"])==digest(self.applied),
                "different_action_history")
        require(digest(state)==digest(row["after"]),"different_final_state")
        return dict(self.summary,final_sha256=digest(state),effect=self.pred["effect"],local_results=self.locals,
                    writes=self.writes,applied=self.applied,history_steps=len(self.history))
