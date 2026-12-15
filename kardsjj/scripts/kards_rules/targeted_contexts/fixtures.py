"""Derive a small, testable effect from a paid play plus the actual target gate."""
from ..bytecode import require
from ..damage_contexts import fixtures as common
from ..storage import digest
from ..turn_contexts.fixtures import block

PLAY = "OnPlayedFromHand"
GATE = "CanPlayFromHand"
GET = "GetTargetedCard"
LOCAL = "GetPlayFromHandDamage"
PRIOR = "didPlayBritishInfantryLastTurn"
HIT = "DamageCard"
CHANGE = ("ChangeAttack", "ChangeDefense")
DESTROY = "DestroyCard"
EVENTS = (PLAY,)
ERRORS = common.ERRORS
TARGET = dict(var="K2Node_Event_targetCard", scope="local")
SOURCE = dict(var="cardID", scope="instance")
HELPER = dict(var="cardFunction", scope="instance")


def matches(row):
    return PLAY in row.get("entries", {}) and GET in row.get("dependencies", ())


def candidates(rows, include_prior=False):
    return sorted(n for n, r in rows.items() if r.get("official_id") and r.get("compiled") and matches(r)
                  and (include_prior or (r.get("grade","red")=="red" and not r.get("executable"))))


def _functions(body):
    return {s["fn"] for s in body if s.get("fn")}


def _only(body, fn):
    matches = [s for s in body if s.get("fn")==fn]
    require(len(matches)==1,"ambiguous_call_site_"+fn)
    step = matches[0]
    require(step["i"]==step["bo"], "unbound_pc")
    return step


def _math(body, op):
    return [s["src"]["args"] for s in body if s.get("src", {}).get("math")==op]


def _damage(gate, main, methods, pg):
    body = pg["locals"][LOCAL]
    detail = _functions(body)
    local = _only(main, LOCAL)
    hit = _only(main,HIT)
    require(pg["local_inputs"][LOCAL]==["targetCard"] and pg["local_outputs"][LOCAL]==["damage"]
            and local["args"][0] in (TARGET,dict(self=True))
            and local["outs"]==[dict(param=1,slot=local["args"][1]["var"])]
            and hit["args"][:6]==[TARGET,local["args"][1],SOURCE]+[dict(bool=False)]*3
            and hit["recv"]==HELPER and len(hit["args"])==7
            and hit["outs"]==[dict(param=6,slot=hit["args"][6]["var"])], "disconnected_damage_slot")
    facts = dict(output=local["outs"][0], local_pc=local["i"], target_is_source=local["args"][0]!=TARGET)
    if methods=={PRIOR,LOCAL,HIT} and not detail and gate=={GET,"GetOppositeSide","IsSameSideUnit"}:
        check=pg["locals"][PRIOR]
        require(_functions(check)=={"IsSideActive","GetCardsPlayedFromHandLastTurn","Array_Get",
                                     "GetCardFromID","IsInfantry"} and
                any(x[0].get("var")=="faction" and x[1]==dict(int=2)
                    for x in _math(check,"EqualEqual_ByteByte")), "unconfirmed_prior_infantry")
        literal, = [s["src"]["int"] for s in body if s.get("dst")=="damage"]
        require(0 < literal < 5, "unsupported_prior_damage")
        return dict(facts, family="prior_infantry", faction="Britain", base=literal)
    require(methods=={LOCAL,HIT}, "other_damage_calls")
    if gate=={GET,"IsUnit"} and detail=={"GetOperationKreditsSpentThisTurn"}:
        return dict(facts,family="operation")
    if gate=={GET,"GetOppositeSide"} and detail=={"GetCardsOnBoardBySide","GetOppositeSide"}:
        require(_math(body,"Subtract_IntInt")==[
            [dict(var=k,scope="instance") for k in ("myUnitCount","enemyUnitCount")]],
            "unconfirmed_unit_difference")
        return dict(facts,family="unit_margin")
    if gate=={GET,"IsLocation"} and detail=={"GetCardsOnBoardBySide","IsLocation","Array_Get","IsTank",
                                            "EnumCompareFaction","EnumCompareCardLocation","getAndDecryptKredit"}:
        require(_only(body,"EnumCompareFaction")["args"][1]==dict(int=1)
                and _only(body,"EnumCompareCardLocation")["args"][1]==dict(int=7), "different_front_predicate")
        return dict(facts,family="front_cost",faction="Germany",zone=7)
    raise ValueError("other_damage_predicate")


def classify(pg, definition):
    require(definition["select_target"] and not definition["choice_targets"] and
            not definition["wait_for_hand_target"] and definition["stats"]["cost"]>0, "other_selection_mode")
    local = pg["locals"][GATE]
    main = block(pg,PLAY)
    gate, methods = _functions(local), _functions(main)
    get = _only(local,GET)
    require(get["recv"]==HELPER and get["args"][0]==dict(self=True) and len(get["args"])==3 and
            get["outs"]==[dict(param=i,slot=get["args"][i]["var"]) for i in (1,2)]
            and not pg["local_inputs"][GATE] and
            pg["local_outputs"][GATE]==["canIt","reason","reasonParam1","reasonParam2","targetedCard"],
            "unexpected_target_signature")
    if {LOCAL,HIT} <= methods:
        effect = HIT
        facts = _damage(gate,main,methods,pg)
    elif set(CHANGE)<=methods:
        effect=CHANGE[0]
        require(any(s.get("src")==TARGET and s["dst"]=="tempCard" for s in main),"unconfirmed_buff_target")
        for fn in CHANGE:
            call=_only(main,fn)
            require(call["args"][:2]==[dict(var="tempCard",scope="instance"),SOURCE]
                    and call["args"][3:5]==[dict(int=1),dict(bool=False)] and call["recv"]==HELPER
                    and len(call["args"])==6 and call["outs"]==[dict(param=5,slot=call["args"][5]["var"])],
                    "unknown_buff_parameters")
        if gate=={GET,"IsInfantry"} and methods=={*CHANGE,"GetOppositeSide","GetLocationCardBySide","getTotalDefense"}:
            require(len(_math(main,"Subtract_IntInt"))==1 and _math(main,"Max")[0][1]==dict(int=0),
                    "unknown_hq_difference")
            facts=dict(family="hq_margin")
        elif gate=={GET,"IsTank","IsInfantry"} and methods=={*CHANGE,"Array_Get","GetCardsOnBoardBySide"}:
            values=[pair[1]["int"] for pair in _math(main,"Multiply_IntInt") if pair[0].get("var")=="count"]
            require(values and len(set(values))==1 and values[0]>0 and
                    any(s.get("cond",{}).get("var")=="hasCovert" for s in main),"unknown_unit_multiplier")
            facts=dict(family="covert",factor=values[0])
        else:
            raise ValueError("other_buff_gate")
    elif DESTROY in methods:
        effect=DESTROY
        dest=_only(main,DESTROY)
        require(dest["args"]==[TARGET,dict(self=True)] and not dest["outs"] and dest["recv"]==HELPER,
                "unknown_destroy_target")
        if methods=={DESTROY} and gate=={GET,"GetAllCardsOnBoard","Array_Get","IsUnit","getTotalDefense"}:
            cap, = [p[1]["int"] for p in _math(local,"LessEqual_IntInt")]
            require(cap==3 and any(s.get("cond",{}).get("var")=="hasMobilize" for s in local),
                    "unconfirmed_mobilize_cap")
            facts=dict(family="mobilize",cap=cap)
        elif methods=={DESTROY,"GetCardsOnBoardBySide","GetOppositeSide","MoveCards"} and gate=={
                GET,"IsUnit","getTotalDefense"}:
            require(_math(local,"EqualEqual_IntInt")[0][1]["var"]=="maxDefense"
                    and pg["local_inputs"]["MoveCards"]==["EnemyUnits"] and not pg["local_outputs"]["MoveCards"],
                    "unconfirmed_maximum")
            facts=dict(family="undamaged")
        else:
            raise ValueError("other_destroy_sequence")
    else:
        raise ValueError("unsupported_followup:" + ",".join(sorted(methods)))
    deploy=facts["family"]=="prior_infantry"
    require((definition["stats"]["kind"]!="order")==deploy and
            (not deploy or "Deployment" in definition["keywords"]), "unconfirmed_source_kind")
    return dict(facts,effect=effect,entry=pg["entrypoints"][PLAY],pc=_only(main,effect)["i"],
                gate_pc=get["i"],gate_slots=get["outs"],deployment=deploy)


def _roles(rows,db):
    """Select neutral references by fields, not card names. Potentially active triggers are excluded."""
    chosen={}
    for n,r in sorted(rows.items()):
        p = r.get("static") or {}
        if (not r.get("compiled") or not r.get("official_id") or not p.get("reference_match") or
                n not in db["definitions"] or r.get("local_events") or db["unknown"].get(n)
                or any(p.get(k) for k in ("trigger_count","suppression_trigger_count","custom_name_indices",
                           "select_target","choice_targets","heavy_armor","target_tax","cipher"))):
            continue
        d=db["definitions"][n]
        kind,w,entries=d["kind"],set(d["keywords"]),set(r["entries"])
        role=None
        if kind=="infantry" and not w:
            if entries=={"OnFullyRepaired"} and d["defense"]==5 and d["operation_cost"]==1 and d["faction"]!="Britain":
                role="infantry"
            elif entries=={"OnSurvivedCombat"} and d["faction"]=="Britain" and d["defense"]==5:
                role="prior"
            elif entries=={"OnAfterExtraKreditSlotGain"} and d["operation_cost"]==2:
                role="mover"
            elif entries=={"OnMoveToFrontline"} and d["defense"]==2:
                role="small"
        elif kind=="order" and not w and entries=={PLAY} and d["cost"]==1:
            role="draw"
        elif kind=="tank":
            if d["faction"]=="Germany" and entries=={PLAY} and w=={"Deployment"} and 1<=d["cost"]<=5:
                role="tank"
            elif d["faction"]!="Germany" and entries=={"OnAfterChangeAttack"} and not w:
                role="another"
        elif kind=="infantry":
            if w=={"Covert"} and entries=={"OnCardRevealed"}:
                role="shadow"
            elif w=={"Mobilize"} and entries=={"OnGainMobilize","OnLoseMobilize"}:
                role="witness"
        if role:
            chosen.setdefault(role,n)
    return chosen


def prepare(names,rows,db,catalog,helpers,manifest,home):
    roles=_roles(rows,db)
    data=common.prepare(sorted(set(names)|set(roles.values())),rows,db,helpers,manifest,home)
    data.update(roles=roles,predicates={})
    for n in names:
        if n in data["failures"]:
            continue
        try:
            require(n not in data["opaque"] and not data["profiles"][n]["differing_fields"],
                    "unresolved_source_fields")
            pred=classify(data["programs"][n],data["definitions"][n])
            allowed = {"operation":{"OnAfterOtherCardAttacks","OnEndOfTurn","OnOtherCardMoveToFrontline"},
                       "prior_infantry":{"OnStartOfTurn"}}.get(pred["family"],set())
            require(set(data["dormant"][n])<=allowed and not data["tags"][n], "uncertain_active_callback")
            data["predicates"][n]=pred
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "unknown_target_gate"
    return data


def packs(pred):
    extras={"operation":["one","zero","lethal"],"unit_margin":["one","zero","lethal","hq"],
            "front_cost":["double","foreign","support","own_hq"],"prior_infantry":["foreign","other_unit"],
            "hq_margin":["one","zero","trailing","foreign"],"covert":["one","zero","tank","foreign"],
            "mobilize":["threshold","above","missing"],"undamaged":["wounded","own"]}
    return ["normal","miss","short",*extras[pred["family"]]]


def scene(name,data,pack):
    pred=data["predicates"][name]
    family=pred["family"]
    entities=[]
    def add(uid,key,player=1,zone="support"):
        n=data["roles"].get(key,key)
        require(n in data["programs"] and n not in data["opaque"] and
                not (data["profiles"][n]["differing_fields"] or data["tags"][n]) and
                (n==name or not data["dormant"][n]), "unknown_entity:"+key)
        slot=sum(c["zone"]==zone and c["player"]==player for c in entities)+int(zone=="support")
        entities.append(dict(id=uid,name=n,player=player,zone=zone,slot=slot))

    target=22
    own=enemy=20
    amount=move=prior=0
    slots=data["definitions"][name]["stats"]["cost"]-int(pack=="short")
    if family=="unit_margin":
        add(22,"infantry",2)
        for i in range({"zero":1,"one":2}.get(pack,3)):
            add(50+i,"infantry")
        if pack=="hq":
            target=41
    elif family=="front_cost":
        add(22,"another" if pack=="foreign" else "tank",1,"support" if pack=="support" else "front")
        if pack=="double":
            add(50,"tank",1,"front")
        target=1 if pack=="own_hq" else 41
    elif family=="operation":
        add(22,"infantry",2)
        add(50,"infantry" if pack=="one" else "mover")
        if pack!="zero":
            move=50
            slots+=data["definitions"][entities[-1]["name"]]["stats"]["operation_cost"]
    elif family=="prior_infantry":
        if pack=="other_unit":
            add(22,"infantry",2)
            prior=50
        else:
            prior=22
        add(prior,"infantry" if pack=="foreign" else "prior",2,"hand")
        add(61,"draw",1,"deck")
    elif family=="hq_margin":
        add(22,"infantry",2 if pack=="foreign" else 1)
        if pack=="trailing":
            own=14
        else:
            enemy={"one":19,"zero":20}.get(pack,14)
    elif family=="covert":
        add(22,"tank" if pack=="tank" else "infantry",2 if pack=="foreign" else 1)
        for i in range({"zero":0,"one":1}.get(pack,2)):
            add(51+i,"shadow")
    elif family=="mobilize":
        add(22,"infantry" if pack in ("threshold","above") else "small",2)
        add(51,"infantry" if pack=="missing" else "witness")
        amount={"threshold":2,"above":1}.get(pack,0)
    elif family=="undamaged":
        add(22,"infantry",1 if pack=="own" else 2)
        amount=int(pack=="wounded")
    else:
        raise ValueError("unknown_family")
    if pack=="lethal":
        amount=3
    if pack=="miss":
        target=22 if family=="front_cost" else 1
    add(31,name,1,"hand")
    entities[-1]["slot"]=int(prior>0)
    return dict(name=name,event=PLAY,enabled=True,pack=pack,mode="target",entities=entities,
                ending=2 if prior else 1,zone="hand",choice=-1,stimulus=family,slots=slots,amount=amount,
                dealer=0,receiver=target,dealing=None,receiving=None,adjacent=0,opposing=10,warmup=0,
                witness=None,tag=None,own_hq=own,enemy_hq=enemy,prior=prior,move=move)


def plan(names,data):
    result=[]
    for n in names:
        if n not in data["predicates"]:
            continue
        try:
            cases=[scene(n,data,k) for k in packs(data["predicates"][n])]
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "missing_target_case"
            continue
        result.extend(dict(c,owner=owner) for c in cases for owner in (1,2))
    require(len(set(map(digest,result)))==len(result),"duplicate_target_case")
    return result
