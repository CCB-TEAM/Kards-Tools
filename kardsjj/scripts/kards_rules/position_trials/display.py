"""Project only reconstructed public synthetic examples into the local HTML."""
from ..bytecode import require
from ..storage import digest
from . import SCOPE, _branches


def _frame(entry, before, labels, options):
    state = entry["after"] if entry else before
    side = ("甲方","乙方")
    names = {1:"甲方总部", 41:"乙方总部"}
    names.update({c["id"]:labels[c["key"]] for c in before["units"]})

    def action(cmd):
        if cmd["op"]=="end":
            return "结束回合"
        unit = names[cmd["actor"]]
        if cmd["op"]=="play":
            return "部署"+unit
        if cmd["op"]=="move":
            return unit+"进入前线"
        return unit+" → "+names[cmd["target"]]

    title = "共同起点"
    outcome = "甲乙双方均可见的测试局面"
    if entry:
        i = before["active"]-1
        command = entry["command"]
        title = side[i]+" · "+action(command)
        if not entry["accepted"]:
            require(entry["reason"]=="summoning","unexpected_demo_denial")
            outcome = "本回合刚部署，不能移动。未扣费，位置不变。"
        elif command["op"]=="end":
            new = 1-i
            loss = before["hq"][new]-state["hq"][new]
            detail = "空牌库，总部扣 "+str(loss) if loss else "抽到"+names[before["decks"][new][0]]
            outcome = f"{side[new]}回合开始，{detail}"
        else:
            paid = before["credits"][i]-state["credits"][i]
            outcome = f"支出 {paid} 指挥点"
            if entry["strikes"]:
                strike = entry["strikes"][0]
                outcome += f'，造成 {strike["damageDefender"]} 伤害，受到 {strike["damageAttacker"]} 伤害'

    def lineup(z):
        team = sorted((u for u in state["units"] if u["zone"]==z),key=lambda u:u["slot"])
        return "、".join(f'{names[u["id"]]} {u["attack"]}/{u["defense"]}' for u in team) or "空"

    def listing(key,ix):
        return "、".join(names[n] for n in state[key][ix]) or "空"

    values = []
    for ix in (1,0):
        values.extend([str(state["hq"][ix]),f'{state["credits"][ix]} / {state["slots"][ix]}',
                       lineup(ix+5),listing("hands",ix),listing("decks",ix)])
        if ix:
            values.append((side[state["front"]-1]+" · " if state["front"] else "")+lineup(7))
    return dict(title=title,outcome=outcome,values=values,options=[action(m) for m in options],
                turn=state["turn"],active=side[state["active"]-1])


def project(report, text, counts):
    result = report.get("positions") or {}
    if result.get("status")!="matched" or result.get("scope")!=SCOPE:
        return None
    from . import scenes
    source = result["source"]
    require(source["build"]==report["build"] and source["seed"]==report["seed"]
            and source["subjects_sha256"]==digest(result["subjects"])
            and result["sha256"]==digest({k:v for k,v in result.items() if k!="sha256"}),
            "position_projection_unbound")
    subjects = dict(sorted(result["subjects"].items()))
    labels = {k:text(v["title"],48) for k,v in subjects.items()}
    profiles = {k:v["profile"] for k,v in subjects.items()}
    example = _branches(profiles,dict(scenes.branches(profiles,report["seed"])))
    require(digest(example)==digest(result["comparison"]),"position_example_modified")
    branches = []
    for trace in example["paths"].values():
        previous = trace["before"]
        branch = [_frame(None,previous,labels,trace["initial_choices"])]
        for entry in trace["logs"]:
            branch.append(_frame(entry,previous,labels,entry["options"]))
            previous = entry["after"]
        branches.append(branch)
    fields = ("subjects","cases","steps","accepted","denied","engine_refused","finished","missing_scripts")
    return dict(fork=example["fork"]+1,paths=branches,summary=counts(result["summary"],fields),
                seed=example["start"]["seed"]&0xffffffff,subjects=list(labels.values()))
