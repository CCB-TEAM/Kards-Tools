"""Stage current catalog only and add observation hooks in a temporary source tree."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..experimental.probe import DRIVER, _source_sha, _stage
from ..pool_trials import _driver as base
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent
DRIVER_FILES = (ROOT / "ChoiceRun.cs", base.ROOT / "PoolProbe.cs", base.ROOT / "PoolProbe.csproj",
                DRIVER, Path(__file__), Path(base.__file__))
VM = "Effects/Blueprint/KismetVm.cs"
API = "Effects/CardApiDispatch.cs"
VM_ASSIGN = "frame.Set(slotExpr, result);"
EVENT = "if (localsSeed is null)"
GET = "var candidates = GetChooseSpawnCards(c, selecting, out bool markAsSeen, out bool keepOrder);"
SHUFFLE = "if (!keepOrder) State.Random.Shuffle(candidates);"
DEVELOP = "var created = State.Create(cardName, side, location, locationNumber, selecting.IsGold);"


def _signature(home):
    return digest([_source_sha(home), *(bridge._sha(p) for p in DRIVER_FILES)])


def _hooks():
    hooks = {key: values.copy() for key, values in base.HOOKS.items()}
    hooks[VM][VM_ASSIGN] += ('\n                if (fn == "selectCardToDraw")\n'
                             '                    ChoiceRun.Assigned(ctx, step, args, result, '
                             'frame.Get(slot, slotExpr.Scope), handled);')
    hooks[VM]["else if (step.OutParams.Count > 0)\n        {"] = (
        "else if (step.OutParams.Count > 0)\n        {\n            ChoiceRun.Missing(fn, step.Index);")
    hooks["Effects/CardApi.cs"] = {EVENT: "ChoiceRun.Trigger(ctx, programName);\n            " + EVENT}
    hooks[API].update({
        GET: GET + "\n        ChoiceRun.Options(c, selecting, candidates, markAsSeen, keepOrder);",
        SHUFFLE: SHUFFLE + "\n        ChoiceRun.Shuffled(State, candidates);",
        DEVELOP: DEVELOP + "\n        ChoiceRun.Developed(selecting, created, isEffect);",
    })
    return hooks


def _stage_driver(tmp):
    _stage(base.ROOT / "PoolProbe.csproj", tmp / "ChoiceRun.csproj", {
        "<StartupObject>PoolProbe</StartupObject>": "<StartupObject>ChoiceRun</StartupObject>",
        ";PoolProbe.cs": ";PoolProbe.cs;ChoiceRun.cs;LegacyProbe.cs",
    })
    _stage(ROOT / "ChoiceRun.cs", tmp / "ChoiceRun.cs", {})
    _stage(DRIVER, tmp / "LegacyProbe.cs", {
        "static Dictionary<string, int> RestoreDispatchReturns":
            "internal static Dictionary<string, int> RestoreDispatchReturns",
    })
    _stage(base.ROOT / "PoolProbe.cs", tmp / "PoolProbe.cs", {
        "static class PoolProbe": "static partial class PoolProbe",
        "int? OperationCost);": "int? OperationCost, string ImportId, Profile? Profile);",
        "OperationCost = e.OperationCost ?? 0": """OperationCost = e.OperationCost ?? 0,
                Range = e.Profile?.Range ?? 0, HeavyArmor = e.Profile?.HeavyArmor ?? 0,
                Cipher = e.Profile?.Cipher ?? 0, TargetTax = e.Profile?.TargetTax ?? 0,
                EffectType = e.Profile?.EffectType ?? 0, Keywords = e.Profile?.Keywords ?? [],
                WaitForHandTarget = e.Profile?.Wait ?? false,
                SelectTargetOnPlayedFromHand = e.Profile?.Select ?? false,
                ChooseOneOptionCount = e.Profile?.Targets.Length ?? 0,
                ChooseOneSelectTargets = e.Profile?.Targets ?? [],
                InnateAbilities = e.Profile?.Innate ?? new Dictionary<string, int[]>()""",
        "}, StringComparer.Ordinal), new(StringComparer.Ordinal));":
            "}, StringComparer.Ordinal), entries.ToDictionary(e => e.ImportId, e => e.Id, StringComparer.Ordinal));",
    })


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-offer-")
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
        for name, replacements in _hooks().items():
            _stage(dst / name, dst / name, replacements)
        _stage_driver(tmp)
        build = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "ChoiceRun.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2000:])
        if _signature(home) != signature:
            raise ValueError("choice_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/ChoiceRun/release/ChoiceRun.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, entries, trials, programs):
    bridge._explicit_names(programs, seed)
    signature = _signature(home)
    driver = _build(home, signature)
    with TemporaryDirectory(prefix="KardsJJ-offer-ir-") as folder:
        ir_path = Path(folder) / "card-ir.json"
        ir_path.write_bytes(canonical(programs))
        result = bridge.quiet_process(
            ["dotnet", str(driver), str(ir_path)], cwd=folder, capture_output=True, timeout=90,
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                | {"KLINK_GCS_NOCACHE": "1"},
            input=canonical(dict(entries=entries, seed=seed, trials=trials)))
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf8", "replace")[:500])
        response = json.loads(result.stdout)
    if _signature(home) != signature:
        raise ValueError("choice_driver_changed")
    return response, signature
