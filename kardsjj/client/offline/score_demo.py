"""Build a reproducible starter cache for the bundled offline replay only."""
import zlib
from pathlib import Path

from .. import forecast, offline
from ..record import dump

OUTPUT=Path(__file__).with_name("demo-scores.z")

def build():
    frames=forecast.demo()
    summaries=[]
    for i,frame in enumerate(frames):
        state=offline.project(frame)
        pair={}
        for mode in forecast.MODES:
            if mode=="public" and state["active"]!="my":
                continue
            report=forecast.calculate(frame,state,mode,frames[0]["roster"],12)
            report["target"]=12
            rows=report["rows"]
            print(i,mode,len(rows),report["samples"],sum(r["completed"] for r in rows),
                  sum(r["failed"] for r in rows),sum(r["limited"] for r in rows),report["best"],flush=True)
            pair[mode]=report
        summaries.append(pair)
    OUTPUT.write_bytes(zlib.compress(dump(summaries).encode(),6))

if __name__=="__main__":
    build()
