"""A second interpreter for actual entry PCs, pool order, table rows and numeric dependencies."""
from hashlib import sha256

from ..bytecode import require
from ..choice_sources.evaluator import ARRAY,LIBRARY,_bool,_list,_number,_slot
from ..pool_spawns.predict import BATTLE,EVENT,PREDICATE,LIMIT,Generation
from . import tables


END="OnEndOfTurn"
DEATH="OnDestroyed"
TAG="CustomAbilityAdd"


class Replay(Generation):
    def __init__(self,pg,db,scopes,case,*,table,priority=()):
        super().__init__(pg,db,scopes,case,alpines={},priority=priority)
        self.event=case["event"]
        self.table=table
        self.lookup=[]
        self.tags=[]
        self.combo=[]
        if self.event!=EVENT:
            self.target=None
            self.self_card=(case["id"],31,self.owner,8 if self.event==DEATH else self.owner+4)

    def expr(self,x):
        if set(x)=={"float"}:
            require(type(x["float"]) in (float,int) and x["float"]==0,"unknown_float_literal")
            return 0.0
        op=x.get("math")
        if op in ("Clamp","Greater_IntInt","Conv_IntToString","Conv_StringToName","FTrunc",
                  "Conv_IntToDouble","EqualEqual_DoubleDouble"):
            vals=[self.expr(v) for v in x["args"]]
            if op=="Clamp":
                val,low,high=map(_number,vals)
                require((low,high)==(3,24),"unbound_table_limit")
                return min(high,max(low,val))
            if op=="Greater_IntInt":
                a,b=map(_number,vals)
                return a>b
            if op=="EqualEqual_DoubleDouble":
                a,b=vals
                require(type(a) is type(b) is float,"unknown_vector_component")
                return a==b
            val,=vals
            if op=="Conv_StringToName":
                require(type(val) is str and val in self.table,"unknown_row_name")
                return val
            if op=="FTrunc":
                require(type(val) is float and val.is_integer(),"not_an_integer_component")
                return int(val)
            return str(_number(val)) if op=="Conv_IntToString" else float(_number(val))
        if x.get("var")==tables.FIELD:
            row=self.expr(x["ctx"])
            require(set(x)=={"ctx","var"} and type(row) is dict and set(row)=={tables.FIELD},"wrong_row_member")
            return row[tables.FIELD]
        fn=x.get("call")
        if fn=="GetDataTableRowFromName":
            entry,key,output=x["args"]
            name=self.expr(key)
            require(entry==dict(obj=tables.TABLE) and name in self.table and _slot(output)[0]=="local"
                    and x["ctx"]==dict(obj="/Script/Engine.Default__DataTableFunctionLibrary"),"unbound_table")
            vectors=self.table[name]
            self.env[_slot(output)]={tables.FIELD:vectors}
            self.lookup.append(dict(key=name,slot=output["var"],vectors=vectors))
            return True
        if fn in ("Array_AddUnique","Array_Contains","Array_Add") and x["args"][0].get("element_type") in (
                "Struct","Int"):
            dest,item=x["args"]
            val=self.expr(item)
            require(x["ctx"]==ARRAY and _slot(dest)[0]=="local","array_receiver")
            if fn=="Array_Contains":
                return _number(val) in _list(self.env[_slot(dest)])
            arr=_list(self.env.setdefault(_slot(dest),[]))
            if fn=="Array_AddUnique":
                require(dest["element_type"]=="Int","unverified_unique_type")
                if _number(val) in arr:
                    return arr.index(val)
            elif dest["element_type"]=="Struct":
                require(type(val) is tuple and len(val)==3 and all(type(v) is int for v in val),"unknown_struct")
            else:
                _number(val)
            arr.append(val)
            return len(arr)-1
        return super().expr(x)

    def _call(self,fn,receiver,args,pc):
        if fn=="GetMaxKreditsBySide":
            require(receiver==LIBRARY and [self.expr(v) for v in args]==[self.owner],"unverified_maximum")
            return _number(self.scene["cap"])
        if fn=="IsLocatedOnBoard":
            require(receiver is None and not args,"unbound_board_check")
            return self.self_card[3] in (5,6,7)
        if fn=="IsSideActive":
            require(receiver is None and len(args)==1,"unbound_active_side")
            return _number(self.expr(args[0]))==(3-self.owner if self.scene["opposite"] else self.owner)
        if fn=="GetSupportLineLocationBySide":
            require(receiver==LIBRARY and [self.expr(v) for v in args]==[self.owner],"unknown_support_side")
            return self.owner+4
        if fn=="IsLocationFull":
            require(receiver==LIBRARY and self.event==DEATH and [self.expr(v) for v in args]==[self.owner+4],
                    "unknown_support_capacity")
            return False
        if fn=="IsGroundUnit":
            require(not args,"unknown_ground_test")
            return self._field(self.expr(receiver),"kind") in ("infantry","tank","artillery")
        return super()._call(fn,receiver,args,pc)

    def _execute(self,s):
        fn,args=s["fn"],s["args"]
        if fn=="BreakVector":
            vector=self.expr(args[0])
            pins=[_slot(v) for v in args[1:]]
            require(s["op"]=="math" and len(pins)==len(set(pins))==3 and all(k=="local" for k,_ in pins)
                    and s["outs"]==[dict(param=i,slot=k) for i,(_,k) in enumerate(pins,1)]
                    and type(vector) is tuple and len(vector)==3 and all(type(v) is int for v in vector),
                    "unknown_vector_slots")
            self.env.update(zip(pins,map(float,vector),strict=True))
        elif fn==TAG:
            label,uid,source,*modifiers=args
            require(self.event==DEATH and len(self.actions)==1 and s.get("recv")==LIBRARY and
                    self.expr(label)=="destruction" and self.expr(uid)==1001 and self.expr(source)==31
                    and modifiers[:3]==[dict(bool=False)]*3 and len(modifiers)==4 and
                    s["outs"]==[dict(param=6,slot=_slot(modifiers[3])[1])],"unbound_grant")
            self.tags.append(dict(fn=fn,index=s["i"],label=label["str"],id=1001,source=31,slot=modifiers[3]["var"]))
        elif fn in self.program.get("locals",{}) and self.program["local_outputs"][fn]==[]:
            require(not s["outs"] and s["op"]=="call" and "recv" not in s,"unknown_void_signature")
            values=[self.expr(v) for v in args]
            cards,combo=values
            require(all(c[1]==0 for c in _list(cards)) and type(combo) is tuple and
                    combo in self.lookup[-1]["vectors"],"unknown_combination")
            self.combo=list(combo)
            require(not self._invoke(fn,values),"unknown_void_result")
        else:
            super()._execute(s)
            if fn==BATTLE:
                require(s["outs"] and self.actions[-1]["declared"],"unbound_spawn_output")
                if self.event==DEATH:
                    # The fixture starts at turn one, with no earlier generated entities.
                    self.env[_slot(args[10])]=1001

    def _callback(self):
        """Run from the event entry, retaining its entry address and shared return."""
        steps=self.program["steps"]
        offsets={s["i"]:i for i,s in enumerate(steps)}
        require(steps[0]["op"]=="pushFlow" and len(offsets)==len(steps) and
                all(s["i"]==s["bo"] and ("to" not in s or s["to"] in offsets) for s in steps),"event_addresses")
        stack=[steps[0]["to"]]
        self.frame=EVENT
        self.frames.append([self.event,0])
        pc=offsets[self.program["entrypoints"][self.event]]
        while True:
            require(0<=pc<len(steps) and len(self.pcs)<LIMIT and len(stack)<64,"event_path_limit")
            step=steps[pc]
            self.pcs.append(step["i"])
            pc+=1
            op=step["op"]
            if op=="return":
                return
            if op=="pushFlow":
                stack.append(step["to"])
            elif op in ("popFlow","popFlowIfNot","jump","jumpIfNot"):
                if op.endswith("IfNot") and _bool(self.expr(step["cond"])):
                    continue
                pc=offsets[stack.pop() if op.startswith("pop") else step["to"]]
            elif op=="set":
                k=step["dst_scope"],step["dst"]
                require(k[0]=="local" or k in (("instance","tmpSide"),("instance","cardDestroyed")),
                        "unknown_event_write")
                self.env[k]=self.expr(step["src"])
            else:
                require(op in ("call","math"),"unknown_event_opcode")
                self._execute(step)

    def inspect(self,predicate=False):
        if predicate or self.event==EVENT:
            result=super().inspect(predicate)
        else:
            self._callback()
            blocked=self.scene["opposite"]==(self.event==END)
            require(len(self.draws)==len(self.actions)==int(not blocked) and
                    [c["key"] for c in self.actions]==[d["selected"] for d in self.draws] and
                    len(self.tags)==int(not blocked and self.event==DEATH),"unknown_event_result")
            result=dict(pcs=len(self.pcs),trace=sha256(self.pcs).hexdigest(),frames=self.frames,
                        reads=self.reads,flags=self.flags,draws=self.draws,ranges=self.ranges,actions=self.actions,
                        slots=self.slots,masked=self.guard_masks,allowed=None,end=self.state)
        if self.lookup:
            require(self.combo and len(self.draws)==3 and self.combo==[
                    self.database["definitions"][d["selected"]]["cost"] for d in self.draws],"combination_mismatch")
        if self.tags:
            tag,=self.tags
            idx=self.pcs.index(tag["index"])
            graph={s["i"]:s["op"] for s in self.program["steps"]}
            require(self.pcs.count(tag["index"])==1 and
                    [graph[pc] for pc in self.pcs[idx-1:idx+2]]==["popFlowIfNot","call","popFlow"],
                    "unverified_grant_branch")
            result["without_pin_trace"]=sha256(self.pcs[:idx]+self.pcs[idx+2:]).hexdigest()
        result.update(rows=self.lookup,combo=self.combo,tags=self.tags)
        return result
