"""Generate one real local match plus the two independent replay analyses."""
from pathlib import Path
from tempfile import TemporaryDirectory
import zlib

from . import load, start
from .. import forecast
from ..library import Library
from ..record import dump, require

OUTPUT=Path(__file__).with_name("strategy-demo.z")

def build():
    with TemporaryDirectory() as folder:
        lib=Library(folder)
        try:
            with lib.db:
                key=start(lib,"德国",333)
            v=lib.request({})
            v=lib.request(dict(op="mode",id=key,rev=v["rev"],mode="public"))
            packets=[]
            reports=[]
            for i in range(180):
                if v["state"]["winner"]:
                    break
                packet=load(lib.db,key,i)
                packets.append(packet)
                request=dict(id=key,rev=v["rev"],cursor=i,mode="public")
                pair={}
                if v.get("canForecast"):
                    pair["public"]=lib.request(dict(request,op="forecast"))
                # Complete the real public decision before computing the full-information counterfactual.
                v=lib.request(dict(request,op="local-ai",useForecast=v.get("canForecast",False)))
                state=lib.current()[3]["events"][i-1]["state"] if i else lib.current()[3]["initial"]
                pair["full"]=dict(forecast.calculate(packet,state,"full",[],12),target=12)
                reports.append(pair)
                print(i,[(mode,r["rows"][0]["rate"],r["rows"][-1]["rate"]) for mode,r in pair.items()],flush=True)
            require(v["state"]["winner"],"示例未结束")
            pack=lib.current()[3]
            pack["title"]="胜率对比 · 德国 对 英国"
            data=dict(version=forecast.VERSION,pack=pack,frames=packets,reports=reports)
            OUTPUT.write_bytes(zlib.compress(dump(data).encode(),6))
        finally:
            lib.close()

if __name__=="__main__":
    build()
