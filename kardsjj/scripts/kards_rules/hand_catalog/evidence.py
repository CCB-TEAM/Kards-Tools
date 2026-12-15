"""Keep both reserve projections and exclude partial paths from the mirrored evidence."""
from collections import defaultdict

from ..bytecode import require
from ..storage import digest
from . import check, fixtures as fx


def sensitivity(main,client):
    lists=[q["pool_sha256"] for q in main["choices"]]
    alternate=[q["pool_sha256"] for q in client["choices"]]
    first=[v["name"] for v in main["selected"]]
    second=[v["name"] for v in client["selected"]]
    return dict(list_changed=lists!=alternate,result_changed=first!=second,official=first,client=second,
                counts=[q["count"] for q in main["choices"]],alternate_counts=[q["count"] for q in client["choices"]])


def _project(scene):
    markers=[dict(m,owner=1,location=m["location"]-scene["owner"]+1) for m in scene["markers"]]
    return dict(scene,owner=1,markers=markers)


def _basis(row):
    def state(s):
        def loc(v):
            return "deck" if v in (1,2) else "hand" if v in (3,4) else v
        cards=[dict(c,location=loc(c["location"]),final_location=loc(c["final_location"])) for c in s["selected"]]
        return dict(price=s["cost"],paths=s["choices"],picks=cards,effects=s["effects"],issues=s["issues"],
                    steps=s["steps"],patches=s["patches"],windows=[(w["start"],w["end"]) for w in s["windows"]])
    result=row["settlement"]
    return digest([_project(row["scene"]),state(result),state(result["client"])])


def _stamp(row):
    return digest({k:v for k,v in row.items() if k not in ("accepted","grade","record_sha256","mirror_sha256")})


def assess(trial,main,client,data,helpers):
    n=trial["id"]
    pred=data["predicates"][n]
    sample=dict(scene=dict(trial,name=n,event=fx.ANSWER),target=dict(source=31,event=fx.ANSWER,**pred),
                grade="red",accepted=False,checked=False,negative_verified=False,transition_observed=False,
                eligible=False,effect_verified=False,output_verified=False,settlement={},issues=[],
                experiment=[digest(group) for group in (*main,*client)])
    try:
        a=check.evaluate(trial,*main,data,helpers,0)
        b=check.evaluate(trial,*client,data,helpers,1)
        changes=sensitivity(a,b)
        require(a["cost"]==b["cost"] and bool(a["selected"])==bool(b["selected"]),"different_admission")
        issues=sorted(set(a["issues"])|set(b["issues"]))
        sample.update(issues=issues,transition_observed=bool(a["selected"]),checked=not issues and bool(a["selected"]),
                      negative_verified=not issues and not a["selected"],settlement=dict(a,client=b,sensitivity=changes))
        sample["record_sha256"]=_stamp(sample)
    except fx.ERRORS as exc:
        sample["issues"]=[str(exc) or "catalog_response_failure"]
    return sample


def _verify(row,meta):
    result=row["settlement"]
    src=row["scene"]
    target=row["target"]
    negative=src["mode"]=="insufficient"
    traces=row["experiment"]
    require(row["record_sha256"]==_stamp(row) and len(traces)==4 and traces[0]==traces[1] and traces[2]==traces[3]
            and not row["issues"] and row["negative_verified"] is negative and row["checked"] is not negative
            and row["transition_observed"] is not negative and result["sensitivity"]==sensitivity(result,result["client"])
            and target["source"]==31 and target["event"]==src["event"]==fx.ANSWER
            and target["entry"]==meta["entry"] and target["play"]==meta["play"]
            and src["credits"]==meta["cost"]-int(negative),"invalid_catalog_receipt")
    for part in (result,result["client"]):
        require(not part["issues"] and not part["dependencies"] and part["cost"]==(0 if negative else meta["cost"]),
                "unknown_dependency_or_wrong_payment")
        if negative:
            require(not part["steps"] and not part["windows"] and not part["patches"] and not part["selected"]
                    and part["after_sha256"]==part["withheld_sha256"],"unverified_shortfall")
            continue
        require(len(part["windows"])==len(part["selected"])==len(part["choices"])==len(src["picks"])
                and part["windows"][0]["before"]!=part["windows"][0]["after"] and part["steps"]>0
                and part["after_sha256"]!=part["withheld_sha256"] and len(part["patches"])==len(part["missing"]),
                "unobserved_catalog_change")
        for i,(w,c,q) in enumerate(zip(part["windows"],part["selected"],part["choices"],strict=True)):
            require(0<w["start"]<w["end"]<=part["steps"] and not q["unknown"] and not q["stress"]
                    and q["offered"][c["index"]]==c["name"] and c["original_id"]==0 and c["created_id"]==7001+i
                    and c["location"]==src["owner"]+2 and c["slot"]>=0 and c["callback"]
                    and (src["hand"] or c["index"]==src["picks"][i]),"invalid_offer_identity")
            if src["hand"]:
                require(q["count"]==len(q["offered"]) and digest(q["offered"])==q["pool_sha256"]
                        and part["effects"]["discarded"]==src["markers"][src["picks"][0]]["id"]
                        and part["effects"]["output"]["stored"]==c["created_id"],"wrong_discard_or_draw")
            elif target["family"]=="redirect":
                require(c["final_cost"]==0 and c["final_location"]==src["owner"],"wrong_deck_insert")
            elif target["family"]=="discount":
                require(c["final_cost"]==max(0,c["base_cost"]-1)
                        and c["final_operation"]==max(0,c["base_operation"]-1),"wrong_discount")
            else:
                require(target["family"]=="repeat" and len(part["selected"])==2
                        and not q["tag_calls"],"unverified_repeat")


def pair(group):
    rows=group["samples"]
    group.update(accepted=False,accepted_count=0,checked_count=sum(r["checked"] for r in rows),issues=[])
    pairs=defaultdict(list)
    for row in rows:
        row.update(accepted=False,grade="red")
        row.pop("mirror_sha256",None)
        pairs[digest(_project(row["scene"]))].append(row)
    if not rows:
        return
    try:
        require(group["status"]=="sampled" and group["cases_sha256"]==digest([r["scene"] for r in rows]),
                "omitted_catalog_case")
        meta=dict(group["predicate"],cost=group["current_cost"])
        matched=[]
        short=False
        for duo in pairs.values():
            a,b=duo
            require({q["scene"]["owner"] for q in duo}=={1,2} and
                    all(q["scene"]["name"]==q["scene"]["id"]==group["name"] for q in duo),
                    "catalog_mirror_missing")
            if any(q["issues"] for q in duo):
                continue
            for q in duo:
                _verify(q,meta)
            basis=_basis(a)
            require(basis==_basis(b),"different_catalog_mirror")
            if a["negative_verified"]:
                short=True
            else:
                matched.extend((q,basis) for q in duo)
        require(short,"unverified_catalog_boundary")
        for q,basis in matched:
            q.update(accepted=True,grade="yellow",mirror_sha256=basis)
        group.update(accepted=bool(matched),accepted_count=len(matched))
    except fx.ERRORS as exc:
        group["issues"].append(str(exc) or "invalid_catalog_group")


def validate(sample,row):
    require(sample["scene"]["name"]==row["id"] and sample["target"]["selector"] in row["dependencies"]
            and sample["checked"] and sample["mirror_sha256"]==_basis(sample),"wrong_response_origin")
    _verify(sample,dict(cost=row["cost"],entry=row["entries"][fx.ANSWER],play=row["entries"][fx.PLAY]))
