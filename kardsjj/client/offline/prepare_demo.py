"""Offline build step for the supplied demo. Never run on user imports or during playback."""
import json
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

from . import ROOT, advance, describe, load, start
from ..library import Library
from ..record import dump, digest, normalize, require

OUTPUT=Path(__file__).with_name("demo-frames.z")

def build():
    pack=normalize(json.loads((ROOT/"replay-ui/public/samples/battle-japan-replay.kardsreplay").read_bytes()))
    require(not pack.get("issue") and len(pack["events"])==70,"示例已变化")
    cards=sorted((c for c in pack["initial"]["cards"] if c["side"]=="my"),key=lambda c:int(c["id"]))
    with TemporaryDirectory() as folder:
        lib=Library(folder)
        try:
            key=start(lib,"日本",422,cards=[c["key"] for c in cards],main="Japan",ally="USA")
            state=lib.current()[3]["initial"]
            require(digest(state)==digest(pack["initial"]),"示例初始局面不一致")
            frames=[]
            for i,e in enumerate(pack["events"]):
                packet=load(lib.db,key,i)
                matches=[j for j,a in enumerate(packet["legal"]) if describe(a,state,packet)==e["decision"]]
                require(len(matches)==1,f"第 {i+1} 步有歧义")
                play=packet["legal"][matches[0]]
                frames.append(dict(packet,actual=matches[0],frameHash=digest(state)))
                state=advance(lib.db,key,i,state,None,"复验",play)["state"]
                require(digest(state)==digest(e["state"]),f"第 {i+1} 步不一致")
        finally:
            lib.close()
    OUTPUT.write_bytes(zlib.compress(dump(frames).encode(),6))
    print(len(frames),"decisions checked")

if __name__=="__main__":
    build()
