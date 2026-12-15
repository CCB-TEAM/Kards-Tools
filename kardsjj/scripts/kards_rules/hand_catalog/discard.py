"""A paid hand discard followed by a full-pool filter, padded random draw and hand creation."""
from .. import pool_trials
from ..bytecode import require
from ..choice_sources.evaluator import LIBRARY
from ..pool_spawns.predict import Generation, EVENT, HAND
from ..storage import digest
from ..selection_contexts import receipts
from ..turn_contexts.fixtures import block
from ..hand_targets import fixtures as selection

ANSWER=selection.ANSWER
REQUEST=selection.HAND
DISCARD="DiscardCardFromHand"


def classify(program,helpers):
    start=block(program,EVENT)
    reply=block(program,ANSWER)
    step,=[s for s in start if s.get("fn")]
    d=program["definition"]
    require(step["fn"]==REQUEST and step["args"][0]=={"var":"cardID","scope":"instance"}
            and step["recv"]==LIBRARY and len(step["args"])==2 and step["args"][1]["scope"]=="local"
            and step["outs"]==[dict(param=1,slot=step["args"][1]["var"])] and helpers["selection_output"]
            and d["waitForHandTarget"] and not d["selectTargetOnPlayedFromHand"] and not d["chooseOneOptionCount"]
            and "IsValidHandTarget" not in program.get("locals",{})
            and "CanPlayFromHand" not in program.get("locals",{}),"unknown_discard_request")
    require({DISCARD,HAND,"GetRandomCard","GetAllActiveStaticCards"}<={s.get("fn") for s in reply}
            and helpers["spawn"]["hand_routine"]==283 and helpers["spawn"]["hand_arity"]==10,
            "unbound_discard_chain")
    return dict(family="discard",selector=REQUEST,pc=step["i"],entry=program["entrypoints"][ANSWER],
                play=program["entrypoints"][EVENT],loop=None)


class Response(Generation):
    """The bounded effect interpreter can also start at a supplied reply PC."""
    def __init__(self,pg,db,scopes,scene):
        entry=pg["entrypoints"][ANSWER]
        super().__init__(dict(pg,entrypoints={EVENT:entry}),db,scopes,scene,alpines={})
        self.selected=scene["markers"][scene["picks"][0]]["id"]
        self.discarded=None
        self.self_card=(scene["id"],31,self.owner,8)

    def expr(self,x):
        if x==dict(var="K2Node_Event_handTargetCardID",scope="local"):
            return self.selected
        if x.get("math")=="Greater_IntInt":
            a,b=map(self.expr,x["args"])
            require(type(a) is type(b) is int,"non_numeric_hand_target")
            return a>b
        return super().expr(x)

    def _call(self,fn,receiver,args,pc):
        if fn==DISCARD:
            require(receiver==LIBRARY and not self.draws and self.discarded is None and
                    [self.expr(a) for a in args]==[self.selected,31,False,False],"unverified_discard")
            self.discarded=self.selected
            return True
        return super()._call(fn,receiver,args,pc)


def predict(pg,db,scopes,scene):
    response=Response(pg,db,scopes,scene)
    outcome=response.inspect()
    require(response.discarded==response.selected and len(outcome["actions"])==len(outcome["draws"])==1
            and outcome["actions"][0]["fn"]==HAND and not outcome["actions"][0]["declared"]
            and outcome["draws"][0]["skip"] is True and len(outcome["reads"])==1,"unverified_discard_output")
    return dict(outcome,discarded=response.discarded)


def _entry(trial,row,db):
    state=receipts.initial(row["scene"],row,db)
    price,moves=receipts.play(trial,row,db,state)
    require(not any(row[k] for k in ("assignments","offers","choices","shuffles","pools","developed","replies",
                                    "seen","last_pick")) and row["moves"]==moves,"unexpected_development")
    trace=row["hand_trace"]
    if not row["played"]:
        require(not (trace["replies_from_hand"] or row["events"] or row["triggers"] or trace["last_hand_target"]
                     or row["windows"] or row["creations"] or trace["draws"] or trace["identities"] or trace["ranges"]
                     or row["evidence"]["reads"] or row["evidence"]["flags"] or trace["count"])
                and row["reason"]=="kredit 不足" and digest(state)==digest(row["after"]),"unverified_discard_shortfall")
        return state,price["paid"],None
    state["pending"]=True
    reply,=trace["replies_from_hand"]
    index,=trial["picks"]
    selected=trial["markers"][index]["id"]
    cards=[v["card"] for v in state["cards"] if v["location"]==trial["owner"]+2]
    window,=row["windows"]
    require(cards[index]["id"]==selected and len(cards)==2 and len({c["name"] for c in cards})==1
            and digest(reply)==digest(dict(source=31,index=index,id=selected,same=True,before=state,cards=cards))
            and trace["last_hand_target"]==dict(selecting_card_id=31,chosen_card_id=selected)
            and row["triggers"]==[dict(name=ANSWER,source=31,target=selected,selected=selected,instigator=31)]
            and digest(window["before"])==digest(state),"wrong_hand_subject")
    return state,price["paid"],selected


def evaluate(trial,active,control,data,index,patches):
    key=trial["id"]
    db=data["projections"][index]
    state,cost,selected=_entry(trial,active,db)
    ordinary,paid,subject=_entry(trial,control,db)
    trace=control["hand_trace"]
    require(cost==paid and subject==selected and digest(state)==digest(ordinary)
            and digest(dict(ordinary,pending=False))==digest(control["after"])
            and not (control["events"] or control["creations"] or trace["draws"] or trace["ranges"]
                     or trace["identities"] or trace["count"] or control["evidence"]["flags"]
                     or control["evidence"]["reads"]), "unwithheld_hand_response")
    needed={key,*[m["name"] for m in trial["markers"]]}
    choices=[]
    records=[]
    effects={}
    if selected is not None:
        trace=active["hand_trace"]
        outcome=data["predictions"][digest(trial)][index]
        action,=outcome["actions"]
        draw,=outcome["draws"]
        raw=active["evidence"]
        read,=raw["reads"]
        expected,=outcome["reads"]
        require(outcome["trace"]==trace["digest"] and trace["count"]==outcome["pcs"]
                and outcome["discarded"]==selected and outcome["draws"]==trace["draws"]
                and outcome["ranges"]==trace["ranges"] and expected["pc"]==read["index"]
                and read["special"] is expected["special"] and read["reserve"] is expected["reserve"]
                and digest(read["ids"])==expected["sha256"] and raw["raw_choice"] is None
                and len(raw["flags"])==1 and pool_trials._binding(key,db["definitions"][key]["reserved"],
                    data["programs"][key]["steps"],raw["flags"],read),"unverified_catalog_draw")
        owner=trial["owner"]
        name=action["key"]
        needed.add(name)
        child,=active["creations"]
        receipts._bound(child,db,name,owner,7001,owner+2,1)
        require(action["location"]==owner+2 and
                trace["identities"]==[dict(fn=HAND,pc=action["pc"],source=31,slot=action["slot"],
                                             handled=True,same=True,result=7001,stored=7001)] and active["events"]==[
                    dict(method=DISCARD,source=31,args=[selected,31,False,False,None],output=True),
                    dict(method=HAND,source=31,args=[owner,name,31,False,False,False,"",None,0,None],
                         output=dict(card=7001))],"unverified_hand_replacement")
        original=receipts.by_id(state)[selected]
        receipts.assign(original,8,original["card"]["slot"])
        remaining,=[v for v in state["cards"] if v["location"]==owner+2]
        receipts.assign(remaining,owner+2,0)
        state["cards"].append(receipts.row(child,owner+2))
        state.update(cursor=draw["consumed"],seed=draw["after"])
        require(digest(state)==digest(active["windows"][0]["after"])
                and digest(dict(state,pending=False))==digest(active["after"]),"unverified_discard_changes")
        choices=[dict(count=len(draw["input"]),pool_sha256=digest(draw["input"]),
                      ordered_sha256=digest(draw["actual"]),offered=draw["input"],cursor=0,
                      end_cursor=draw["consumed"],end_seed=draw["after"],steps=trace["count"],
                      pc_sha256=trace["digest"],scopes=[expected],tag_calls={},unknown=[],stress=None)]
        records=[dict(index=draw["index"],name=name,created_id=7001,original_id=0,location=owner+2,slot=1,
                      final_location=owner+2,final_cost=child["cost"],final_operation=child["operation"],
                      base_cost=child["cost"],base_operation=child["operation"],callback=True)]
        effects=dict(discarded=selected,retained=remaining["card"]["id"],ranges=trace["ranges"],
                     output=trace["identities"][0])
    dependencies={k:data["issues"][k] for k in sorted(needed) if data["issues"][k]}
    return dict(cost=cost,after_sha256=digest(active["after"]),withheld_sha256=digest(control["after"]),
                windows=[dict(start=w["start"],end=w["end"],before=digest(w["before"]),after=digest(w["after"]))
                         for w in active["windows"]],choices=choices,selected=records,effects=effects,
                issues=sorted({i for v in dependencies.values() for i in v}),dependencies=dependencies,
                warnings=[],missing=active["missing"],patches=patches,steps=active["steps"])
