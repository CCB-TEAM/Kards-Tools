"""Repeatable, local-only self-play. Ctrl+C leaves the previous complete batch intact."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import math
import random

from . import ROOT, BIN, HQ, PERSONAL_HQ, deck, run
from ..record import dump, require

VERSION="selfplay-2"
TRAIN_SEED=2000001
TEST_SEED=90000001
DIR=ROOT/"data/offline-core/strategies"
MODEL=DIR/(VERSION+".json")
JP_CODE=Path(__file__).with_name("jp-pl.txt")
JP_MODEL=DIR/"jp-pl.json"
SEAT_FIELDS=("left_wins","left_losses","left_draws")
FIELDS=("wins","losses","draws","failed","unfinished","steps")
FEATURES=("部署","单位攻击","单位防御","部署费用","指令","低血量防御","前移","前移攻击力",
          "进攻总部","总部伤害","压低总部","消灭目标","敌方威胁","自身损失","低血量解场","结束回合","剩余费用","选择")


def selected(path):
    base=read(path)
    tuned=read(path.with_suffix(".tuned.json"))
    if (base and tuned and tuned.get("base")==signature(base) and
            tuned["test"]["wins"]>tuned["test"]["losses"] and
            not tuned["test"]["failed"] and not tuned["test"]["unfinished"]):
        return tuned
    return base


def read(path=None):
    if path is None:
        return selected(MODEL)
    try:
        data=json.loads(path.read_text("utf8"))
        w=data["weights"]
        if (data["version"]==VERSION and isinstance(data["engine"],str) and isinstance(w,list) and
                0<data["updates"]<=data["played"] and data["evaluated"]>0 and
                all(type(data["test"][f]) is int and data["test"][f]>=0 for f in FIELDS) and
                sum(data["test"][f] for f in FIELDS[:-1])==data["evaluated"] and
                len(w)==len(FEATURES) and all(type(v) in (int,float) and math.isfinite(v) and abs(v)<=6 for v in w)):
            return data
    except (OSError,TypeError,ValueError,KeyError):
        pass
    return None


def signature(state):
    return sha256(dump([state["engine"],state["weights"],state["played"]]).encode()).hexdigest()


def save(target,state):
    tmp=target.with_suffix(".tmp")
    tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(target)


def setup(code=None):
    left=deck("德国")
    hq=HQ["德国"]
    if code is not None:
        from .. import collection,lobby
        d=collection.decode(code)
        ids=lobby.definitions()
        require(set(d["cards"])<=ids.keys(),"此牌表有本机内核不支持的卡")
        left=[ids[k] for k,n in sorted(d["cards"].items()) for _ in range(n)]
        hq=PERSONAL_HQ[lobby.NATIONS[d["main"]]]
    opening=dict(left_deck=left,right_deck=deck("英国"),headquarters=[hq,HQ["英国"]],rng_profile="client")
    if code is not None:
        opening["factions"]=dict(main=[lobby.FACTIONS[d["main"]],"Britain"],ally=[lobby.FACTIONS[d["ally"]],""])
    return opening


def train(path,games,tests,opening):
    require(0<games<=1000000 and 2<=tests<=100000 and tests%2==0,"训练局数须为正，评估局数须为正偶数")
    fingerprint=sha256(BIN.read_bytes()+dump(opening).encode()).hexdigest()
    path.parent.mkdir(parents=True,exist_ok=True)
    progress=path.with_suffix(".progress.json")
    if path==MODEL and progress.exists() and json.loads(progress.read_text("utf8")).get("engine")!=fingerprint:
        # Preserve the default deck's old progress across engine upgrades. Named
        # experiments still reject any change of deck or executable.
        progress=path.with_suffix("."+fingerprint[:16]+".progress.json")
        print("内核已更新，使用独立训练进度",progress.name,flush=True)
    state=dict(version=VERSION,engine=fingerprint,updates=0,weights=None,played=0,
               train=dict.fromkeys(FIELDS,0),features=FEATURES)
    if progress.exists():
        state=json.loads(progress.read_text("utf8"))
        require(state["version"]==VERSION and state["engine"]==fingerprint,"内核或训练牌组已改变，请换用新的实验名称")
        require(state["played"]<=games,"已有更多训练局数，请提高目标或换实验名称")
    def batch(first,n,evaluate):
        r=run(dict(train=dict(setup=opening,seed=first,games=n,evaluate=evaluate,
                              weights=state["weights"],updates=state["updates"])))
        require(sum(r[k] for k in FIELDS[:-1])==n,"训练计数不一致")
        dest=state["test" if evaluate else "train"]
        for key in FIELDS+(SEAT_FIELDS if evaluate else ()):
            dest[key]=dest.get(key,0)+r[key]
        if r["first_error"]:
            state["first_error"]=r["first_error"][:150]
        if not evaluate:
            state.update(weights=r["weights"],updates=r["updates"])
    while state["played"]<games:
        size=min(24,games-state["played"])
        batch(TRAIN_SEED+state["played"],size,False)
        state["played"]+=size
        save(progress,state)
        print("训练",state["played"],"/",games,"更新",state["updates"],flush=True)
    require(state["updates"]>0,"无有效终局，未生成策略")
    state["test"]=dict.fromkeys(FIELDS,0)
    for i in range(0,tests,24):
        batch(TEST_SEED+i//2,min(tests-i,24),True)
    require(state["test"]["wins"]+state["test"]["draws"]+state["test"]["losses"]>0,"评估没有终局")
    state.update(evaluated=tests,train_seed=TRAIN_SEED,test_seed=TEST_SEED,opponent="initial-policy")
    save(path,state)
    print("训练",state["train"],"换边评估",state["test"],path,flush=True)
    return state


def refine(path,rounds,tests,opening):
    """Fit greedy decision weights on paired deals separated from the final test set."""
    state=read(path)
    require(state and state["engine"]==sha256(BIN.read_bytes()+dump(opening).encode()).hexdigest(),
            "请先完成相同内核和牌组的自我对战")
    require(1<=rounds<=100 and 2<=tests<=100000 and tests%2==0,"筛选轮数需为 1 到 100，评估局数须为正偶数")
    progress=path.with_suffix(".tuning.json")
    key=signature(state)
    if progress.exists() and json.loads(progress.read_text("utf8")).get("base")!=key:
        progress=path.with_suffix("."+key[:16]+".tuning.json")
    state.update(base=key,rounds=0,tuning_games=0)
    if progress.exists():
        state=json.loads(progress.read_text("utf8"))
        require(state["base"]==key and state["rounds"]<=rounds,"筛选进度不符，请检查实验名称和目标轮数")
    def evaluate(w,seed,count):
        return run(dict(train=dict(setup=opening,seed=seed,games=count,evaluate=True,weights=w,updates=0)))
    def score(r):
        return r["wins"]-r["losses"]-r["unfinished"]-r["failed"]
    with ThreadPoolExecutor(6) as pool:
        for i in range(state["rounds"],rounds):
            seed=6000001+1000*i
            rng=random.Random(seed)
            start=state["weights"]
            candidates=[start]+[[max(-6.,min(6.,x+rng.gauss(0,1.1/(1+i/5)**.5))) for x in start]
                                 for _ in range(11)]
            # Common deals for all contenders. Re-test the three best against the
            # incumbent on two new sets before changing the active weights.
            trial=list(pool.map(lambda w:evaluate(w,seed,48),candidates))
            top=[0]+sorted(range(1,len(trial)),key=lambda k:score(trial[k]),reverse=True)[:3]
            scores={k:0 for k in top}
            jobs=[(k,seed+d) for k in top for d in (100,200)]
            for (k,_),r in zip(jobs,pool.map(lambda p:evaluate(candidates[p[0]],p[1],64),jobs)):
                scores[k]+=score(r)
            best=max(top,key=scores.get)
            state.update(weights=candidates[best],rounds=i+1,tuning_games=state["tuning_games"]+48*len(trial)+64*len(jobs))
            save(progress,state)
            print("筛选",i+1,"/",rounds,"换边净胜",scores[0],"→",scores[best],flush=True)
        state.update(test=dict.fromkeys(FIELDS,0),test_seed=100000001,evaluated=tests)
        def holdout(i):
            return evaluate(state["weights"],state["test_seed"]+i//2,min(tests-i,48))
        for r in pool.map(holdout,range(0,tests,48)):
            for f in FIELDS+SEAT_FIELDS:
                state["test"][f]=state["test"].get(f,0)+r[f]
    require(sum(state["test"][k] for k in FIELDS[:-1])==tests,"评估计数不一致")
    save(path.with_suffix(".tuned.json"),state)
    print("独立评估",state["test"],flush=True)
    return state


def main():
    cli=argparse.ArgumentParser(description="离线自我对战，重复运行从已完成批次继续")
    cli.add_argument("--games",type=int,default=2048)
    cli.add_argument("--refine",type=int,default=0,help="仅在已有模型上筛选行动权重，指定总轮数")
    cli.add_argument("--tests",type=int,default=256)
    cli.add_argument("--deck-file",type=Path,help="仅供本机沙盘使用的 UTF-8 卡组代码文件，不写入收藏或账号")
    cli.add_argument("--jp-pl",action="store_true",help="使用固定的日波自残离线测试牌表")
    cli.add_argument("--name",default=VERSION)
    a=cli.parse_args()
    if a.jp_pl:
        require(a.deck_file is None and a.name==VERSION,"日波自残使用独立实验名和固定牌表")
        a.name=JP_MODEL.stem
        a.deck_file=JP_CODE
    else:
        require(a.name!=JP_MODEL.stem,"jp-pl 是固定测试牌表的保留名称")
    require(a.name.isascii() and a.name.replace("-","").isalnum(),"实验名称请用英文、数字和短横线")
    require(not a.deck_file or a.name!=VERSION,"自定义牌表请使用 --name 指定独立实验名称")
    opening=setup(a.deck_file.read_text("utf-8-sig") if a.deck_file else None)
    if a.refine:
        refine(DIR/(a.name+".json"),a.refine,a.tests,opening)
    else:
        train(DIR/(a.name+".json"),a.games,a.tests,opening)


if __name__=="__main__":
    main()
