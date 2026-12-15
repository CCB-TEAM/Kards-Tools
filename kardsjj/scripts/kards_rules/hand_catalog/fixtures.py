"""Bind both reserve lists, recompile actually used inputs and audit isolated static queries."""
from collections import defaultdict

from .. import alignment, analysis, catalog_contexts, pool_spawns, pool_trials
from ..bytecode import require
from ..choice_sources import _driver as isolated, scenes, tags, verification
from ..choice_sources.evaluator import Query
from ..hand_targets import fixtures as selection
from ..selection_contexts import plans, queries
from ..storage import digest
from . import discard


PLAY=selection.PLAY
ANSWER=selection.ANSWER
ACTIVE="GetAllActiveStaticCards"
ERRORS=selection.ERRORS


def matches(row):
    return selection.matches(row) and ACTIVE in row.get("dependencies",())


def alternatives(rows,db,manifest):
    alternate,ordinary,differences=pool_spawns.fixtures.alternatives(rows,db,manifest)
    scopes=pool_trials._scopes(db)
    other={(s,r):[k for k in scopes[s,True] if r or not alternate["definitions"][k]["reserved"]]
           for s,r in scopes}
    require(all(other[pair]==ids for pair,ids in ordinary.items()),"inconsistent_pool_projection")
    return alternate,scopes,other,differences


def _stress(pg,scene,db,scopes,labels,proof):
    """A deterministic stress pair. Unknown tag names are never taken as verified labels."""
    unavailable=proof["unresolved"]
    if not unavailable:
        return None
    touched=proof["queries"]
    groups=[]
    for enabled in (False,True):
        values={tag:(cards | set(unavailable) if enabled else cards - set(unavailable)) if tag in touched else cards
                for tag,cards in labels["labels"].items()}
        result=Query(pg,scene,db,scopes,dict(labels=values,unknown=set())).evaluate()
        groups.append(dict(count=len(result["observed"]["names"]),sha256=digest(result["observed"])))
    return dict(unbound=unavailable,tags=sorted(touched),absent=groups[0],present=groups[1],
                changes_output=groups[0]!=groups[1],verified=False)


def _queries(seed,entries,rows,db,scopes,programs,home,manifest):
    tests=[c for n,pg in sorted(programs.items()) for c in scenes.cases(n,pg,db,seed)
           if not c["as_text"] and c["value"] is not False]
    legacy=tags.table(home)
    keys=sorted({k for q in legacy.values() for k in q})
    runs,token=isolated.invoke(home,seed,entries,tests,programs,keys)
    require(digest(runs[0]["tags"])==digest(runs[1]["tags"]),"different_tag_table")
    fields,summary=tags.audit(rows,manifest,legacy,runs[0]["tags"])
    labels=plans.labels(dict(tag_fields=fields),home)
    groups=defaultdict(lambda: dict(cases=[]))
    cache={}
    for scene,a,b in zip(tests,runs[0]["results"],runs[1]["results"],strict=True):
        key=scene["id"]
        pg=programs[key]
        proof=verification.check(pg,scene,db,scopes,labels,a,b)
        identity=digest([dict(scene,owner=1),proof["observed"],proof["unresolved"]])
        if identity not in cache:
            cache[identity]=_stress(pg,scene,db,scopes,labels,proof)
        proof["stress"]=cache[identity]
        groups[key]["cases"].append(proof)
    return dict(groups=dict(groups),labels=labels,tag_fields=fields,summary=summary,tag_sha256=digest(fields),
                isolated_sha256=digest(groups),driver_sha256=token)


def _marker(key,owner,location,slot):
    return dict(id=55+slot,name=key,owner=owner,location=location,slot=slot)


def scenes_for(name,shape,db,labels,rows,seed):
    cost=db["definitions"][name]["cost"]
    require(cost>0 and not shape.live and not shape.target and not shape.local and shape.catalog and not shape.effect,
            "unknown_selection_shape")
    witness=None
    if shape.board:
        witness=next(n for n in sorted(labels["labels"][shape.board]) if n not in labels["unknown"]
                     and rows[n]["compiled"] and rows[n]["static"]["trigger_count"]==0
                     and db["definitions"][n]["ordinary"] and db["definitions"][n]["is_unit"])
    if shape.deck:
        witness=pool_spawns.fixtures._target(rows,db,"infantry")
    for owner in (1,2):
        markers=[]
        if shape.deck:
            markers=[_marker(witness,owner,owner,i) for i in range(3)]
        elif shape.board:
            markers=[_marker(witness,owner,owner+4,1)]
        case=dict(id=name,owner=owner,faction="Britain",other="Japan",seed=seed,markers=markers,
                  credits=cost,flag=None,target=None,mode="normal",local=False,hand=False)
        yield dict(case,credits=cost-1,mode="insufficient",picks=[])
        for i in range(3):
            yield dict(case,picks=[i,(2-i)%3] if shape.loop else [i])
            if shape.deck:
                yield dict(case,picks=[i],markers=[],mode="empty_deck")
            if shape.faction:
                for faction in ("Japan","USA","Germany","Soviet"):
                    yield dict(case,picks=[i],faction=faction,other="Britain")


def _profile(name,pg):
    shape=plans.Shape.from_program(pg)
    require(not shape.effect,"special_dispatch")
    events={s["fn"] for s in pg["steps"] if s.get("fn")}
    need={"JSON_SetBool","PersistCustomFields","AddToTriggerQueue"}
    if shape.loop and need<=events:
        family="repeat"
    elif shape.faction and {"ChangeKreditCost","ChangeOperationCost"}<=events:
        family="discount"
    elif shape.deck and {"ChangeKreditCost","MoveCardToTopOfOwnersDeck","RandomIntFromRangeWithStream"}<=events:
        family="redirect"
    else:
        raise ValueError("unverified_reply_family")
    return shape,dict(family=family,selector=selection.OFFER,pc=shape.call["i"],entry=pg["entrypoints"][ANSWER],
                      play=pg["entrypoints"][PLAY],loop=shape.loop)


def prepare(names,rows,db,seed,helpers,home,manifest):
    index,_=alignment.load_index(home)
    programs,proofs,shapes,predicates,failures={},{},{},{},{}
    rows={k:dict(v,steam_build=db["build"]) for k,v in rows.items() if k in db["definitions"]}
    alternate,scopes,other,differences=alternatives(rows,db,manifest)

    def load(n):
        pg=analysis.recompile(rows[n],manifest,index,rows[n]["program_sha256"],proofs=proofs,helpers=helpers)
        programs[n]=pg
        return pg

    discard_names=[]
    for n in names:
        try:
            pg=load(n)
            if "GetChooseSpawnCards" not in pg.get("locals",{}):
                predicates[n]=discard.classify(pg,helpers)
                discard_names.append(n)
                continue
            shapes[n],predicates[n]=_profile(n,pg)
        except ERRORS as exc:
            failures[n]=str(exc) or "unknown_offer_type"
    groups=[]
    projected=pool_trials._checked(db)
    query_programs={k:programs[k] for k in shapes}
    trials=[]
    needed=set()
    if shapes:
        for pool,scope in ((db,scopes),(alternate,other)):
            entries=[dict(e,reserved=pool["definitions"][e["id"]]["reserved"]) for e in projected]
            ev=_queries(seed,entries,rows,pool,scope,query_programs,home,manifest)
            if not groups:
                for n,shape in shapes.items():
                    trials.extend(scenes_for(n,shape,db,ev["labels"],rows,seed))
            needed.update(plans.dependencies(pool,query_programs,ev,ev["labels"],trials))
            groups.append(ev)
        require(groups[0]["tag_sha256"]==groups[1]["tag_sha256"],"tag_projection_changed")
    predictions={}
    for n in discard_names:
        try:
            witness=pool_spawns.fixtures._target(rows,db,"infantry")
            pending=[]
            cost=db["definitions"][n]["cost"]
            for owner in (1,2):
                markers=[dict(id=55+i,name=witness,owner=owner,location=owner+2,slot=i+1) for i in range(2)]
                case=dict(id=n,owner=owner,faction="Japan",other="Britain",seed=seed,markers=markers,
                          flag=None,target=None,local=False,hand=True)
                pending.append(dict(case,credits=cost-1,picks=[],mode="insufficient"))
                for i,value in enumerate(dict.fromkeys((seed,*range(7)))):
                    scene=dict(case,credits=cost,seed=value,mode="normal",picks=[i%2])
                    answers=[discard.predict(programs[n],pool,scope,scene)
                             for pool,scope in ((db,scopes),(alternate,other))]
                    predictions[digest(scene)]=answers
                    needed.update(a["actions"][0]["key"] for a in answers)
                    pending.append(scene)
            needed.add(witness)
            trials.extend(pending)
        except ERRORS as exc:
            failures[n]=str(exc) or "unknown_discard_answer"
    for k in sorted(needed-programs.keys()):
        if rows[k]["compiled"]:
            load(k)
    entries,profiles,ir,issues=catalog_contexts._projection(db,rows,programs,rows)
    second=[dict(e,reserved=alternate["definitions"][e["id"]]["reserved"]) for e in entries]
    replays=[]
    for pool,scope,ev in zip((db,alternate),(scopes,other),groups):
        replay=queries.Replay(dict(pool,selection_profiles=profiles),programs,ev,ev["labels"])
        replay.scopes=scope
        replays.append(replay)
    projections=[dict(p,selection_profiles=profiles) for p in (db,alternate)]
    return dict(trials=trials,shapes=shapes,predicates=predicates,profiles=profiles,programs=programs,proofs=proofs,
                entries=entries,alternate=second,issues=issues,facets=groups,failures=failures,differences=differences,
                ir=ir,rows=rows,replays=replays,projections=projections,predictions=predictions)
