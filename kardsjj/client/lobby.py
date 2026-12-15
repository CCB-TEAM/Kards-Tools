"""The game request identifies a saved revision, never a client-supplied card list."""
from contextlib import nullcontext
from functools import lru_cache

from . import collection, offline
from .offline import train
from .record import require

NATIONS = ("", "德国", "英国", "日本", "苏联", "美国", "法国", "意大利", "波兰", "芬兰", "澳新军团")
FACTIONS = ("", "Germany", "Britain", "Japan", "Soviet", "USA", "France", "Italy", "Poland", "Finland", "Anzac")
MODES = ("ranked", "casual", "classic")

@lru_cache(maxsize=1)
def definitions():
    return {c["import_id"]: c["id"] for c in offline.catalog().values() if c["import_id"]}

def inspect(d):
    total = collection.validate(d["main"], d["ally"], d["cards"])
    reserve = sum(n for k,n in d["cards"].items() if collection.catalog()["cards"][k]["reserve"])
    missing = sum(d["missing"].values())
    reason = (f"缺少或未核实 {missing} 张" if missing else
              f"当前 {total} / 39 张" if total != 39 else
              "缺少对应的本机规则" if d["cards"].keys() - definitions().keys() else "")
    return dict(key=d["key"], title=d["title"], version=d["version"], main=d["main"],
                nation=NATIONS[d["main"]], ally=NATIONS[d["ally"]], total=total,
                reserve=reserve, reason=reason)

def ledger(lib, scope):
    return lib.tools.ledger(scope) if scope is not None else nullcontext(lib.db)

def profile_for(model):
    profile={k:model[k] for k in ("version","played","test","updates")} if model else None
    if profile:
        profile.update(rounds=model.get("rounds",0))
    return profile

def list_decks(lib, scope):
    with ledger(lib, scope) as db:
        decks = [inspect(d) for d in collection.decks(db)]
    return dict(books=lib.tools.books(), decks=decks, strategy=profile_for(train.read()),
                jpStrategy=profile_for(train.selected(train.JP_MODEL)))

def start(lib, request):
    model=None
    lab="preset" in request
    if lab:
        require(request["preset"]=="jp-pl" and not any(k in request for k in
                ("deck","code","cards","scope","nation","version","queue","battleCode")),"仅支持固定的本机测试牌组")
    if request.get("trained") is True:
        model=train.selected(train.JP_MODEL) if lab else train.read()
        require(model and model["played"]==request.get("episodes") and model.get("rounds",0)==request.get("rounds",0),
                "训练策略已更新，请重新打开对战大厅")
    if lab:
        opening=train.setup(train.JP_CODE.read_text("utf-8-sig"))
        return offline.start(lib,"日本",cards=opening["left_deck"],queue="training",title="日波自残",
                             main="Japan",ally="Poland",model=model,opponent="英国")
    if "deck" not in request:
        require(not any(k in request for k in ("scope","version","queue")), "请选择保存的卡组")
        return offline.start(lib, request.get("nation"),model=model)
    with ledger(lib, request.get("scope")) as db:
        d = next((d for d in collection.decks(db) if d["key"] == request["deck"]), None)
        require(d, "当前档案中没有这套卡组")
        require(type(request.get("version")) is int and d["version"] == request["version"],
                "卡组已更新，请重新打开大厅")
        info = inspect(d)
        require(not info["reason"], info["reason"])
        queue = request.get("queue")
        require(queue in MODES, "请选择练习模式")
        require(not info["reserve"] or queue == "classic", "携带预备卡只能进入经典")
        ids = [definitions()[k] for k,n in sorted(d["cards"].items()) for _ in range(n)]
        return offline.start(lib, info["nation"], cards=ids, queue=queue, title=d["title"],
                             version=d["version"], main=FACTIONS[d["main"]], ally=FACTIONS[d["ally"]],model=model)
