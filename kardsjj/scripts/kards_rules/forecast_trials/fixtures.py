"""Infer a *set* from client links. A proposed ordering remains conditional."""
from .. import analysis, bytecode, catalog_contexts, flow, helper_evidence, static_evidence
from ..bytecode import require
from ..pool_spawns.fixtures import _target
from ..storage import digest

HAND, ATTACK, OBSERVE = "OnPlayedFromHand", "OnAfterAttack", "OnOtherCardForecasted"
FUNCTION = "Forecast"


def events(row):
    declared = set(row.get("entries", {}))
    issuers = {HAND, ATTACK} if FUNCTION in row.get("dependencies", ()) else set()
    return declared & (issuers | {OBSERVE})


def _count(data, local):
    if isinstance(data, list):
        return sum(_count(v, local) for v in data)
    if isinstance(data, dict):
        return (int(data.get("scope")=="local" and data.get("var")==local)
                + sum(_count(v, local) for v in data.values()))
    return 0


def _unused(step, steps):
    outs = step.get("outs")
    return bool(outs) and all(
        out["slot"] and step["args"][out["param"]].get("var")==out["slot"] and
        _count(steps, out["slot"])==1 for out in outs)


def declaration(program):
    steps = program["steps"]
    def calls(event):
        return [s for s in flow.reachable(steps, program["entrypoints"][event]) if s.get("fn")]
    entries = program["entrypoints"]
    sources = [(event, s) for event in sorted({HAND, ATTACK} & entries.keys())
               for s in calls(event) if s["fn"]==FUNCTION]
    info = {}
    if sources:
        (event, site), = sources
        require(len(site["args"])==2 and site["args"][0]=={"self":True}
                and site["outs"]==[dict(slot=site["args"][1]["var"],param=1)]
                and _unused(site,steps), "forecast_result_read")
        info.update(event=event, pc=site["bo"], slot=site["outs"][0]["slot"],
                    calls=[s["fn"] for s in calls(event)])
    if OBSERVE in entries:
        sites = calls(OBSERVE)
        effects = {s["fn"]:s for s in sites if s["fn"] in
                   {"ChangeAttack","ChangeDefense","DrawCardsFromDeckBySide"}}
        require(len(effects)==sum(s["fn"] in effects for s in sites)
                and len([s for s in sites if s["fn"]=="IsLocatedOnBoard"])==1,"observer_calls")
        if set(effects)=={"ChangeAttack","ChangeDefense"}:
            args = [effects[k]["args"] for k in ("ChangeAttack","ChangeDefense")]
            require(args[0][:2]==args[1][:2] and all(len(a)==6 and a[2:5]==[{"int":1},{"int":1},{"bool":False}]
                    for a in args) and any(s["fn"]=="GetAllUnitsOnBoard" for s in sites),
                    "observer_effect_shape")
            model = "other_allies"
        else:
            require(set(effects)=={"DrawCardsFromDeckBySide"} and
                    effects["DrawCardsFromDeckBySide"]["args"][1:5]==[
                        {"scope":"instance","var":"side"},{"int":1},{"bool":False},{"bool":False}],
                    "observer_draw_shape")
            model = "draw_one"
        info.update(observer=model, effects={k:v["bo"] for k,v in effects.items()})
    info["unread"] = sorted(fn for fn in {s.get("fn") for s in steps} if fn
            and all(_unused(s, steps) for s in steps if s.get("fn")==fn))
    return info


def infer(helpers, manifest, rows, actors):
    raw, source = helper_evidence.reviewed_export(manifest)
    require(source==helpers["source"],"weather_version")
    code = bytecode.decode(raw)
    pin = helpers["helpers"][FUNCTION]
    fn = code[pin["routine"]]
    start, announce = fn.steps[0], fn.steps[50]
    require(pin["signature"]==["object","out:num"] and pin["structural_unassigned_return"]
            and [x[0] for x in fn.steps.values()]==["set_array","on","return","end"]
            and announce[2][0]=="call" and announce[2][3][2]==start[1]
            and len(start[2])==3 and all(x[0]=="name" and x[2]==0 for x in start[2]),"weather_instructions")
    ids = [x[1] for x in start[2]]
    duplicates = [[f.index,pc] for f in code.values() if f.index!=fn.index for pc,s in f.steps.items()
                  if s[0]=="set_collection" and s[-1]==start[2]]
    require(len(set(ids))==3 and len(duplicates)==1,"weather_names_ambiguous")
    anchors = {name:rows[name]["static"]["related_ids"] for name in actors if rows[name]["static"]["related_ids"]}
    # An issuer may also link to its upgraded unit. Keep those references in the
    # audit, but never put a unit among the selectable weather orders.
    extras = {k:[n for n in v if rows[n]["kind"]!="order"] for k,v in anchors.items()}
    candidates = {tuple(sorted(n for n in links if rows[n]["kind"]=="order")) for links in anchors.values()}
    require(len(anchors)>=3 and len(candidates)==1,"weather_links_disagree")
    pool, = candidates
    require(len(set(pool))==len(pool)==3 and all(
        rows[name]["category"]=="spawnable" and rows[name]["kind"]=="order" and rows[name]["cost"]==0
        and {HAND,"OnHandTargetSelected","OnStartOfTurn"}<=set(rows[name]["entries"]) for name in pool),
        "weather_catalog")
    return dict(routine=fn.index, names=ids, selection_pc=50, repeated=duplicates, anchors=sorted(anchors),
                order=[pool[sorted(ids).index(n)] for n in ids], order_inferred=True, name_verified=False,
                excluded_links={k:v for k,v in extras.items() if v}, registration_inferred=True)


def _profile(entry, stat, program, issues):
    """Keep a current, doubly matched cost. Do not silently reuse an earlier static value."""
    require(set(stat["differing_fields"])=={"cost","cipher"} and stat["keyword_match"]
            and stat["select_target"] is True and not stat["choice_targets"] and not stat["wait_for_hand_target"]
            and not stat["custom_name_indices"] and not stat["innate_abilities"] and not stat["target_tax"]
            and not stat["heavy_armor"] and not stat["keywords"] and not stat["stats"]["range"]
            and not stat["effect_type"] and stat["stats"]["kind"]=="order" and
            entry["cost"]==stat["stats"]["cost"]==program["definition"]["kredits"] and
            stat["cipher"]==program["definition"]["cipher"] and stat["cipher"]>=0 and
            set(issues)<={"unknown_trigger_registration","unconfirmed_static_fields","incomplete_fields"},
            "weather_unconfirmed_static")
    return dict(range=0,heavy_armor=0,cipher=stat["cipher"],target_tax=0,effect_type=0,keywords=[],wait=False,
                select=True,targets=[],innate={})


def prepare(rows, db, names, helpers, manifest, index, home):
    ref = static_evidence.load_reference(home)
    require(ref["pinned"], "weather_reference")
    programs = {}
    def load(key):
        r = rows[key]
        require(r["compiled"] and r["static"]["reference_pinned"] and
                r["static"]["sha256"]==r["sha256"], "weather_source")
        programs[key] = analysis.recompile(dict(r, steam_build=db["build"]), manifest, index,
                                              r["program_sha256"], helpers=helpers)
    roots = sorted(k for k,row in rows.items() if row.get("compiled") and events(row))
    for key in roots:
        load(key)
    meta = {k:declaration(programs[k]) for k in roots}
    actors = sorted(k for k in meta if "event" in meta[k])
    offer = infer(helpers,manifest,rows,actors)
    for key in offer["order"]:
        load(key)
    unit = _target(rows, db, "infantry")
    needed = set(programs)|{unit}
    entries,_,ir,issues = catalog_contexts._projection(db,rows,programs,needed)
    require(set(ir)==set(programs) and not issues[unit], "weather_coverage")
    for e in entries:
        k = e["id"]
        if k not in programs:
            continue
        static = rows[k]["static"]
        tags = ref["live"][k]["usedTriggers"]
        require(not static["suppression_trigger_count"] and set(tags)<=set(programs[k]["entrypoints"])
                and len(tags)==len(set(tags))==static["trigger_count"]==len(static["trigger_indices"]),
                "weather_event_registration")
        e["events"] = tags
        if not e["profile"]:
            e["profile"]=_profile(e,static,programs[k],issues[k])
        else:
            allowed = {"unknown_trigger_registration"}
            if k in offer["order"]:
                allowed.add("unknown_custom_name")
            require(not set(issues[k])-allowed and static["reference_match"],"weather_incomplete_profile")
    guides = [k for k in actors if meta[k]["event"]==HAND and "observer" not in meta[k]
              and not programs[k]["definition"]["chooseOneOptionCount"]
              and not programs[k]["definition"]["selectTargetOnPlayedFromHand"]
              and "DrawCardsFromDeckBySide" not in meta[k]["calls"]]
    require(guides, "weather_guide")
    guide = min(guides,key=lambda k:(len(programs[k]["entrypoints"]),len(programs[k]["steps"]),k))
    return dict(offer=offer, entry_map={e["id"]:e for e in entries if e["id"] in needed},
                programs=programs,meta=meta,entries=entries,ir=ir,issues=issues,
                guide=guide,unit=unit,targets=names,projection_sha256=digest(entries))


def scenes(data, seed):
    for name in data["targets"]:
        info = data["meta"][name]
        for watching in (False,True):
            if ("observer" if watching else "event") not in info:
                continue
            key = data["guide"] if watching else name
            event = data["meta"][key]["event"]
            attack = event==ATTACK
            entry = data["entry_map"][key]["profile"]
            require(not entry["targets"] or entry["targets"]==[False,False],"weather_choice")
            for owner in (1,2):
                common = dict(id=key, event=event, unit=data["unit"], owner=owner, seed=seed,
                              option=0 if entry["targets"] else None, short=False,
                              observer=name if watching else None, target=attack or entry["select"],
                              unit_target=entry["select"], foreign=False, muted=False, variant="native")
                for i in (0,1,2,-1,3):
                    yield dict(common,index=i)
                yield dict(common,index=0,short=True)
                if watching:
                    yield dict(common,index=0,foreign=True)


def arms(t):
    return [t, dict(t,index=-1), dict(t,muted=True), dict(t,variant="no_autoplay"),
            dict(t,variant="no_forecast_tag")]
