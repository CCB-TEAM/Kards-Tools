"""Ephemeral KLink driver. Reuse the pool, headquarters and PlayCard instrumentation."""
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


BODY = Path(__file__).with_name("Selection.cs")
STEP = "var step = program.Steps[pc];"


def hooks():
    edits = {f: {k: v.replace("ChoiceRun.", "Selection.") for k, v in rows.items()}
             for f, rows in play._hooks().items()}
    edits[play.VM][STEP] = STEP + "\n                Selection.At(step.Index);"
    edits[play.VM][play.VM_ASSIGN] += (
        '\n                if (fn == "getTotalKreditCost")\n'
        '                    Selection.Cost(step, receiver, frame.Get(slot, slotExpr.Scope), handled);')
    edits[play.API][chooser.CALL] = (
        "Selection.Begin(c);\n        " + edits[play.API][chooser.CALL] + "\n        Selection.End(outs);")
    # The reply event is inside DevelopChosenCardCore. Bind the full call, never
    # a matching fragment encountered in another method.
    call = ('FireTrigger("OnHandTargetSelected", selecting, side,\n'
            '                    eventArgs: new object?[] { created.CardId, selecting.CardId },\n'
            '                    eventSubject: created);')
    edits[play.API][call] = call + "\n        Selection.Replied(selecting, created);"
    return edits


def signature(home):
    return digest([play._signature(home), chooser.signature(home), hooks(), bridge._sha(Path(__file__)),
                   bridge._sha(BODY)])


@bridge.serialized_build
@lru_cache(maxsize=2)
def build(home, token):
    work = TemporaryDirectory(prefix="KardsJJ-selection-context-")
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
            ";LegacyProbe.cs": ";LegacyProbe.cs;Selection.cs;QueryInputs.cs",
        })
        _stage(chooser.BODY, tmp / chooser.BODY.name, {})
        _stage(BODY, tmp / BODY.name, {})
        result = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "Selection.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            out = (result.stdout + result.stderr).decode("utf8", "replace")
            raise RuntimeError(("\n".join(r for r in out.splitlines() if "error " in r) or out)[-1900:])
        if signature(home) != token:
            raise ValueError("selection_driver_changed")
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
        raise ValueError("selection_driver_changed")
    return results, token
