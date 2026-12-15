"""Temporary KLink build. The trace hook reads branch locals without evaluating expressions twice."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import asset_registry, compiler, inventory, kernel_bridge, static_evidence
from ..bytecode import require
from ..experimental import probe as experiment


DRIVER = Path(__file__).with_name("ConditionProbe.cs")


def info(home):
    return dict(experiment.experimental_info(home), condition_driver=kernel_bridge._sha(DRIVER))


def _compile(work, home):
    source = home / "KLink.Bot"
    stage = experiment._stage
    project = work / "ConditionProbe.csproj"
    stage(experiment.ROOT / "Experimental.csproj", project, {
        "$(SourceRoot)/Effects/CardApi.cs": "$(SourceRoot)/Effects/CardApi.cs;$(SourceRoot)/Effects/Blueprint/KismetVm.cs",
        "ProbeExtensions.cs": "ProbeExtensions.cs;KismetVm.cs",
    })
    stage(DRIVER, work / "LegacyProbe.cs", {})
    stage(experiment.ROOT / "ProbeExtensions.cs", work / "ProbeExtensions.cs", {})
    stage(source / "Effects/CardApi.cs", work / "CardApi.cs", {
        "State.Move(card, where, slot);":
            "var priorOccupants = State.Cards(side, where).Where(v => v != card && v.LocationNumber == slot)"
            ".Select(v => v.CardId).ToArray();\n"
            "        State.Move(card, where, slot);\n"
            "        ObservedMoves.Add(new { id = card.CardId, argument = locationNumber, requested = slot, "
            "occupants = priorOccupants, afterMove = card.LocationNumber });",
        "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
    })
    stage(source / "Effects/Blueprint/KismetVm.cs", work / "KismetVm.cs", {
        "public int ProgramsExecuted":
            "public Action<KismetProgram, KismetStep, object?>? EntryObservation;\n"
            "    public int ProgramsExecuted",
        "StepsExecuted++;":
            "StepsExecuted++;\n                EntryObservation?.Invoke(program, step, "
            "step.Condition?.Var is string pin ? frame.Get(pin, step.Condition.Scope) : null);",
    })
    environment = {**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    build = kernel_bridge.quiet_process(
        ["dotnet", "build", str(project), "-c", "Release", "--artifacts-path", str(work),
         "-p:SourceRoot=" + str(source), "-p:Scratch=" + str(work), "--nologo", "-v:q"],
        cwd=work, timeout=150, capture_output=True, env=environment)
    if build.returncode:
        raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-1600:])
    return work / "bin/ConditionProbe/release/ConditionProbe.dll"


def definitions(items, signatures, manifest):
    staged, static = {}, {}
    for key in signatures:
        item = items[key]
        reader = asset_registry if item.get("record_source") == "registry" else inventory
        profile = static_evidence.parse_record(item, reader.read_record(item, manifest))
        static[key] = profile
        staged[key] = dict(compiler.definition(item), name=key, selectTargetOnPlayedFromHand=profile["select_target"],
                           chooseOneOptionCount=len(profile["choice_targets"]),
                           chooseOneSelectTargets=profile["choice_targets"])
    return staged, static


def run(home, programs, definitions, cases):
    meta = info(home)
    raw = (home / "BotData/cards.live.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == meta["cards_sha256"], "fixture_changed")
    templates = json.loads(raw)
    cards = {k: templates[k] for k in kernel_bridge.INERT}
    cards.update(definitions)
    payload = json.dumps(cases, allow_nan=False).encode()
    with TemporaryDirectory(prefix="KardsJJ-ConditionProbe-") as folder:
        work = Path(folder)
        driver = _compile(work, home)
        for filename, value in (("cards.json", cards), ("sources.json", programs),
                                ("card-effects.json", {}), ("deck_code_ids.json", {})):
            (work / filename).write_text(json.dumps(value, allow_nan=False), encoding="utf8")

        def observe():
            response = kernel_bridge.quiet_process(["dotnet", str(driver)], input=payload, cwd=work,
                                                   capture_output=True, timeout=90)
            if response.returncode:
                raise RuntimeError(response.stderr.decode("utf8", "replace")[-1200:])
            rows = [json.loads(line) for line in response.stdout.splitlines()]
            require([x["index"] for x in rows] == list(range(len(cases))), "result_index")
            return rows

        rows = observe()
        repeat = observe()
        require(info(home) == meta, "kernel_changed")
        return rows, repeat, meta
