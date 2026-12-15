"""Select by event blocks, lifecycle and pin signatures, never by a card identifier."""
from .. import alignment,analysis,static_evidence,veteran_trials
from ..bytecode import require
from ..damage_contexts import fixtures as common
from ..storage import digest
from ..targeted_contexts.fixtures import _roles
from ..turn_contexts.fixtures import block
from . import declarations
from .declarations import SPAWN,CIPHER


PLAY="OnPlayedFromHand"
DESTROY="OnDestroyed"
LEAVE="OnAfterLeaveBoard"
HEAL="OnFullyRepaired"
CONVERT="OnOtherCardConverted"
END="OnEndOfTurn"
START="OnStartOfTurn"
EVENTS=(PLAY,DESTROY,LEAVE,HEAL,CONVERT,END,START)
DELAY={START,END}
TARGETS={"stored_id","stored_name","countdown"}
PAID=TARGETS|{"cipher","covert"}
ERRORS=common.ERRORS


def entries(row):
    if SPAWN not in (row.get("dependencies") or ()):
        return set()
    return set(EVENTS).intersection(row.get("entries") or {})


def matches(row):
    return bool(entries(row))


def candidates(rows,include_prior=False):
    return sorted(n for n,r in rows.items() if r.get("compiled") and r.get("official_id") and matches(r)
                  and (include_prior or (r.get("grade","red")=="red" and not r.get("executable"))))


def classify(pg):
    bodies={e:block(pg,e) for e in pg["entrypoints"] if e in EVENTS}
    selected=[e for e,b in bodies.items() if any(s.get("fn")==SPAWN for s in b)]
    require(len(selected)==1,"ambiguous_or_missing_spawn_event")
    event=selected[0]
    body=bodies[event]
    calls={s["fn"] for s in body if s.get("fn")}
    hand={s["fn"] for s in bodies.get(PLAY,[]) if s.get("fn")}
    gate=pg.get("locals",{}).get("CanPlayFromHand",[])
    checks={s["fn"] for s in gate if s.get("fn")}
    sites=sorted((s for s in body if s.get("fn")==SPAWN),key=lambda s:s["i"])
    flags=[s["args"][11]["bool"] for s in sites]
    names={s["args"][2].get("name") for s in sites}
    require(len(names)==1,"unknown_spawn_name")
    literal,=names
    facts={}
    if "GetAllActiveStaticCards" in calls or "Random Card" in calls:
        raise ValueError("whole_catalog_or_random_choice_required")
    if event==START and "RemoveCardFromBoard" in hand and "JSON_GetInt" in calls and flags==[False]:
        limit,=[s["src"]["args"][1]["int"] for s in gate if s.get("src",{}).get("math")=="LessEqual_IntInt"]
        require(checks=={"GetTargetedCard","IsUnit","getTotalAttack"} and limit==3,"unknown_attack_gate")
        family="stored_id"
        facts["limit"]=limit
    elif event==END and "RemoveCardFromBoard" in hand and "JSON_GetString" in calls and flags==[False,True]*2:
        require(checks=={"GetTargetedCard","EnumCompareFaction","IsGroundUnit"}
                and [s["args"][1] for s in gate if s.get("fn")=="EnumCompareFaction"]==[dict(int=1)],
                "unknown_faction_gate")
        family="stored_name"
    elif event==PLAY and "SetCountdown" in calls and flags==[True]:
        turns,=[s["args"][1]["int"] for s in body if s.get("fn")=="SetCountdown"]
        require(checks=={"GetTargetedCard","IsUnit"} and 0<turns<=9,"unknown_countdown")
        family="countdown"
        facts["turns"]=turns
    elif event==PLAY and CIPHER in calls and literal and flags==[True]:
        require([s["src"]["args"][1] for s in body if s.get("src",{}).get("math")=="EqualEqual_NameName"]
                ==[dict(name=literal)],"unknown_cipher_count")
        family="cipher"
    elif event==PLAY and "DiscardCardFromDeck" in calls and "IsLocatedInDeck" in calls and flags==[False,True]:
        family="covert"
    elif event==DESTROY and literal and flags==[True] and calls=={SPAWN,"IsSideActive","GetOppositeSide"}:
        family="opponent_turn"
    elif event==DESTROY and literal and flags==[True,True] and calls in (
            {SPAWN,"GetCardsInSupportLineBySide"},{SPAWN,"GetCardsInSupportLineBySide","GiveGuard","GiveShock"}):
        family="twins"
        facts["grants"]=[]
        if "GiveShock" in calls:
            for site,fn in zip(sites,("GiveGuard","GiveShock"),strict=True):
                give,=[s for s in body if s.get("fn")==fn]
                require(give["args"][:2]==[site["args"][10],dict(var="cardID",scope="instance")],
                        "unbound_keyword_recipient")
                facts["grants"].append(fn)
    elif event==LEAVE and literal and flags==[True] and calls=={
            SPAWN,"EnumCompareCardLocation","GetCardsInSupportLineBySide"}:
        require({s["args"][1]["int"] for s in body if s.get("fn")=="EnumCompareCardLocation"}=={3,4},
                "wrong_leave_zones")
        family="recalled"
    elif event==HEAL and literal and flags==[True] and calls=={SPAWN}:
        family="repaired"
    elif event==CONVERT and literal and flags==[True] and calls=={
            SPAWN,"GetCardFromID","EnumCompareSide","IsLocatedOnBoard"}:
        family="converted"
    else:
        raise ValueError("unsupported_spawn_sequence")
    return dict(family=family,event=event,entry=pg["entrypoints"][event],literal=literal,flags=flags,
                pcs=[s["i"] for s in sites],paid=family in PAID,target=family in TARGETS,**facts)


def _restore(n,rows,db,data,helpers,manifest,home,hints,reference):
    """Admit only the two specific kinds of differences used in the short-lived setup."""
    row=dict(rows[n],steam_build=db["build"])
    p=static_evidence.compare_record(row,analysis.read_record(row,manifest),reference)
    require(row["compiled"] and row["official_status"]=="matched" and n in db["definitions"]
            and p["sha256"]==row["sha256"] and p["reference_pinned"] and p["base_match"]
            and all(digest(p[k])==digest(v) for k,v in row["static"].items())
            and all(db["definitions"][n][k]==v for k,v in p["stats"].items())
            and not any(p[k] for k in ("custom_name_indices","suppression_trigger_count","suppression_trigger_indices",
                                        "choice_targets","wait_for_hand_target","innate_abilities")),
            "unconfirmed_local_exception")
    pg=analysis.recompile(row,manifest,hints,row["program_sha256"],proofs=data["proofs"],helpers=helpers)
    events=set(pg["entrypoints"])-{PLAY}
    old=reference["live"][n]["usedTriggers"]
    require(pg["entrypoints"]==row["entries"] and len(events)==len(p["trigger_indices"])==p["trigger_count"]
            and ((p["differing_fields"]==["keywords"] and set(old)==events=={START} and
                  set(p["keywords"])=={"Shock","Smokescreen"} and p["keyword_table_entry"])
                 or (p["differing_fields"]==["trigger_count"] and old==[END] and
                     events=={END,"OnOtherCardReset"} and not p["keywords"])),"unknown_template_difference")
    definition,=veteran_trials._definitions({n:p},{n:pg},home)
    definition["observers"]=sorted(events)
    data["exceptions"][n]=dict(fields=p["differing_fields"],original_labels=old,current_labels=sorted(events),
                               current_record=p["sha256"],registration_inferred=True)
    data["definitions"][n]=definition
    data["profiles"][n]=p
    data["programs"][n]=pg
    data["tags"][n]=sorted(events)
    data["dormant"][n]=[]
    data["failures"].pop(n,None)


def prepare(names,rows,db,catalog,helpers,manifest,home):
    roles={k:v for k,v in _roles(rows,db).items() if k in ("mover","small","infantry","shadow","draw")}
    keys=sorted(set(names)|set(roles.values()))
    data=common.prepare(keys,rows,db,helpers,manifest,home)
    hints,_=alignment.load_index(home)
    reference=static_evidence.load_reference(home)
    shared=declarations.signatures(manifest,helpers)
    data.update(roles=roles,shared=shared,exceptions={},sites={},predicates={})
    for n in names:
        try:
            if n not in data["programs"]:
                require(data["failures"].get(n)=="unbound_registration","no_bound_source")
                _restore(n,rows,db,data,helpers,manifest,home,hints,reference)
            pg=data["programs"][n]
            pred=classify(pg)
            literal=pred["literal"]
            if literal and literal not in data["programs"]:
                _restore(literal,rows,db,data,helpers,manifest,home,hints,reference)
            subjects={n,literal} if literal else {n}
            definition=data["definitions"][n]
            require(not definition["wait_for_hand_target"] and not definition["choice_targets"]
                    and definition["select_target"] is pred["target"]
                    and all(x not in data["opaque"] and not data["dormant"][x] for x in subjects),
                    "unknown_template_or_admission")
            if pred["event"] in DELAY|{CONVERT}:
                require(pred["event"] in data["tags"][n],"unbound_observer")
            candidate,sites=declarations.rebind(dict(rows[n],steam_build=db["build"]),pg,manifest,hints,helpers,shared)
            data["sites"][n]=sites
            data["predicates"][n]=pred
            data["staged"][n]=candidate
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "unknown_spawn_contract"
    for n,pg in data["programs"].items():
        if n not in data["predicates"]:
            data["staged"][n]=pg
    return data


def packs(pred):
    family=pred["family"]
    if family in TARGETS:
        return ("normal","enemy","invalid","short")
    return ("normal",)+{
        "repaired":("partial",),"converted":("other",),"twins":("own",),"opponent_turn":("own",),
        "recalled":("destroy",),"cipher":("intel","short"),"covert":("short",)
    }[family]


def scene(n,data,pack):
    pred=data["predicates"][n]
    event,family=pred["event"],pred["family"]
    entities=[]
    def add(uid,key,side=1,zone="support"):
        name=data["roles"].get(key,key)
        require(name in data["programs"] and name in data["definitions"] and not data["dormant"][name],
                "unbound_fixture")
        slot=sum(e["player"]==side and e["zone"]==zone for e in entities)+int(zone=="support")
        entities.append(dict(id=uid,name=name,player=side,zone=zone,slot=slot))
    mode="board"
    slots=10
    dealer=receiver=amount=0
    ending=1
    if pred["paid"]:
        mode="delayed" if event in DELAY else "hand"
        add(31,n,1,"hand")
        slots=data["definitions"][n]["stats"]["cost"]-int(pack=="short")
        require(0<=slots<=12,"unpayable_source")
        if pred["target"]:
            receiver=41 if pack=="invalid" else 22
            if receiver==22:
                add(22,"small" if family=="stored_name" else "infantry",2 if pack=="enemy" else 1)
        if mode=="delayed":
            add(45,"draw",2,"deck")
            add(46,"draw",1,"deck")
        elif pack=="intel":
            add(22,"small",2,"hand")
        elif family=="covert":
            add(22,"shadow",1,"deck")
    else:
        add(31,n)
        if event==HEAL:
            amount=2
            receiver=31
            dealer=1 if pack=="partial" else 2
        elif event==CONVERT:
            add(22,"small",2)
            add(42,"mover",2 if pack=="other" else 1)
        else:
            add(42,"mover",2)
            if event==DESTROY and pack!="own":
                ending=2
            if pack=="destroy":
                mode="destroy"
    return dict(owner=1,name=n,event=event,enabled=True,pack=pack,mode=mode,entities=entities,ending=ending,
                zone=entities[0]["zone"],choice=-1,stimulus=family,slots=slots,amount=amount,dealer=dealer,
                receiver=receiver,dealing=None,receiving=None,adjacent=0,opposing=10,warmup=0,
                witness=data["roles"].get("infantry") if family=="converted" else None,tag=None)


def plan(names,data):
    cases=[]
    for n in names:
        if n in data["failures"]:
            continue
        try:
            scenes=[scene(n,data,p) for p in packs(data["predicates"][n])]
            cases.extend(dict(case,owner=owner) for case in scenes for owner in (1,2))
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "incomplete_fixture"
    return cases
