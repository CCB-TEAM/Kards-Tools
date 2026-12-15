"""Keep event evidence separate from both raw card trials and stronger whole-rule grades."""
from copy import deepcopy

from . import conversion_checks, damage_contexts, reveal_contexts, counter_contexts, revision
from . import turn_contexts, draw_contexts, paid_contexts, self_draw_contexts, deck_contexts
from . import exit_contexts, summon_contexts, pool_spawns
from . import hand_targets
from . import movement_contexts
from . import hand_catalog
from . import combat_contexts
from . import targeted_contexts
from . import progress_contexts
from . import forecast_trials
from . import entry_observers
from . import conditional_plays
from . import weather_choices
from . import battlefield_spawns
from . import catalog_deliveries
from . import catalog_battlefield
from .analysis import field_only
from .bytecode import require
from .storage import digest
from .validation import COUNTERS


FAMILIES = {"damage": damage_contexts, "reveal": reveal_contexts, "counter": counter_contexts,
            "turn": turn_contexts, "draw": draw_contexts, "paid": paid_contexts,
            "self_draw": self_draw_contexts, "deck": deck_contexts,
            "exit": exit_contexts, "summon": summon_contexts, "pool_spawn": pool_spawns,
            "movement": movement_contexts, "hand_catalog": hand_catalog, "combat": combat_contexts, "targeted": targeted_contexts, "progress": progress_contexts, "forecast": forecast_trials, "entry": entry_observers, "conditional": conditional_plays, "weather": weather_choices, "battlefield": battlefield_spawns, "catalog_delivery": catalog_deliveries, "catalog_battle": catalog_battlefield, "hand_target": hand_targets}
PREFIX = "confirmation/events/"
NOTES = {
    "catalog_battle": "核对筛选、随机序列及战场落位。预备牌、触发登记及生成后的其他效果仍需另验",
    "catalog_delivery": "核对实际付费、选牌与入手，标签、预备名单、入手后的后续能力仍需另验",
    "battlefield": "对照生成的真实实例、阵线与后续授予能力。潜伏、随机卡池与生成卡的其他效果单独验证",
    "weather": "仅从已在手的初阶天气牌显式出牌。选项标签、应答次数与自动出牌未核实",
    "conditional": "对照付费、阵线及每条执行指令。手牌边缘标记和牌库顶海军标签由试验设置，移动后补入手牌的过程仍待核对",
    "entry": "共享进场及出牌入口按联合效果计。总部标记和折扣由测试预设，尚未证明取得过程及模板未来事件。",
    "forecast": "只核对三项选择、临时创建和对应触发。候选顺序与自动出牌标签仍依赖推断，不据此确定手牌顺序或后继结算",
    "progress": "只确认老练、攻防或指挥点上限变化后的额外结算。升阶后子卡、上限和压制情况单独检查",
    "targeted": "只确认实际支付和指定目标结算。部分场景在前置行动后放入待测牌，尚未确认完整入手和其他回调",
    "combat": "核对合法攻击、扣费和实际触发。合成子类型仅代表给定条件，压制状态幸存与满手溢出另列",
    "hand_catalog": "只确认实际选牌后的额外变化。预备标记会影响候选和选中结果，旧标签敏感的名单另列",
    "movement": "仅确认这次合法行动后的移动和关联结算，递归及未解析返回另列",
    "hand_target": "核对实际选中与弃置的实例，含连续两轮应答。所选实例与同名弃牌可能不同",
    "exit": "离场、压制与重置只核对该入口的额外变化。满手溢出不算获得手牌",
    "summon": "只确认已核对的生成与落位，事件注册和返回编号仍依赖推断",
    "pool_spawn": "按官网快照筛选，另用本机预备牌标记复算。子卡后续行动及随机优先属性未完全核对",
    "self_draw": "仅核对入手、复制标记或牌顶变化的局部结果。费用和护卫查询不证明该单位已打出",
    "deck": "按实例身份核对牌库筛选、实际移动和满手弃牌。旧标签参与的筛选仍依赖推断",
    "turn": "仅核对一次回合交接。计数或标记复位未证明下次能正确触发",
    "draw": "仅核对这次抽牌、生成或弃牌。直接构造的入手与真实出牌分列",
    "paid": "实付出牌时核对该事件的额外结算。手牌顺序、流亡字段、合成标签和重复入口另列假设",
    "damage": "仅核对这次伤害的数值或回调引起的后续变化。未核对发起攻击的合法性",
    "counter": "仅核对事件接收和本次结算。合成反制样本未经过实际支付、启用或拦截",
    "reveal": "仅核对本次揭示、情报或洗牌后的变化。只改变计数的样本不能证明后续收益",
}


def _events(family, row):
    if family == "catalog_battle":
        return catalog_battlefield.fixtures.entries(row)
    if family == "catalog_delivery":
        return {"OnPlayedFromHand"} if catalog_deliveries.fixtures.matches(row) else set()
    if family == "battlefield":
        return battlefield_spawns.fixtures.entries(row)
    if family == "weather":
        return {"OnHandTargetSelected"} if weather_choices.fixtures.matches(row) else set()
    if family == "conditional":
        return {"OnPlayedFromHand"} if conditional_plays.fixtures.matches(row) else set()
    if family == "entry":
        return entry_observers.fixtures.entries(row)
    if family == "forecast":
        return forecast_trials.fixtures.events(row)
    if family == "progress":
        return progress_contexts.declarations.entries(row)
    if family == "targeted":
        return {"OnPlayedFromHand"} if targeted_contexts.fixtures.matches(row) else set()
    if family == "combat":
        return combat_contexts.declarations.entries(row)
    if family == "hand_catalog":
        return {"OnHandTargetSelected"} if hand_catalog.fixtures.matches(row) else set()
    if family == "movement":
        return movement_contexts.declarations.entries(row)
    if family == "hand_target":
        return {"OnHandTargetSelected"} if hand_targets.fixtures.matches(row) else set()
    if family == "exit":
        return exit_contexts.declarations.entries(row)
    if family in ("summon", "pool_spawn"):
        return {"OnPlayedFromHand"} if FAMILIES[family].fixtures.matches(row) else set()
    if family == "self_draw":
        declared = self_draw_contexts.declarations
        group = set(declared.EVENTS) & row["entries"].keys()
        if declared.SPAWN in group and declared.CREATE in row["entries"]:
            group.add(declared.CREATE)
        return group
    if family == "deck":
        fx = deck_contexts.fixtures
        return set(fx.EVENTS) & row["entries"].keys() if fx.DRAW in row.get("dependencies", ()) else set()
    if family == "turn":
        return set(turn_contexts.fixtures.EVENTS) & row["entries"].keys()
    if family == "draw":
        return set(draw_contexts.declarations.EVENTS) & (row.get("entries", {}).keys() | row.get("local_events", {}).keys())
    if family == "paid":
        return paid_contexts.fixtures.entries(row)
    if family == "damage":
        return damage_contexts.fixtures.entries(row)
    if family == "counter":
        return set(counter_contexts.declarations.EVENTS) & set(row.get("local_events", {}))
    return set(reveal_contexts.declarations.EVENTS) & row["entries"].keys()


def _prior(row):
    return {k: row[k] for k in conversion_checks.SECTIONS if row.get(k)}


def plan(rows, jobs, build):
    if build != revision.BASE or "veteran-actions" not in jobs:
        return {}
    compiled = [r for r in rows if r.get("official_id") and r.get("compiled")]
    literals = {r["id"]: r["literal_cards"] for r in compiled}
    functions = {r["id"]: r["hand_scope"]["functions"] for r in compiled
                 if r.get("hand_scope", {}).get("functions")}
    jobs_out = {}
    for family in FAMILIES:
        previous = {r["id"]: _prior(r) for r in compiled if r["grade"] == "red"
                    and not r["executable"] and _events(family, r)}
        if previous:
            jobs_out[PREFIX + family] = dict(jobs["veteran-actions"], previous=previous, literals=literals,
                                             functions=functions)
    return jobs_out


def run(family, payload, items, catalog, manifest, home, seed, helpers, reference):
    context = FAMILIES[family]
    db, rows = conversion_checks.rebuild(payload, items, catalog, manifest, home, reference)
    previous = payload["previous"]
    require(payload["functions"].keys() <= payload["programs"].keys(), "来源卡的出牌入口不完整")
    for row in rows:
        row["hand_scope"] = dict(functions=payload["functions"].get(row["id"], []))
    batch = context.observe(rows, catalog, helpers, seed=seed, manifest=manifest, home=home, targets=sorted(previous))
    require(batch["build"] == db["build"] == revision.BASE and batch["seed"] == seed and
            batch["driver_sha256"] == context.context_info(home)["driver_sha256"] and
            batch["source"] == helpers["source"] and batch["catalog_sha256"] == db["catalog_sha256"]
            and batch["groups"].keys() == previous.keys()
            and all(g["baseline"]["sha256"] == digest(previous[n]) for n, g in batch["groups"].items()),
            "事件来源或原结论变化")
    return batch


def _damage(sample, row):
    scene, cause = sample["scene"], sample["target"]
    exp, result = sample["experiment"], sample["settlement"]
    control = exp["withheld"]
    require(scene["enabled"] and cause["calls"] and result["input"] == control["input"] == scene["amount"]
            and result["final_sha256"] == exp["active"]["after_sha256"] != exp["control"]["after_sha256"]
            and control["final_sha256"] == exp["control"]["after_sha256"]
            and exp["repeats"] == [exp[k]["sha256"] for k in ("active", "control")]
            and (not cause["numeric"] or result["settled"] != control["settled"]),
            "缺少伤害变化或复验记录")
    trials = exp["trials"]
    require(not trials or (len(trials) == 6 and trials[0] == trials[2] and trials[3] == trials[5]),
            "额外输出的两次伤害对照不同")


def _field_only(sample):
    if not sample["accepted"] or sample["target"]["numeric"]:
        return False
    active, held = sample["settlement"], sample["experiment"]["withheld"]
    methods = set(active["reactions"]) | set(held["reactions"])
    return bool(methods) and methods <= COUNTERS and all(
        active[k] == held[k] for k in ("input", "calculated", "settled", "hq", "moves", "finished"))


def _broadcast(sample, row):
    scene, cause = sample["scene"], sample["target"]
    exp, result = sample["experiment"], sample["settlement"]
    require(not scene["muted"] and cause["reached"] and cause["steps"]
            and cause["entry"] == cause["steps"][0]
            and result["changes"] and exp["matched"] and exp["control_touched"] and exp["disabled_entry_only"]
            and exp["active"] != exp["muted"]
            and all(len(exp[k]) == 2 and exp[k][0] == exp[k][1] for k in ("active", "muted"))
            and len(exp["scalar"]) == 3 and exp["scalar"][0] == exp["scalar"][2],
            "缺少触发前后对照或入口不符")


def _reveal(sample, row):
    _broadcast(sample, row)
    cause = sample["target"]
    require(row["entries"][cause["event"]] == cause["entry"], "揭示入口不符")


def _counter(sample, row):
    _broadcast(sample, row)
    cause, scene = sample["target"], sample["scene"]
    op, result = sample["active"]["fn"], sample["settlement"]
    require(cause["entry"] == row["local_events"][cause["event"]] and cause["deliveries"]
            and sample["active"]["after_sha256"] != sample["control"]["after_sha256"],
            "没有实际进入监听事件")
    if cause["event"] == counter_contexts.declarations.COUNTER:
        if scene["counter"]:
            activation = result["activation"]
            require(not result["synthetic_counter"] and op == "PlayCard" and activation["intercepted"]
                    and activation["armed"] and activation["credits"][0] > activation["credits"][1]
                    and {scene["parent"], scene["counter"]} <= set(result["dependencies"]),
                    "反制卡没有实际付费或拦截")
        else:
            require(result["synthetic_counter"] and op == "GotchaTriggered" and not result["activation"],
                    "合成反制与实际出牌混淆")
    else:
        expected = "Destroy" if cause["event"] == counter_contexts.declarations.DEATH else "PlayCard"
        require(op == expected and scene["parent"] in result["dependencies"]
                and result["resolutions"] == result["extra"]+1, "亡语或部署的重复次数和实际结果不符")


def _turn(sample, row):
    scene, cause = sample["scene"], sample["target"]
    exp, result = sample["experiment"], sample["settlement"]
    current, skipped = exp["active"], exp["control"]
    difference = sample["difference"]
    require(scene["enabled"] and row["entries"][scene["event"]] == cause["entry"] and cause["source"]==31
            and cause["start"]<cause["end"] and cause["active"] in (1,2)
            and exp["repeats"]==[current["sha256"],skipped["sha256"]]
            and current["before_sha256"]==skipped["before_sha256"]
            and current["after_sha256"]==result["final_sha256"]!=result["withheld_sha256"]==skipped["after_sha256"]
            and result["window_before"]!=result["window_after"]
            and difference["in_window"] and difference["final_vs_control"]
            and (not exp["trials"] or len(exp["trials"])==3 and exp["trials"][0]==exp["trials"][2]),
            "回合交接的入口、实际差异或复跑记录不符")


def _draw(sample, row):
    _broadcast(sample, row)
    scene, cause = sample["scene"], sample["target"]
    active, muted, result = sample["active"], sample["control"], sample["settlement"]
    require(cause["entry"]==(row["entries"]|row["local_events"])[scene["event"]]
            and cause["source"]==31 and cause["deliveries"]
            and active["before_sha256"]==muted["before_sha256"]
            and active["after_sha256"]!=muted["after_sha256"]==result["after_control_sha256"],
            "入手或弃牌前后的状态不符")
    if scene["parent"]:
        require(active["fn"]=="PlayCard" and scene["parent"] in result["dependencies"]
                and result["paid"]>0 and result["played"],"没有实际支付并打出抽取来源")
    else:
        require(not result["paid"] and not result["played"] and active["fn"]!="PlayCard", "入手对照与出牌混淆")


def _paid(sample, row):
    scene, cause, pay = sample["scene"], sample["target"], sample["payment"]
    exp, result = sample["experiment"], sample["settlement"]
    original = exp["originals"]
    require(scene["enabled"] and row["entries"][scene["event"]]==cause["entry"]==cause["steps"][0]
            and cause["subject"]==scene["actor_id"]==pay["id"] and cause["source"]==31
            and pay["allowed"] and pay["cost"]==pay["paid"] and pay["before"]-pay["paid"]+sum(pay["extra"])==pay["after"]
            and pay["zone"][0]==pay["payer"]+2 and pay["zone"][1] in (8, pay["payer"]+4)
            and result["changes"] and result["operations"] and result["replay_sha256"]!=result["baseline_sha256"]
            and sample["mirror_sha256"] == paid_contexts.evidence._mirror(scene, sample, result)
            and exp["matched"] and exp["disabled_entry_only"] and exp["control_touched"]
            and len(original)==2 and original[0]==original[1]
            and len(exp["scalar"])==3 and exp["scalar"][0]==exp["scalar"][2]
            and all(exp[k]==[sample[label]["sha256"]]*2 for k,label in (("active","active"),("muted","control")))
            and sample["active"]["before_sha256"]==sample["control"]["before_sha256"]
            and sample["active"]["after_sha256"]!=sample["control"]["after_sha256"],
            "出牌、费用或关闭单一事件的对照不完整")
    if not scene["witness"].startswith("fixture_"):
        require(scene["witness"] in result["dependencies"], "实际出牌卡未纳入重测")
    if info := exp["bindings"].get("exile"):
        require(info["actor"]==pay["id"] and info["host"] and info["old"] is False and info["proposed"] is True,
                "流亡效果缺少字段对照")


def _self_draw(sample, row):
    exp, result = sample["experiment"], sample["settlement"]
    active, muted = sample["active"], sample["control"]
    require(exp["matched"] and exp["disabled_entry_only"] and sample["target"]["reached"]
            and active["before_sha256"] == muted["before_sha256"]
            and active["after_sha256"] != muted["after_sha256"] == result["after_control_sha256"]
            and all(len(exp[k]) == 2 and exp[k][0] == exp[k][1] for k in ("active", "muted"))
            and sample["counterOnly"] is (result["kind"] == "copy"),
            "自身入手或牌库变化缺少同局面对照")


def _deck(sample, row):
    exp, result = sample["experiment"], sample["settlement"]
    active, muted = exp["active"], exp["control"]
    ids = result["received"] + result["burned"]
    require(sample["complete"] and not sample["denied"] and result["received"]
            and active["before_sha256"] == muted["before_sha256"]
            and active["after_sha256"] == result["final_sha256"] != result["withheld_sha256"] == muted["after_sha256"]
            and [p["actual"] for p in result["physical"]] == ids and len(set(ids)) == len(ids)
            and all(p["actual"] == p["requested"] and p["same"] and p["cause"] == sample["target"]["source"]
                    and p["actual"] in p["before"]["deck"] and p["actual"] not in p["after"]["deck"]
                    and (p["actual"] in p["after"]["hand"]) == (p["actual"] in result["received"])
                    for p in result["physical"]),
            "未核实从牌库中实际抽出的同一张牌")


def _progress(sample, row):
    _broadcast(sample, row)
    progress_contexts.evidence.validate(sample, row)


def _combat(sample, row):
    _broadcast(sample, row)
    combat_contexts.evidence.validate(sample, row)


def _movement(sample, row):
    _broadcast(sample, row)
    movement_contexts.evidence.validate(sample, row)


def _exit(sample, row):
    _broadcast(sample, row)
    target = sample["target"]
    require(target["entry"] == row["entries"][target["event"]]
            and sample["active"]["after_sha256"] != sample["control"]["after_sha256"]
            == sample["settlement"]["after_control_sha256"], "离场或重置未对应到原始入口")


def _summon(sample, row):
    entry, result = sample["target"], sample["settlement"]
    require(entry["entry"] == row["entries"][entry["event"]] and entry["source"] == 31
            and result["cost"] == row["cost"] and result["generated"]
            and all(x["pc"] == entry["pc"] and x["integer_readback"] is True
                    and x["param"] == entry["pin"] for x in result["generated"])
            and result["final_sha256"] != result["withheld_sha256"], "召唤入口或新实例与测试不符")


def _inferred(info):
    return (info["eligible"] is info["effect_verified"] is info["output_verified"] is False
            and info.get("live_verified", False) is False)


def _validate(family, group, row):
    prior = _prior(row)
    require(group["baseline"] == dict(grade="red", executable=False, sections=sorted(prior), sha256=digest(prior))
            and group["name"] == row["id"] and _inferred(group), "事件原始结论变化")
    mirror = deepcopy(group)
    FAMILIES[family].evidence.pair(mirror)
    require(group["accepted"] == mirror["accepted"] and group["accepted_count"] == mirror["accepted_count"]
            and all((a["accepted"], a.get("mirror_sha256")) == (b["accepted"], b.get("mirror_sha256"))
                    for a, b in zip(group["samples"], mirror["samples"], strict=True)), "缺少相互印证的双方局面")
    for s in group["samples"]:
        if not s["accepted"]:
            continue
        require(s["checked"] and s["transition_observed"] and not s["negative_verified"] and s["mirror_sha256"]
                and not s["issues"] and s["grade"] == "yellow" and _inferred(s)
                and s["scene"]["name"] == row["id"] and s["target"]["event"] == s["scene"]["event"]
                and s["target"]["event"] in _events(family, row), "事件结论与卡牌入口不相符")
        {"damage": _damage, "reveal": _reveal, "counter": _counter,
         "turn": _turn, "draw": _draw, "paid": _paid, "self_draw": _self_draw, "deck": _deck,
         "exit": _exit, "summon": _summon, "pool_spawn": pool_spawns.evidence.validate,
         "movement": _movement, "hand_catalog": hand_catalog.evidence.validate, "combat": _combat, "targeted": targeted_contexts.evidence.validate, "progress": _progress, "forecast": forecast_trials.evidence.validate, "entry": entry_observers.evidence.validate, "conditional": conditional_plays.evidence.validate, "weather": weather_choices.evidence.validate, "battlefield": battlefield_spawns.evidence.validate, "catalog_delivery": catalog_deliveries.evidence.validate, "catalog_battle": catalog_battlefield.evidence.validate, "hand_target": hand_targets.evidence.validate}[family](s, row)


def attach(report, batches):
    rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
    # All jobs in this wave share the same baseline. Check every group before counting overlapping cards.
    for family, batch in batches.items():
        ctx = FAMILIES[family]
        order = ctx.TRIALS if hasattr(ctx, "TRIALS") else ctx.VARIANTS
        require(batch["build"] == revision.BASE and _inferred(batch) and batch["live_verified"] is False
                and batch["registration_inferred"] is True and batch["summary"] == ctx.summary(batch)
                and tuple(batch["mode_order"]) == ctx.MODES and tuple(batch["perturbation_order"]) == order,
                "事件测试范围或结果汇总变化")
        for name, g in batch["groups"].items():
            row = rows[name]
            require(row["grade"] == "red" and not row["executable"] and row["compiled"], "事件证据重复计入")
            _validate(family, g, row)
            if family in ("movement", "hand_catalog", "combat", "targeted", "progress", "forecast", "entry", "conditional", "weather", "battlefield", "catalog_delivery", "catalog_battle", "hand_target", "deck", "summon", "pool_spawn") and g["accepted"]:
                require(g["program_sha256"] == row["program_sha256"] and not g.get("issues"),
                        "抽取或生成的入口程序有变化")
            if family == "paid":
                for s in g["samples"]:
                    if s["accepted"] and (info := s["experiment"]["bindings"].get("exile")):
                        witness = s["scene"]["witness"]
                        require(batch["exile"]["hosts"].get(witness) == info["host"]
                                == rows[witness]["static"]["exile_faction"] == rows[witness]["catalog_exile"],
                                "流亡效果与当前来源不符")
    for family in FAMILIES:
        if family not in batches:
            continue
        batch, gained = batches[family], 0
        for name, group in batch["groups"].items():
            row = rows[name]
            if family == "damage":
                # A notification can write an internal field without changing the damage or any visible state.
                samples = [dict(s, counterOnly=_field_only(s)) for s in group["samples"]]
                group = dict(group, samples=samples, counterOnly=bool(group["accepted"]) and
                             all(s["counterOnly"] for s in samples if s["accepted"]))
            if family == "turn":
                group = dict(group, counterOnly=group["counter_only"],
                             samples=[dict(s,counterOnly=s["counter_only"]) for s in group["samples"]])
            row[family + "_contexts"] = group
            if group["accepted"]:
                if not row["executable"]:
                    gained += 1
                    row.update(grade="yellow", executable=True, reason="事件触发与关闭对照经双方换位复验，仍依赖事件注册推断")
                row["counter_only"] = field_only(row)
                row["assumptions"].append(NOTES[family])
        report[family + "_checks"] = dict({k: v for k, v in batch.items() if k != "groups"}, gained=gained)
