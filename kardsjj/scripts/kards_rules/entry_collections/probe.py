"""Verify the cursor separately from asynchronous or unresolved loop consumers."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge, novel_candidates
from ..bytecode import require
from ..experimental import probe as experiment


DRIVER = Path(__file__).with_name("CollectionProbe.cs")


def info(home):
    return dict(kernel_source=experiment._source_sha(home),
                project=kernel_bridge._sha(experiment.ROOT / "Experimental.csproj"),
                driver=kernel_bridge._sha(DRIVER), cards_sha256=kernel_bridge.kernel_info(home)["cards_sha256"])


def _compile(work, home):
    source = home / "KLink.Bot"
    project = work / "CollectionProbe.csproj"
    experiment._stage(experiment.ROOT / "Experimental.csproj", project, {
        "$(SourceRoot)/Effects/CardApi.cs": "$(SourceRoot)/Effects/Blueprint/KismetVm.cs",
        "$(Scratch)/CardApi.cs;ProbeExtensions.cs": "$(Scratch)/KismetVm.cs",
    })
    experiment._stage(DRIVER, work / "LegacyProbe.cs", {})
    experiment._stage(source / "Effects/Blueprint/KismetVm.cs", work / "KismetVm.cs", {
        "public int ProgramsExecuted":
            "public Action<KismetStep, Func<string, object?>>? CursorObservation;\n    public int ProgramsExecuted",
        "StepsExecuted++;":
            'StepsExecuted++;\n                CursorObservation?.Invoke(step, name => frame.Get(name, "local"));',
    })
    build = kernel_bridge.quiet_process(
        ["dotnet", "build", str(project), "-c", "Release", "--artifacts-path", str(work),
         "-p:SourceRoot=" + str(source), "-p:Scratch=" + str(work), "--nologo", "-v:q"],
        cwd=work, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    if build.returncode:
        raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-1600:])
    return work / "bin/CollectionProbe/release/CollectionProbe.dll"


def _run(home, signature, programs, cases, definitions):
    raw = (home / "BotData/cards.live.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == signature["cards_sha256"], "fixture_changed")
    templates = json.loads(raw)
    cards = {k: templates[k] for k in kernel_bridge.INERT}
    cards.update(definitions)
    # Draw probes must discover the actual IDs. Do not disclose the Python
    # expectations to the driver, even as unused sample inputs.
    payload = json.dumps([dict(c, items=[]) if c.get("draw_source") else c for c in cases],
                         allow_nan=False).encode()
    with TemporaryDirectory(prefix="KardsJJ-CollectionProbe-") as folder:
        work = Path(folder)
        driver = _compile(work, home)
        for filename, value in (("cards.json", cards), ("parts.json", programs),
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


def inputs(projection):
    """Explicit values. A repeated ID is the same object on both visits."""
    sequence = [45, 42, 45, 43] if projection.kind == "Object" else [9, 0, -2, 9]
    yield [], False
    yield sequence[:1], False
    yield sequence, False
    if projection.cursor.break_pin:
        yield sequence, True


def _expected_steps(program, n):
    steps = program["steps"]
    pc, stack, seen, taken = 0, [], [], 0
    while len(seen) <= len(steps) * (n + 1):
        current = steps[pc]
        seen.append(pc)
        op = current["op"]
        if op == "return":
            require(not stack and taken == n + 1, "incomplete_model_path")
            return seen
        if op in ("jumpIfNot", "popFlowIfNot"):
            if taken < n:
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
    raise ValueError("nonterminating_model")


def assess(projection, program, case, row, repeat):
    require("error" not in row, row.get("error", "no_row"))
    require(novel_candidates._digest(row) == novel_candidates._digest(repeat), "different_repeat")
    require(row["programs_executed"] == 1 and not any(row[k] for k in (
        "warnings", "unresolved_jumps", "step_limit_hits", "faulted_programs", "unsupported_instructions",
        "unsupported_ops", "unimplemented_calls", "engine_gaps")), "engine_gap")
    source = [dict(card=n) if projection.kind == "Object" else n for n in case["items"]]
    visited = [] if case["stop"] else source
    expected = [dict(index=i, item=value) for i, value in enumerate(visited)]
    require(novel_candidates._digest(row["input"]) == novel_candidates._digest(source), "input_mutation")
    require(novel_candidates._digest(row["reads"]) == novel_candidates._digest(expected), "item_or_index_changed")
    require(novel_candidates._digest(row["conditions"]) == novel_candidates._digest(
            [True] * len(visited) + [False]), "predicate_mismatch")
    require(row["steps"] == _expected_steps(program, len(visited)) and row["steps_executed"] == len(row["steps"]),
            "unexpected_flow")
    output = None
    if projection.body:
        output = [v["card"] for v in visited] if projection.body == "append_card_id" else visited
        output = case.get("prior", []) + output
    require(novel_candidates._digest(row["output"]) == novel_candidates._digest(output), "append_mismatch")
    detail = dict(items=source, stopped=case["stop"], visited=visited, output=output, steps=len(row["steps"]),
                  trace_sha256=novel_candidates._digest(row))
    if case.get("draw_source"):
        full = case["full"]
        require(row["zones"] == dict(deck=[81, 82, 83, 84][len(source):],
                                     hand=list(range(50, 60)) if full else source,
                                     other=[91, 92, 93, 94], discard=source if full else []), "draw_zones")
        detail.update(zones=row["zones"], prior=case["prior"], full_hand=full)
    return detail


def run(candidates, home, signature, seed, draws=()):
    programs, cases, groups, definitions = {}, [], [], {}
    for i, (record, projection) in enumerate(candidates):
        key = "fragment_%04d" % i
        program, pins = projection.trial_program()
        programs[key] = program
        start = len(cases)
        for items, stop in inputs(projection):
            cases.append(dict(index=len(cases), alias=key, pins=pins, kind=projection.kind,
                              items=items, stop=stop, seed=seed))
        groups.append((record, projection, program, range(start, len(cases)), projection.body or "cursor_only"))
    for i, (record, projection, draw) in enumerate(draws):
        key = "draw_%04d" % i
        program, pins = draw.stage(projection)
        programs[key] = program
        definitions[draw.key] = draw.definition
        start = len(cases)
        for prior, full in (([], False), ([63, 63], False), ([], True)):
            cases.append(dict(index=len(cases), alias=key, pins=pins, kind="Int", items=[81, 82, 83][:draw.count],
                              stop=False, seed=seed, draw_source=draw.key, prior=prior, full=full))
        scope = "draw_event" if draw.entry else "draw_segment"
        groups.append((record, projection, program, range(start, len(cases)), scope))
    if not cases:
        return
    once, repeat = _run(home, signature, programs, cases, definitions)
    for record, part, program, indices, scope in groups:
        try:
            checks = [assess(part, program, cases[i], once[i], repeat[i]) for i in indices]
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            record["trial"] = dict(status="unconfirmed", issue=str(exc)[:120])
        else:
            record["trial"] = dict(status="observed", scope=scope,
                                   synthetic_input=not scope.startswith("draw_"),
                                   synthetic_continuation=scope != "draw_event",
                                   repeatable=True, cases=checks)
