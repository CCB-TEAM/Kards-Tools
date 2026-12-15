"""A disposable copy of the turn driver with physical draws and direct play windows."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..choice_sources import tags
from ..experimental.probe import _stage
from ..storage import canonical, digest
from ..turn_contexts import _driver as source


ROOT = Path(__file__).resolve().parent


def signature(home):
    return digest([source.signature(home), bridge._sha(Path(tags.__file__)),
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".cs", ".py")}])


def _prepare(home, tmp):
    project = source._prepare(home, tmp)
    _stage(project, project, {";Turns.cs;": ";Turns.cs;Deck.cs;"})
    _stage(ROOT/"Deck.cs", tmp/"Deck.cs", {})
    probe = tmp/"VeteranProbe.cs"
    _stage(probe, probe, {
        "cases.Add(RunTurn(input, scene))": "cases.Add(RunDeck(input, scene))",
        "int Opposing, string? Tag);": "int Opposing, string? Tag, DeckEntity[] Entities);",
    })
    api = tmp/"KLink.Bot/Effects/CardApi.cs"
    anchor = ('var program = library?.FindProgram(card.Definition.Name, "OnPlayedFromHand");\n'
              '        if (program is not null)\n        {\n            Vm.Run(program, ctx);')
    _stage(api, api, {anchor: anchor.replace("Vm.Run(program, ctx);",
        'using var play = VeteranProbe.Window(ctx,"OnPlayedFromHand",out bool withheld);\n'
        '            if (!withheld) Vm.Run(program, ctx);')})
    match = tmp/"KLink.Bot/Engine/MatchEngine.cs"
    anchor = ('private CardInstance? DrawCardCore(Side side, bool startOfTurnDraw, int instigatorId, '
              'bool cardSeen, bool opponentDraw, int? selectedCardId)\n    {')
    _stage(match, match, {anchor: anchor + '\n        using var drawCheck = VeteranProbe.ObserveDraw('
            'State,side,startOfTurnDraw,instigatorId,cardSeen,opponentDraw,selectedCardId);'})
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-Deck-")
    try:
        tmp = Path(scratch.name)
        project = _prepare(home, tmp)
        p = bridge.quiet_process(["dotnet", "build", str(project), "--artifacts-path", str(tmp),
                                 "-p:Scratch="+str(tmp), "-c", "Release", "--nologo", "-v:q"],
                                 cwd=tmp, capture_output=True, timeout=150,
                                 env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if p.returncode:
            raise RuntimeError((p.stdout+p.stderr).decode("utf8", "replace")[-1700:])
        if signature(home) != identity:
            raise ValueError("deck_driver_changed")
        atexit.register(scratch.cleanup)
        return tmp/"bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, seed, profiles, scenes, programs, *, modes=("native", "native")):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    driver = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-DeckCases-") as tmp:
        (Path(tmp)/"programs.json").write_bytes(canonical(programs))
        for mode in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs), cases=scenes, variant=mode))
            process = bridge.quiet_process(["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True,
                timeout=100, env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                              | {"KLINK_GCS_NOCACHE": "1"})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:620])
            runs.append(json.loads(process.stdout))
    if signature(home) != identity:
        raise ValueError("deck_driver_changed")
    return runs, identity
