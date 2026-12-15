"""Resolve source and candidate profiles, then predeclare both complete pool orders and the events."""
from copy import deepcopy

from .. import analysis,bytecode,catalog_contexts,pool_trials,static_evidence
from ..battlefield_spawns import declarations
from ..bytecode import require
from ..damage_contexts import fixtures as common
from ..name_evidence import _branch,_scope
from ..pool_spawns import fixtures as generators
from ..storage import digest
from ..turn_contexts.receipts import _static
from . import tables
from .predict import BATTLE,EVENT,END,DEATH,TAG,Replay


ERRORS=common.ERRORS
EVENTS=(EVENT,END,DEATH)
REQUIRED={BATTLE,"GetAllActiveStaticCards","GetRandomCard"}


def entries(row):
    uses=set(row.get("dependencies") or ())
    if not REQUIRED<=uses:
        return set()
    available=set(row.get("entries") or ())
    if EVENT in available and ({"DestroyCard","IsSameSideUnit","Map_Find"}<=uses
                                or {"GetDataTableRowFromName","BreakVector","Array_AddUnique"}<=uses):
        return {EVENT}
    if END in available and {"IsSideActive","IsLocatedOnBoard"}<=uses:
        return {END}
    if DEATH in available and {TAG,"GetOppositeSide","IsSideActive","IsGroundUnit"}<=uses:
        return {DEATH}
    return set()


def matches(row):
    return bool(entries(row))


def candidates(rows):
    return sorted(k for k,r in rows.items() if r.get("compiled") and r.get("official_id") and
                  r.get("grade")=="red" and not r.get("executable") and matches(r))


def _classify(item,pg,data,manifest,hints,helpers,shared):
    name=item["id"]
    event,=entries(item)
    select=pg["definition"]["selectTargetOnPlayedFromHand"]
    require(not pg["definition"].get("chooseOneOptionCount") and not pg["definition"]["waitForHandTarget"]
            and select==("CanPlayFromHand" in pg.get("locals",{})) and
            (event!=END or event in data["tags"][name]),"unbound_event_or_target")
    if event==EVENT and not select:
        family="budget"
        routines=bytecode.decode(analysis.read_record(item,manifest))
        current,names,_=analysis.compile_current(item,routines,hints[name],helpers)
        require(digest(current["locals"])==digest(pg["locals"]),"changed_nested_program")
        (local,step),=[(key,s) for key,body in pg["locals"].items() for s in body if s.get("fn")==BATTLE]
        pc=step["i"]
        slot=step["args"][10]["var"]
        require(step["args"][10]==dict(scope="local",var=slot) and step["args"][11]==dict(bool=True)
                and len(step["args"])==12 and step["outs"]==[dict(param=10,slot=slot)],"unbound_nested_pin")
        (f,node),=[(r,r.steps[pc][2]) for r in routines.values() if pc in r.steps and r.steps[pc][0]=="on"
                   and r.steps[pc][2][0]=="call" and names.name(r.steps[pc][2])==BATTLE]
        ref=node[3][10][1]
        require(node[3][10][0]=="var" and f.types[ref]=="num" and names.locals[f.index,ref]==slot
                and node[3][11]==("const",True) and sum(x==("var",ref) for raw in f.steps.values()
                for x in bytecode.walk(raw))==1,"unknown_nested_spawn_slot")
        site=dict(fn=BATTLE,pc=pc,slot=slot,param=10,body=f.index,local=local,added=False,numeric=True)
        candidate=pg
    else:
        family={EVENT:"replace",END:"turn",DEATH:"death"}[event]
        candidate,sites=declarations.rebind(item,pg,manifest,hints,helpers,shared)
        site,=sites
        if event==DEATH:
            step,=[s for s in pg["steps"] if s.get("fn")==TAG]
            pin,=step["outs"]
            require(step["args"][1]==dict(var=site["slot"],scope="local") and _static(
                    dict(fn=TAG,pc=step["i"],slot=pin["slot"],param=pin["param"]),
                    candidate,data["proofs"][name],helpers)=="bool","read_or_aliased_grant_result")
    return candidate,dict(event=event,family=family,entry=pg["entrypoints"][event],selected=select,site=site)


def scenes(n,pred,witness,seed):
    event=pred["event"]
    end=event==END
    for owner in (1,2):
        base=dict(id=n,owner=owner,event=event,opposite=event==DEATH,cap=12,
                  target=None if pred["family"]=="budget" else witness,
                  enemy=event!=EVENT,front=False,short=False,seed=seed)
        for i,value in enumerate(dict.fromkeys((seed,0,1,2,4,5))):
            yield dict(base,seed=value,front=pred["selected"] and i%2==1)
        if event==EVENT:
            yield dict(base,short=True)
            if pred["selected"]:
                yield dict(base,enemy=True)
            else:
                yield dict(base,cap=10)
        else:
            yield dict(base,opposite=end,enemy=not end)


def _predict(pg,db,scopes,scene,table):
    def replay(predicate):
        return Replay(pg,db,scopes,scene,table=table).inspect(predicate)
    gate=replay(True) if scene["target"] and scene["event"]==EVENT else None
    allowed=not scene["short"] and (gate is None or gate["allowed"])
    return gate,replay(False) if allowed else None


def _priority(records,rows,manifest,reference,helpers):
    """Exclude a single priority symbol using same-record ordering, plus an omission challenge."""
    keys={k for _,a,_,b in records for v in (a,b) for d in (v[1] or {}).get("draws",[])
          if not d["skip"] for k in d["input"]}
    if not keys:
        return {}
    origin,branch=_branch.review(manifest)
    require(origin==helpers["source"] and _branch.PRIORITY in branch["query_literals"],"unknown_priority_check")
    controls={}
    for k in sorted(keys):
        row=rows[k]
        profile=row["static"]
        if "119" not in profile["custom_name_indices"]:
            continue
        raw=analysis.read_record(row,manifest)
        info=static_evidence.parse_record(row,raw)
        words,_=_scope._layout(raw,row,info,bytecode.decode(raw))
        token=profile["custom_name_indices"]["119"]
        old=reference["live"][k]["customName1"]
        anchor,=[i for i,s in words.items() if s=="blueprinttype"]
        require(info["custom_name_indices"]==profile["custom_name_indices"] and token>anchor
                and _branch.PRIORITY.lower()<words[anchor] and old and ";" not in old
                and _branch.PRIORITY not in old,"unknown_priority_label")
        controls[k]=dict(token=token,anchor=anchor,legacy=old,known_label=False)
    return controls


def prepare(names,rows,db,manifest,home,hints,helpers,seed):
    scopes=pool_trials._scopes(db)
    other,alternate,differences=generators.alternatives(rows,db,manifest)
    require(alternate[False,True]==scopes[False,True],"alternate_pool_membership")
    reference=static_evidence.load_reference(home)
    shared=declarations.signatures(manifest,helpers)
    table,meta={},None
    wanted=any("GetDataTableRowFromName" in rows[n]["dependencies"] for n in names)
    if wanted:
        table,meta=tables.inspect(manifest,home)
    witness=generators._target({n:r for n,r in rows.items()
                                if (r.get("static") or {}).get("eligible_for_probe")},db,"infantry")
    original=common.prepare(names,rows,db,helpers,manifest,home)
    predicted,cases,failures,prepared={},{},{},{}
    dependencies=set(names)|{witness}
    ordered=[]
    for n in names:
        try:
            pg=original["programs"][n]
            candidate,pred=_classify(rows[n],pg,original,manifest,hints,helpers,shared)
            prepared[n]=candidate
            predicted[n]=pred
            for scene in scenes(n,pred,witness,seed):
                key=digest(scene)
                require(key not in cases,"duplicate_catalog_scene")
                primary=_predict(candidate,db,scopes,scene,table)
                client=_predict(candidate,other,alternate,scene,table)
                sensitivity=generators.compare(primary,client)
                dependencies.update(d["selected"] for source in (primary,client)
                                    for d in (source[1] or {}).get("draws",[]))
                cases[key]=(scene,primary,sensitivity,client)
                ordered.append(cases[key])
        except ERRORS as exc:
            failures[n]=str(exc) or "unknown_catalog_entry"
    programmed=[n for n in sorted(dependencies) if rows[n]["compiled"]]
    current=common.prepare(programmed,rows,db,helpers,manifest,home)
    programs=current["programs"]
    entries_,profiles,ir,issues=catalog_contexts._projection(db,rows,programs,rows)
    for n,p in prepared.items():
        require(digest(original["programs"][n])==digest(programs[n]),"changed_catalog_ir")
        ir[n]={k:v for k,v in p.items() if k!="definition"}
    priority=_priority(ordered,rows,manifest,reference,helpers)
    for n in sorted(dependencies):
        problems=set(issues[n])
        if n in programs and n in current["tags"] and n in ir:
            problems.discard("unknown_trigger_registration")
            if n in current["opaque"]:
                problems.discard("unknown_custom_name")
        if n not in profiles or "Covert" in (profiles.get(n) or {}).get("keywords",[]):
            problems.add("unknown_or_concealed_profile")
        if n not in names and (row:=rows[n]).get("is_data_only"):
            p=static_evidence.compare_record(row,analysis.read_record(row,manifest),reference)
            if (not p["reference_match"] or p["has_local_functions"] or not p["eligible_for_probe"]
                    or not all(digest(p[k])==digest(v) for k,v in row["static"].items())):
                problems.add("static_child_unconfirmed")
        issues[n]=sorted(problems)
    for e in entries_:
        n=e["id"]
        if n in dependencies:
            e.update(observers=current["tags"].get(n,[]))
            opaque=current["opaque"].get(n,{})
            if opaque:
                e.update(label_one=opaque.get("customName1"),label_two=opaque.get("customName2"))
        if n in priority:
            e.update(label_one=priority[n]["legacy"])
    client=[dict(e,reserved=other["definitions"][e["id"]]["reserved"]) for e in entries_]
    old=[]
    for e in entries_:
        key=e["id"]
        old.append(dict(e,observers=e.get("observers",[])+current["dormant"].get(key,[]),
                        label_one=None,label_two=None))
    return dict(entries=entries_,alternate=client,registration=old,issues=issues,predicates=predicted,ir=ir,
                current_ir={n:{k:v for k,v in pg.items() if k!="definition"} for n,pg in programs.items() if n in ir},
                cases=ordered,changes=differences,unavailable=failures,table=meta,witness=witness,
                priority=priority,tags=current["tags"],dormant=current["dormant"],opaque=current["opaque"])
