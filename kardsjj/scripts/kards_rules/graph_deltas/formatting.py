"""Finite lowering of the visible FormatArgumentData integer aggregate.

Only literal templates with direct integral substitutions are accepted. Other
texts, localization, precision specifiers and nested argument structures must
be handled explicitly in another pass. The original client addresses survive.
"""
import re

from .. import bytecode
from ..bytecode import require

FIELD_OFFSETS=(0,6,1,5,3,2,4)
PLACEHOLDER=re.compile(r"\{([A-Za-z_][a-zA-Z0-9_]*)\}")


def _parts(source,keys):
    require(isinstance(source,str) and 0<len(source)<=256 and 0<len(keys)<=12, "format_length")
    parts = PLACEHOLDER.split(source)
    require(sorted(parts[1::2])==sorted(keys) and len(keys)==len(set(keys))
            and all(re.fullmatch(r"[a-zA-Z0-9_:+ \-]*",s) for s in parts[::2]),"format_fields")
    return parts


def _aggregate(fn, steps, block):
    records = [steps[r["bo"]] for r in block]
    require(len(records)==7 and all(r["op"]=="set" and r["dst"]=="" and r["dst_scope"] is None for r in block)
            and all(x[0]=="set" and x[1][0]=="struct_member" for x in records),"format_member_layout")
    member = records[0][1]
    ref = member[2]
    require(ref[0]=="var" and fn.types.get(ref[1])=="other" and ref[1] not in (*fn.inputs,*fn.outputs)
            and all(x[1]==("struct_member",(member[1][0]+delta,0),ref)
                    for x,delta in zip(records,FIELD_OFFSETS)), "format_member_sequence")
    values = [x[2] for x in records]
    require(values[0][0]=="const" and type(values[0][1]) is str and values[3][0]=="var"
            and values[2]==("text",0,None,[]) and all(values[j]==("const",0)
                and type(values[j][1]) is (float if j in (4,5) else int) for j in (1,4,5,6)),
            "format_noninteger")
    key = values[0][1]
    sources = [(pc,r) for pc,r in fn.steps.items() if r[:2]==("set",values[3])]
    require(len(sources)==1 and sources[0][0]<block[0]["bo"] and
            sources[0][1][2][:2]==("call",0x68) and len(sources[0][1][2][3])==1,"format_source")
    number = sources[0][1][2][3][0]
    require(number[0]=="var" and fn.types.get(number[1])=="num" and
            fn.types.get(values[3][1])=="other" and
            sum(node==values[3] for step in fn.steps.values() for node in bytecode.walk(step))==2,
            "format_integer_input")
    return dict(key=key,ref=ref,start=block[0]["bo"],integer=block[3]["bo"],converter=sources[0][0],
                addresses=[r["bo"] for r in block])


def normalize(fn,steps,rows):
    indices = [i for i,r in enumerate(rows) if steps[r["bo"]][0]=="set" and
               steps[r["bo"]][1][0]=="struct_member"]
    if not indices:
        return []
    require(fn.graph and len(indices)%7==0, "struct_writes_outside_graph")
    groups={}
    for start in indices[::7]:
        item=_aggregate(fn,steps,rows[start:start+7])
        require(item["ref"] not in groups,"reused_argument_instance")
        groups[item["ref"]]=item
    require([pc for g in groups.values() for pc in g["addresses"]]==[rows[i]["bo"] for i in indices],
            "noncontiguous_struct")
    by_pc={r["bo"]:r for r in rows}
    # One assignment block per record. No alternate entry or branch may skip a
    # member write, and the aggregate is used once in the make-array instruction.
    uses = [i for i,r in enumerate(rows) if steps[r["bo"]][0]=="set_array"
            and any(x in steps[r["bo"]][2] for x in groups)]
    require(len(uses)==1 and uses[0]+1<len(rows),"format_argument_array")
    pos = uses[0]
    array, call = rows[pos:pos+2]
    _,arr,refs = steps[array["bo"]]
    require(arr[0]=="var" and refs==list(groups) and len(array["values"])==len(refs)
            and all(sum(n==ref for stmt in fn.steps.values() for n in bytecode.walk(stmt))==8 for ref in refs)
            and sum(n==arr for stmt in fn.steps.values() for n in bytecode.walk(stmt))==2,"format_aliasing")
    format_pc=call["bo"]
    expr=steps[format_pc]
    require(expr[0]=="set" and expr[2][:2]==("call",0x68) and call["src"]["math"]=="Format"
            and len(expr[2][3])==2 and expr[2][3][1]==arr and call["src"]["args"][1]["var"]==array["dst"]
            and call["src"]["args"][1]["element_type"]=="Struct","format_operation")
    raw=expr[2][3][0]
    require(raw[0]=="text" and raw[1] in (1,2) and raw[3] and raw[3][0][0]=="const","format_template")
    fmt=raw[3][0][1]
    _parts(fmt,[g["key"] for g in groups.values()])
    start = min(g["converter"] for g in groups.values())
    require(not any(start<r["bo"]<=format_pc and r["op"] in ("jump","jumpIfNot","pushFlow","popFlow",
                "popFlowIfNot","return") or start<r.get("to",-1)<=format_pc for r in rows),"format_cross_entry")
    require(start < array["bo"] < format_pc and not any(
        start < pc <= format_pc and node[0] not in {"set","set_array","on","call"}
        or node[0] in {"jump","unless","push"} and start < node[1] <= format_pc
        for pc,node in steps.items()), "format_branch")
    records=[]
    for i,(ref,info) in enumerate(groups.items()):
        slot=array["values"][i]
        require(slot["scope"]=="local" and re.fullmatch("K2Node_MakeStruct_FormatArgumentData(_[0-9]+)?",slot["var"])
                and by_pc[info["converter"]]["src"]["math"]=="Conv_IntToInt64"
                and info["addresses"][-1]<array["bo"],"format_declaration")
        for j,pc in enumerate(info["addresses"]):
            # The same local that originally stored the aggregate now stores
            # its integer field. All six unused metadata writes are preserved
            # in distinct private temporaries with no read access.
            dst = ref if j==3 else ("var",(-pc-1,0))
            label = slot["var"] if j==3 else "__jj_field_"+str(pc)
            require(j==3 or (dst[1] not in fn.types and not any(n==dst for s in fn.steps.values()
                                                            for n in bytecode.walk(s))),"format_temporary_collision")
            steps[pc]=("set",dst,steps[pc][2])
            by_pc[pc].update(dst=label,dst_scope="local")
        records.append(dict(key=info["key"],slot=slot["var"],integer=info["integer"],
                            fields=info["addresses"],converter=info["converter"]))
    return [dict(kind="integer_format",routine=fn.index,pc=format_pc,start=start,array=array["bo"],
                 template=fmt,arguments=records)]


def lower(program,edits):
    for edit in edits:
        if edit["kind"]!="integer_format":
            continue
        records=edit["arguments"]
        keys={r["key"]:r["slot"] for r in records}
        parts=_parts(edit["template"],list(keys))
        require(all(not(edit["start"]<p<=edit["pc"]) for p in program["entrypoints"].values()),
                "format_wrapper_crosses_fields")
        positions={r["bo"]:r for r in program["steps"]}
        op = positions[edit["pc"]]
        require(op["src"]["math"]=="Format" and op["src"]["args"][0]=={"str":edit["template"]},
                "format_text_replaced")
        expr={"str":parts[0]}
        for key,tail in zip(parts[1::2],parts[2::2],strict=True):
            number={"math":"Conv_IntToString","args":[{"var":keys[key],"scope":"local"}]}
            expr={"math":"Concat_StrStr","args":[expr,number]}
            if tail:
                expr={"math":"Concat_StrStr","args":[expr,{"str":tail}]}
        op["src"]=expr
