"""Confirm a narrow set of observable effects in disposable KLink scenes."""
from copy import deepcopy
import hashlib
import json

from .. import asset_registry, compiler, inventory, kernel_bridge, result_slots, static_evidence
from ..actions import probe as actions
from ..bytecode import require
from ..experimental import probe as experiment
from ..selection_scenes import probe as selections
from ..storage import digest
from .recovery import SELECTOR


def _repeat(run):
    first = run()
    require(digest(first) == digest(run()), "not_repeatable")
    return first


def _clean(row):
    require(row["entryReached"] and not row.get("error") and not row.get("unimplemented")
            and not row.get("missingDependencies") and not row.get("choicePending"), "kernel_diagnostic")


def _movement(key, program, home, seed):
    calls = [r for r in program["steps"] if r.get("fn")]
    require(len(calls) == 1 and calls[0]["fn"] == result_slots.DRAW and
            [out["param"] for out in calls[0]["outs"]] == [5], "movement_contract")
    row = _repeat(lambda: actions.probe_action([key], {key: program}, home=home, seed=seed,
                                               event="OnMoveToFrontline")[0])
    _clean(row)
    before, after = row["before"], row["after"]
    first = before["decks"][0][0]
    require(row["ok"] and row["stimulusAccepted"] and row["dispatchCount"] == 1 and
            not row["nestedDispatch"] and row["sceneBefore"]["location"] == 5 and row["sceneAfter"]["location"] == 7 and
            after["decks"] == [before["decks"][0][1:], before["decks"][1]] and
            after["hands"] == [[*before["hands"][0], first], before["hands"][1]], "draw_transition")
    require(len(row["outputs"]) == 1 and row["outputs"][0]["expectedSlots"] == [calls[0]["outs"][0]["slot"]]
            and row["outputs"][0]["write"] and not row["outputs"][0]["warning"], "draw_slot")
    return dict(scope="moved_and_drew", drawn_id=first, dispatch_count=row["dispatchCount"],
                output_slot_written=True, list_contents_verified=False, digest=digest(row))


def _pickup(key, program, run, static, dependencies, items):
    pool = selections.fixed_pool(program)
    require(pool and set(pool) == static | dependencies, "pool_mismatch")

    def tree(mode):
        group = run(mode, program)
        selections._audit(group, program, dependencies, static)
        require(group["enumerationComplete"] and group["fixedPool"] == list(pool), "missing_path")
        result = []
        for row in group["paths"]:
            _clean(row)
            require(row["choiceVerified"] and not row["continuationPending"] and len(row["replies"]) == 1
                    and row["name"] == key and row["played"] and row["canPlay"], "unresolved_selection")
            reply = row["replies"][0]
            i, made = reply["index"], reply["createdId"]
            require([x["name"] for x in reply["offers"]] == list(pool)
                    and [x["cost"] for x in reply["offers"]] == [items[n]["cost"] for n in pool]
                    and reply["kind"] == "pool" and reply["selected"]["name"] == pool[i], "offer_identity")
            old, new = row["before"], row["after"]
            require(31 in old["hands"][0] and new["hands"] == [[x for x in old["hands"][0] if x != 31] + [made],
                    old["hands"][1]] and new["kredits"] == old["kredits"] - old["cost"], "selected_hand")
            damage = sum(s["args"][1]["int"] for s in program["steps"] if s.get("fn") == "DamageCard")
            require(new["hq"] == [old["hq"][0] - damage, old["hq"][1]], "hq_transition")
            warnings = [o["fn"] for o in row["outputs"] if o["warning"]]
            require((row["ok"] and not warnings) or (mode == "baseline" and row["status"] == "vm_warning"
                    and warnings == ["DamageCard"] and damage > 0), "unexplained_warning")
            # KLink's board projection only stores hand IDs. Fresh runs can
            # reuse 1001 for different cards, so include the observed identity.
            result.append(dict(index=i, selected=pool[i], created_id=made, own_hq=new["hq"][0],
                               state_digest=digest([new, row["created"], reply["selected"]]), warnings=warnings))
        require(sorted(x["index"] for x in result) == list(range(len(pool))), "choice_indices")
        return sorted(result, key=lambda x: x["index"])

    baseline = _repeat(lambda: tree("baseline"))
    if any(x["warnings"] for x in baseline):
        adjusted = _repeat(lambda: tree("damage"))
        require(adjusted == [dict(x, warnings=[]) for x in baseline], "damage_adapter_changed_state")
    return dict(scope="offered_and_received", pool=list(pool), paths=baseline,
                damage_adapter_compared=any(x["warnings"] for x in baseline), damage_return_verified=False)


def _created(row, calls):
    _clean(row)
    require(row["ok"] and row["played"] and row["canPlay"], "spawn_not_observed")
    ordered = [call["args"][2]["name"] for call in calls]
    require([x["name"] for x in row["created"]] == ordered, "spawn_order")
    instances = [x["id"] for x in row["created"]]
    board = {x["id"]: x for x in row["after"]["units"]}
    require(len(set(instances)) == len(instances) and
            all(board[i]["owner"] == 1 and board[i]["location"] == 5 and board[i]["name"] == n
                for i, n in zip(instances, ordered)), "spawn_location")
    return instances


def _spawn(program, entry, run):
    by_pc = {r["bo"]: r for r in program["steps"]}
    calls = [by_pc[pc] for pc in entry["assignment_order"] if by_pc[pc]["op"] == "call"]
    require(calls and all(c["fn"] == result_slots.BOARD and len(c["args"]) == 12
                          and [o["param"] for o in c["outs"]] == [10] and c["args"][1] == {"bool": False}
                          for c in calls), "spawn_contract")
    raw = _repeat(lambda: run("baseline", program))
    trial = _repeat(lambda: run("spawn", program))
    ids = _created(trial, calls)
    require(ids == _created(raw, calls) and raw["after"] == trial["after"], "spawn_adapter_changed_state")
    require(len(trial["outputs"]) == len(calls) and len(trial["evidence"]) == len(calls), "spawn_count")
    ledger = []
    for call, obj, event, out in zip(calls, ids, trial["evidence"], trial["outputs"], strict=True):
        slot, flag = call["outs"][0]["slot"], call["args"][11]["bool"]
        require(event["spawner"] == 31 and event["spawned"] == obj and event["flag"] is flag
                and event["method"] == (6 if flag else 3) and out["expectedSlots"] == [slot]
                and out["write"] == f"{slot} = {obj}", "spawn_output")
        ledger.append(dict(name=call["args"][2]["name"], id=obj, method=event["method"], flag=flag))
    # Vary the unassigned text in isolated controls only. The name and type of
    # the native default still cannot be certified by these KLink observations.
    controls = []
    if entry["uninitialized_temporaries"]:
        for value in ("", "probe"):
            variant = deepcopy(program)
            for call in variant["steps"]:
                if (call.get("fn") == result_slots.BOARD and
                        call["args"][4].get("var") in entry["uninitialized_temporaries"]):
                    call["args"][4] = {"str": value}
            response = run("spawn", variant)
            controls.append(_created(response, calls) == ids and response["after"] == trial["after"])
    return dict(scope="created_and_id_written", objects=ledger, text_control_agreement=controls,
                default_value_verified=False, original_slot_writes=[x["write"] for x in raw["outputs"]])


def info(home):
    return dict(selection=selections.tree_info(home), movement=actions.action_info(home),
                spawn=experiment.experimental_info(home))


def observe(key, entry, program, items, samples, home, seed, source, manifest=inventory.STEAM):
    pool = set(entry["destinations"])
    dependencies = pool & samples.keys()
    static = pool - dependencies
    if entry["name"] == "OnMoveToFrontline":
        result = _movement(key, program, home, seed)
    else:
        chooser = entry["name"] == SELECTOR
        meta = source["selection" if chooser else "spawn"]
        driver = (selections._build(home, meta["tree_sha256"]) if chooser else
                  experiment._build(home, meta["experiment_sha256"]))
        raw = (home / "BotData/cards.live.json").read_bytes()
        require(hashlib.sha256(raw).hexdigest() == meta["cards_sha256"], "fixture_changed")
        baseline = json.loads(raw)
        definitions = {name: baseline[name] for name in kernel_bridge.INERT}
        for name in sorted(pool):
            item = items[name]
            reader = asset_registry if item.get("record_source") == "registry" else inventory
            fields = static_evidence.parse_record(item, reader.read_record(item, manifest))
            definitions[name] = dict(compiler.definition(item), name=name,
                                     selectTargetOnPlayedFromHand=fields["select_target"])
        fixture = dict(hand=[kernel_bridge.INERT[1]] * 2, deck=[kernel_bridge.INERT[1]] * 4,
                       maxDepth=3, maxPaths=16) if chooser else None

        def run(mode, current):
            # The reference field here is compiler.compile_current's freshly
            # emitted program, never the historical IR in alignment.load_index.
            programs = {name: samples[name].reference for name in dependencies}
            programs[key] = current
            return experiment._observe([key], programs, seed, mode, True, driver, definitions,
                                       sorted(dependencies), static, scene=fixture)[0]

        result = (_pickup(key, program, run, static, dependencies, items) if chooser
                  else _spawn(program, entry, run))
    return dict(result, status="observed", repeatable=True, compiled_dependencies=sorted(dependencies),
                static_only=sorted(static), dependency_effects_verified=False, whole_card=False)
