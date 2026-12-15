"""Temporary driver for isolating local candidate queries. No persistent build state."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import _source_sha, _stage
from ..pool_trials import _driver as base
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent
BODY = ROOT / "QueryInputs.cs"
CALL = 'var outs = Vm.RunLocalProgramMulti(program, c, null, "cards", "markAsSeen", "keepOrder");'
BINDINGS = {
    "Cards/CardPoolTable.cs": base.HOOKS["Cards/CardPoolTable.cs"],
    "Effects/Blueprint/KismetVm.cs": {
        "var step = program.Steps[pc];":
            "var step = program.Steps[pc];\n                QueryInputs.At(step.Index);",
    },
    "Effects/CardApiDispatch.cs": {CALL: CALL + "\n        QueryInputs.Finish(outs);"},
}


def signature(home):
    return digest([_source_sha(home), BINDINGS, *[bridge._sha(p) for p in
                   (BODY, base.ROOT / "PoolProbe.cs", base.ROOT / "PoolProbe.csproj", Path(__file__))]])


@bridge.serialized_build
@lru_cache(maxsize=2)
def build(home, token):
    work = TemporaryDirectory(prefix="KardsJJ-query-input-")
    try:
        tmp = Path(work.name)
        src, dst = home / "KLink.Bot", tmp / "KLink.Bot"
        for p in src.rglob("*.cs"):
            path = p.relative_to(src)
            if path.parts[0] in ("obj", "bin"):
                continue
            if not p.resolve().is_relative_to(home):
                raise ValueError("unexpected_source")
            (dst / path).parent.mkdir(parents=True, exist_ok=True)
            (dst / path).write_bytes(p.read_bytes())
        _source_sha(tmp)
        for file, hooks in BINDINGS.items():
            _stage(dst / file, dst / file, hooks)
        _stage(base.ROOT / "PoolProbe.csproj", tmp / "QueryInputs.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>QueryInputs</StartupObject>",
            ";PoolProbe.cs": ";PoolProbe.cs;QueryInputs.cs",
        })
        _stage(base.ROOT / "PoolProbe.cs", tmp / "PoolProbe.cs", {})
        _stage(BODY, tmp / BODY.name, {})
        result = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "QueryInputs.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-1900:])
        if signature(home) != token:
            raise ValueError("query_inputs_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/QueryInputs/release/QueryInputs.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, entries, scenes, programs, tags):
    bridge._explicit_names(programs, seed)
    token = signature(home)
    driver = build(home, token)
    inputs = canonical(dict(entries=entries, cases=scenes, tags=tags))
    results = []
    with TemporaryDirectory(prefix="KardsJJ-choices-") as tmp:
        path = Path(tmp) / "card-ir.json"
        path.write_bytes(canonical(programs))
        for _ in range(2):
            proc = bridge.quiet_process(["dotnet", str(driver), str(path)], cwd=tmp, capture_output=True,
                timeout=180, env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                        | {"KLINK_GCS_NOCACHE": "1"}, input=inputs)
            if proc.returncode:
                raise RuntimeError(proc.stderr.decode("utf8", "replace")[:700])
            results.append(json.loads(proc.stdout))
    if signature(home) != token:
        raise ValueError("query_inputs_changed")
    return results, token
