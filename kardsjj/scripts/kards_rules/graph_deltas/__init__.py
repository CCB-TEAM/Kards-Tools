"""Small lossless corrections when old labels omit a visible client assignment.

Each rewrite is private to one alignment. No unknown target, reference step,
arbitrary old method body or changed jump is inserted into an executable path.
"""
from copy import deepcopy
from dataclasses import replace

from .. import alignment, bytecode, compiler, field_evidence, revision
from ..bytecode import require

from . import formatting, blocks


def _scope(fn, template):
    addresses = [p for p,raw in fn.steps.items() if raw[0]!="dispatch"]
    if fn.graph:
        rows = template["steps"]
        return (None,rows) if addresses==[x["bo"] for x in rows] else (None,[])
    matches = [(k,rows) for k,rows in template.get("locals",{}).items()
               if addresses==[x["bo"] for x in rows]]
    return matches[0] if len(matches)==1 else (None,[])


def _self(fn, steps, rows, pos):
    rec = rows[pos]
    pc = rec["bo"]
    _,dst,expr = steps[pc]
    require(rec["dst"]=="" and rec["dst_scope"]=="instance" and dst[0]=="on"
            and dst[1]==("self",) and dst[2][0]=="member" and expr[0]=="var"
            and fn.types[expr[1]]=="object","self_destination")
    # A distinct write to another object must never be redirected to self.
    require(pos+1<len(rows),"no_readback")
    read = rows[pos+1]
    address = read["bo"]
    node = steps[address]
    require(node[0]=="on" and node[2][0]=="call" and read["op"]=="call"
            and sum(x==dst for x in node[2][3])==1,"self_field_not_read")
    names=alignment.Symbols()
    alignment._match_value(fn.index,node,read,names)
    label = names.members[dst[2][1:]]
    require(label and not any(x==("member",dst[2][1]) for x in bytecode.walk(expr)),
            "destination_missing")
    steps[pc] = ("set",dst[2],expr)
    rec["dst"]=label
    return dict(kind="self_destination",routine=fn.index,pc=pc,member=dst[2][1],label=label,read=address)


def _zero_vector(fn, steps, rec):
    pc = rec["bo"]
    _,dst,expr = steps[pc]
    require(dst[0]=="var" and dst[1] in fn.outputs and fn.types.get(dst[1])=="other"
            and expr[0]=="vector" and len(expr[2])==3 and all(type(v) is float and v==0. for v in expr[2])
            and rec["src"]=={"struct":"/Script/CoreUObject.Vector","array":[{"float":0.}]*3},
            "not_zero_vector")
    # The kernel's BreakVector consumes a three-value IList. Passing a struct
    # name string would instead make the engine silently synthesize all zeroes.
    require(all(type(x["float"]) is float for x in rec["src"]["array"]),"vector_type")
    steps[pc]=("set_array",dst,[("const",n) for n in expr[2]])
    rec.update(op="setArray",values=rec.pop("src")["array"])
    return dict(kind="vector_literal",routine=fn.index,pc=pc,components=list(expr[2]))


def _assigned_returns(steps, writes, exits):
    """Every reachable path must assign the boolean before returning."""
    order = sorted(steps)
    require(order and order[0] == 0, "return_entry")
    following = dict(zip(order, order[1:]))
    work, seen, finished = [(0, False)], set(), set()
    while work:
        pc, ready = work.pop()
        if (pc, ready) in seen:
            continue
        seen.add((pc, ready))
        op = steps[pc][0]
        if op == "return":
            require(ready, "uninitialized_return")
            finished.add(pc)
            continue
        require(op in {"set", "call", "on", "jump", "unless"}, "indirect_return_control")
        if op in ("jump", "unless"):
            target = steps[pc][1]
            require(target in steps and target > pc, "return_control_cycle")
            work.append((target, ready))
        if op != "jump":
            require(pc in following, "unterminated_return")
            work.append((following[pc], ready or pc in writes))
    require(finished == set(exits) and set(writes) <= {pc for pc, _ in seen}, "unreachable_return")


def _return_slot(fn, template, name, rows, routines):
    if (not name or fn.inputs or len(fn.outputs)!=1 or fn.types.get(fn.outputs[0])!="bool"
            or template.get("local_outputs",{}).get(name)!=[]):
        return []
    exits = [pc for pc,node in fn.steps.items() if node[0]=="return"]
    require(exits and all(fn.steps[p]==("return",("var",fn.outputs[0])) for p in exits),
            "return_not_direct")
    writes=[r for r in rows if fn.steps[r["bo"]][:2]==("set",("var",fn.outputs[0]))]
    require(writes and all(r["dst_scope"]=="local" and r["dst"]=="ReturnValue"
        and fn.steps[r["bo"]][2][0]=="const" and type(fn.steps[r["bo"]][2][1]) is bool for r in writes),
        "bool_return_writes")
    _assigned_returns(fn.steps, {r["bo"] for r in writes}, exits)
    reads=[]
    for caller,pc,call,_,target in field_evidence.call_sites(routines,bytecode.class_names(routines)):
        if target!=fn.index:
            continue
        instr=routines[caller].steps[pc]
        require(instr[0]=="set" and instr[2]==call and call[3]==[] and instr[1][0]=="var"
                and routines[caller].types[instr[1][1]]=="bool", "return_mismatched_consumer")
        reads.append([caller,pc])
    require(reads, "return_no_consumer")
    template["local_outputs"][name]=["ReturnValue"]
    return [dict(kind="return_slot",routine=fn.index,pc=exits[0],label=name,
                 writes=[r["bo"] for r in writes],reads=reads)]


def _empty(fn,routines):
    # Some exports retain an unreferenced local function containing nothing
    # except an explicit void return and the end opcode. Keep it in the audit.
    if not (fn.parent==0 and fn.size==fn.compiled==3 and not fn.graph and not fn.wrapper
            and not fn.inputs and not fn.outputs and not fn.types
            and fn.steps=={0:("return",("const",None)),2:("end",)}):
        return False
    if any(t==fn.index for _,_,_,_,t in field_evidence.call_sites(routines,bytecode.class_names(routines))):
        return False
    return not any(n[0] in ("bind","delegate","multicast") for f in routines.values()
                   for expr in f.steps.values() for n in bytecode.walk(expr))


def match(item,routines,reference,helpers):
    require(reference and helpers.get("status")=="inferred" and bytecode.class_names(routines)
            and helpers.get("source", {}).get("steam_build")==revision.BASE
            and item.get("steam_build",revision.BASE)==revision.BASE
            and all(not f.issue for f in routines.values()), "unreviewed_delta")
    template = deepcopy(reference)
    bodies = dict(routines)
    edits = []
    extras = sum(not f.graph and not f.wrapper for f in routines.values()) - len(template.get("locals",{}))
    detached = []
    if extras:
        require(extras==1, "unexpected_routines")
        possible=[f.index for f in routines.values() if _empty(f,routines)]
        require(len(possible)==1,"nonempty_extra_body")
        del bodies[possible[0]]
        detached.append(possible[0])
        edits.append(dict(kind="unreferenced_empty_body",routine=possible[0],pc=0))
    for idx,fn in list(bodies.items()):
        if fn.wrapper:
            continue
        name,rows = _scope(fn,template)
        if not rows:
            continue
        steps = dict(fn.steps)
        for pos,rec in enumerate(rows):
            node = steps[rec["bo"]]
            if node[0]!="set":
                continue
            if node[1][0]=="on":
                edits.append(_self(fn,steps,rows,pos))
            if node[2][0]=="vector":
                edits.append(_zero_vector(fn,steps,rec))
        edits.extend(_return_slot(fn,template,name,rows,routines))
        edits.extend(formatting.normalize(fn,steps,rows))
        bodies[idx]=replace(fn,steps=steps)
    if not edits:
        return blocks.realign(item,routines,reference)
    program,names,changes=compiler._compile_complete(item,bodies,template,helpers)
    names.detached.extend(detached)
    formatting.lower(program,edits)
    require(all(s.get("dst","nonassignment") for body in [program["steps"],*program.get("locals",{}).values()]
                for s in body), "empty_destination")
    names.current_recovery = edits
    names.reasons.append("旧参照的字段或返回标签缺失。根据本地写入、读取和控制流补充，仅作离线候选")
    return program,names,changes
