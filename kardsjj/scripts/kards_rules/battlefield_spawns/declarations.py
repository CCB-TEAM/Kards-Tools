"""Re-bind the numeric pin before the new flag, independently of the legacy slot spelling."""
from collections import Counter
from copy import deepcopy

from .. import analysis,bytecode,extra_signatures,helper_evidence,outputs
from ..bytecode import require
from ..storage import digest


SPAWN="SpawnCardOnBattlefield"
CIPHER="SetCardsSeenByCipher"


def signatures(manifest,helpers):
    body,source=helper_evidence.reviewed_export(manifest)
    require(helpers["source"]==source and helpers["spawn"]["wrappers"][SPAWN]==dict(
            routine=284,output_slot=10,added_bool_slot=11,forward_pc=297)
            and helpers["spawn"]["methods"]=={"false":3,"true":6},"unbound_spawn_declaration")
    shared=bytecode.decode(body)
    signature=helper_evidence._signature(shared[284])
    require(signature=="byte bool name num string_like bool num byte bool bool out:num bool",
            "changed_spawn_signature")
    # Do not choose one anonymous routine by order. Both candidates have the
    # same unassigned scalar output. Neither supplies a known return value.
    alternatives=[extra_signatures._output(f) for f in shared.values()
                  if helper_evidence._signature(f)=="num num byte out:num"]
    return {SPAWN:dict(signature=signature,routine=284,output_slot=10,flag_slot=11),
            CIPHER:dict(alternatives=alternatives,output_slot=3,routine=None,value_verified=False)}


def rebind(item,pg,manifest,hints,helpers,shared):
    routines=bytecode.decode(analysis.read_record(item,manifest))
    current,names,_=analysis.compile_current(item,routines,hints[item["id"]],helpers)
    require(digest(current["steps"])==digest(pg["steps"]),"changed_spawn_instructions")
    candidate=deepcopy(pg)
    sites=[]
    counts=Counter(outputs._uses(pg))
    for step in candidate["steps"]:
        fn=step.get("fn")
        if fn not in shared:
            continue
        pc=step["i"]
        index=shared[fn]["output_slot"]
        args=step["args"]
        slot=args[index]["var"]
        require(step["bo"]==pc and args[index]==dict(var=slot,scope="local")
                and slot not in pg.get("instance_defaults",{}) and
                all(slot not in fields for key in ("local_inputs","local_outputs")
                    for fields in pg.get(key,{}).values()),"not_an_ordinary_numeric_slot")
        matches=[]
        for f in routines.values():
            node=f.steps.get(pc)
            if not (node and node[0]=="on" and node[2][0]=="call" and names.name(node[2])==fn):
                continue
            raw=node[2][3]
            if len(raw)!=len(args) or raw[index][0]!="var":
                continue
            ref=raw[index][1]
            if names.locals.get((f.index,ref))==slot and f.types[ref]=="num":
                matches.append((f,ref,raw))
        (f,ref,raw),=matches
        uses=sum(x==("var",ref) for node in f.steps.values() for x in bytecode.walk(node))
        pins=[dict(param=index,slot=slot)]
        added=not step["outs"]
        if fn==SPAWN:
            require(len(args)==12 and args[11] in (dict(bool=True),dict(bool=False))
                    and raw[11]==("const",args[11]["bool"]) and type(raw[11][1]) is bool
                    and (added or step["outs"]==pins),"wrong_spawn_output")
            step["outs"]=pins
        else:
            candidates=shared[fn]["alternatives"]
            require(len(args)==4 and step["outs"]==pins and uses==counts[slot]==1 and candidates
                    and all(c["output_slot"]==3 and c["output_type"]=="num" and
                            c["structural_unassigned_return"] and not c["write_pcs"] and
                            not c["other_access_pcs"] for c in candidates),"unproven_cipher_return_use")
        sites.append(dict(fn=fn,pc=pc,slot=slot,param=index,body=f.index,added=added,
                          numeric=True,uses=uses,ref=list(ref)))
    require(any(s["fn"]==SPAWN for s in sites),"no_board_spawn")
    return candidate,sites
