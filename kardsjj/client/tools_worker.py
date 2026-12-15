"""One request against a pinned Kards-Tools router, with no server or scheduler."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import sys

BASE = Path(__file__).resolve().parents[1]/"data/kardstool-local/console-v2"
DIGEST = "cd8cf0ba26355643ae1fdd7b6fd4cb91670852e9975edfd80372dfe05d1be3ee"
PATHS = {
    "GET": {"/status","/accounts","/current/overview","/current/inventory"},
    "POST": {"/current/claim-crate","/current/login-reward/claim","/current/claim-nation-reward",
             "/current/store/claim-free"},
}


def permitted(method,path):
    return path in PATHS.get(method,()) or (
        method=="POST" and re.fullmatch(r"/accounts/[A-Za-z0-9_-]{1,96}/refresh",path) is not None)


def player_scope(player_id):
    return hashlib.sha256(("kards-player-"+str(player_id)).encode()).hexdigest()[:32]


async def read_inventory(routes,expected):
    """Use the existing login for two self-only reads. No caller-supplied URLs or player IDs."""
    import httpx
    from kards_tools import kards_api
    settings=routes.load_vault().settings

    async def read(session,profile):
        player=profile.player_id
        if type(player) is not int or player<=0 or player_scope(player)!=expected:
            return {"status":409}
        async with httpx.AsyncClient(timeout=18,follow_redirects=False) as client:
            async def get(path):
                response=await client.get(kards_api.BASE_URL+path,
                    headers=kards_api._build_headers(settings,jwt=session))
                response.raise_for_status()
                return response.json()
            library,items=await asyncio.gather(get(f"/players/{player}/library"),get(f"/items/{player}"))
        if not isinstance(library.get("cards"),list) or not isinstance(items.get("items"),list) or not isinstance(items.get("equipped_items"),list):
            return {"status":502}
        if any(type(c.get("player_id")) is not int or c["player_id"]!=player for c in library["cards"]):
            return {"status":409}
        return {"status":200,"data":dict(scope=expected,
            cards=[[c["card_type"],c["count"],c["gold_card_count"]] for c in library["cards"]],
            items=[i["item_id"] for i in items["items"] if str(i["item_id"]).startswith("emote_")],
            equipped=[[e["faction"],e["slot"],e["item_id"]] for e in items["equipped_items"]
                      if str(e["slot"]).startswith("emote_")])}
    try:
        return await routes.run_with_session(*routes._require_current_credentials(),settings,read)
    except (httpx.HTTPError,kards_api.KardsApiError,ValueError,KeyError,TypeError,AttributeError):
        return {"status":503}


def restrict_offers(extract,selected):
    """The reviewed router forwards freeCurrencies to the currency retry logic.
    Keep only explicit zero-price items. Never allow retries in any currency.
    """
    def filtered(data):
        prices={}
        for group in [data.get("alwaysFeatured"),*(data.get("groups") or [])]:
            if not isinstance(group,dict):
                continue
            for row in group.get("offers") or []:
                if not isinstance(row,dict):
                    continue
                key=row.get("offerId")
                amounts=[row[n] for n in ("gold","diamonds","real") if row.get(n) is not None]
                prices[key]=key not in prices and bool(amounts) and all(
                    type(v) in (float,int) and v==0 for v in amounts)
        rows=[o for o in extract(data) if prices.get(o.get("offerId"))]
        if selected is None:
            return rows
        return [dict(o,freeCurrencies=[]) for o in rows
                if o.get("claimable") is True and o.get("offerId")==selected]
    return filtered


def router_app():
    root = BASE/"kards_tools"
    data = b"".join(p.name.encode()+b"\0"+p.read_bytes().replace(b"\r\n",b"\n")
                    for p in sorted(root.glob("*.py")))
    if hashlib.sha256(data).hexdigest()!=DIGEST:
        raise ValueError("unexpected Kards-Tools version")
    os.environ["KARDS_TOOLS_DATA_DIR"] = str(Path(os.environ["LOCALAPPDATA"])/"KardsJJ"/"tools-v2")
    sys.path.insert(0,str(BASE))
    from fastapi import FastAPI
    from kards_tools import routes
    from kards_tools import __version__
    if __version__!="2.0.0":
        raise ValueError("unexpected backend")
    routes.extract_free_offers=restrict_offers(routes.extract_free_offers,None)
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    app.include_router(routes.router)
    return app,routes


async def execute(app,routes,msg):
    import httpx
    method,path=msg["method"],msg["path"]
    if not permitted(method,path):
        return {"status":403}
    body=msg.get("body")
    if path=="/current/store/claim-free":
        selected=body["offerId"]
        if type(selected) is not int or selected<=0:
            return {"status":400}
        routes.extract_free_offers=restrict_offers(routes.extract_free_offers,selected)
        body=None  # only the route that re-fetches the live store accepts this
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://localhost") as api:
        if path=="/current/inventory" or (path.startswith("/current/") and method=="POST"):
            check=await api.get("/api/status")
            if check.status_code!=200 or check.json()["registry"].get("deviceIdHash")!=msg.get("current") or not msg.get("current"):
                return {"status":409}
        if path=="/current/inventory":
            if body is not None or msg.get("query") or not msg.get("scope"):
                return {"status":400}
            return await read_inventory(routes,msg["scope"])
        response=await api.request(method,"/api"+path,params=msg.get("query"),json=body)
        if response.status_code!=200:
            return {"status":response.status_code}
        result=response.json()
        if method=="POST" and path.startswith("/current/"):
            if not isinstance(result,dict) or result.get("success") is False or result.get("ok") is False or result.get("error"):
                return {"status":502}
            result={"claimed":result.get("claimed",0)} if path.endswith("claim-free") else {"ok":True}
        return {"status":200,"data":result}


if __name__=="__main__":
    # Only these routes are invoked on demand. No app lifespan, command execution
    # from the request, logging of responses, or binding another TCP port.
    try:
        app,routes=router_app()
        msg=json.loads(sys.stdin.buffer.read())
        result=asyncio.run(execute(app,routes,msg))
        sys.stdout.buffer.write(json.dumps(result,ensure_ascii=True,allow_nan=False).encode())
    except Exception:
        sys.stdout.buffer.write(b'{"status":503}')
