"""Re-align separate event blocks only when wrappers and all graph edges agree."""
from copy import deepcopy

from .. import alignment, bytecode, compiler
from ..bytecode import require

EVENT_SHAPES = {"OnPlayedFromHand":["object","object"],"OnStartOfTurn":["num"]}


def _wrapper_order(routines, graph):
    wrappers = sorted((f for f in routines.values() if f.wrapper),key=lambda f:f.local_name)
    require(len(wrappers)==len(EVENT_SHAPES) and all(f.local_name and f.parent<0 and
        f.wrapper[0]==graph.index and not f.outputs for f in wrappers),"entry_wrapper_inventory")
    result={}
    for (name,types),f in zip(sorted(EVENT_SHAPES.items()),wrappers,strict=True):
        copies=[n for n in f.steps.values() if n[0]=="save"]
        require([f.types[s] for s in f.inputs]==types==[graph.types[n[1]] for n in copies]
                and [n[2] for n in copies]==[("var",v) for v in f.inputs],"entry_wrapper_signature")
        result[name]=f.wrapper[1]
    slots = [n[1] for w in wrappers for n in w.steps.values() if n[0]=="save"]
    require(len(slots)==len(set(slots)) and len(set(result.values()))==len(EVENT_SHAPES),
            "aliased_event_inputs")
    return result


def _check_bindings(routines,graph,entries,names):
    expected = {"OnStartOfTurn":["K2Node_Event_turnnumber"],
                "OnPlayedFromHand":["K2Node_Event_targetCard",None]}
    for fn in (f for f in routines.values() if f.wrapper):
        event = next(name for name,pc in entries.items() if pc==fn.wrapper[1])
        lower = entries[event]
        upper = min([pc for pc in entries.values() if pc>lower] or [max(graph.steps)+1])
        slots = [n[1] for n in fn.steps.values() if n[0]=="save"]
        for slot,label in zip(slots,expected[event],strict=True):
            uses = [pc for pc,node in graph.steps.items() if ("var",slot) in bytecode.walk(node)]
            require((not uses or (label and names.locals.get((graph.index,slot))==label))
                    and all(lower<=pc<upper for pc in uses), "unexpected_event_input")
            if event=="OnStartOfTurn":
                require(uses, "turn_input_missing")


def _variables(node):
    if isinstance(node,list):
        for item in node:
            yield from _variables(item)
    elif isinstance(node,dict):
        if node.get("scope")=="local" and node.get("var"):
            yield node["var"]
        for item in node.values():
            yield from _variables(item)


def _pure_pair(rows):
    """Order independent Boolean writes by their use in a commutative conjunction."""
    left,right,join=rows
    require(all(s["op"]=="set" and s["dst_scope"]=="local" for s in rows)
            and len({s["dst"] for s in rows})==3
            and left["src"]["math"]=="EqualEqual_IntInt" and right["src"]["math"]=="Greater_IntInt"
            and join["src"]["math"]=="BooleanAND"
            and [x.get("var") for x in join["src"]["args"]]==[right["dst"],left["dst"]]
            and not any(v.get("var") in (left["dst"],right["dst"]) or not set(v)<={"var","scope","int"}
                        for s in (left,right) for v in s["src"]["args"]), "dependent_predicates")
    return right,left,join


def realign(item,routines,reference):
    # Compile the new graph's complete address space, not the old optional tail.
    # Two inherited wrappers must identify the *same* two event shapes. Restrict
    # this case to a conditional block absent from all current paths.
    graph, = [f for f in routines.values() if f.graph]
    require(reference["entrypoints"].keys()==EVENT_SHAPES.keys(),"event_types_changed")
    entries=_wrapper_order(routines,graph)
    order = sorted(entries,key=entries.get)
    template = deepcopy(reference)
    old, prior = template["steps"],template["entrypoints"]
    pcs = [p for p,s in graph.steps.items() if s[0]!="dispatch"]
    require(order==["OnStartOfTurn","OnPlayedFromHand"] and sorted(prior,key=prior.get)==order[::-1]
            and old[0]["bo"]==min(prior.values()) and pcs[0]==min(entries.values())
            and len(pcs)==len(old)-4 and [x["op"] for x in old[-2:]]==["return"]*2
            and [graph.steps[p] for p in pcs[-2:]]==[("return",("const",None)),("end",)],
            "block_order_or_tail")
    start=next(i for i,r in enumerate(old) if r["bo"]==prior[order[0]])
    old_end=old[-2]["bo"]
    turn=old[start:-2]
    play=old[:start]
    require(len(play)>5 and len(turn)>4 and len(turn)+1==pcs.index(entries[order[1]])
            and all(r["op"]=="call" for r in play[:-5])
            and all(r.get("to",old_end)==old_end for r in old)
            and all(r["op"] in ("set","call","jumpIfNot") for r in turn),"entry_would_cross")
    query,comparison,branch,effect,exit_step=play[-5:]
    require([s["op"] for s in play[-5:]]==["call","set","jumpIfNot","call","jump"]
            and query["fn"]=="GetKreditsBySide" and len(query["outs"])==1
            and comparison["src"]=={"math":"EqualEqual_IntInt",
                "args":[{"var":query["outs"][0]["slot"],"scope":"local"},{"int":0}]}
            and branch["cond"]=={"var":comparison["dst"],"scope":"local"} and effect["fn"],
            "unconfirmed_previous_guard")
    turn[1:4]=_pure_pair(turn[1:4])
    rebuilt=turn+[exit_step]+play[:-5]+old[-2:]
    removed = {query["outs"][0]["slot"],comparison["dst"],
               *(out["slot"] for out in effect.get("outs",[]))}
    require(not removed.intersection(_variables(rebuilt)), "retained_stale_read")
    moves=[]
    for pc,row in zip(pcs,rebuilt,strict=True):
        moves.append([row["bo"],pc])
        row.update(bo=pc,i=pc)
        if "to" in row:
            row["to"]=pcs[-2]
    require(graph.steps[pcs[len(turn)]]==("jump",pcs[-2]),"missing_exit_between_events")
    template.update(entrypoints=entries,steps=rebuilt)
    names=alignment.align(routines,template)
    _check_bindings(routines,graph,entries,names)
    program=compiler.emit(item,routines,names,template)
    require([s["bo"] for s in program["steps"]]==pcs and all(
        s["op"]=="call" for s in program["steps"][len(turn)+1:-2]),"unbound_hand_body")
    names.current_recovery=[dict(kind="event_blocks",routine=graph.index,pc=entries["OnPlayedFromHand"],
        entries=entries,previous=dict(prior),mapping=moves,omitted=[query["fn"],effect["fn"]],
        comparisons=[turn[1]["bo"],turn[2]["bo"]],join=turn[3]["bo"])]
    names.reasons.append("本机入口顺序及判断顺序发生变化。旧版的费用判断和附带效果不在当前指令中，未沿用")
    return program,names,[]
