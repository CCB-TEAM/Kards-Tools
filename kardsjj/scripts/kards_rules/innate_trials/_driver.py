"""Current client declarations, compiled into a scratch copy of the pinned kernel."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import _source_sha, _stage
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent / "pool_trials/PoolProbe.csproj"
KEYWORDS = ROOT.parent / "keyword_trials/KeywordProbe.cs"
DEPLOY = ROOT.parent / "kernel/Deployment.cs"
DRIVER = ROOT / "ActionProbe.cs"


def signature(home):
    return digest([_source_sha(home), *(bridge._sha(p) for p in (PROJECT, KEYWORDS, DEPLOY, DRIVER, Path(__file__)))])


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, fingerprint):
    work = TemporaryDirectory(prefix="KardsJJ-innate-")
    try:
        tmp = Path(work.name)
        source = home / "KLink.Bot"
        for item in source.rglob("*.cs"):
            path = item.relative_to(source)
            if path.parts[0] in ("obj", "bin"):
                continue
            if not item.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            dest = tmp / "KLink.Bot" / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(item.read_bytes())
        _source_sha(tmp)
        _stage(PROJECT, tmp / "ActionProbe.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>ActionProbe</StartupObject>",
            ";PoolProbe.cs": ";ActionProbe.cs;KeywordProbe.cs;Deployment.cs",
        })
        for item in (DRIVER, DEPLOY):
            _stage(item, tmp / item.name, {})
        _stage(KEYWORDS, tmp / KEYWORDS.name, {
            "static void Main(string[] args)": "internal static void Run(CardDatabase db)",
            "var db = CardDatabase.Load(args[0]);": "",
            'KismetLibrary.Initialize(Path.Combine(args[0], "programs.json"));': "",
        })
        result = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "ActionProbe.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode("utf8", "replace")[-1800:])
        if signature(home) != fingerprint:
            raise ValueError("innate_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/ActionProbe/release/ActionProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, profiles, suites):
    marker = signature(home)
    driver = _build(home, marker)
    fields = ("id", "stats", "heavy_armor", "effect_type", "target_tax", "cipher", "keywords", "innate_abilities")
    definitions = [{k: profile[k] for k in fields} for profile in profiles.values()]
    observations = {}
    with TemporaryDirectory(prefix="KardsJJ-innate-data-") as folder:
        (Path(folder) / "profiles.json").write_bytes(canonical(definitions))
        (Path(folder) / "programs.json").write_bytes(b"{}")
        for mode, cases in suites.items():
            runs = []
            for _ in range(2):
                process = bridge.quiet_process(
                    ["dotnet", str(driver), mode], cwd=folder, input=canonical(cases),
                    timeout=80, capture_output=True,
                    env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")})
                if process.returncode:
                    raise RuntimeError(process.stderr.decode("utf8", "replace")[:600])
                runs.append(json.loads(process.stdout))
            observations[mode] = runs
    if signature(home) != marker:
        raise ValueError("innate_driver_changed")
    return observations, marker
