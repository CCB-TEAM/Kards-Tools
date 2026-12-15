"""Add read-after-write observations to a temporary copy of the verified pool driver."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import _source_sha, _stage
from ..pool_choices import _driver as choices
from ..storage import canonical, digest


SOURCE = Path(__file__).with_name("CatalogRun.cs")


def signature(home):
    return digest([choices._signature(home), bridge._sha(SOURCE), bridge._sha(Path(__file__))])


def _hooks():
    hooks = choices._hooks()
    vm = hooks[choices.VM]
    vm[choices.VM_ASSIGN] += ('\n                CatalogRun.Assigned(fn, ctx, step, result, '
                              'frame.Get(slot, slotExpr.Scope), handled, slot);')
    implicit = "frame.Set(step.Args[^1], spawned.CardId);"
    vm[implicit] = (implicit + "\n            CatalogRun.Implicit(ctx, step, implicitOut, "
                    "frame.Get(implicitOut, step.Args[^1].Scope), spawned, handled);")
    vm["StepsExecuted++;"] = "StepsExecuted++;\n                CatalogRun.Step(ctx, program, step);"
    api = hooks["Effects/CardApi.cs"]
    api[choices.EVENT] = "CatalogRun.Invocation(ctx, programName);\n            " + api[choices.EVENT]
    hand = ('var program = library?.FindProgram(card.Definition.Name, "OnPlayedFromHand");\n'
            "        if (program is not null)\n        {\n            Vm.Run(program, ctx);")
    api[hand] = hand.replace("Vm.Run(program, ctx);",
                              'CatalogRun.Invocation(ctx, "OnPlayedFromHand");\n            Vm.Run(program, ctx);')
    pick = "CardInstance picked = selectionPool[index];"
    api[pick] = (pick + "\n        CatalogRun.Draw(pool, selectionPool, skipCustomAlways, index,"
                 " seedBefore, cursorBefore, State);")
    hooks["Engine/UeRandomStream.cs"] = {
        "return range <= 0 ? min : unchecked(min + (int)(GetFraction() * range));":
            """uint before = Seed;
        long cursor = ConsumedCount;
        int value = range <= 0 ? min : unchecked(min + (int)(GetFraction() * range));
        CatalogRun.Range(min, max, value, before, Seed, cursor);
        return value;"""}
    return hooks


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, fingerprint, *, extension=None):
    work = TemporaryDirectory(prefix="KardsJJ-CatalogContexts-")
    try:
        tmp = Path(work.name)
        src, dst = home / "KLink.Bot", tmp / "KLink.Bot"
        for path in src.rglob("*.cs"):
            relative = path.relative_to(src)
            if relative.parts[0] in ("obj", "bin"):
                continue
            if not path.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            (dst / relative).parent.mkdir(exist_ok=True, parents=True)
            (dst / relative).write_bytes(path.read_bytes())
        _source_sha(tmp)
        for path, replacements in _hooks().items():
            _stage(dst / path, dst / path, replacements)
        choices._stage_driver(tmp)
        project = tmp / "ChoiceRun.csproj"
        _stage(project, project, {
            "<StartupObject>ChoiceRun</StartupObject>": "<StartupObject>CatalogRun</StartupObject>",
            ";LegacyProbe.cs": ";LegacyProbe.cs;CatalogRun.cs"})
        _stage(SOURCE, tmp / SOURCE.name, {})
        _stage(tmp / "ChoiceRun.cs", tmp / "ChoiceRun.cs", {
            "static object Read(CardInstance c)": "internal static object Read(CardInstance c)",
            "static object Snapshot(GameState s)": "internal static object Snapshot(GameState s)",
            "assignments = []; pools = [];": "CatalogRun.Begin(null);\n        assignments = []; pools = [];",
            "assignments, pools, shuffles, developed, triggers, followups,":
                "assignments, pools, shuffles, developed, triggers, followups, extraSpawn = CatalogRun.Spawns,",
        })
        if extension is not None:
            extension._extend(tmp, project)
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2500:])
        if (extension.signature(home) if extension else signature(home)) != fingerprint:
            raise ValueError("catalog_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/ChoiceRun/release/ChoiceRun.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, entries, trials, programs, *, offer_seed=None, extension=None):
    """Only the requested IR is loaded. Static definitions always cover the checked catalog."""
    identify = extension.signature if extension is not None else signature
    fingerprint = identify(home)
    driver = _build(home, fingerprint, extension=extension)
    payload = dict(entries=entries, trials=trials)
    with TemporaryDirectory(prefix="KardsJJ-CatalogIR-") as folder:
        path = Path(folder) / "card-ir.json"
        path.write_bytes(canonical(programs))
        command = ["dotnet", str(driver), str(path)]
        if offer_seed is not None:
            payload["seed"] = offer_seed
            command.append("offers")
        run = bridge.quiet_process(
            command, cwd=folder, capture_output=True, timeout=120, input=canonical(payload),
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                | {"KLINK_GCS_NOCACHE": "1"})
        if run.returncode:
            raise RuntimeError(run.stderr.decode("utf8", "replace")[:600])
        output = json.loads(run.stdout)
    if identify(home) != fingerprint:
        raise ValueError("catalog_driver_changed")
    return output, fingerprint
