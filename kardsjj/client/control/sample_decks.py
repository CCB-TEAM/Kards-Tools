"""Constructed, account-free deck headers for the tour and worker checks."""
from functools import cache

from .. import collection
from .matching import FACTION
from ..lobby import NATIONS


@cache
def samples(faction):
    main=FACTION[faction]
    rows=[]
    for number,(label,reserve) in enumerate([("机动试验",False),("经典试验",True),("支援试验",False)],1):
        cards={}
        all_cards=list(collection.catalog()["cards"].items())
        for code,c in (reversed(all_cards) if number==3 else all_cards):
            if c["nation"]==main and c["reserve"]==reserve:
                cards[code]=min(c["limit"],39-sum(cards.values()))
                if sum(cards.values())==39:
                    break
        deck=collection.encode(main,2 if main==1 else 1,cards)
        rows.append(dict(id=number,name=NATIONS[main]+" · "+label,main_faction=faction,deck_code=deck))
    return rows
