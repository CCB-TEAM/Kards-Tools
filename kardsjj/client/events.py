"""Read public event notices only on request. No player data, sign-up or cookies."""
from datetime import datetime, timezone
import re
from urllib.request import urlopen

NEWS="https://www.kards.com/news"
ARCHIVE=[
    dict(slug="skirmish-tournament-dec-11-13", start="2026-12-11T12:00:00+00:00",
         end="2026-12-13T18:00:00+00:00", note="随机分配战火号召卡组，公告列有入场费"),
    dict(slug="skirmish-december-4-6-2026", start="2026-12-04T12:00:00+00:00",
         end="2026-12-06T18:00:00+00:00", note="卡组至少包含 20 张步兵"),
]
MONTHS="January February March April May June July August September October November December".split()
STAMP=r"([A-Z][a-z]+) (\d{1,2}) at (\d\d?):(\d\d) UTC"

def window(article,year):
    m=re.search(STAMP+r"\s+(?:until|to|through)\s+(?:[A-Za-z]+, )?"+STAMP,article)
    if not m:
        return {}
    def when(month,day,hour,minute):
        return datetime(year,MONTHS.index(month)+1,int(day),int(hour),int(minute),tzinfo=timezone.utc)
    a,b=when(*m.groups()[:4]),when(*m.groups()[4:])
    return dict(start=a.isoformat(),end=b.isoformat()) if b>a else {}

def read(path):
    with urlopen(NEWS+path,timeout=4) as r:
        return r.read(2*1024*1024).decode("utf8","replace").replace('\\"','"')

def schedule(refresh=False):
    if not refresh:
        return dict(items=ARCHIVE,live=False)
    items=[]
    try:
        index=read("")
        pattern=r'"date":"\w{3} \w{3} \d{1,2} (20\d{2}) [^"]+"(?:(?!"date":).){0,1000}?"link":\{"href":"/news/(skirmish-[a-z0-9-]+)"'
        for year,slug in list(dict.fromkeys(re.findall(pattern,index)))[:3]:
            note=next((i["note"] for i in ARCHIVE if i["slug"]==slug),"条件请查看公告")
            try:
                dates=window(read("/"+slug),int(year))
            except (OSError,ValueError):
                dates={}
            items.append(dict(slug=slug,note=note,**dates))
    except (OSError,ValueError):
        pass
    return dict(items=items or ARCHIVE,live=bool(items))
