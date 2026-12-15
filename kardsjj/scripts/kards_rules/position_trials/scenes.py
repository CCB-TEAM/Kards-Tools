"""Deterministic position suites. No roster names, hand-written effects or match data."""
from random import Random
from . import model
from .model import add, step, default_start, HQ


def path(start, *steps):
    return dict(start=start, steps=list(steps), last_only=False)


def pairs(profiles, seed):
    for i,a in enumerate(profiles):
        for j,b in enumerate(profiles):
            for side in model.SIDES:
                other = 3-side
                s = default_start(active=side,seed=seed)
                att = add(s,a,side,7)
                tgt = add(s,b,other,other+4)
                yield f"pair/{i}/{j}/{side}", path(s,step("attack",att,tgt),
                                                   step("attack",att,HQ[other]),step("end"))


def varied(profiles, seed, *, negatives):
    rand = Random(seed)
    own = rand.choice(model.SIDES)
    s = default_start(active=own,seed=seed)
    keys = list(profiles)
    for side in model.SIDES:
        s["hq"][side-1] = rand.choice([20,15,5])
        s["credits"][side-1] = s["slots"][side-1] = rand.randint(1,12)
        for z,high in ((side,3),(side+2,4),(side+4,4),(7,3 if side==own else 0)):
            for _ in range(rand.randint(0,high)):
                add(s,rand.choice(keys),side,z)
    state = model.initialize(s,profiles)
    steps = []
    ids = [u["id"] for u in s["units"]]+[1,41,39,79]
    for _ in range(16 if negatives else 14):
        choices = model.options(state,profiles)
        if not choices:
            break
        if negatives and rand.randrange(3):
            command = rand.choice([step("attack",rand.choice(ids),rand.choice(ids)),
                                   step("move",rand.choice(ids)),step("play",rand.choice(ids))])
        else:
            command = rand.choice(choices)
        state = model.apply(state,profiles,command)["after"]
        steps.append(command)
    return path(s,*steps)


def choose(profiles, kind, word=None):
    for k,r in profiles.items():
        if r["stats"]["kind"]==kind and (word in r["keywords"] if word else not r["keywords"]):
            return k
    raise ValueError("position_missing_role:"+kind)


def boundaries(profiles, seed):
    e = choose(profiles,"infantry")
    p = choose(profiles,"tank")
    g = choose(profiles,"infantry","Guard")
    f = choose(profiles,"fighter")
    # Force one cause at a time, including attempts on a non-board target.
    for tag,action,z,z2,side in (
            ("hqplay",step("play",1),5,6,1), ("wrongplay",step("play",42),5,4,1),
            ("fieldplay",step("play",2),5,6,1), ("wrongmove",step("move",42),5,6,1),
            ("deckmove",step("move",2),1,7,1), ("deckhit",step("attack",2,42),1,7,1),
            ("targethand",step("attack",2,42),7,4,1), ("wronghit",step("attack",42,2),7,6,1),
            ("hqhit",step("attack",1,42),5,6,1), ("ownhit",step("attack",2,1),5,6,1),
            ("nohit",step("attack",2,77),7,6,1), ("flip",step("attack",42,2),3,7,2),
            ("lowhit",step("attack",2,42),7,6,1), ("lowmove",step("move",2),5,6,1),
            ("lowplay",step("play",2),3,6,1), ("blocked",step("move",2),5,7,1),
            ("guard",step("attack",2,41),5,6,1)):
        s = default_start(active=side,seed=seed)
        if tag.startswith("low"):
            s["credits"] = [0,0]
        add(s,f if tag=="guard" else e,1,z)
        add(s,g if tag=="guard" else e,2,z2)
        yield "deny/"+tag, path(s,action)
    for z in (5,7):
        s = default_start(seed=seed)
        add(s,p,1,3 if z==5 else 5)
        for _ in range(4+(z==7)):
            add(s,e,1,z)
        yield "deny/full"+str(z), path(s,step("play" if z==5 else "move",2))
    s = default_start(seed=seed)
    s["hq"] = [2,2]
    yield "edge/empty", path(s,*[step("end") for _ in range(6)])
    s = default_start(seed=seed)
    s["hq"] = [20,1]
    add(s,e,1,7)
    yield "edge/finish", path(s,step("attack",2,41),step("end"))
    s = default_start(seed=seed)
    for _ in range(9):
        add(s,e,2,4)
    for _ in range(2):
        add(s,p,2,2)
    yield "edge/burn", path(s,step("end"))
    s = default_start(active=2,seed=seed)
    for _ in range(3):
        add(s,e,2,4)
        add(s,p,2,2)
    yield "edge/order", path(s,step("play",42),step("end"),step("end"),step("play",44),step("end"),step("end"))
    s = default_start(seed=seed)
    add(s,choose(profiles,"bomber"),1,5)
    add(s,choose(profiles,"artillery"),1,5)
    add(s,e,2,6)
    add(s,f,2,6)
    yield "edge/air", path(s,step("attack",2,42),step("attack",3,43))


def branches(profiles, seed):
    """Equal starts, identical two-step prefix, diverging targets, both sides act."""
    p = choose(profiles,"tank")
    e = choose(profiles,"infantry")
    a = choose(profiles,"artillery")
    for side in model.SIDES:
        other = 3-side
        s = default_start(active=side,seed=seed)
        tank = add(s,p,side,side+2)
        add(s,e,side,side+2)
        gun = add(s,a,side,side+4)
        unit = add(s,e,other,other+4)
        response = add(s,p,other,other)
        add(s,e,other,other)
        for label,target in (("unit",unit),("hq",HQ[other])):
            yield f"branch/{side}/{label}", path(s,step("play",tank),step("move",tank),
                step("attack",gun,target),step("end"),step("play",response),step("end"),
                step("move",tank),step("attack",tank,HQ[other]))


def plan(profiles, seed):
    yield from branches(profiles,seed)
    yield from boundaries(profiles,seed)
    yield from pairs(profiles,seed)
    for mode,count in (("sequence",250),("mixed",300)):
        for i in range(count):
            token = (seed+i+(count if mode=="mixed" else 0)) & 0xffffffff
            yield f"{mode}/{token}",varied(profiles,token,negatives=mode=="mixed")
