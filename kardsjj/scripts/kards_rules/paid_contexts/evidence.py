"""Require an actual payment, identified callback, withholding, independent delta and mirror."""
from collections import defaultdict

from ..bytecode import require
from ..storage import digest
from . import fixtures, settlement as st


def _stable(row):
    return digest({k:row[k] for k in ("scene","before","after","acted","allowed","setup","charge","trace",
                 "receipts","exiles","omitted","output_frames","applied","moved","created","actions","reason")})


def _sane(row, scene, data):
    require(not row.get("error") and all(row["scene"][k]==v for k,v in scene.items()), "unexpected_scene")
    require(not any(row[k] for k in ("truncated","waiting","stop_further_actions","faults","unsupported_ops",
             "variant_fallbacks","unimplemented_calls")) and not row["after"]["is_finished"], "incomplete_payment")
    known = set()
    for f in row["output_frames"]:
        pg = data["staged"][f["name"]]
        require(f["body"] in pg.get("locals" if f["local"] else "entrypoints", {}), "unbound_nested_program")
        if f["local"]:
            known.add("<local-ran:"+f["body"]+">")
    require(set(row["state_issues"]) <= known, "unknown_payment_call")
    for w in row["outputs"]:
        require(digest(w["result"])==digest(w["value"]), "result_not_written")
    for q in row["queries"]:
        if q["source"] != 31 or q["fn"] not in st.WRITES:
            continue
        i = q["start"]-1
        require(0<=i<len(row["trace"]), "missing_call_pc")
        actual = row["trace"][i]
        frames = [f for f in row["output_frames"] if f["source"]==31 and f["start"]<=i<f["end"]]
        frame = min(frames,key=lambda f:f["end"]-f["start"])
        pg = data["staged"][scene["name"]]
        block = pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
        (step,) = [s for s in block if s["i"]==actual["pc"]]
        require(actual["kind"]=="step" and actual["source"]==31 and actual["fn"]==step["fn"]==q["fn"]
                and len(step["args"])==len(q["inputs"]), "payment_call_changed")
        for expr, value in zip(step["args"],q["inputs"]):
            if len(expr)==1 and set(expr).intersection({"name","int","bool","string"}):
                require(digest(next(iter(expr.values())))==digest(value), "literal_argument_changed")


def _event(row, disabled, scene, data):
    event, actor = scene["event"], scene["actor_id"]
    pg = data["staged"][scene["name"]]
    entry = pg["entrypoints"][event]
    args = [actor,1] if event==fixtures.ENTER else [actor]
    (active,), (control,) = row["receipts"], disabled["receipts"]
    require(active["before"]==control["before"]==control["after"]
            and active["start"]==control["start"]==control["end"]
            and active["subject"]==control["subject"]==actor and active["args"]==control["args"]==args
            and active["start"]<active["end"] and active["start"]>0, "callback_before_control")
    start, end = active["start"],active["end"]
    prefix = row["trace"][:start]
    require(prefix==disabled["trace"][:start] and prefix[-1]==dict(kind="event",source=31,target=actor,
            name=event,args=args), "wrong_payment_subject")
    frames = [f for f in row["output_frames"] if f["start"]==start and f["end"]==end]
    require(any(f["source"]==31 and f["body"]==event and f["subject"]==actor for f in frames)
            and not any(f["source"]==31 and f["body"]==event and f["start"]>=disabled["setup"]
                        for f in disabled["output_frames"]), "withheld_callback_executed")
    steps = [s["pc"] for s in row["trace"][start:end] if s["kind"]=="step" and s["source"]==31]
    require(steps and steps[0]==entry and event in data["tags"][scene["name"]], "wrong_callback_entry")
    for candidate in (row,disabled):
        seen = [(o["name"],o["source"],o["subject"]) for o in candidate["omitted"]]
        expected = [(scene["alternate"],31,actor)] if scene["alternate"] else []
        require(seen==expected, "second_callback_control")
    return dict(event=event,entry=entry,source=31,subject=actor,args=args,steps=steps,reached=True,
                immediate=st.diff(st.snapshot(active["before"]),st.snapshot(active["after"])))


def _bindings(row, original, scene, data):
    name, actor = scene["name"], scene["actor_id"]
    details = {}
    require(row["before"]==original["before"] and row["charge"]==original["charge"]
            and row["acted"]==original["acted"], "binding_changed_setup")
    if scene["alternate"]:
        require(original["omitted"]==[] and not original["scene"]["alternate"], "missing_unmodified_action")
        details["overlap"] = dict(event=scene["alternate"], identical=st.snapshot(row["after"])==st.snapshot(original["after"]))
        require(details["overlap"]["identical"], "removing_duplicate_changed_effect")
    if row["exiles"] or original["exiles"]:
        (w,), (old,) = row["exiles"], original["exiles"]
        host = data["exile"]["hosts"].get(scene["witness"])
        require(old==dict(w,mapped=False) and w["mapped"] and w["original"] is False
                and w["source"]==31 and w["actor"]==actor and w["name"]==scene["witness"]
                and scene["witness"] in data["profiles"] and w["host"]==host
                and w["offered"] is bool(host), "unverified_exile_receiver")
        for trial, expected in ((row,bool(host)),(original,False)):
            (result,) = [v for v in trial["outputs"] if v["source"]==31 and v["fn"]=="IsExile"]
            require(result["result"] is expected and result["value"] is expected, "exile_slot")
        details["exile"] = dict(actor=actor, host=host, old=False, proposed=bool(host))
    if scene["mark_edges"] and row["acted"]:
        units = st.snapshot(row["before"])["units"]
        card = units[actor]
        slots = sorted(c["slot"] for c in units.values() if c["zone"]==card["zone"])
        require(slots==list(range(len(slots))), "ambiguous_hand_order")
        checks = {"WasLeftMostCardWhenPlayedFromHand":card["slot"]==0,
                  "WasRightMostCardWhenPlayedFromHand":card["slot"]==slots[-1]}
        reads = [q for q in row["queries"] if q["source"]==31 and q["fn"] in checks]
        require(all(q["inputs"][0]==actor and q["result"] is checks[q["fn"]] for q in reads), "edge_lookup")
        details["edges"] = dict(slot=card["slot"],size=len(slots),checks=checks,reads=len(reads))
    sites = data["tag_sites"].get(name)
    if sites:
        details["tag_sites"] = sites
        for s in sites:
            reads = [q for q in row["queries"] if q["source"]==31 and q["fn"]==s["function"]]
            writes = [v for v in row["outputs"] if v["pc"]==s["pc"] and v["source"]==31]
            require(len(reads)==len(writes) and all(q["receiver"]==actor and w["slot"]==s["slot"] and
                    q["result"] is w["value"] is (s["tag"]==scene["tag"])
                    for q,w in zip(reads,writes)), "unbound_tag_query")
    return details


def _record(row):
    return dict(sha256=digest(row),before_sha256=digest(row.get("before")),after_sha256=digest(row.get("after")),
                trace_sha256=digest(row.get("trace")), error=row.get("error"), fn="PlayCard")


def _mirror(scene, receipt, proof):
    # Fixture IDs are owner-relative. Only zone codes and explicit sides reverse.
    def zone(code):
        return code - 1 + code%2 if code in range(1,7) else code
    result = []
    for change in proof["changes"]:
        past, now, key = change["before"],change["after"],change["field"]
        if key=="zone":
            past, now = zone(past),zone(now)
        elif key=="owner":
            past, now = (None if past is None else past==scene["owner"]), now==scene["owner"]
        result.append([change["id"],key,past,now])
    return digest([dict(scene,owner=0),receipt["target"]["steps"],receipt["payment"]["paid"],result,
                   [(r["fn"],r["position"]) for r in proof["operations"]]])


def assess(scene, pairs, variants, originals, data, seed):
    row, disabled = pairs[0]
    exp = dict(active=[digest(p[0]) for p in pairs], muted=[digest(p[1]) for p in pairs],
               scalar=[digest(p) for p in variants], originals=[digest(z) for z in originals],
               matched=False, disabled_entry_only=True, control_touched=False, bindings={})
    s = dict(scene=scene, active=_record(row), control=_record(disabled), experiment=exp, target=dict(event=scene["event"]),
             issues=[], counterOnly=False, accepted=False, checked=False, live_verified=False,
             transition_observed=False, negative_verified=False, grade="red", settlement={},
             eligible=False, output_verified=False, effect_verified=False, ok=False)
    try:
        require(len(pairs)==2 and pairs[0]==pairs[1] and len(variants)==3 and variants[0]==variants[2]
                and len(originals)==2 and originals[0]==originals[1], "unstable_replay")
        for i, arm in enumerate(pairs[0]):
            _sane(arm, dict(scene,enabled=not i), data)
            for trial in variants[:2]:
                other = trial[i]
                _sane(other, dict(scene,enabled=not i), data)
                require(not other["missing"] and _stable(other)==_stable(arm), "scalar_changes_resolution")
        s["payment"] = st.price(row,scene,data["definitions"],seed)
        require(st.price(disabled,scene,data["definitions"],seed)==s["payment"]
                and row["before"]==disabled["before"], "payment_control_changed")
        exp["matched"]=True
        if not row["acted"]:
            s.update(negative_verified=True, negative="insufficient", mirror_sha256=digest(dict(scene,owner=0)))
            return s
        s["target"]=_event(row,disabled,scene,data)
        exp["control_touched"]=True
        exp["bindings"]=_bindings(row,originals[0],scene,data)
        if st.snapshot(row["after"])==st.snapshot(disabled["after"]):
            s.update(negative_verified=True,negative="no_extra_result",mirror_sha256=digest(dict(scene,owner=0)))
            return s
        s["transition_observed"]=True
        proof = st.replay(row,disabled,data)
        require(proof["operations"] and proof["changes"], "no_extra_mutation")
        if exp["bindings"].keys() & {"exile","edges","tag_sites"}:
            require(st.snapshot(originals[0]["after"])!=st.snapshot(row["after"]), "binding_not_discriminating")
        s.update(checked=True,settlement=proof,mirror_sha256=_mirror(scene,s,proof),
                 counterOnly=all(c["field"]=="fields" for c in proof["changes"]))
    except (ValueError,TypeError,AttributeError,KeyError,IndexError,StopIteration) as exc:
        s["issues"].append(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    return s


def pair(group):
    tests = defaultdict(list)
    negatives = defaultdict(set)
    for sample in group["samples"]:
        sample.update(accepted=False,grade="red")
        tests[digest(dict(sample["scene"],owner=0))].append(sample)

    def matches(samples):
        return (len(samples)==2 and {s["scene"]["owner"] for s in samples}=={1,2}
                and all(not s["issues"] and s.get("mirror_sha256") for s in samples)
                and samples[0]["mirror_sha256"]==samples[1]["mirror_sha256"])
    for samples in tests.values():
        if matches(samples) and all(s["negative_verified"] for s in samples):
            negatives[samples[0]["scene"]["event"]].add(samples[0]["negative"])
    for samples in tests.values():
        if not all(s["checked"] for s in samples):
            continue
        event = samples[0]["scene"]["event"]
        if not matches(samples):
            continue
        if not {"insufficient","no_extra_result"} <= negatives[event]:
            continue
        for s in samples:
            s.update(accepted=True,grade="yellow")
    positive = [s for s in group["samples"] if s["accepted"]]
    group.update(accepted=bool(positive),accepted_count=len(positive),
                 checked_count=sum(s["checked"] for s in group["samples"]),
                 counterOnly=bool(positive) and all(s["counterOnly"] for s in positive),
                 negative_controls={k:sorted(v) for k,v in negatives.items()})
