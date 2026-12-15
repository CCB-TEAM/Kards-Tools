"""A pinned plaintext vector table in the local build, checked against the consumer and the kernel."""
import re
import struct

from .. import inventory
from ..bytecode import require
from ..storage import digest


TABLE="/Game/Structs/kreditCombinationsUSUnits.kreditCombinationsUSUnits"
FIELD="combos_4_561CC77D4BB75053570144B4E1CA91A4"
REFERENCE=("27198077",8675017898,10070,"788acd2fcd9041ee5f568523b7e84f3a8c4e0277fef7ffaac7327d9fa90603cf")


def parse(body):
    require(body[:14]==struct.pack("<HiII",768,-5,0,22) and body[-4:]==inventory.TAG,"table_header")
    pos=14
    rows={}
    labels=sorted(str(n) for n in range(3,25))
    for n in range(3,25):
        index,suffix,kind,size=struct.unpack_from("<IIHI",body,pos)
        require(index==labels.index(str(n)) and not suffix and kind==768 and 0<size<100,"table_row")
        pos+=14
        vectors=[]
        for _ in range(size):
            vector=struct.unpack_from("<3d",body,pos)
            pos+=24
            require(all(x.is_integer() and 1<=x<=n for x in vector) and sum(vector)==n,"table_budget")
            vectors.append(tuple(map(int,vector)))
        expected=[(i,j,n-i-j) for i in range(n-2,0,-1) for j in range(i,0,-1) if j>=n-i-j>=1]
        require(vectors==expected,"table_order_or_membership")
        rows[str(n)]=vectors
    require(pos+4==len(body),"table_trailing_fields")
    return rows


def inspect(manifest,home):
    build,offset,size,expected=REFERENCE
    require(inventory._build(manifest)==build,"unreviewed_vector_table_build")
    _,paths,package=inventory._paths(manifest)
    entries=[s.split("\t",1)[0] for s in paths.read_text("utf-8-sig").splitlines()]
    require(all(entries.count("kards/Content/Structs/kreditCombinationsUSUnits."+ext)==1
                for ext in ("uasset","uexp")),"undeclared_vector_table")
    with package.open("rb") as source:
        body=inventory._entry(source,offset,size)
    require(inventory._hash(body)==expected,"changed_vector_table")
    rows=parse(body)
    path=home/"KLink.Bot/Effects/Blueprint/LiveRuleTables.cs"
    code=path.read_text("utf-8-sig")
    require(code.count('"'+TABLE+'"')==1 and code.count('"'+FIELD+'"')==1,"unknown_kernel_table")
    old=re.findall(r'^\s*\["([0-9]+)"\] = (\[\[.+?\]\]),\s*$',code,flags=re.MULTILINE)
    require(len(old)==len(rows) and [k for k,_ in old]==list(rows),"missing_kernel_rows")
    for key,literal in old:
        rendered="["+", ".join("["+", ".join(f"{k}.0d" for k in vector)+"]" for vector in rows[key])+"]"
        require(rendered==literal,"vector_table_mismatch")
    return rows,dict(build=build,offset=offset,size=size,sha256=expected,rows=len(rows),
                     vectors=sum(map(len,rows.values())),rows_sha256=digest(rows),
                     field=FIELD,path=TABLE,identity_inferred=True,eligible=False)
