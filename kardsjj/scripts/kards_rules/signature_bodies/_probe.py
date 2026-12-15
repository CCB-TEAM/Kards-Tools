"""Direct VM observation in a temporary build. The observer never substitutes a return value."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge
from ..bytecode import require
from ..entry_conditions import probe as definitions
from ..experimental import probe as experiment
from ..storage import digest


DRIVER = Path(__file__).with_name("SignatureProbe.cs")


def info(home):
    return dict(kernel_source=experiment._source_sha(home), cards_sha256=kernel_bridge.kernel_info(home)["cards_sha256"],
                project=kernel_bridge._sha(experiment.ROOT / "Experimental.csproj"),
                driver=kernel_bridge._sha(DRIVER))


@kernel_bridge.serialized_build
def _compile(work, home):
    source = home / "KLink.Bot"
    project = work / "SignatureProbe.csproj"
    experiment._stage(experiment.ROOT / "Experimental.csproj", project, {
        "$(SourceRoot)/Effects/CardApi.cs": "$(SourceRoot)/Effects/Blueprint/KismetVm.cs",
        "$(Scratch)/CardApi.cs;ProbeExtensions.cs": "$(Scratch)/KismetVm.cs",
    })
    experiment._stage(DRIVER, work / "LegacyProbe.cs", {})
    experiment._stage(source / "Effects/Blueprint/KismetVm.cs", work / "KismetVm.cs", {
        "public int ProgramsExecuted":
            "public Action<KismetProgram, KismetStep, object?>? SignatureObserver;\n    public int ProgramsExecuted",
        "StepsExecuted++;":
            "StepsExecuted++;\n                SignatureObserver?.Invoke(program, step, "
            "step.Condition?.Var is string name ? frame.Get(name, step.Condition.Scope) : null);",
        "? _api.InvokeByName(fn, receiver, args, ctx, out handled) : null;":
            "? LegacyProbe.Observe(_api, step, fn, receiver, args, ctx, out handled) : null;",
    })
    build = kernel_bridge.quiet_process(
        ["dotnet", "build", str(project), "-c", "Release", "--artifacts-path", str(work),
         "-p:SourceRoot=" + str(source), "-p:Scratch=" + str(work), "--nologo", "-v:q"],
        cwd=work, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    if build.returncode:
        raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-1600:])
    return work / "bin/SignatureProbe/release/SignatureProbe.dll"


def run(home, signature, programs, cases, cards):
    raw = (home / "BotData/cards.live.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == signature["cards_sha256"], "fixture_changed")
    data = json.loads(raw)
    fixtures = {k: data[k] for k in kernel_bridge.INERT}
    fixtures.update(cards)
    payload = json.dumps(cases, allow_nan=False).encode()
    with TemporaryDirectory(prefix="KardsJJ-SignatureProbe-") as folder:
        work = Path(folder)
        driver = _compile(work, home)
        for name, value in (("cards.json", fixtures), ("entries.json", programs),
                            ("card-effects.json", {}), ("deck_code_ids.json", {})):
            (work / name).write_text(json.dumps(value, allow_nan=False), encoding="utf8")

        def observe():
            process = kernel_bridge.quiet_process(["dotnet", str(driver)], input=payload, cwd=work,
                                                  capture_output=True, timeout=90,
                                                  env={k: v for k, v in os.environ.items()
                                                       if not k.upper().startswith("KLINK_")})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[-1200:])
            rows = [json.loads(line) for line in process.stdout.splitlines()]
            require([row["index"] for row in rows] == list(range(len(cases))), "signature_trial_index")
            return rows

        once, repeat = observe(), observe()
        require(info(home) == signature, "signature_trial_kernel_changed")
        return once, repeat


def _family(entry):
    names = [s["name"] for s in entry["effects"]]
    if names == ["WhichChooseOne", "NotEqual_ByteByte", "NotEqual_ByteByte"] + ["DamageCard"] * 3:
        return "choice_damage"
    if names == ["ForceCardChangeLocation"] * 2:
        return "exchange"
    return None


def _controls(entry, profile, family):
    require(not entry["conditional"] and not entry["eligible"] and entry["kind"] == "event"
            and entry["name"] == "OnPlayedFromHand" and profile["stats"]["kind"] == "order"
            and entry["used_inputs"] == [0, 1] and entry["external_inputs"] == [1]
            and len(entry["inputs"]) == 2, "unsupported_direct_inputs")
    program = entry["program"]
    require(entry["program_sha256"] == digest(program), "changed_entry_before_trial")
    if family == "choice_damage":
        require(profile["choice_targets"] == [True, True] and len(program.get("instance_defaults", {})) == 1,
                "unreviewed_target_choice")
        (field, amount), = program["instance_defaults"].items()
        require(type(amount) is int and 0 < amount <= 10 and amount == entry["default"]["value"],
                "bad_member_value")
        damages = [s for s in program["steps"] if s.get("fn") == "DamageCard"]
        for step, target in zip(damages, [0, 0, 1], strict=True):
            args = step["args"]
            require(args[:3] == [dict(var=entry["inputs"][target], scope="local"),
                                 dict(var=field, scope="instance"), dict(var="cardID", scope="instance")]
                    and args[3:6] == [dict(bool=False)] * 3 and len(step["outs"]) == 1
                    and step["outs"][0]["param"] == 6, "unconfirmed_damage_read")
            slot = step["outs"][0]["slot"]
            # An unused Boolean is not interchangeable with a consumed missing Boolean.
            require(sum(1 for s in program["steps"] for v in _variables(s) if v == slot) == 1,
                    "damage_return_consumed")
        for mode in (None, amount + 1):
            for choice, targets in ((0, [42, None]), (0, [43, 42]), (1, [42, 43]), (1, [43, 42])):
                yield dict(choice=choice, targets=targets, field=field, override=mode, front=False,
                           health=[amount+4, amount+6])
    elif family == "exchange":
        require(profile["select_target"] and not profile["choice_targets"] and not entry["branches"]
                and {m["name"] for m in entry["members"]} >= {"location", "locationNumber"},
                "unreviewed_exchange")
        for front in (False, True):
            for pair in ([42, 43], [43, 42], [42, 42]):
                yield dict(choice=0, targets=pair, field=None, override=None, front=front, health=[6, 8])
    else:
        raise ValueError("unsupported_family")


def _variables(value):
    if isinstance(value, list):
        for v in value:
            yield from _variables(v)
    if isinstance(value, dict):
        if "var" in value:
            yield value["var"]
        for v in value.values():
            yield from _variables(v)


def prepare(items, plans, manifest, seed):
    programs, cases, groups, staged = {}, [], {}, {}
    for key, name in sorted(plans):
        entry, graph = plans[key, name]
        if entry["conditional"]:
            entry["trial"] = dict(status="conditional_only")
            continue
        family = _family(entry)
        if not family:
            entry["trial"] = dict(status="no_independent_control")
            continue
        current, static = definitions.definitions(items, {key}, manifest)
        try:
            controls = list(_controls(entry, static[key], family))
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            entry["trial"] = dict(status="unreviewed_inputs", issue=str(exc)[:120])
            continue
        require(key not in programs, "duplicate_direct_event")
        staged.update(current)
        programs[key] = entry["program"]
        groups[key] = entry, graph, family
        for option in controls:
            for mirror in (False, True):
                cases.append(dict(index=len(cases), key=key, name=name, inputs=entry["inputs"], mirror=mirror,
                                  seed=seed, **option))
    return programs, cases, groups, staged


def _trace(entry, graph, case, row, repeat):
    require("error" not in row and digest(row) == digest(repeat), "non_repeatable_or_failed_trial")
    require(row["index"] == case["index"] and row["programs_executed"] == 1
            and row["steps_executed"] == len(row["pcs"])
            and not any(row[k] for k in ("engine_gaps", "unresolved_jumps", "step_limit_hits", "faulted_programs",
                                         "unsupported_instructions", "unsupported_ops", "unimplemented_calls")),
            "incomplete_trial")
    history = row["pcs"]
    if graph.prefix:
        require(history[:2] == [graph.prefix[0]["bo"], -1], "bad_prefix")
        history = history[2:]
    route = graph.trace(history)
    require(row["guards"] == [dict(pc=pc, value=state) for pc, state in route]
            and all(type(condition["value"]) is bool for condition in row["guards"]), "unconfirmed_condition")
    expected = {v["i"]: v["fn"] for v in entry["program"]["steps"] if v["op"] == "call"}
    require([(c["pc"], c["name"]) for c in row["calls"]] == [(i, expected[i]) for i in history if i in expected]
            and all(c["handled"] for c in row["calls"]), "missing_or_extra_invocation")
    for label, target in zip(case["inputs"], case["targets"], strict=True):
        require(row["values"][label] == (dict(card=target) if target else None), "target_alias")
    before = {u["id"]: u for u in row["before"]["units"]}
    after = {u["id"]: u for u in row["after"]["units"]}
    require(before.keys() == after.keys() == {1, 31, 41, 42, 43}
            and all(before[i] == after[i] for i in (1, 31, 41))
            and [before[i]["hp"] for i in (42, 43)] == case["health"]
            and before[42]["owner"] == before[43]["owner"] == (1 if case["mirror"] else 2)
            and before[31]["owner"] == (2 if case["mirror"] else 1)
            and all(row["before"][key] == row["after"][key] for key in ("own", "other")),
            "unexpected_fixture_change")
    return dict(paths=history, guards=row["guards"], before=[before[42], before[43]], after=[after[42], after[43]],
                before_front=row["before"]["front"], after_front=row["after"]["front"],
                calls=row["calls"], result_sha256=digest(row)), route


def _damage(entry, case, row, observation):
    choose, *effects = row["calls"]
    choice = case["choice"]
    targets = case["targets"][:1+choice]
    value = case["override"]
    amount = value if value is not None else entry["default"]["value"]
    fields = {} if value is None else {case["field"]: value}
    require(row["variables"] == fields and type(choose["result"]) is int and choose["result"] == choice
            and choose["name"] == "WhichChooseOne" and len(effects) == len(targets)
            and row["damage_warnings"] == row["warnings"] == len(effects), "unexpected_choice_or_warning")
    require([g["value"] for g in row["guards"]] == ([False] if choice == 0 else [True, False]), "wrong_branch")
    steps = {s["i"]: s for s in entry["program"]["steps"]}
    expected = deepcopy(observation["before"])
    for effect, target in zip(effects, targets, strict=True):
        slot, = steps[effect["pc"]]["outs"]
        require(effect["name"] == "DamageCard" and effect["result"] is None and row["values"][slot["slot"]] is None
                and digest(effect["args"]) == digest([{"card": target}, amount, 31, False, False, False, None]),
                "different_damage_call")
        expected[target-42]["hp"] -= amount
    require(expected == observation["after"] and observation["before_front"] == observation["after_front"],
            "damage_not_observed")
    observation.update(outcome="damage", amount=amount, hits=targets, unused_unfilled_outputs=len(effects))


def _exchange(entry, case, row, observation):
    first, second = row["calls"]
    a, b = case["targets"]
    before, after = observation["before"], observation["after"]
    left, right = before[a-42], before[b-42]
    dest = [right["zone"], right["slot"]]
    prior = [left["zone"], left["slot"]]
    require(not row["warnings"] and not row["guards"] and first["args"] == [a, 31, *dest, None, None, None]
            and first["result"] == [a != b, *prior] and second["args"] == [b, 31, *prior, None, None, None]
            and second["result"][:2] == [a != b, right["zone"]], "old_location_not_propagated")
    stores = [s["dst"] for s in entry["program"]["steps"] if s.get("dst_scope") == "instance"]
    require(len(stores) == 2 and [row["variables"][v] for v in stores] == dest, "missing_saved_location")
    for step, call in zip((v for v in entry["program"]["steps"] if v["op"] == "call"), row["calls"], strict=True):
        require(digest([row["values"][v["slot"]] for v in step["outs"]]) == digest(call["result"]),
                "location_return_not_captured")
    require(all(v["hp"] == w["hp"] and v["owner"] == w["owner"] for v, w in zip(before, after, strict=True)),
            "location_side_or_hp_changed")
    if a == b:
        require(before == after, "same_object_moved")
        outcome = "same_object_no_change"
    elif not case["front"]:
        outcome = "same_row_unchanged" if before == after else "same_row_changed"
    else:
        require(after[a-42]["zone"] == right["zone"] and after[b-42]["zone"] == left["zone"],
                "rows_not_exchanged")
        exact = after[a-42]["slot"] == right["slot"] and after[b-42]["slot"] == left["slot"]
        outcome = "exchanged" if exact else "rows_exchanged_position_differs"
    observation.update(outcome=outcome, copied=dest, old_location=prior)


def assess(entry, graph, family, rows):
    evidence, branches = [], set()
    for case, row, repeat in rows:
        record, route = _trace(entry, graph, case, row, repeat)
        branches.update(route)
        if family == "choice_damage":
            _damage(entry, case, row, record)
        else:
            require(family == "exchange", "unrecognized_family")
            _exchange(entry, case, row, record)
        evidence.append(dict(case=case, **record))
    outcomes = Counter(x["outcome"] for x in evidence)
    require({x["case"]["mirror"] for x in evidence} == {True, False}, "no_mirror")
    notes = ["second_input_supplied_explicitly", "legal_play_not_checked"]
    if family == "choice_damage":
        baseline = {(c["case"]["mirror"], c["case"]["choice"], tuple(c["case"]["targets"])): c["amount"]
                    for c in evidence if c["case"]["override"] is None}
        variant = {(c["case"]["mirror"], c["case"]["choice"], tuple(c["case"]["targets"])): c["amount"]
                   for c in evidence if c["case"]["override"] is not None}
        require(baseline.keys() == variant.keys() and len(baseline) == 8
                and all(variant[k] == n + 1 for k, n in baseline.items()), "missing_sensitivity_control")
        notes.extend(["damage_return_unused_and_unfilled", "only_declared_choices_run"])
    else:
        require(len(evidence) == 12 and outcomes["same_object_no_change"] == 4, "missing_exchange_control")
        notes.extend(k for k in ("same_row_unchanged", "rows_exchanged_position_differs") if outcomes[k])
    return dict(status="observed", family=family, repeatable=True, cases=evidence, outcomes=dict(outcomes),
                tested_edges=len(branches), edges=2*len(entry["branches"]), caveats=notes,
                legal_play_verified=False, execution_verified=False)


def trials(items, plans, manifest, home, seed):
    signature = info(home)
    programs, cases, groups, staged = prepare(items, plans, manifest, seed)
    if programs:
        first, second = run(home, signature, programs, cases, staged)
        for key, (entry, graph, family) in groups.items():
            records = [(case, a, b) for case, a, b in zip(cases, first, second, strict=True) if case["key"] == key]
            try:
                entry["trial"] = assess(entry, graph, family, records)
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                entry["trial"] = dict(status="unconfirmed", issue=str(exc)[:140], cases_sha256=digest(records))
    return signature
