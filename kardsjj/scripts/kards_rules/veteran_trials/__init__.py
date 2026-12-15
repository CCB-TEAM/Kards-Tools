"""Offline veteran trials on fresh declarations and current, cross-checked programs.

Only the normal event/move/order paths load current IR. The component trials
deliberately use an empty VM and cannot demonstrate a unit's trigger effect.
Registration names for other-card callbacks are an experimental condition.
"""
from collections import Counter

from .. import alignment, analysis, inventory, more_helpers, pool, static_evidence
from .. import veteran_profiles as vp
from ..bytecode import require
from ..storage import digest
from . import _driver, evidence


PLAYED = "OnOtherCardPlayedFromHand"


def _scene(name, mode, owner, zone="hq", witness=None, enabled=True):
    return dict(name=name, mode=mode, owner=owner, zone=zone, witness=witness, enabled=enabled)


def _plans(audit, profiles, programs):
    pairs = audit["results"]
    negative = audit["control"]
    require(negative not in pairs and negative + "_vet" not in profiles, "阴性对照带有老练形态")
    active = sorted(k for k in pairs if pairs[k]["identity"] and pairs[k]["compiled"] and k in programs)
    mutual = [k for k in active if pairs[k]["self_event"] and pairs[k]["move_event"]
              and not profiles[k]["trigger_count"] and not profiles[k]["has_deployment"]]
    require(mutual, "没有同时含移入和自身升级入口的试验单位")
    receivers = [k for k in audit["coverage"][vp.QUERY] if k in programs]
    orders = [k for k in receivers if profiles[k]["stats"]["kind"] == "order"
              and "OnPlayedFromHand" in programs[k]["entrypoints"]]
    witnesses = [k for k in receivers if k in active and PLAYED in programs[k]["entrypoints"]]
    component, events = [], []
    for side in (1, 2):
        for name, candidate in sorted(pairs.items()):
            if not candidate["identity"]:
                continue
            component.extend(_scene(name, mode, side, zone) for mode, zone in (
                ("direct", "hq"), ("direct", "front"), ("direct", "hand"), ("dead", "hq"), ("missing", "hq")))
            component.append(_scene(candidate["variant"], "lookup", side))
            if name in active and candidate["self_event"]:
                events.extend(_scene(name, "self", side, zone) for zone in ("hq", "front"))
            if name in active and candidate["move_event"]:
                events.extend([_scene(name, "move", side), _scene(name, "move", side, enabled=False),
                               _scene(name, "advanced_move", side)])
        component.append(_scene(negative, "direct", side))
        for observer in audit["coverage"][vp.OTHER]:
            if observer in programs:
                events.extend(_scene(mutual[0], mode, side, witness=observer, enabled=enabled)
                              for enabled in (True, False) for mode in ("broadcast", "opponent"))
        for name in active + [negative]:
            events.extend(_scene(name, "order", side, witness=order) for order in orders)
            # Isolate the activation of the other-card callback from a simultaneous deployment script.
            if (not pairs.get(name, {}).get("self_event") and not profiles[name]["has_deployment"]
                    and not ({"OnPlayedFromHand", "OnEnterPlay"} & programs[name]["entrypoints"].keys())):
                events.extend(_scene(name, "deploy", side, "hand", observer, enabled)
                              for observer in witnesses if observer != name for enabled in (True, False))
    return dict(static=component, events=events)


def _programs(audit, profiles, rows, manifest, home, helpers):
    require(helpers["source"] == audit["source"]["source"] and
            helpers["helpers"][vp.MAKE]["routine"] == audit["source"]["routine"], "共享函数身份变化")
    index, checksum = alignment.load_index(home)
    require(checksum == more_helpers.IR_DIGEST, "候选符号来源已变化")
    programs, unused, failures = {}, {}, {}
    for name in sorted(profiles):
        row = rows[name]
        if not row["compiled"]:
            if profiles[name]["has_local_functions"]:
                failures[name] = "uncompiled"
            continue
        try:
            program = analysis.recompile(dict(row, steam_build=audit["build"]), manifest, index,
                                         row["program_sha256"], helpers=helpers, proofs=unused)
            require(program["entrypoints"] == row["entries"], "事件地址变化")
            programs[name] = program
        except (ValueError, KeyError, TypeError, IndexError):
            failures[name] = "recompile_changed"
    require(audit["control"] in programs, "无可用的阴性对照")
    return programs, unused, failures


def _definitions(profiles, programs, home):
    reference = static_evidence.load_reference(home)
    require(reference["pinned"], "注册名称对照版本已变化")
    fields = ("id", "stats", "heavy_armor", "effect_type", "cipher", "target_tax",
              "keywords", "innate_abilities", "select_target", "wait_for_hand_target", "choice_targets")
    definitions = []
    for name, profile in sorted(profiles.items()):
        tags = reference["live"].get(name, {}).get("usedTriggers", ())
        entries = programs.get(name, {}).get("entrypoints", {})
        # Use only the tested name, never copy a historical trigger table.
        candidates = [k for k in (vp.OTHER, PLAYED) if k in entries and tags.count(k) == 1
                      and len(tags) == profile["trigger_count"]
                      and profile["compared_fields"].get("trigger_count") is True]
        definitions.append(dict({key: profile[key] for key in fields}, observers=candidates))
    return definitions


def _results(suites, runs, seed, profiles, programs, unused):
    records = []
    for mode, cases in suites.items():
        first, second = runs[mode]
        require(first["restores"] == second["restores"], "重复运行的返回位置不一致")
        if mode == "static":
            require(not first["restores"], "静态试验不允许加载程序")
        else:
            require(first["restores"].keys() == programs.keys(), "重读程序集合不同")
            for name, repaired in first["restores"].items():
                program = programs[name]
                for event, pc in repaired.items():
                    require(event in program["entrypoints"] and program["steps"][0]["op"] == "pushFlow"
                            and program["steps"][0]["to"] == pc
                            and any(s["i"] == pc and s["op"] == "return" for s in program["steps"]),
                            "原程序不存在对应返回语句")
        for case, observed, repetition in zip(cases, first["cases"], second["cases"], strict=True):
            require(observed.get("scene") == repetition.get("scene") == case, "场景输入或顺序不符")
            records.append(evidence.assess(case, observed, repetition, seed, profiles, programs, unused))
    return records


def summary(report):
    cases = report["cases"]
    by_mode = {}
    for name in sorted({c["mode"] for c in cases}):
        group = [c for c in cases if c["mode"] == name]
        by_mode[name] = dict(count=len(group), reproduced=sum(c["reproduced"] for c in group),
                             entered=sum(c.get("entered", False) for c in group),
                             observers=sum(c.get("observer", False) for c in group),
                             upgrades=sum(c.get("upgraded", False) for c in group),
                             checked=sum(c["checked"] for c in group))
    local = {}
    for name in report["identities"]:
        trials = [c for c in cases if c["name"] == name and c["mode"] in ("direct", "missing", "dead")]
        if len(trials) == 10 and all(c["reproduced"] for c in trials):
            local[name] = all(c["checked"] for c in trials)
    return dict(build=report["build"], seed=report["seed"], identities=len(report["identities"]),
                profiles=len(local), matching_attributes=sum(local.values()), cases=len(cases),
                repeated=sum(c["repeatable"] for c in cases), reproduced=sum(c["reproduced"] for c in cases),
                checked=sum(c["checked"] for c in cases), by_mode=by_mode,
                outcomes=dict(Counter(issue for c in cases for issue in c["issues"])),
                query_results=dict(Counter(str(c["query"]) for c in cases if c.get("query") is not None)),
                unavailable=report["unavailable"], eligible=False, effect_verified=False)


def observe(cards, catalog, helpers, *, seed, manifest=inventory.STEAM, home=alignment.HOME):
    """Two independent .NET processes per suite; no callbacks, decks or state are persisted."""
    manifest, home = pool._local(manifest), pool._local(home)
    audit, profiles, rows = vp._inspect(cards, catalog, manifest, home)
    require(audit["relation"]["matched"], "无法核对完整的老练关系")
    programs, unused, failures = _programs(audit, profiles, rows, manifest, home, helpers)
    definitions = _definitions(profiles, programs, home)
    plans = _plans(audit, profiles, programs)
    runs, driver = _driver.invoke(home, seed, definitions, plans, programs)
    results = _results(plans, runs, seed, profiles, programs, unused)
    require(inventory._build(manifest) == audit["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1] == more_helpers.IR_DIGEST, "试验期间输入变化")
    return dict(build=audit["build"], seed=seed, source=audit["source"], relation=audit["relation"],
                identities=sorted(k for k, v in audit["results"].items() if v["identity"]),
                input_sha256=audit["input_sha256"], driver_sha256=driver, programs_sha256=digest(programs),
                restored_returns={k: v for k, v in runs["events"][0]["restores"].items() if v},
                unavailable=failures, cases=results, registration_inferred=True, live_verified=False,
                eligible=False, effect_verified=False)
