"""Run the unmodified combat engine in a scratch build with the existing profile adapter."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import _source_sha, _stage
from ..innate_trials import _driver as existing
from ..storage import canonical, digest


BODY = Path(__file__).with_name("StaticActions.cs")


def signature(home):
    return digest([existing.signature(home), bridge._sha(Path(__file__)), bridge._sha(BODY)])


@bridge.serialized_build
@lru_cache(maxsize=2)
def build(home, fingerprint):
    work = TemporaryDirectory(prefix="KardsJJ-static-actions-")
    try:
        tmp = Path(work.name)
        src = home / "KLink.Bot"
        for p in src.rglob("*.cs"):
            path = p.relative_to(src)
            if path.parts[0] in ("obj", "bin"):
                continue
            if not p.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            dest = tmp / "KLink.Bot" / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(p.read_bytes())
        _source_sha(tmp)
        _stage(existing.PROJECT, tmp / "StaticActions.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>StaticActions</StartupObject>",
            ";PoolProbe.cs": ";StaticActions.cs;ActionProbe.cs;Deployment.cs;KeywordProbe.cs",
        })
        # The previous synthetic counter's name occurs among the real
        # subjects. Keep both synthetic records under distinct fixture IDs.
        _stage(existing.DRIVER, tmp / existing.DRIVER.name, {
            'const string Unit = "card_unit_30th_regiment"': 'const string Unit = "unused_unit_fixture"',
            'const string Hq = "card_location_berlin"': 'const string Hq = "static_hq_fixture"',
        })
        _stage(existing.KEYWORDS, tmp / existing.KEYWORDS.name, {
            "static void Main(string[] args)": "internal static void Run(CardDatabase db)",
            "var db = CardDatabase.Load(args[0]);": "",
            'KismetLibrary.Initialize(Path.Combine(args[0], "programs.json"));': "",
        })
        for item in (existing.DEPLOY, BODY):
            _stage(item, tmp / item.name, {})
        result = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "StaticActions.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            text = (result.stdout + result.stderr).decode("utf8", "replace")
            raise RuntimeError(("\n".join(t for t in text.splitlines() if "error " in t) or text)[-1800:])
        if signature(home) != fingerprint:
            raise ValueError("static_actions_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/StaticActions/release/StaticActions.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, profiles, cases, *, size=192):
    token = signature(home)
    driver = build(home, token)
    with TemporaryDirectory(prefix="KardsJJ-static-inputs-") as folder:
        (Path(folder) / "profiles.json").write_bytes(canonical(list(profiles.values())))
        (Path(folder) / "programs.json").write_bytes(b"{}")
        for start in range(0, len(cases), size):
            group = cases[start:start+size]
            inputs = canonical(group)
            runs = []
            for _ in range(2):
                proc = bridge.quiet_process(["dotnet", str(driver)], cwd=folder, input=inputs,
                    timeout=120, capture_output=True,
                    env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")})
                if proc.returncode:
                    raise RuntimeError(proc.stderr.decode("utf8", "replace")[:700])
                rows = json.loads(proc.stdout)
                if len(rows) != len(group):
                    raise ValueError("incomplete_static_cases")
                runs.append(rows)
            yield from zip(group, *runs, strict=True)
        if signature(home) != token:
            raise ValueError("static_actions_driver_changed")
