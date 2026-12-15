"""Observe native conversions and their VM outputs in an isolated, temporary KLink build."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import _stage
from ..storage import canonical, digest
from ..veteran_contexts import _driver as shared


ROOT = Path(__file__).resolve().parent


def signature(home):
    return digest([shared.signature(home), {p.name: bridge._sha(p) for p in ROOT.iterdir()
                                           if p.suffix in (".py", ".cs")}])


def _prepare(home, tmp):
    project = shared._stage(home, tmp)
    _stage(project, project, {";Contexts.cs": ";Contexts.cs;Conversion.cs"})
    _stage(ROOT / "Conversion.cs", tmp / "Conversion.cs", {})
    veteran = tmp / "VeteranProbe.cs"
    _stage(veteran, veteran, {
        'cases.Add(RunAction(input, scene))': 'cases.Add(RunConversion(input, scene))',
        'scene.Enabled || p.Id != (scene.Witness ?? scene.Name) + "_vet"':
            'scene.Enabled || scene.Mode == "observe" || p.Id != scene.Witness',
        'string? Witness, bool Enabled);': 'string? Witness, bool Enabled, bool Muted);',
        'Scene[] Cases, string Variant);': 'Scene[] Cases, string Variant, string[] Options);',
        'UsedTriggers = p.Observers':
            'UsedTriggers = (scene.Muted && p.Id == scene.Witness) || '
            '(!scene.Enabled && scene.Mode == "observe" && p.Id == scene.Name) ? [] : p.Observers',
        'id = c.CardId, c.Name, owner': 'id = c.CardId, c.Name, c.CardSeen, tags=CardApi.AddedTags(c), owner',
    })
    contexts = tmp / "Contexts.cs"
    _stage(contexts, contexts, {
        'o is bool or int ? o : (o as CardInstance)?.CardId;': 'Pack(o);',
    })
    engine = tmp / "KLink.Bot/Engine/MatchEngine.cs"
    entry = 'public void ExecuteOnEnterPlayEvents(CardInstance card, int method)\n    {'
    _stage(engine, engine, {entry: entry + '\n        VeteranProbe.Entry(card,method);'})
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-Conversion-")
    try:
        tmp = Path(scratch.name)
        project = _prepare(home, tmp)
        result = bridge.quiet_process(
            ["dotnet", "build", str(project), "--artifacts-path", str(tmp), "-p:Scratch=" + str(tmp),
             "-c", "Release", "--nologo", "-v:q"], cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-2200:])
        if signature(home) != identity:
            raise ValueError("conversion_driver_changed")
        atexit.register(scratch.cleanup)
        return tmp / "bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, seed, profiles, cases, programs, options=(), *, modes=("native", "native")):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    driver = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-ConversionCases-") as tmp:
        (Path(tmp) / "programs.json").write_bytes(canonical(programs))
        for variant in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs),
                                     cases=cases, variant=variant, options=list(options)))
            process = bridge.quiet_process(
                ["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True, timeout=100,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                    | {"KLINK_GCS_NOCACHE": "1"})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:600])
            runs.append(json.loads(process.stdout))
    if signature(home) != identity:
        raise ValueError("conversion_driver_changed")
    return runs, identity
