"""Compare engine actions against a second implementation of the client's loops."""
from collections import Counter, defaultdict

from ..bytecode import require
from ..storage import digest
from .predict import EVENT, PREDICATE, BATTLE, HAND

SIDES = {1: "Left", 2: "Right"}
ZONES = {3: "HandLeft", 4: "HandRight", 5: "BoardHqLeft", 6: "BoardHqRight", 7: "BoardFrontline"}


def equal(actual, expected, issue):
    # Python's bool/int equality must not make a malformed pin look valid.
    require(digest(actual) == digest(expected), issue)


def phase(actual, expected, *, entry=False, contrast=False):
    require((contrast or not actual["extra"]) and actual["evidence"]["raw_choice"] is None, "nested_witness")
    expected_prelude = ([-1000000, -999999] if len(expected["frames"]) and entry == "flow"
                        else [-1000000] if entry else [])
    equal(actual["prelude"], expected_prelude, "dispatch")
    for field in ("pcs", "trace", "ranges", "draws"):
        equal(actual[field], expected[field], "replay_" + field)
    flags = expected["flags"]
    slots = defaultdict(list)
    for pin in expected["slots"]:
        slots[pin["fn"]].append((pin["index"], pin["slot"]))
    expected_flags = [dict(flag, written=True, slot=slot) for flag, (pc,slot) in
                      zip(flags, slots["IsCardReserved"], strict=True) if flag["index"] == pc]
    equal(actual["evidence"]["flags"], expected_flags, "flag_pin")
    require(len(flags) == len(expected_flags), "flag_pc")
    for (pc,slot), query, receipt in zip(slots["GetAllActiveStaticCards"], expected["reads"],
                                           actual["evidence"]["reads"], strict=True):
        items = receipt["ids"]
        equal(receipt, dict(slot=slot, index=pc, ids=items, written=True,
                            special=query["special"], reserve=query["reserve"]), "scope_pin")
        require(query["pc"] == pc and len(items) == query["count"] and digest(items) == query["sha256"],
                "wrong_catalog_order")
    equal(actual["writes"], [dict(fn="GetRandomCard", index=pc, slot=slot, source=31,
                                   value=choice["selected"], written=True)
                             for (pc,slot), choice in zip(slots["GetRandomCard"],expected["draws"],strict=True)],
          "random_pin")
    if not entry:
        require(not actual["returns"] and not actual["spawns"], "effect_in_predicate")


def _assert_empty(group):
    require(group["pcs"] == 0 and not any(group[k] for k in
            ("draws", "writes", "ranges", "returns", "spawns", "extra", "prelude")), "unexpected_body")


def _index(state):
    cards = {c["id"]: c for c in state["cards"]}
    require(len(cards) == len(state["cards"]) and all(type(k) is int for k in cards), "non_unique_instance")
    return cards


def _piece(card, stats, key, owner, zone, slot, blitz=False, bonus=0):
    expected = dict(name=key, id=card["id"], owner=owner, zone=ZONES[zone], slot=slot, is_gold=False,
                    cost=stats["cost"], attack=stats.get("attack", 0)+bonus, defense=stats.get("defense", 0)+bonus,
                    max_defense=stats.get("defense", 0)+bonus, operation=stats.get("operation_cost", 0),
                    heavy_armor=stats.get("heavy_armor", 0), cipher=stats.get("cipher", 0),
                    keywords=sorted(set(stats.get("keywords", [])) | ({"Blitz"} if blitz else set())
                                    | ({"HeavyArmor"} if stats.get("heavy_armor") else set())),
                    pinned_turns=0, custom_ability=stats.get('innate'))
    equal(card, expected, "unit_state")


def _admission(record, t, gate, log, db, enabled):
    equal(record["trial"], dict(t, enabled=enabled), "wrong_fixture")
    require(record["count"] == len(db["definitions"]) and record["error"] is None and
            record["waiting"] is False and record["last_pick"] is None and not record["unsupported"]
            and not record["unresolved"] and record["faults"] == 0, "engine_diagnostic")
    before = record["before"]
    initial = _index(before)
    owner = t["owner"]
    require(initial.keys() == ({1, 41, 31, 12} if t["target"] else {1, 41, 31}), "initial_roster")
    stats = db["definitions"]
    cost = stats[t["id"]]["cost"]
    _piece(initial[31], stats[t["id"]], t["id"], owner, 2+owner, 0)
    if t["target"]:
        side = 3-owner if t["enemy"] else owner
        _piece(initial[12], stats[t["target"]], t["target"], side,
               7 if t["front"] else side+4, 0 if t["front"] else 1)
    for side, uid in ((1,1),(2,41)):
        require(initial[uid]["owner"] == side and initial[uid]["zone"] == ZONES[side+4] and
                initial[uid]["slot"] == 0 and initial[uid]["defense"] == 20, "headquarters")
    left = cost-int(t["short"]) if owner == 1 else 0
    right = cost-int(t["short"]) if owner == 2 else 0
    equal(before, dict(cards=before["cards"], seed=t["seed"] & 0xffffffff, cursor=0, effects=0,
                       restrictions=0, left=left, right=right, slots=[12,12]), "initial_state")
    can = log is not None
    if gate is not None:
        phase(record["predicate"], gate)
        require(record["allowed"] is can and (not can or gate["allowed"]), "predicate")
    else:
        require(record["predicate"] is record["allowed"] is None, "extra_query")
    require(record["legal"] is can and record["played"] is can and record["events"] == int(can), "admission")
    active = log if enabled else None
    names = [f"<local-ran:{name}>" for q in (gate, active) if q for name, _ in q["frames"]
             if name not in (PREDICATE, EVENT)]
    equal(record["diagnostics"], dict(Counter(names)), "local_calls")
    if not active:
        _assert_empty(record["action"])
    if not can:
        require(not record["creations"] and not record["moves"], "denied_mutation")
        equal(before, record["after"], "denied_state")
    return cost


def _emissions(m, log, owner, db):
    steps = log["actions"]
    created, writes, calls = m["creations"], list(m["action"]["spawns"]), m["action"]["returns"]
    counts = Counter({owner + 4: 1})
    final = _index(m["after"])
    cursor = alpine = 0
    made = []
    moves = [dict(id=31, **{"from": ZONES[owner+2]}, to="Discard")]
    for s, call in zip(steps, calls, strict=True):
        key = s["fn"]
        require(call["fn"] == key and call["pc"] == s["pc"] and call["source"] == 31, "effect_order")
        if key == "DestroyCard":
            require(call["target"] == 12 and call["count"] == 2 and call["returned"] is None, "destruction")
            moves.append(dict(id=12, **{"from": _index(m["before"])[12]["zone"]}, to="Discard"))
            continue
        destination = s["location"]
        front = destination == 7
        instance = created[cursor]
        uid, name = instance["id"], s["key"]
        cursor += 1
        require(type(uid) is int and uid not in (1,12,31,41) and uid in final, "spawn_reused")
        equal(call, dict(fn=key, pc=s["pc"], source=31, target=None, count=12 if key==BATTLE else 10,
                         key=name, side=owner, front=front if key==BATTLE else None,
                         instigator=31, returned=uid, kind="CardInstance"), "spawn_arguments")
        _piece(instance, db["definitions"][name], name, owner, destination, 0)
        slot = counts[destination]
        counts[destination] += 1
        mountain = destination >= 5 and "Alpine" in instance["keywords"]
        _piece(final[uid], db["definitions"][name], name, owner, destination, slot, s["blitz"],
               alpine if mountain else 0)
        alpine += int(mountain)
        pin = "absent"
        if s["declared"] or key == HAND:
            item = writes.pop(0)
            common = dict(source=31, fn=key, index=s["pc"], slot=s["slot"], actual=uid)
            if key == HAND:
                equal(item, dict(common, arity=10, implicit_out=True, written=True, returned=uid, name=name,
                                 owner=owner, destination=ZONES[destination]), "hand_result")
                pin = "integer"
            else:
                equal(item, dict(common, kind="CardInstance"), "battle_result")
                pin = "object"
        made.append(dict(id=uid, key=name, zone=destination, slot=slot, blitz=s["blitz"], pc=s["pc"],
                         param=s["param"], readback=pin))
    require(len(created) == cursor and len({v["id"] for v in made}) == cursor and not writes, "extra_output")
    equal(m["moves"], moves, "move_order")
    return made

def verify(t, expected, pair, db, flow, *, contrast=False):
    gate, log = expected
    active, control = pair
    for m, enabled in zip(pair, (True, False), strict=True):
        cost = _admission(m, t, gate, log, db, enabled)
    for k in ("predicate", "before", "legal", "allowed", "played", "events"):
        equal(active[k], control[k], "different_control_" + k)
    before = active["before"]
    if not log:
        return dict(cost=0, generated=[], removed=[], selections=[], flags=[], queries=[],
                    steps=0, ranges=0, end=before["seed"])
    owner = t["owner"]
    phase(active["action"], log, entry="flow" if flow else "event", contrast=contrast)
    require(not control["creations"], "control_generated")
    off = dict(before, left=0, right=0, cards=[dict(c,zone="Discard") if c["id"] == 31 else c
                                              for c in before["cards"]])
    equal(control["after"], off, "disabled_state")
    equal(control["moves"], [{"id":31, "from":ZONES[owner+2], "to":"Discard"}], "disabled_moves")
    made = _emissions(active, log, owner, db)
    removed = [s["target"] for s in log["actions"] if s["fn"] == "DestroyCard"]
    final = _index(active["after"])
    cards = [dict(c,zone="Discard") if c["id"] in removed else c for c in off["cards"]]
    cards.extend(final[c["id"]] for c in made)
    equal(active["after"], dict(off,cards=sorted(cards,key=lambda c:c["id"]),seed=log["end"],
                               cursor=len(log["ranges"])), "unrelated_state_change")
    selections = [dict(count=len(p["input"]), candidates=p["input"], ordered=digest(p["input"]),
                       selected=p["selected"], index=p["index"], skip=p["skip"], cursor=p["cursor"])
                  for p in log["draws"]]
    require([s["key"] for s in made] == [d["selected"] for d in selections], "spawn_selection")
    return dict(cost=cost, generated=made, removed=removed, selections=selections,
                steps=log["pcs"], trace=log["trace"], flags=log["flags"], queries=log["reads"],
                ranges=len(log["ranges"]), stream=log["ranges"], end=log["end"], masked=log["masked"])


def _basis(receipt):
    scene, data = receipt["scene"], receipt["settlement"]
    def side_neutral(r):
        return dict(r, generated=[dict(c,zone="front" if c["zone"] == 7 else
                         "support" if c["zone"] in (5,6) else "hand") for c in r["generated"]])
    actual = {k:v for k,v in data.items() if k not in
              ("after_sha256","withheld_sha256","alternative_sha256","client")}
    return digest([dict(scene,owner=1),side_neutral(actual),side_neutral(data["client"])])


def assess(case, evidence, db, f):
    trial, official, sensitivity, direct = case
    name = trial["id"]
    program = f["programs"][name]
    entry = program["entrypoints"][EVENT]
    scene = dict(trial, name=name, event=EVENT)
    a,b,c,d = evidence
    exp = [digest(v) for v in evidence]
    receipt = dict(scene=scene, target=dict(source=31, event=EVENT, entry=entry),
                   grade="red", checked=False, negative_verified=False, accepted=False,
                   effect_verified=False, output_verified=False, eligible=False,
                   transition_observed=False, issues=[], experiment=exp, settlement={})
    try:
        require(exp[0] == exp[1] and exp[2] == exp[3], "unstable_generation")
        flow = program["steps"][0]["op"] == "pushFlow"
        for plan, pair_data in ((official,a),(direct,c)):
            query, body = plan
            if query:
                phase(pair_data[0]["predicate"], query)
            if body:
                phase(pair_data[0]["action"], body, entry="flow" if flow else "event", contrast=True)
        def choices(prediction):
            if not prediction:
                return []
            pins = [p for p in prediction["slots"] if p["fn"] == "GetRandomCard"]
            return [dict(local=pin["local"], pc=pin["index"], skip=d["skip"], candidates=d["input"], selected=d["selected"])
                    for pin,d in zip(pins,prediction["draws"],strict=True)]
        receipt["pool_test"] = dict(sensitivity, draws=len(official[1]["draws"]) if official[1] else 0,
                                    official=choices(official[1]), client=choices(direct[1]),
                                    positive=bool(official[1]), resolved=True)
        primary = verify(trial, official, a, db, flow)
        # The alternative pool is a sensitivity measurement only. It never
        # authorises a path, even if a nested trigger leaves no physical delta.
        client = verify(trial, direct, c, db, flow, contrast=True)
        client.update(eligible=False, other_sources=sorted({p["source"] for p in c[0]["action"]["extra"]}))
        gate = official[0]
        dependencies = sorted({name,*([trial["target"]] if trial["target"] else []),
                               *(i["key"] for r in (primary,client) for i in r["generated"])})
        data = dict(primary, dependencies=dependencies, client=client, sensitivity=sensitivity,
                    gate=dict(allowed=gate["allowed"], flags=gate["flags"], steps=gate["pcs"],
                              trace=gate["trace"], queries=gate["reads"]) if gate else None,
                    after_sha256=digest(a[0]["after"]), withheld_sha256=digest(a[1]["after"]),
                    alternative_sha256=digest(c[0]["after"]))
        receipt.update(settlement=data, transition_observed=bool(primary["generated"]))
        dependencies_used = {name,*([trial["target"]] if trial["target"] else []),
                             *(i["key"] for i in primary["generated"])}
        issues = sorted({v for n in dependencies_used for v in f["issues"][n]})
        data["client_issues"] = sorted({v for n in dependencies for v in f["issues"][n]})
        receipt.update(issues=issues, checked=bool(primary["generated"]) and not issues,
                       negative_verified=not primary["generated"] and not issues)
        receipt["mirror_sha256"] = _basis(receipt)
    except (KeyError, AttributeError, TypeError, IndexError, ValueError) as exc:
        receipt["issues"] = [str(exc) or "invalid_evidence"]
    return receipt


def validate(sample, row):
    s, target, e = sample["settlement"], sample["target"], sample["experiment"]
    require(sample["pool_test"]["resolved"] and sample["pool_test"]["positive"]
            and target["entry"] == row["entries"][EVENT] and target["source"] == 31
            and e[0] == e[1] and e[2] == e[3] and len(e) == 4
            and s["cost"] == row["cost"] and s["cost"] > 0 and s["steps"] > 0
            and s["after_sha256"] != s["withheld_sha256"]
            and _basis(sample) == sample["mirror_sha256"], "invalid_spawn_receipt")
    for full in (s, s["client"]):
        require(full["generated"] and len(full["stream"]) == full["ranges"] > 0
                and full["end"] == full["stream"][-1]["after"], "wrong_final_seed")
        for pin,draw in zip(full["generated"],full["selections"],strict=True):
            require(len(draw["candidates"]) == draw["count"] and digest(draw["candidates"]) == draw["ordered"]
                    and 0 <= draw["index"] < draw["count"] and
                    draw["candidates"][draw["index"]] == draw["selected"] == pin["key"]
                    and pin["zone"] in (2+sample["scene"]["owner"],4+sample["scene"]["owner"],7)
                    and pin["slot"] >= 0, "invalid_generation")


def pair(group):
    all_pairs = defaultdict(list)
    count = 0
    for sample in group["samples"]:
        sample.update(accepted=False, grade="red")
        all_pairs[digest(dict(sample["scene"], owner=1))].append(sample)
    boundaries = any(all(t["negative_verified"] for t in duo) and len(duo)==2
                     and {t["scene"]["owner"] for t in duo} == {1,2}
                     and duo[0]["scene"]["short"] for duo in all_pairs.values())
    for a,b in all_pairs.values():
        require({a["scene"]["owner"],b["scene"]["owner"]} == {1,2}, "missing_side")
        if boundaries and all(t["checked"] and not t["issues"] and t["transition_observed"]
                              and _basis(t) == t["mirror_sha256"] for t in (a,b)):
            require(a["mirror_sha256"] == b["mirror_sha256"], "asymmetric_generation")
            for t in (a,b):
                t.update(accepted=True,grade="yellow")
            count += 2
    group.update(accepted_count=count, accepted=bool(count), counterOnly=False,
                 checked_count=sum(s["checked"] for s in group["samples"]))
