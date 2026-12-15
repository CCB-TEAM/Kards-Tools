"""Find paid-play paths that receive either the entering card or a snapshot observer."""
from .. import static_evidence,veteran_profiles,veteran_trials
from ..bytecode import require
from ..damage_contexts import fixtures as common
from ..storage import digest
from ..turn_contexts.fixtures import block


ENTER="OnEnterPlay"
OTHER="OnOtherCardEnterPlay"
OBSERVE="OnOtherCardPlayedFromHand"
PLAY="OnPlayedFromHand"
EVENTS=(ENTER,OTHER,OBSERVE)
MAKE="MakeVeteran"
SUPPRESS="SuppressMultipleUnits"
DRAW="DrawCardsFromDeckBySide"
CHANGE="ChangeDefense"
ATTACK="ChangeAttack"
EFFECTS=(MAKE,SUPPRESS,DRAW,CHANGE,ATTACK)
ERRORS=common.ERRORS
CARD=dict(var="cardID",scope="instance")
SIDE=dict(var="side",scope="instance")
WITNESS=dict(var="K2Node_Event_cardPlayed",scope="local")


def entries(row):
    return set(EVENTS).intersection(row.get("entries") or {})


def matches(row):
    return bool(entries(row))


def candidates(rows,include_prior=False):
    return sorted(n for n,r in rows.items() if r.get("compiled") and r.get("official_id") and matches(r)
                  and (include_prior or (r.get("grade","red")=="red" and not r.get("executable"))))


def _pick(rows,db):
    roles={}
    for n,r in sorted(rows.items()):
        p=r.get("static") or {}
        if (not r.get("compiled") or not r.get("official_id") or not p.get("reference_match")
                or n not in db["definitions"] or r.get("local_events") or db["unknown"].get(n)
                or any(p.get(k) for k in ("trigger_count","suppression_trigger_count","custom_name_indices",
                           "select_target","choice_targets","heavy_armor","target_tax","cipher","wait_for_hand_target"))):
            continue
        d=db["definitions"][n]
        kind,w,events=d["kind"],set(d["keywords"]),set(r["entries"])
        if kind=="infantry" and not w and events=={"OnFullyRepaired"}:
            roles.setdefault("unit",n)
        elif kind=="order" and not w and events=={PLAY} and d["cost"]==1:
            roles.setdefault("draw",n)
        elif kind=="tank" and w=={"Blitz"} and events=={"OnAfterAttack"}:
            roles.setdefault("tank",n)
        elif kind=="infantry" and w=={"Mobilize"} and events=={"OnGainMobilize","OnLoseMobilize"}:
            roles.setdefault("mobilize",n)
    return roles


def _only(body,fn):
    found=[s for s in body if s.get("fn")==fn]
    require(len(found)==1 and found[0]["bo"]==found[0]["i"],"ambiguous_call_"+fn)
    return found[0]


def _math(body,fn):
    return [s["src"]["args"] for s in body if s.get("src",{}).get("math")==fn]


def _shape(n,pg):
    events=entries(dict(entries=pg["entrypoints"]))
    body={e:block(pg,e) for e in events}
    calls={e:{s["fn"] for s in body[e] if s.get("fn")} for e in events}
    facts={}
    if events=={ENTER,OTHER} and calls[ENTER]==calls[OTHER]=={
            "Array_Get","EnumCompareSide",MAKE,"GetAllUnitsOnBoard","IsLocatedOnBoard","IsVeteran"}:
        family,effect="companion",MAKE
        literal,=[right["name"] for left,right in _math(body[ENTER],"EqualEqual_NameName")
                   if left.get("var")=="name" and left.get("ctx")]
        require(literal!=n and _only(body[ENTER],MAKE)==_only(body[OTHER],MAKE) and
                _only(body[ENTER],"EnumCompareSide")["args"][1]==SIDE,"unconfirmed_companion")
        facts["witness"]=literal
    elif events=={ENTER} and calls[ENTER]=={"GetMaxKreditsBySide",MAKE}:
        family,effect="low_cap",MAKE
        limit,=[b["int"] for a,b in _math(body[ENTER],"Less_IntInt")]
        require(PLAY in pg["entrypoints"] and _only(block(pg,PLAY),MAKE)==_only(body[ENTER],MAKE)
                and _only(block(pg,PLAY),"GetMaxKreditsBySide")==_only(body[ENTER],"GetMaxKreditsBySide")
                and 2<limit<12,"unconfirmed_shared_path")
        facts.update(limit=limit,alias=pg["entrypoints"][PLAY])
    elif events=={ENTER} and calls[ENTER]=={"Array_Get","GetAllUnitsOnBoard",SUPPRESS}:
        family,effect="same_name",SUPPRESS
        cap,=[b["int"] for a,b in _math(body[ENTER],"Greater_IntInt") if a.get("var")=="count"]
        names=[b.get("name") for a,b in _math(body[ENTER],"EqualEqual_NameName") if a.get("var")=="name"]
        require(cap==3 and len(names)==2 and set(names)=={n} and
                _only(body[ENTER],SUPPRESS)["args"][:2]==[dict(var="unitsToSuppress",scope="instance",element_type="Int"),
                                                        CARD],"unconfirmed_suppression")
        facts.update(cap=cap)
    elif events=={OTHER} and calls[OTHER]=={"IsLocatedOnBoard","GetLocationCardBySide",CHANGE,DRAW}:
        family,effect="mobilized",CHANGE
        gates=_math(body[OTHER],"EqualEqual_ByteByte")
        require({b["int"] for a,b in gates if a.get("var")=="K2Node_Event_method"}=={1,5,6}
                and [dict(SIDE,ctx=WITNESS),SIDE] in gates and
                any(b==dict(var="hasMobilize",scope="instance",ctx=WITNESS)
                    for a,b in _math(body[OTHER],"BooleanAND")),"unknown_entry_predicate")
        hq=_only(body[OTHER],"GetLocationCardBySide")
        increase=_only(body[OTHER],CHANGE)["args"]
        draw=_only(body[OTHER],DRAW)["args"]
        require(hq["args"][2]==SIDE and increase[:2]==[hq["args"][0],CARD] and
                increase[3:5]==[dict(int=1),dict(bool=False)] and draw[:5]==[
                CARD,SIDE,dict(int=1),dict(bool=False),dict(bool=False)] and 0<increase[2]["int"]<=5,
                "unconfirmed_headquarters_gain")
        facts.update(gain=increase[2]["int"])
    elif events=={OBSERVE} and calls[OBSERVE]=={"GetLocationCardBySide","HasCustomAbilityFromCard",
                                              "IsLocatedOnBoard","IsTank",ATTACK,CHANGE}:
        family,effect="headquarters_tag",ATTACK
        paid=block(pg,PLAY)
        grant=_only(paid,"CustomAbilityAdd")
        tag=_only(body[OBSERVE],"HasCustomAbilityFromCard")["args"][0]
        require(tag.get("str") and grant["args"][:6]==[
            tag,_only(paid,"GetLocationCardBySide")["args"][1],CARD,*([dict(bool=False)]*3)]
            and _only(body[OBSERVE],"HasCustomAbilityFromCard")["args"][1]==CARD and
            any(s.get("src")==WITNESS and s["dst"]=="tempCard" for s in body[OBSERVE]),"unconfirmed_hq_tag")
        for fn in (ATTACK,CHANGE):
            require(_only(body[OBSERVE],fn)["args"][:5]==[
                    dict(var="tempCard",scope="instance"),CARD,dict(int=1),dict(int=1),dict(bool=False)],
                    "unconfirmed_tag_bonus")
        facts.update(tag=tag["str"],origin_pc=grant["i"],gain=1)
    else:
        raise ValueError("other_entry_sequence:"+",".join(sorted(set.union(*calls.values()))))
    key=next(e for e in EVENTS if e in events)
    call=_only(body[key],effect)
    require(call["recv"]==dict(var="cardFunction",scope="instance") and len(call["outs"])==1,
            "unbound_call_signature")
    if effect==MAKE:
        require(call["args"][0]==dict(self=True) and call["outs"]==[dict(param=1,slot=call["args"][1]["var"])],
                "unknown_promotion_target")
    return dict(facts,family=family,effect=effect,pc=call["i"],slot=call["outs"][0],
                entries={e:pg["entrypoints"][e] for e in EVENTS if e in events})


def prepare(names,rows,db,catalog,helpers,manifest,home):
    roles=_pick(rows,db)
    data=common.prepare(sorted(set(names)|set(roles.values())),rows,db,helpers,manifest,home)
    data.update(roles=roles,predicates={},relation=None,template_events={})
    pending={}
    for n in names:
        if n in data["failures"]:
            continue
        try:
            p=_shape(n,data["programs"][n])
            require(not data["profiles"][n]["differing_fields"] and n not in data["opaque"],"unverified_fields")
            require(set(data["tags"][n]) & {OTHER,OBSERVE}==set(p["entries"]) & {OTHER,OBSERVE} and
                    (not data["dormant"][n] or (p["family"]=="mobilized" and data["dormant"][n]==[OBSERVE])),
                    "uncertain_registration")
            if p["family"]=="companion":
                other=p["witness"]
                q=_shape(other,data["programs"][other])
                require(q["family"]=="companion" and q["witness"]==n and OTHER in data["tags"][other]
                        and not data["dormant"][other],"unconfirmed_reciprocal")
            pending[n]=p
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "unclassified_entry"
    required={k for n,p in pending.items() if p["effect"]==MAKE for k in (n,p.get("witness",n))}
    failures={}
    if required:
        try:
            audit,full,_=veteran_profiles._inspect(list(rows.values()),catalog,manifest,home)
            require(audit["relation"]["matched"] and audit["relation"]["fingerprint"]==veteran_profiles.RELATION,
                    "unconfirmed_veteran_relation")
            data["relation"]=audit["relation"]["fingerprint"]
        except ERRORS as exc:
            failures={k:str(exc) or "veteran_reference" for k in required}
        else:
            forms={}
            old=static_evidence.load_reference(home)
            require(old["pinned"],"unconfirmed_reference")
            for k in sorted(required):
                try:
                    link=audit["results"][k]
                    v=link["variant"]
                    form=full[v]
                    registered=old["live"][v].get("usedTriggers",[])
                    # A board instance stays bound to the base program. The separate veteran
                    # definition only supplies new stats and keywords in this play window.
                    plain=not registered and rows[v].get("is_data_only")
                    future=(registered==["OnEndOfTurn"] and "OnEndOfTurn" in data["tags"][k] and
                            not rows[v].get("compiled") and not rows[v].get("entries"))
                    require(link["identity"] and link["makes"] and link["legacy_fields_match"]
                            and not link["legacy_differences"] and (plain or future) and form["reference_match"]
                            and link["variant_trigger_count"]==form["trigger_count"]==len(registered)
                            and not link["variant_script"] and not form["differing_fields"]
                            and not form["custom_name_indices"] and not form["suppression_trigger_count"]
                            and v not in data["programs"]
                            and link["records_sha256"]==[data["profiles"][k]["sha256"],form["sha256"]],
                            "unconfirmed_veteran_shape")
                    data["veterans"][k]=link
                    data["template_events"][v]=registered
                    forms[v]=form
                except ERRORS as exc:
                    failures[k]=str(exc) or "unconfirmed_shape"
            for d in veteran_trials._definitions(forms,{},home):
                d["observers"]=data["template_events"][d["id"]]
                data["definitions"][d["id"]]=d
    for n,p in pending.items():
        if n in failures or p.get("witness",n) in failures:
            data["failures"][n]=failures.get(n) or failures[p["witness"]]
        else:
            data["predicates"][n]=p
    return data


def packs(pred):
    family=pred["family"]
    extras={"companion":["enemy","different"],"low_cap":["at_cap","full_price","lower"],
            "same_name":["below","different","enemy","split_line"],"mobilized":["ordinary","enemy","reversed"],
            "headquarters_tag":["ordinary","missing","wrong","enemy"]}
    return {e+":"+p:(e,p) for e in pred["entries"] for p in ("normal","short",*extras[family])}


def scene(n,data,key):
    pred=data["predicates"][n]
    family=pred["family"]
    event,pack=packs(pred)[key]
    entities=[]
    def add(uid,name,player=1,zone="support"):
        key=data["roles"].get(name,name)
        require(key in data["programs"] and not data["profiles"][key]["differing_fields"] and
                key not in data["opaque"] and (uid==31 or not data["dormant"][key]),"unknown_fixture_"+key)
        slot=sum(e["player"]==player and e["zone"]==zone for e in entities)+int(zone=="support")
        entities.append(dict(id=uid,name=key,player=player,zone=zone,slot=slot))
    who=2 if pack=="enemy" else 1
    dealer=31 if event==ENTER else 22
    mode="entry"
    discount=giver=0
    cap=12
    actor=n
    if family=="companion":
        other="unit" if pack=="different" else pred["witness"]
        if dealer==31:
            add(22,other,who)
        else:
            add(31,n,who)
            actor=other
    elif family=="low_cap":
        mode="joint"
        if pack!="full_price":
            cap=pred["limit"]-int(pack!="at_cap")-int(pack=="lower")
            discount=data["definitions"][n]["stats"]["cost"]-min(pred["limit"]-1,cap)
            require(discount>0,"unnecessary_cost_adjustment")
    elif family=="same_name":
        for i in range(pred["cap"]-int(pack=="below")):
            add(51+i,"unit" if pack=="different" and not i else n,who if not i else 1,
                "front" if pack=="split_line" and not i else "support")
    elif family=="mobilized":
        add(31,n,who)
        actor="unit" if pack=="ordinary" else "mobilize"
        for uid in ((62,61) if pack=="reversed" else (61,62)):
            add(uid,"draw",1,"deck")
    elif family=="headquarters_tag":
        add(31,n,who,"discard")
        actor="unit" if pack=="ordinary" else "tank"
        giver=0 if pack=="missing" else 1 if pack=="wrong" else 31
    else:
        raise ValueError("unconfirmed_entry")
    add(dealer,actor,1,"hand")
    actor=entities[-1]["name"]
    d=data["definitions"][actor]
    require(d["stats"]["kind"] not in ("order","countermeasure") and not d["select_target"]
            and not d["choice_targets"] and not d["wait_for_hand_target"],"unsafe_actor")
    slots=d["stats"]["cost"]-discount-int(pack=="short")
    require(0<=slots<=cap,"impossible_payment")
    return dict(name=n,event=event,pack=key,enabled=True,mode=mode,zone="hand",entities=entities,ending=1,
                choice=-1,stimulus=family,slots=slots,cap=cap,discount=discount,amount=0,dealer=dealer,
                receiver=0,dealing=None,receiving=None,adjacent=giver,opposing=10,warmup=0,witness=actor,
                tag=pred.get("tag"))


def plan(names,data):
    result=[]
    for n in names:
        if n not in data["predicates"]:
            continue
        try:
            scenes=[scene(n,data,k) for k in packs(data["predicates"][n])]
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "missing_entry_case"
            continue
        result.extend(dict(c,owner=owner) for c in scenes for owner in (1,2))
    require(len(set(map(digest,result)))==len(result),"duplicate_observer_case")
    return result
