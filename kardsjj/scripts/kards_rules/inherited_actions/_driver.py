"""Stage the existing observation method in a fresh build, with no changes to KLink."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..bytecode import require
from ..experimental.probe import _source_sha, _stage
from ..innate_trials import _driver as base
from ..static_actions import _driver as combat
from ..storage import canonical, digest


BODY = Path(__file__).with_name("Probe.cs")


def signature(home):
    return digest([combat.signature(home), bridge._sha(Path(__file__)), bridge._sha(BODY)])


@bridge.serialized_build
@lru_cache(maxsize=2)
def build(home, fingerprint):
    tmp = TemporaryDirectory(prefix="KardsJJ-inherited-")
    try:
        root = Path(tmp.name)
        src = home / "KLink.Bot"
        for file in src.rglob("*.cs"):
            rel = file.relative_to(src)
            if rel.parts[0] in ("bin", "obj"):
                continue
            require(file.resolve().is_relative_to(home), "unexpected_engine_source")
            dest = root / "KLink.Bot" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(file.read_bytes())
        _source_sha(root)
        _stage(base.PROJECT, root / "Inherited.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>InheritanceProbe</StartupObject>",
            ";PoolProbe.cs": ";Probe.cs;StaticActions.cs;ActionProbe.cs;Deployment.cs;KeywordProbe.cs",
        })
        # Visibility only in the staged copy of our observer. Engine files
        # remain byte-identical to the reviewed source in the independent tree.
        _stage(combat.BODY, root / combat.BODY.name, {
            "static object Observe(CardDatabase db, Combat scene)":
            "internal static object Observe(CardDatabase db, Combat scene)",
        })
        _stage(base.DRIVER, root / base.DRIVER.name, {
            'const string Unit = "card_unit_30th_regiment"': 'const string Unit = "unused_unit_fixture"',
            'const string Hq = "card_location_berlin"': 'const string Hq = "static_hq_fixture"',
        })
        _stage(base.KEYWORDS, root / base.KEYWORDS.name, {
            "static void Main(string[] args)": "internal static void Run(CardDatabase db)",
            "var db = CardDatabase.Load(args[0]);": "",
            'KismetLibrary.Initialize(Path.Combine(args[0], "programs.json"));': "",
        })
        for item in (base.DEPLOY, BODY):
            _stage(item, root / item.name, {})
        result = bridge.quiet_process(
            ["dotnet", "build", str(root / "Inherited.csproj"), "--artifacts-path", str(root),
             "-p:Scratch=" + str(root), "-c", "Release", "--nologo", "-v:q"],
            cwd=root, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            text = (result.stdout + result.stderr).decode("utf8", "replace")
            raise RuntimeError(("\n".join(t for t in text.splitlines() if "error " in t) or text)[-1800:])
        require(signature(home) == fingerprint, "inherited_sources_changed")
        atexit.register(tmp.cleanup)
        return root / "bin/Inherited/release/Inherited.dll"
    except BaseException:
        tmp.cleanup()
        raise


def _invoke(home, mode, programs, tests, *, profiles=None, legacy=None, size=256):
    token = signature(home)
    driver = build(home, token)
    with TemporaryDirectory(prefix="KardsJJ-inherited-inputs-") as tmp:
        if profiles is not None:
            (Path(tmp) / "profiles.json").write_bytes(canonical(list(profiles.values())))
        if legacy is not None:
            require(not programs and mode in ("legacy", "fields"), "nonempty_legacy_library")
            (Path(tmp) / "cards.json").write_bytes(canonical(legacy))
            for name in ("card-effects.json", "card-ir.json", "deck_code_ids.json"):
                (Path(tmp) / name).write_bytes(b"{}")
        (Path(tmp) / "programs.json").write_bytes(canonical(programs))
        for start in range(0, len(tests), size):
            batch = tests[start:start+size]
            inputs = canonical(batch)
            observations = []
            for _ in range(2):
                proc = bridge.quiet_process(["dotnet", str(driver), mode], cwd=tmp, input=inputs,
                    timeout=120, capture_output=True,
                    env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")})
                if proc.returncode:
                    raise RuntimeError(proc.stderr.decode("utf8", "replace")[:500])
                raw = json.loads(proc.stdout)
                require(raw["card_count"] == len(programs) and len(raw["results"]) == len(batch),
                        "unexpected_inherited_batch")
                observations.append(raw["results"])
            yield from zip(batch, *observations, strict=True)
        require(signature(home) == token, "inherited_sources_changed")


def lookup(home, programs, links):
    return _invoke(home, "lookup", programs, links)


def legacy(home, mode, profiles, records, tests):
    return _invoke(home, mode, {}, tests, profiles=profiles, legacy=records)


def trials(home, mode, profiles, tests, pairs):
    # No recovered or old card program can enter this action path.
    from .controls import library
    return _invoke(home, "action", library(mode, profiles, pairs), tests, profiles=profiles)
