"""Personal tracker notebook. Never requests or stores game credentials."""
from functools import cache
import base64
import json
from pathlib import Path
import re
from uuid import uuid4

from .record import dump, require

NATIONS = "0123456789a"
ROOT = Path(__file__).resolve().parent
ART = ROOT.parent / "assets/collection"


@cache
def catalog():
    return json.loads((ROOT/"collection-data.json").read_text("utf8"))


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS deck_versions(
        key TEXT, version INTEGER, payload TEXT, saved TEXT,
        PRIMARY KEY(key,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS notebook(
        name TEXT PRIMARY KEY, version INTEGER, payload TEXT)""")


def validate(main, ally, counts):
    require(type(main) is int and 1<=main<=5 and type(ally) is int and
            1<=ally<=10 and main!=ally, "请分别选择主国和盟国")
    require(type(counts) is dict and len(counts)<=39, "卡组最多容纳 39 张牌")
    total = allies = 0
    for code,n in counts.items():
        c = catalog()["cards"].get(code)
        require(c, "有卡牌不在当前可组牌目录中")
        require(type(n) is int and 1<=n<=c["limit"], c["name"]+" 超出稀有度数量限制")
        nations = (c["nation"], c["exile"])
        if main not in nations:
            require(ally in nations, c["name"]+" 不属于当前主国或盟国")
            allies += n
        total += n
    require(total<=39, "总部外最多 39 张牌")
    require(allies<=12, "盟国最多 12 张牌")
    return total


def encode(main, ally, cards):
    if validate(main,ally,cards)!=39:
        return ""
    groups = ["".join(sorted(k for k,v in cards.items() if v==n)) for n in range(1,5)]
    return "%%"+str(main)+NATIONS[ally]+"|"+";".join(groups)


def _decode_counts(body):
    groups = body.split(";")
    require(1<=len(groups)<=4 and re.fullmatch("[0-9A-Za-z;]+",body),"卡组代码格式错误")
    counts = {}
    for n,group in enumerate(groups,1):
        require(len(group)%2==0,"卡组代码不完整")
        for i in range(0,len(group),2):
            code = group[i:i+2]
            require(code not in counts,"卡组代码含有重复的卡种")
            counts[code] = n
    return counts


def decode(text):
    require(isinstance(text,str) and len(text)<=16384, "请粘贴单份卡组代码")
    matches = re.findall(r"(?<![a-zA-Z0-9])(?:%%)?([1-5])([1-9aA])\|([^\s）)】\]]+)",text)
    require(len(matches)==1,"请粘贴一份 KARDS 卡组代码")
    m,a,body = matches[0]
    main,ally = int(m),NATIONS.index(a.lower())
    base,extended,tail = body.partition("~")
    counts = _decode_counts(base)
    require(validate(main,ally,counts)==39,"卡组码应含 39 张牌和一个总部")
    if extended:
        # The live API appends a second set of counts and a four-character tag.
        # They describe existing copies, never extra cards or proof of ownership.
        detail,_,tag = tail.partition("|")
        require(base.count(";")==detail.count(";")==3 and re.fullmatch("[0-9A-Za-z]{4}",tag),
                "卡组附加信息格式错误")
        require(all(n<=counts.get(code,0) for code,n in _decode_counts(detail).items()),
                "卡组附加信息与牌表不一致")
    return dict(main=main,ally=ally,cards=counts)


def read_note(db,name):
    row = db.execute("SELECT version,payload FROM notebook WHERE name=?",(name,)).fetchone()
    return {"version":row[0],"data":json.loads(row[1])} if row else {"version":0,"data":{}}


def write_note(db,name,note):
    note["version"] += 1
    db.execute("INSERT OR REPLACE INTO notebook VALUES (?,?,?)",(name,note["version"],dump(note["data"])))


def sync_inventory(db,data):
    # Keep the old screenshot notebook separate. Replace, never union, server snapshots.
    previous = read_note(db,"inventory")
    preview = read_note(db,"local-emotes")
    selected = {}
    for nation,server in data["equipped"].items():
        old = previous["data"].get("equipped",{}).get(nation)
        local = preview["data"].get(nation)
        selected[nation] = list(server)
        if old and local:
            for i,value in enumerate(local):
                if value!=old[i] and (not value or value in data["choices"][nation][i]):
                    selected[nation][i] = value
    previous["data"] = data
    preview["data"] = selected
    write_note(db,"inventory",previous)
    write_note(db,"local-emotes",preview)


def owned_cards(db):
    verified = read_note(db,"inventory")
    if verified["data"].get("unavailable"):
        return {}
    return verified["data"]["owned"] if verified["version"] else read_note(db,"owned")["data"]


def accept(db,proof):
    owned = read_note(db,"owned")
    for k,pair in proof.get("cards",{}).items():
        stored = owned["data"].setdefault(k,[None,None])
        for i,n in enumerate(pair):
            if n is not None:
                stored[i] = n
    if proof.get("cards"):
        write_note(db,"owned",owned)
    if "slots" in proof:
        nation = str(proof["nation"])
        note = read_note(db,"choices")
        choices = note["data"].setdefault(nation,[[] for _ in range(8)])
        equipped = read_note(db,"emotes")
        slots = equipped["data"].setdefault(nation,[""]*8)
        for i,text in enumerate(proof["slots"]):
            if text and text not in choices[i]:
                choices[i].append(text)
            if text and not slots[i]:
                slots[i] = text
        write_note(db,"choices",note)
        write_note(db,"emotes",equipped)


def amount(owned,key):
    return sum(n or 0 for n in owned.get(key,[]))


def decks(db, key=None):
    if key is None:
        rows = db.execute("""SELECT d.key,d.version,d.saved,d.payload FROM deck_versions d
            JOIN (SELECT key,max(version) version FROM deck_versions GROUP BY key)
            USING(key,version) ORDER BY d.rowid DESC""")
    else:
        rows = db.execute("SELECT key,version,saved,payload FROM deck_versions WHERE key=? ORDER BY version DESC",(key,))
    owned = owned_cards(db)
    result = []
    for k,v,t,p in rows:
        item = json.loads(p)
        missing = {c:n-amount(owned,c) for c,n in item["cards"].items() if n>amount(owned,c)}
        if missing:
            item["code"] = ""
        result.append(dict(key=k,version=v,saved=t,missing=missing,**item))
    return result


def snapshot(db):
    verified = read_note(db,"inventory")
    if verified["version"]:
        data = verified["data"]
        if data.get("unavailable"):
            return dict(decks=decks(db),owned=dict(version=verified["version"],data={}),
                        choices={},emotes=dict(version=0,data={}),unavailable=True)
        return dict(decks=decks(db),owned=dict(version=verified["version"],data=data["owned"]),
                    choices=data["choices"],emotes=read_note(db,"local-emotes"),
                    inventory=data["summary"],equipped=data["equipped"])
    return dict(decks=decks(db),owned=read_note(db,"owned"),choices=read_note(db,"choices")["data"],
                emotes=read_note(db,"emotes"))


def handle(db,a,pending):
    op = a["op"]
    if op=="collection-read":
        return dict(build=catalog()["build"],cards=catalog()["cards"],**snapshot(db))
    if op in ("collection-preview","collection-accept"):
        require(not read_note(db,"inventory")["version"],"此角色使用同步收藏，截图请在原有本机档案中记录")
    if op=="collection-preview":
        from .ownership import recognize
        proof = recognize(base64.b64decode(a["image"],validate=True),a["kind"])
        token = uuid4().hex
        pending.clear()
        pending[token] = proof
        return dict(token=token,**proof)
    if op=="collection-accept":
        proof = pending.pop(a["token"],None)
        require(proof,"预览已失效，请重新选择截图")
        skip = a.get("skip",[])
        require(isinstance(skip,list) and all(isinstance(s,str) for s in skip),"无效的记录选择")
        if "cards" in proof:
            proof["cards"] = {k:v for k,v in proof["cards"].items() if k not in skip}
            require(proof["cards"],"请至少勾选一种已确认的卡")
        else:
            proof["slots"] = [text if str(i) not in skip else "" for i,text in enumerate(proof["slots"])]
            require(any(proof["slots"]),"请至少勾选一条已确认的台词")
        accept(db,proof)
        return snapshot(db)
    if op=="collection-emotes":
        nation = str(a["nation"])
        verified = read_note(db,"inventory")["data"]
        require(not verified.get("unavailable"),"请先在账号后台重新读取收藏和表情")
        choices = (verified["choices"] if verified else read_note(db,"choices")["data"]).get(nation)
        slots = a["slots"]
        key = "local-emotes" if verified else "emotes"
        note = read_note(db,key)
        require(a.get("version")==note["version"],"请重新打开表情页")
        require(choices and isinstance(slots,list) and len(slots)==8 and
                all(isinstance(v,str) and (not v or v in choices[i]) for i,v in enumerate(slots)),
                "没有持有该表情的记录")
        note["data"][nation] = slots
        write_note(db,key,note)
        return snapshot(db)
    if op=="collection-decode":
        return decode(a["code"])
    if op=="collection-history":
        return {"decks":decks(db,a["key"])}
    if op=="collection-copy":
        current = decks(db,a["key"]) if isinstance(a["key"],str) else []
        require(current and current[0]["version"]==a.get("version"),"卡组已更新，请重新打开")
        require(current[0]["code"],"卡组未组满或未确认持有全部卡牌")
        return {"code":current[0]["code"]}
    if op in ("collection-save","collection-import"):
        title = a["title"]
        require(isinstance(title,str) and 1<=len(title.strip())<=40 and title.isprintable(),"请输入 1 到 40 字的卡组名称")
        prior = {}
        key = a.get("key")
        if key is None:
            key,version = uuid4().hex,0
        else:
            row = db.execute("SELECT version,payload FROM deck_versions WHERE key=? ORDER BY version DESC LIMIT 1",(key,)).fetchone()
            require(row and row[0]==a.get("version"),"卡组已有新版，请重新打开")
            version,previous = row[0],json.loads(row[1])
            require((a.get("main"),a.get("ally"))==(previous["main"],previous["ally"]),"不能更改已有卡组的主盟国")
            prior = previous["cards"]
        if op=="collection-import":
            require(not version,"导入只允许新建卡组")
            data = decode(a["code"])
            main,ally,cards = data["main"],data["ally"],data["cards"]
        else:
            main,ally,cards = a["main"],a["ally"],a["cards"]
            validate(main,ally,cards)
            owned = owned_cards(db)
            for k,n in cards.items():
                require(n<=max(amount(owned,k),prior.get(k,0)),
                        catalog()["cards"][k]["name"]+" 已超出持有数量")
        code = encode(main,ally,cards)
        payload = dict(title=title.strip(),main=main,ally=ally,cards=cards,code=code)
        db.execute("INSERT INTO deck_versions VALUES(?,?,?,datetime('now','localtime'))",
                   (key,version+1,dump(payload)))
        return {"decks":decks(db)}
    raise ValueError("未知的收藏操作")
