"""Build an isolated position verifier from pinned sources. No client program is launched."""
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
import atexit
import json
import os

from .. import kernel_bridge as bridge
from ..experimental.probe import _source_sha, _stage
from ..innate_trials import _driver as adapter
from ..storage import canonical, digest

BODY = Path(__file__).with_name("Position.cs")


def signature(home):
    return digest([adapter.signature(home), bridge._sha(BODY), bridge._sha(Path(__file__))])


@bridge.serialized_build
@lru_cache(maxsize=2)
def build(home, token):
    scratch = TemporaryDirectory(prefix="KardsJJ-Position-")
    try:
        root = Path(scratch.name)
        src = home/"KLink.Bot"
        for item in src.rglob("*.cs"):
            key = item.relative_to(src)
            if key.parts[0] in ("obj", "bin"):
                continue
            if not item.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            target = root/"KLink.Bot"/key
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(item.read_bytes())
        _source_sha(root)
        # Share only the typed static definition adapter. Avoid loading legacy
        # definitions and keep the two laboratory counters outside the roster.
        head, tail = adapter.DRIVER.read_text("utf-8").split("static class ActionProbe")
        if "FromProfiles" not in head or "internal const string Hq" not in tail:
            raise ValueError("unknown_profile_adapter")
        (root/"Adapter.cs").write_text(head + '''static class ActionProbe {
            internal const string Hq="static_hq_fixture";
            internal const string Unit="unused_unit_fixture";
        }
''',encoding="utf-8")
        _stage(BODY,root/BODY.name,{})
        project = root/"Position.csproj"
        _stage(adapter.PROJECT, project, {
            "<StartupObject>PoolProbe</StartupObject>":"<StartupObject>Position</StartupObject>",
            ";PoolProbe.cs":";Adapter.cs;Position.cs"})
        built = bridge.quiet_process(
            ["dotnet","build",str(project),"--artifacts-path",str(root),"-p:Scratch="+str(root),
             "-c","Release","--nologo","-v:q"],cwd=root,timeout=150,capture_output=True,
             env={**os.environ,"DOTNET_CLI_TELEMETRY_OPTOUT":"1"})
        if built.returncode:
            raise RuntimeError((built.stdout+built.stderr).decode("utf8","replace")[-2000:])
        if signature(home)!=token:
            raise ValueError("position_driver_changed")
        atexit.register(scratch.cleanup)
        return root/"bin/Position/release/Position.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, profiles, cases):
    stamp = signature(home)
    dll = build(home,stamp)
    with TemporaryDirectory(prefix="KardsJJ-Position-Inputs-") as folder:
        (Path(folder)/"programs.json").write_bytes(b"{}")
        payload = dict(profiles=[profiles[k] for k in sorted(profiles)],cases=cases)
        output = bridge.quiet_process(["dotnet", str(dll)], cwd=folder, input=canonical(payload)+b"\n",
            capture_output=True,timeout=120, env={k:v for k,v in os.environ.items()
                                                    if not k.upper().startswith("KLINK_")})
        if output.returncode:
            raise RuntimeError(output.stderr.decode("utf8","replace")[:480])
        result = json.loads(output.stdout)
        if len(result) != len(cases) or signature(home)!=stamp:
            raise ValueError("unbound_position_trials")
        return result
