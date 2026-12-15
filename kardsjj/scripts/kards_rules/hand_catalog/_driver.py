"""Stage deferred catalog responses only in a disposable, offline source copy."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..choice_sources import _driver as chooser
from ..experimental.probe import _source_sha, _stage
from ..pool_choices import _driver as play
from ..storage import canonical, digest


from ..selection_contexts import _driver as source

ROOT = Path(__file__).resolve().parent
BODY = ROOT / "CatalogReply.cs"


def hooks():
    edits=source.hooks()
    edits["Effects/CardApi.cs"][play.EVENT]=edits["Effects/CardApi.cs"][play.EVENT].replace(
        play.EVENT,'using var response=Selection.Window(ctx,programName);\n'
                   '            if (response!=null && !Selection.Current.Enabled) return;\n            '+play.EVENT)
    edits[play.VM][source.STEP]=source.STEP+"\n                Selection.Advance(ctx,step,program);"
    edits[play.VM][play.VM_ASSIGN]+=(
        "\n                Selection.Pin(ctx,step,slot,result,frame.Get(slot,slotExpr.Scope),handled);")
    origin="frame.Set(step.Args[^1], spawned.CardId);"
    edits[play.VM][origin]=origin+("\n            Selection.Implicit(ctx,step,implicitOut,spawned,"
                                    "frame.Get(implicitOut,step.Args[^1].Scope),handled);")
    pick="CardInstance picked = selectionPool[index];"
    edits["Effects/CardApi.cs"][pick]=pick+(
        "\n        Selection.Draw(pool,selectionPool,skipCustomAlways,index,seedBefore,cursorBefore,State);")
    random="return range <= 0 ? min : unchecked(min + (int)(GetFraction() * range));"
    edits["Engine/UeRandomStream.cs"]={random:
        "uint before=Seed;\n        long cursor=ConsumedCount;\n        int value="
        +random[7:]+"\n        Selection.Range(min,max,value,before,Seed,cursor);\n        return value;"}
    return edits


def signature(home):
    return digest([source.signature(home),hooks(),
                   {k.name:bridge._sha(k) for k in ROOT.iterdir() if k.suffix in (".py",".cs")}])


def stage(tmp):
    _stage(BODY,tmp/BODY.name,{})
    _stage(source.BODY,tmp/source.BODY.name,{
        "bool Local);": "bool Local, bool Enabled, string Variant, bool Hand);",
        "static class Selection": "static partial class Selection",
        "choices=[]; assignments=[];":"Reset(scene);\n        choices=[]; assignments=[];",
        "engine.Api.ObserveSelections(events);":"engine.Api.ObserveSelections(events);\n"
                                                "        engine.Api.WatchResponse(scene.Variant, patches);\n"
                                                "        if (scene.Hand) engine.PickHandTargetId=Pick;",
        "scene, before, after=Status(s),":"scene, before, after=Status(s), addresses, windows, pins, patches,\n"
                                          "            handTrace=HandTrace(),s.StopFurtherActions, vm.StepLimitHits, "
                                          "vm.ProgramsExecuted,",
    })


@bridge.serialized_build
@lru_cache(maxsize=2)
def build(home, token):
    work = TemporaryDirectory(prefix="KardsJJ-catalog-reply-")
    try:
        tmp = Path(work.name)
        src, dst = home / "KLink.Bot", tmp / "KLink.Bot"
        for p in src.rglob("*.cs"):
            path = p.relative_to(src)
            if path.parts[0] in ("obj", "bin"):
                continue
            if not p.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            (dst / path).parent.mkdir(parents=True, exist_ok=True)
            (dst / path).write_bytes(p.read_bytes())
        _source_sha(tmp)
        for file, replacements in hooks().items():
            _stage(dst / file, dst / file, replacements)
        play._stage_driver(tmp)
        _stage(tmp / "ChoiceRun.cs", tmp / "ChoiceRun.cs", {
            "static object Read(CardInstance c)": "internal static object Read(CardInstance c)"})
        _stage(tmp / "ChoiceRun.csproj", tmp / "Selection.csproj", {
            "<StartupObject>ChoiceRun</StartupObject>": "<StartupObject>Selection</StartupObject>",
            ";LegacyProbe.cs": ";LegacyProbe.cs;Selection.cs;QueryInputs.cs;CatalogReply.cs",
        })
        _stage(chooser.BODY, tmp / chooser.BODY.name, {})
        stage(tmp)
        result = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "Selection.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            out = (result.stdout + result.stderr).decode("utf8", "replace")
            raise RuntimeError(("\n".join(r for r in out.splitlines() if "error " in r) or out)[-1900:])
        if signature(home) != token:
            raise ValueError("catalog_response_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/Selection/release/Selection.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, entries, trials, programs, tags):
    bridge._explicit_names(programs, seed)
    token = signature(home)
    driver = build(home, token)
    inputs = canonical(dict(entries=entries, trials=trials, tags=sorted(tags)))
    results = []
    with TemporaryDirectory(prefix="KardsJJ-selection-ir-") as folder:
        path = Path(folder) / "card-ir.json"
        path.write_bytes(canonical(programs))
        for _ in range(2):
            proc = bridge.quiet_process(["dotnet", str(driver), str(path)], cwd=folder, capture_output=True,
                timeout=180, env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                | {"KLINK_GCS_NOCACHE": "1"}, input=inputs)
            if proc.returncode:
                raise RuntimeError(proc.stderr.decode("utf8", "replace")[:900])
            results.append(json.loads(proc.stdout))
    if signature(home) != token:
        raise ValueError("catalog_response_driver_changed")
    return results, token
