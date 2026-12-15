"""Build and run the direct entry observer entirely in an isolated temporary directory."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge
from ..bytecode import require
from ..experimental import probe as experiment
from . import evidence, project


DRIVER = Path(__file__).with_name("OperandProbe.cs")


def info(home):
    return dict(kernel_source=experiment._source_sha(home), cards_sha256=kernel_bridge.kernel_info(home)["cards_sha256"],
                project=kernel_bridge._sha(experiment.ROOT / "Experimental.csproj"),
                driver=kernel_bridge._sha(DRIVER))


@kernel_bridge.serialized_build
def _compile(work, home):
    source = home / "KLink.Bot"
    project_file = work / "OperandProbe.csproj"
    experiment._stage(experiment.ROOT / "Experimental.csproj", project_file, {
        "$(SourceRoot)/Effects/CardApi.cs": "$(SourceRoot)/Effects/Blueprint/KismetVm.cs",
        "$(Scratch)/CardApi.cs;ProbeExtensions.cs": "$(Scratch)/KismetVm.cs",
    })
    experiment._stage(DRIVER, work / "LegacyProbe.cs", {})
    experiment._stage(source / "Effects/Blueprint/KismetVm.cs", work / "KismetVm.cs", {
        "public int ProgramsExecuted":
            "public Action<KismetProgram, KismetStep, object?>? OperandObserver;\n    public int ProgramsExecuted",
        "StepsExecuted++;":
            "StepsExecuted++;\n                OperandObserver?.Invoke(program, step, "
            "step.Condition?.Var is string name ? frame.Get(name, step.Condition.Scope) : null);",
        "? _api.InvokeByName(fn, receiver, args, ctx, out handled) : null;":
            "? LegacyProbe.Invoke(_api, step, fn, receiver, args, ctx, out handled) : null;",
    })
    build = kernel_bridge.quiet_process(
        ["dotnet", "build", str(project_file), "-c", "Release", "--artifacts-path", str(work),
         "-p:SourceRoot=" + str(source), "-p:Scratch=" + str(work), "--nologo", "-v:q"],
        cwd=work, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    if build.returncode:
        raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-1600:])
    return work / "bin/OperandProbe/release/OperandProbe.dll"


def _run(home, signature, programs, cases, definitions):
    raw = (home / "BotData/cards.live.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == signature["cards_sha256"], "fixture_changed")
    templates = json.loads(raw)
    cards = {k: templates[k] for k in kernel_bridge.INERT}
    cards.update(definitions)
    payload = json.dumps(cases, allow_nan=False).encode()
    with TemporaryDirectory(prefix="KardsJJ-OperandProbe-") as folder:
        work = Path(folder)
        driver = _compile(work, home)
        for path, value in (("cards.json", cards), ("events.json", programs),
                            ("card-effects.json", {}), ("deck_code_ids.json", {})):
            (work / path).write_text(json.dumps(value, allow_nan=False), encoding="utf8")

        def observe():
            process = kernel_bridge.quiet_process(["dotnet", str(driver)], input=payload, cwd=work,
                                                  capture_output=True, timeout=90,
                                                  env={k: v for k, v in os.environ.items()
                                                       if not k.upper().startswith("KLINK_")})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[-1200:])
            rows = [json.loads(line) for line in process.stdout.splitlines()]
            require([v["index"] for v in rows] == list(range(len(cases))), "observation_index")
            return rows

        once, repeat = observe(), observe()
        require(info(home) == signature, "kernel_changed")
        return once, repeat


def family(entry):
    effects = sorted(v["name"] for v in entry["effects"])
    roles = {
        "cost": (project.BUFF, "ChangeOperationCost"),
        "identity": (evidence.OPPOSITE, "GetLocationCardBySide", "DamageCard"),
        "draw": (project.ABILITY, evidence.OPPOSITE, "DrawCardsFromDeckBySide"),
        "turn": (evidence.TURN, project.ABILITY, evidence.OPPOSITE, "GetLocationCardBySide", "DamageCard"),
        "discard": (project.ABILITY, evidence.OPPOSITE, "DiscardRandomCardFromHand"),
    }
    return next((k for k, v in roles.items() if effects == sorted(v)), None)


def _layouts(kind):
    # Layout, synthetic turn of entry, subject owned by the other side.
    if kind == "cost":
        for name in ("blank", "same", "foreign"):
            yield name, 4, False
    elif kind == "identity":
        yield "same", 4, False
        yield "different", 4, False
    else:
        for other in (False, True):
            for name in ("grant", "absent", "foreign"):
                yield name, 4, other
            if kind == "draw":
                yield "grant", 0, other
            if kind == "turn":
                yield "grant", 5, other
                yield "absent", 5, other
            if kind == "discard":
                yield "cleared", 4, other
        if kind == "discard":
            yield "null", 4, False


def prepare(plans, seed):
    programs, cases, groups, definitions = {}, [], [], {}
    for k, method, entry, program, graph in plans:
        alias = "operand_%04d" % len(groups)
        kind = family(entry)
        require(kind, "unsupported_fixture")
        programs[alias] = program
        definition = dict(program["definition"], name=k)
        require(definitions.setdefault(k, definition) == definition, "definition_changed")
        used = entry["used_inputs"]
        require(used == {"cost": [], "draw": [0], "identity": [1], "turn": [0], "discard": [1]}[kind],
                "unknown_subject")
        require(len(entry["flags"]) == int(kind == "discard"), "unknown_flags")
        abilities = [r["args"][0]["str"] for r in program["steps"] if r.get("fn") == project.ABILITY]
        require(len(abilities) == int(kind in ("turn", "draw", "discard")), "unknown_ability")
        first = len(cases)
        for layout, entered, other in _layouts(kind):
            for mirror in (False, True):
                for alternate in ((False, True) if abilities else (False,)):
                    cases.append(dict(index=len(cases), alias=alias, key=k, name=entry["name"], family=kind,
                                      inputs=entry["inputs"], types=method["inputs"],
                                      subject_index=used[0] if used else None,
                                      flag=next(iter(entry["flags"]), None), ability=next(iter(abilities), None),
                                      layout=layout, entered=entered, mirror=mirror, other=other,
                                      alternate=alternate, seed=seed))
        groups.append((entry, program, graph, range(first, len(cases))))
    return programs, cases, groups, definitions
