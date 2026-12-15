"""Two-run, in-memory KLink experiments with a single varying query per paired event."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge, novel_candidates
from ..bytecode import require
from ..experimental import probe as experiment
from . import contracts, lower


DRIVER = Path(__file__).with_name("SourceProbe.cs")
_digest = novel_candidates._digest


def info(home):
    return dict(kernel_source=experiment._source_sha(home),
                project=kernel_bridge._sha(experiment.ROOT / "Experimental.csproj"),
                driver=kernel_bridge._sha(DRIVER), cards_sha256=kernel_bridge.kernel_info(home)["cards_sha256"])


def _compile(work, home):
    source = home / "KLink.Bot"
    project = work / "SourceProbe.csproj"
    experiment._stage(experiment.ROOT / "Experimental.csproj", project, {
        "$(SourceRoot)/Effects/CardApi.cs": "$(SourceRoot)/Effects/Blueprint/KismetVm.cs",
        "$(Scratch)/CardApi.cs;ProbeExtensions.cs": "$(Scratch)/KismetVm.cs",
    })
    experiment._stage(DRIVER, work / "LegacyProbe.cs", {})
    experiment._stage(source / "Effects/Blueprint/KismetVm.cs", work / "KismetVm.cs", {
        "public int ProgramsExecuted":
            "public Action<KismetStep, Func<string, object?>>? SourceObservation;\n    public int ProgramsExecuted",
        "StepsExecuted++;":
            'StepsExecuted++;\n                SourceObservation?.Invoke(step, name => frame.Get(name, "local"));',
    })
    build = kernel_bridge.quiet_process(
        ["dotnet", "build", str(project), "-c", "Release", "--artifacts-path", str(work),
         "-p:SourceRoot=" + str(source), "-p:Scratch=" + str(work), "--nologo", "-v:q"],
        cwd=work, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    if build.returncode:
        raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-1600:])
    return work / "bin/SourceProbe/release/SourceProbe.dll"


def _run(home, signature, programs, cases, definitions):
    raw = (home / "BotData/cards.live.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == signature["cards_sha256"], "fixture_changed")
    templates = json.loads(raw)
    cards = {k: templates[k] for k in kernel_bridge.INERT}
    cards.update(definitions)
    payload = json.dumps(cases, allow_nan=False).encode()
    with TemporaryDirectory(prefix="KardsJJ-SourceProbe-") as folder:
        work = Path(folder)
        driver = _compile(work, home)
        for filename, value in (("cards.json", cards), ("segments.json", programs),
                                ("card-effects.json", {}), ("deck_code_ids.json", {})):
            (work / filename).write_text(json.dumps(value, allow_nan=False), encoding="utf8")

        def observe():
            process = kernel_bridge.quiet_process(["dotnet", str(driver)], input=payload, cwd=work,
                                                  capture_output=True, timeout=90)
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[-1200:])
            rows = [json.loads(line) for line in process.stdout.splitlines()]
            require([v["index"] for v in rows] == list(range(len(cases))), "observation_index")
            return rows

        once, repeat = observe(), observe()
        require(info(home) == signature, "kernel_changed")
        return once, repeat


def _query_only(plan):
    """A frontline held by the other side must never trigger this movement entry."""
    require(plan.mode == "paired_event" and plan.query in contracts.SIDE, "bad_counterfactual")
    rows = [r for r in plan.program["steps"] if r.get("fn") in (contracts.OPPOSITE, plan.query)]
    require([r["fn"] for r in rows] == [contracts.OPPOSITE, plan.query], "unsafe_counterfactual")
    program, _ = lower._pack([dict(rows[0], bo=0), dict(rows[1], bo=1), dict(op="return", bo=2)])
    pins = dict(plan.pins, output=None, result=None, read_at=-1, lookup_at=-1)
    return replace(plan, mode="paired_query", program=program, pins=pins, event=None, source_sites=[])


def _layouts(plan):
    if plan.mode == "paired_event":
        return ("empty", "ordered", "reversed", "lethal")
    if plan.mode == "paired_query":
        return ("opposing_front",)
    return {
        contracts.ALL: ("empty", "zones"),
        contracts.NEIGHBORS: ("isolated", "beside_hq", "between"),
        contracts.READ: ("missing", "blank", "duplicates"),
    }[plan.query]


def _prepare(plans, seed):
    programs, cases, groups, definitions = {}, [], [], {}
    for plan in plans:
        modes = [plan, _query_only(plan)] if plan.mode == "paired_event" else [plan]
        for mode in modes:
            key = "provider_%04d" % len(groups)
            programs[key] = mode.program
            start = len(cases)
            actor = mode.actor if mode.query in contracts.SIDE else None
            if actor:
                require(definitions.setdefault(actor, mode.definition) == mode.definition, "definition_conflict")
            for layout in _layouts(mode):
                for mirror in (False, True):
                    cases.append(dict(index=len(cases), alias=key, pins=mode.pins, layout=layout, mirror=mirror,
                                      actor=actor, seed=seed))
            groups.append((mode, range(start, len(cases))))
    return programs, cases, groups, definitions


def _expected_steps(program, branches):
    """Walk the projected control flow with an independently predicted condition sequence."""
    steps = program["steps"]
    pc, stack, seen, taken = 0, [], [], 0
    while len(seen) <= len(steps) * (len(branches) + 1):
        require(0 <= pc < len(steps), "invalid_pc")
        current = steps[pc]
        seen.append(pc)
        op = current["op"]
        if op == "return":
            require(not stack and taken == len(branches), "incomplete_path")
            return seen
        if op in ("jumpIfNot", "popFlowIfNot"):
            require(taken < len(branches), "unexpected_condition")
            if branches[taken]:
                pc += 1
            else:
                pc = stack.pop() if op == "popFlowIfNot" else current["to"]
            taken += 1
        elif op == "jump":
            pc = current["to"]
        elif op == "popFlow":
            pc = stack.pop()
        else:
            if op == "pushFlow":
                stack.append(current["to"])
            pc += 1
    raise ValueError("nonterminating_path")


def _expected_ids(plan, layout):
    # KLink's result order is observable. The live engine's order is unconfirmed.
    if plan.query == contracts.ALL:
        return [1, 41, 31] + ([44, 42, 43, 46] if layout == "zones" else [])
    if plan.query == contracts.NEIGHBORS:
        return {"isolated": [], "beside_hq": [41, 43], "between": [43, 44]}[layout]
    if plan.query == contracts.READ:
        return [43, 42, 43] if layout == "duplicates" else []
    require(plan.query in contracts.SIDE, "unknown_side_query")
    if layout == "empty":
        return [41]
    if plan.query == contracts.SUPPORT:
        if layout == "opposing_front":
            return [41, 42]
        if layout == "reversed":
            return [41, 43, 42]
    return [41, 42, 43]


def _placement(plan, layout, own, other):
    """Independent expected IDs, physical zones and slots, including mirrored support lines."""
    front = plan.mode == "paired_event"
    positions = {1: (own, own+4, 0), 41: (other, other+4, 0),
                 31: (own, 7, 0) if front else (own, own+4, 1)}
    support = {"ordered": [1, 2], "reversed": [2, 1], "lethal": [1, 2], "duplicates": [1, 2],
               "between": [2, 3, 1], "beside_hq": [1, 2, 3], "opposing_front": [1]}
    for n, slot in enumerate(support.get(layout, ()), 42):
        positions[n] = (other, other+4, slot)
    if layout == "isolated":
        positions[42] = (other, 7, 0)
    elif layout == "opposing_front":
        positions[43] = (other, 7, 0)
    elif layout == "zones":
        positions.update({44: (other, other+2, 0), 42: (own, own, 0), 43: (other, 8, 0),
                          46: (other, other+4, 1)})
    return positions


def _board(plan, case, before, ids):
    state = deepcopy(before)
    own, other = (2, 1) if case["mirror"] else (1, 2)
    cards = {v["id"]: v for v in state["cards"]}
    positions = {n: (c["side"], c["zone"], c["slot"]) for n, c in cards.items()}
    require(len(state["cards"]) == len(cards) and positions == _placement(plan, case["layout"], own, other),
            "fixture_placement")
    require(state["own"] == state["other"] == cards[41]["hp"] == cards[1]["hp"] == 20
            and cards[31]["side"] == cards[1]["side"] == own and cards[41]["side"] == other
            and not any(c["pinned"] or c["pin_sources"] for c in cards.values()), "bad_fixture")
    if plan.mode == contracts.PIN:
        for n in ids:
            if n != 41:
                cards[n]["pinned"] = True
                cards[n]["pin_sources"] = [31]
    result = None
    if plan.mode == "paired_query":
        require(cards[31]["zone"] == own+4 and cards[43]["zone"] == 7, "opposing_front_required")
    elif plan.mode == "paired_event":
        require(cards[31]["zone"] == 7 and all(cards[n]["side"] == other and cards[n]["zone"] == other+4
                                                for n in ids), "invalid_entry_fixture")
        result = []
        amount = plan.pins["amount"]
        state["other"] -= amount
        for n in ids:
            cards[n]["hp"] -= amount
            if cards[n]["hp"] <= 0:
                result.append(n)
                cards[n]["zone"] = 8
        if case["layout"] == "lethal":
            require(result == [42], "bad_lethal_fixture")
            cards[43]["slot"] = 1
        else:
            require(not result, "unexpected_destroyed")
    return state, result


def assess(plan, case, row, repeat):
    require("error" not in row, row.get("error", "missing_row"))
    require(_digest(row) == _digest(repeat), "different_repeat")
    require(row["programs_executed"] == 1 and not any(row[k] for k in (
        "warnings", "unresolved_jumps", "step_limit_hits", "faulted_programs", "unsupported_instructions",
        "unsupported_ops", "unimplemented_calls", "engine_gaps")), "engine_gap")
    ids = _expected_ids(plan, case["layout"])
    objects = [dict(card=n) for n in ids]
    source = ids if plan.query == contracts.READ else objects
    query_only = plan.mode == "paired_query"
    found = case["layout"] != "missing" if plan.query == contracts.READ else None
    conditions = [True] * len(ids) + [False]
    if found is not None:
        conditions = [found] + (conditions if found else [])
    elif query_only:
        conditions = []
    require(row["found"] is found, "unconfirmed_read_status")
    require(_digest(row["source"]) == _digest(source), "query_mismatch")
    require(_digest(row["items"]) == _digest([] if query_only else source), "read_mismatch")
    require(_digest(row["resolved"]) == _digest(objects if plan.mode == "GetCardFromID" else []),
            "lookup_mismatch")
    require(_digest(row["branches"]) == _digest(conditions), "wrong_branch")
    require(row["steps"] == _expected_steps(plan.program, conditions)
            and row["steps_executed"] == len(row["steps"]), "unexpected_flow")
    output = ids if plan.mode == "paired_event" else None
    require(_digest(row["output"]) == _digest(output), "append_mismatch")
    after, result = _board(plan, case, row["before"], ids)
    require(_digest(row["after"]) == _digest(after), "board_mismatch")
    require(_digest(row["result"]) == _digest(result), "destroyed_mismatch")
    return dict(layout=case["layout"], mirror=case["mirror"], query_only=query_only,
                source=source, visited=row["items"], resolved=row["resolved"], found=found,
                output=output, result=result, pinned=[c["id"] for c in after["cards"] if c["pinned"]],
                hq=[after["own"], after["other"]], steps=len(row["steps"]), conditions=conditions,
                trace_sha256=_digest(row), before_sha256=_digest(row["before"]), after_sha256=_digest(after))


def compare(alternatives):
    require(tuple(p["name"] for p in alternatives) == contracts.SIDE, "incomplete_comparison")
    comparisons = []
    for scope in ("trial", "counterfactual"):
        a, b = [p[scope] for p in alternatives]
        if {a["status"], b["status"]} != {"observed"}:
            return dict(status="unconfirmed", winner=None)
        for x, y in zip(a["cases"], b["cases"], strict=True):
            require(all(x[k] == y[k] for k in ("layout", "mirror", "before_sha256", "query_only")),
                    "different_starting_board")
            ids, other = ([v["card"] for v in row["source"]] for row in (x, y))
            comparisons.append(dict(layout=x["layout"], mirror=x["mirror"], query_only=x["query_only"],
                                    same_order=ids == other, same_targets=sorted(ids) == sorted(other),
                                    same_board=x["after_sha256"] == y["after_sha256"]))
    return dict(status="compared", cases=comparisons, winner=None, execution_verified=False)


def run(pending, home, signature, seed):
    if not pending:
        return
    programs, cases, groups, definitions = _prepare([p for _, p in pending], seed)
    once, repeat = _run(home, signature, programs, cases, definitions)
    offset = 0
    for report, original in pending:
        for scope in (("trial", "counterfactual") if original.mode == "paired_event" else ("trial",)):
            plan, indices = groups[offset]
            offset += 1
            try:
                checks = [assess(plan, cases[i], once[i], repeat[i]) for i in indices]
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                report[scope] = dict(status="unconfirmed", issue=str(exc)[:120])
            else:
                report[scope] = dict(status="observed", mode=plan.mode, repeatable=True,
                                     synthetic_continuation=plan.mode != "paired_event", cases=checks)
