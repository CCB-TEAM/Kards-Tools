"""Compile the existing creation extension and observation hooks in a disposable tree."""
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
EXTENSION = ROOT.parent / "experimental/ProbeExtensions.cs"
PROBE = ROOT / "ChildProbe.cs"
HOOKS = {
    "Effects/CardApi.cs": {
        "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
        "public void ExecuteCardCreationModifiers(CardInstance created)\n    {": 'ChildProbe.At("modifiers", created);',
        "internal void ExecuteOtherCardEnterPlayEvents(CardInstance entered, int method)\n    {":
            'ChildProbe.At("others", entered, method);',
        "private void ExecuteOnSpawnedInHandEvents(CardInstance card, Side side)\n    {":
            'ChildProbe.At("hand", card);',
    },
    "Effects/CardApiDispatch.cs": {
        "internal void ExecuteOnAfterDeckChanged(Side side)\n    {": 'ChildProbe.At("deck", null, (int)side);'
    },
    "Engine/MatchEngine.cs": {
        "public void ExecuteOnEnterPlayEvents(CardInstance card, int method)\n    {":
            'ChildProbe.At("enter", card, method);',
        "CardMoveReason moveReason = CardMoveReason.Uncategorized)\n    {":
            'ChildProbe.At("location", card);',
    },
    "Effects/GameplayTagTable.cs": {
        "public static bool Has(string cardName, string tag)\n    {":
            'if (ChildProbe.Lookup(cardName, "tag:" + tag)) return false;',
        "public static bool Any(string cardName)\n    {":
            'if (ChildProbe.Lookup(cardName, "tag:*")) return false;',
    },
    "Engine/CardCustomNames.cs": {
        "internal static string Text(CardInstance card, string key)\n    {":
            'ChildProbe.Lookup(card.Name, "custom:" + key);',
    },
}


def signature(home):
    return digest([_source_sha(home), *(bridge._sha(p) for p in (PROJECT, EXTENSION, PROBE, Path(__file__)))])


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    work = TemporaryDirectory(prefix="KardsJJ-static-child-")
    try:
        tmp = Path(work.name)
        src, dst = home / "KLink.Bot", tmp / "KLink.Bot"
        for item in src.rglob("*.cs"):
            path = item.relative_to(src)
            if path.parts[0] in ("obj", "bin"):
                continue
            if not item.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            (dst / path).parent.mkdir(parents=True, exist_ok=True)
            (dst / path).write_bytes(item.read_bytes())
        _source_sha(tmp)
        for file, bindings in HOOKS.items():
            hooks = {key: key + "\n        " + value if key.endswith("{") else value
                     for key, value in bindings.items()}
            _stage(dst / file, dst / file, hooks)
        _stage(PROJECT, tmp / "ChildProbe.csproj", {
            "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>ChildProbe</StartupObject>",
            ";PoolProbe.cs": ";ChildProbe.cs;ProbeExtensions.cs",
        })
        for path in (EXTENSION, PROBE):
            _stage(path, tmp / path.name, {})
        proc = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "ChildProbe.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, capture_output=True, timeout=150,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr).decode("utf8", "replace")[-2000:])
        if signature(home) != identity:
            raise ValueError("child_probe_source_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/ChildProbe/release/ChildProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, current, legacy, cases):
    bridge._explicit_names(legacy, seed)
    identity = signature(home)
    probe = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-child-data-") as tmp:
        for filename in ("card-ir.json", "card-effects.json", "deck_code_ids.json"):
            (Path(tmp) / filename).write_bytes(b"{}")
        (Path(tmp) / "cards.json").write_bytes(canonical(legacy))
        payload = canonical(dict(seed=seed, current=current, cases=cases))
        for _ in range(2):
            process = bridge.quiet_process(
                ["dotnet", str(probe)], cwd=tmp, capture_output=True, timeout=100, input=payload,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")})
            if process.returncode:
                raise RuntimeError(process.stderr.decode("utf8", "replace")[:650])
            runs.append(json.loads(process.stdout))
    if signature(home) != identity:
        raise ValueError("child_probe_source_changed")
    return runs, identity
