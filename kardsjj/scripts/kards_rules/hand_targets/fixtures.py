"""Classify deferred selectors and construct real, independently bound hand and deck objects."""
from copy import deepcopy
from itertools import product

from .. import static_evidence
from ..bytecode import require
from ..choice_sources import tags
from ..damage_contexts import fixtures as common
from ..deck_contexts import fixtures as deck
from ..selection_contexts.plans import select
from ..storage import digest
from ..turn_contexts.fixtures import block


PLAY = "OnPlayedFromHand"
ANSWER = "OnHandTargetSelected"
HAND = "selectTargetFromHand"
OFFER = "selectCardToDraw"
BOARD = "SpawnCardOnBattlefield"
EVENTS = (ANSWER,)
ERRORS = common.ERRORS


def matches(row):
    return {PLAY,ANSWER} <= set(row.get("entries",{})) and bool(
        {HAND,OFFER}.intersection(row.get("dependencies",())))


def candidates(rows, include_prior=False):
    return sorted(n for n,r in rows.items() if r.get("official_id") and r.get("compiled") and matches(r)
                  and (include_prior or not r.get("executable")))


def classify(pg, definition, helpers):
    starts = block(pg,PLAY)
    answers = block(pg,ANSWER)
    before = {s["fn"] for s in starts if s.get("fn")}
    after = {s["fn"] for s in answers if s.get("fn")}
    call, = [s for s in starts if s.get("fn") in (HAND,OFFER)]
    require(not definition["choice_targets"] and call["op"]=="call" and call["i"]==call["bo"]
            and call["args"][0]==dict(var="cardID",scope="instance")
            and call["recv"]==dict(var="cardFunction",scope="instance"), "unconfirmed_selector")
    local = pg.get("locals",{})
    predicate = local.get("IsValidHandTarget",[])
    checks = {s["fn"] for s in predicate if "fn" in s}
    label = None
    template = None
    slot = None
    item = None
    if call["fn"]==HAND:
        require(helpers["selection_output"] and len(call["args"])==2 and call["args"][1].get("scope")=="local"
                and call["outs"]==[dict(param=1,slot=call["args"][1]["var"])], "unbound_request_output")
        if {"JSON_SetInt","PersistCustomFields"}<=before and {
                "DiscardCardFromHand","JSON_GetInt","DestroyCard"}<=after and checks=={"IsAirUnit"}:
            family = "air_discard"
            write, = [s for s in starts if s.get("fn")=="JSON_SetInt"]
            read, = [s for s in answers if s.get("fn")=="JSON_GetInt"]
            slot = write["args"][1].get("str")
            require(slot and read["args"][1]==write["args"][1],"unbound_target_id")
        elif "DrawCardsFromDeckBySide" in before and after=={"DiscardCardFromHand"} and not checks:
            family = "draw_discard"
            draw, = [s for s in starts if s.get("fn")=="DrawCardsFromDeckBySide"]
            require(draw["args"][2]=={"int":2} and draw["i"]<call["i"],"unbound_draw_count")
        elif {BOARD,"DiscardCardFromHand"}<=after and checks=={"getHasGameplayTag"}:
            family = "tag_discard"
            words = [s["args"][0]["array"][0].get("name") for f in (predicate,local["CanPlayFromHand"])
                     for s in f if s.get("fn")=="getHasGameplayTag"]
            require(len(words)==2 and words[0] and words[0]==words[1], "unconfirmed_filter_label")
            label = words[0]
        elif {"SetCardSeen","GetCardFromID",BOARD}<=after and checks=={"IsUnit","getTotalKreditCost"}:
            thresholds = [s["src"]["args"][1] for s in predicate if s.get("src",{}).get("math")=="LessEqual_IntInt"]
            require(thresholds==[{"int":3}], "unknown_hand_threshold")
            family = "cheap_copy"
        elif "GetAllActiveStaticCards" in after:
            raise ValueError("catalog_after_discard")
        else:
            raise ValueError("unknown_hand_filter")
        if BOARD in after:
            step, = [s for s in answers if s.get("fn")==BOARD]
            args = step["args"]
            require(helpers["spawn"]["wrappers"][BOARD]==dict(routine=284,added_bool_slot=11,
                    output_slot=10,forward_pc=297) and helpers["spawn"]["methods"]=={"false":3,"true":6}
                    and len(args)==12 and args[11]=={"bool":True} and args[10].get("var")
                    and args[10]["scope"]=="local" and step["outs"] in (
                        [],[dict(param=10,slot=args[10]["var"])]),"unknown_board_entry")
            template = args[2].get("name")
            require(bool(template)==(family=="tag_discard"),"unconfirmed_child")
            item = dict(pc=step["i"],slot=args[10]["var"],param=10,implicit=not step["outs"])
    else:
        require("FilterCardsToScry" not in local, "deck_filter_deferred")
        selected = select(pg)
        require(selected==call,"unrecognized_offer")
        query = {s.get("fn") for s in local["GetChooseSpawnCards"]}
        if "GetAllActiveStaticCards" in query:
            raise ValueError("catalog_offers")
        require(call["args"][2]=={"bool":False} and "CanPlayFromHand" in local, "special_offer")
        if "GetCardsInHandBySide" in query and {"DiscardCardFromHand","SetCardSeen"}<=after:
            family = "enemy_hand"
        elif {"GetAllCards","IsLocatedInDeck"}<=query and after=={"LoseKreditSlot"}:
            family = "own_deck"
        elif {"GetAllCards","IsLocatedInDeck","JSON_GetBool"}<=query and {
                "AddToTriggerQueue","JSON_SetBool","PersistCustomFields"}<=after:
            family = "both_decks"
            write, = [s for s in answers if s.get("fn")=="JSON_SetBool"]
            slot = write["args"][1]["str"]
        else:
            raise ValueError("unverified_offer_source")
    require(definition["select_target"]==(family=="air_discard"), "unbound_board_target")
    return dict(family=family,selector=call["fn"],event=ANSWER,entry=pg["entrypoints"][ANSWER],
                play=pg["entrypoints"][PLAY],wait=definition["wait_for_hand_target"],
                self_gate="CanPlayFromHand" in local,tag=label,field=slot,template=template,spawn=item,
                pc=call["i"],output=call["outs"][0],stages=2 if family=="both_decks" else 1,
                sha256=digest([starts,answers]))


def prepare(names, rows, db, catalog, helpers, manifest, home):
    reference = static_evidence.load_reference(home)
    labels = tags.table(home)
    legacy = deck._roles(rows,db,reference,labels)
    roles = {k:legacy[k] for k in ("order","unit","expensive","faction","subtype.commando","subtype.spitfire")
             if k in legacy}
    keys = sorted(set(names)|set(roles.values()))
    data = common.prepare(keys,rows,db,helpers,manifest,home)
    data.update(staged=deepcopy(data["programs"]),roles=roles,predicates={},labels={},tag_fields={})
    for n in set(keys)|data["programs"].keys():
        if n not in data["profiles"]:
            continue
        try:
            fields = tags.read_slots(dict(rows[n],steam_build=db["build"]),manifest)
            require(len(fields)==len(labels.get(n,[])), "unknown_label_count")
            data["labels"][n]=labels.get(n,[])
            data["tag_fields"][n]=fields
        except ERRORS:
            continue
    for n in names:
        if n in data["failures"]:
            continue
        try:
            pg=data["programs"][n]
            pred=classify(pg,data["definitions"][n],helpers)
            require(n not in data["opaque"] and not data["dormant"][n], "unverified_actor")
            if pred["spawn"]:
                if pred["spawn"]["implicit"]:
                    site, = [s for s in data["staged"][n]["steps"] if s["i"]==pred["spawn"]["pc"]]
                    site["outs"]=[dict(param=10,slot=pred["spawn"]["slot"])]
                if pred["template"]:
                    key=pred["template"]
                    require(key in data["programs"] and not data["dormant"][key] and key not in data["opaque"]
                            and "OnEnterPlay" in data["programs"][key]["entrypoints"],"unverified_actor_child")
            data["predicates"][n]=pred
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "unsupported_hand_selector"
    return data


def packs(pred):
    family = pred["family"]
    answer_count = 2 if family in ("air_discard","cheap_copy","tag_discard") else 4 if family=="draw_discard" else 3
    options = {"pick_"+"_".join(map(str,idx)):list(idx)
               for idx in product(range(answer_count),repeat=pred["stages"])}
    options.update(short=[0],decline=[-1],reversed=[0]*pred["stages"])
    if pred["self_gate"]:
        options["miss"]=[0]
    if family=="air_discard":
        options["too_strong"]=[0]
    if family=="cheap_copy":
        options["empty"]=[0]
    if family=="tag_discard":
        options["single"]=[0]
    if family=="draw_discard":
        options["new_only"]=[1]
    if family=="enemy_hand":
        options.update(duplicate_0=[0],duplicate_1=[1],duplicate_2=[2])
    if family=="both_decks":
        options["decline_second"]=[0,-1]
    return options


def scene(name,data,pack):
    pred=data["predicates"][name]
    family=pred["family"]
    picked=packs(pred)[pack]
    owner_cost=data["definitions"][name]["stats"]["cost"]
    roles=data["roles"]
    entities=[]

    def add(uid,key,zone="hand",player=1):
        who=roles.get(key,key)
        require(who in data["programs"] and not data["dormant"][who] and who not in data["opaque"],
                "missing_fixture_program")
        if family=="tag_discard":
            require(who in data["labels"] and (
                    data["labels"][who]==[pred["tag"]] if key==pred["tag"] else not data["labels"][who]),
                    "unknown_fixture_label")
        slot=sum(c["zone"]==zone and c["player"]==player for c in entities)+int(zone=="support")
        entities.append(dict(id=uid,name=who,zone=zone,player=player,slot=slot))

    if family=="air_discard":
        add(22,"faction" if pack=="too_strong" else "unit","support",2)
    if pred["selector"]==HAND:
        first,last=(55,51) if pack=="reversed" else (51,55)
        if family=="draw_discard":
            if pack!="new_only":
                add(first,"order")
                add(last,"order")
            add(73,"unit","deck")
            add(67,"order","deck")
            add(63,"expensive","deck")
            add(42,"unit","hand",2)
        else:
            suitable="subtype.spitfire" if family in ("tag_discard","air_discard") else "subtype.commando"
            add(53,"order")
            if pack not in ("empty","miss"):
                add(first,suitable)
                if pack!="single":
                    add(last,suitable)
            add(52,"unit")
            add(54,suitable,"hand",2)
    else:
        for who in (1,2):
            if family=="enemy_hand" and who==1:
                add(53,"order")
                continue
            roster=["order","subtype.commando","expensive","faction"]
            if pack=="miss" and (who==2 or family=="own_deck"):
                roster=roster[:2]
            if pack.startswith("duplicate"):
                roster=["order","expensive","order"]
            if pack=="reversed":
                roster=roster[::-1]
            for i,role in enumerate(roster):
                add(60+who*10+i,role,"hand" if family=="enemy_hand" else "deck",who)
    add(31,name)
    return dict(name=name,event=ANSWER,enabled=True,pack=pack,mode="reply",entities=entities,ending=1,
                zone="hand",choice=-1,stimulus=family,slots=owner_cost-int(pack=="short"),amount=0,
                dealer=0,receiver=22 if family=="air_discard" else 0,dealing=None,receiving=None,
                adjacent=0,opposing=10,warmup=0,witness=pred["template"],tag=pred["tag"],picks=picked,
                self_gate=pred["self_gate"],selector=pred["selector"])


def plan(names,data):
    cases=[]
    for n in names:
        if n not in data["predicates"]:
            continue
        try:
            rows=[scene(n,data,p) for p in packs(data["predicates"][n])]
        except ERRORS as exc:
            data["failures"][n]=str(exc) or "missing_hand_scene"
            continue
        cases.extend(dict(s,owner=owner) for s in rows for owner in (1,2))
    require(len(set(map(digest,cases)))==len(cases),"duplicate_choice_scene")
    return cases
