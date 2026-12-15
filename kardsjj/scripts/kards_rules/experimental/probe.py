"""Rebuild an isolated KLink variant from checked local sources in a scratch folder."""
import atexit
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge


ROOT = Path(__file__).resolve().parent
DRIVER = bridge.PROJECT.with_name("LegacyProbe.cs")
BASE = "a9e31c623883dd08f969300eab48c6d7b3d0084c9c7725c3ced770796697bd2e"
SPAWN = {"SpawnCardOnBattlefield": (11, 10), "SpawnCardInFrontline": (9, 5),
         "SpawnNextToCard": (8, 3), "SpawnMultipleCardsOnBattlefield": (7, 5)}
CREATION_HOOK = {
    "state.CardCreated += c => generated.Add(c.Name);":
        "state.CardCreated += c => { generated.Add(c.Name);"
        " row.Created.Add(new { id = c.CardId, name = c.Name }); };",
}
CREATION_LIST = "public List<object> Created { get; } = [];"


def _source_sha(home):
    source = home / "KLink.Bot"
    entries = {p.relative_to(source).as_posix(): bridge._sha(p) for p in source.rglob("*.cs")
               if p.relative_to(source).parts[0] not in ("obj", "bin")}
    fingerprint = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    if fingerprint != BASE:
        raise ValueError("独立 KLink 来源版本有变，实验扩展须先重新核对")
    return fingerprint


def experimental_info(home=None):
    home = bridge._home(home)
    inputs = [ROOT / "Experimental.csproj", ROOT / "ProbeExtensions.cs", ROOT / "Scenarios.cs",
              DRIVER, Path(__file__)]
    signature = hashlib.sha256("".join(bridge._sha(p) for p in inputs).encode()).hexdigest()
    return {"kernel_source": _source_sha(home), "experiment_sha256": signature,
            "cards_sha256": bridge.kernel_info(home)["cards_sha256"]}


def _stage(source, destination, replacements):
    text = source.read_text("utf-8-sig")
    for old, new in replacements.items():
        if text.count(old) != 1:
            raise ValueError(f"无法唯一绑定 {source.name} 的试验位置")
        text = text.replace(old, new)
    destination.write_text(text, encoding="utf-8")


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, signature):
    work = TemporaryDirectory(prefix="KardsJJ-Experimental-")
    try:
        tmp = Path(work.name)
        src = home / "KLink.Bot"
        # Other drivers build against the unmodified VM. Only this temporary
        # project records actual owner and local-slot writes inside created
        # units. The parent's static instruction table cannot tell us these.
        project = tmp / "Experimental.csproj"
        _stage(ROOT / "Experimental.csproj", project, {
            "$(SourceRoot)/Effects/CardApi.cs": "$(SourceRoot)/Effects/CardApi.cs;$(SourceRoot)/Effects/Blueprint/KismetVm.cs",
            "ProbeExtensions.cs": "ProbeExtensions.cs;KismetVm.cs",
        })
        _stage(ROOT / "ProbeExtensions.cs", tmp / "ProbeExtensions.cs", {
            "internal bool ProbePlaying": "internal List<object>? TrialAssignments;\n    internal bool ProbePlaying",
        })
        _stage(src / "Effects/Blueprint/KismetVm.cs", tmp / "KismetVm.cs", {
            "frame.Set(slotExpr, result);":
                "frame.Set(slotExpr, result);\n"
                "                if (result is int or bool && slotExpr.Context is null && slotExpr.Scope == \"local\")\n"
                "                    _api.TrialAssignments?.Add(new { fn, step.Index, slot, value = result,\n"
                "                        source = ctx.Self?.CardId, duringPlay = _api.ProbePlaying, handled,\n"
                "                        arity = step.Args.Count, param = step.OutParams[0], count = step.OutParams.Count,\n"
                "                        readback = Equals(frame.Get(slot, slotExpr.Scope), result) });",
            'StepTrace?.Add($"      [!] {fn} 返回 null，输出槽未写入");':
                'StepTrace?.Add($"      [!] {fn} 返回 null，输出槽未写入");\n'
                "            var dest = step.Args[step.OutParams[0]];\n"
                "            _api.TrialAssignments?.Add(new { fn, step.Index, slot = dest.Var, value = (object?)null,\n"
                "                source = ctx.Self?.CardId, duringPlay = _api.ProbePlaying, handled,\n"
                "                arity = step.Args.Count, param = step.OutParams[0], count = step.OutParams.Count,\n"
                '                local = dest.Context is null && dest.Scope == "local", readback = false });',
        })
        _stage(src / "Effects/CardApi.cs", tmp / "CardApi.cs", {
            "if (newGiveBlitz)": "ObserveTrialEntry(card);\n        if (newGiveBlitz)",
        })
        _stage(DRIVER, tmp / "LegacyProbe.cs", {
            **CREATION_HOOK,
            "static class LegacyProbe": "static partial class LegacyProbe",
            "const int Source = 31;": 'const int Source = 31;\n    static string mode = "baseline";',
            "string directory = args[0];":
                'string directory = args[0];\n        mode = File.ReadAllText(Path.Combine(directory, "mode.txt"));'
                '\n        ReadFixture(directory, json);',
            "public string Name => name;":
                "public string Name => name;\n        public List<object> Evidence { get; } = [];"
                "\n        public List<string> RequestedSpawns { get; } = [];"
                "\n        public List<object> Assignments { get; } = [];\n        " + CREATION_LIST,
            "var engine = Scene(db, row.Seed);":
                "var engine = WithFixture(db, row.Seed);"
                "\n        engine.Api.InstallTrial(mode, row.Evidence, row.RequestedSpawns);"
                '\n        if (mode is "both" or "spawn0" or "spawn1") engine.Api.TrialAssignments = row.Assignments;',
            "Source, CardLocation.HandLeft, 1);": "Source, CardLocation.HandLeft, fixture?.SourceSlot ?? 1);",
            "foreach (int id in new[] { 42, 2, 41, 1 })":
                "foreach (int id in fixture?.Targets ?? new[] { 42, 2, 41, 1 })",
            "row.Played = engine.PlayCard(card, target);":
                "engine.Api.ProbePlaying = true;\n            try { row.Played = engine.PlayCard(card, target); }"
                "\n            finally { engine.Api.ProbePlaying = false; }",
        })
        with (tmp / "LegacyProbe.cs").open("a", encoding="utf-8") as stream:
            stream.write("\n" + (ROOT / "Scenarios.cs").read_text("utf-8"))
        build = bridge.quiet_process(
            ["dotnet", "build", str(project), "-c", "Release",
             "--artifacts-path", str(tmp), "-p:SourceRoot=" + str(src), "-p:Scratch=" + str(tmp),
             "--nologo", "-v:q"], cwd=tmp, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf8", "replace")[-2500:])
        if experimental_info(home)["experiment_sha256"] != signature:
            raise ValueError("构建期间试验来源有变化")
        atexit.register(work.cleanup)
        return tmp / "bin/Experimental/release/Experimental.dll"
    except BaseException:
        work.cleanup()
        raise


def _bind_outputs(program, mode):
    """Explicitly bind known output slots in the input copy. Never append a default flag."""
    if mode in ("spawn0", "spawn1"):
        mode = "both"
    if mode in ("display0", "display1"):
        mode = "bool0" if mode == "display0" else "bool1"
    for block in (program.get("steps", []), *program.get("locals", {}).values()):
        for step in block:
            fn = step.get("fn")
            if fn in SPAWN and mode in ("spawn", "both"):
                flag, output = SPAWN[fn]
                size = flag + 1
            elif fn == "DamageCard" and mode in ("damage", "both", "bool0", "bool1"):
                size, output = 7, 6
            elif fn in ("JSON_SetInt", "JSON_SetBool", "JSON_SetString") and mode in ("counters", "damage", "both", "bool0", "bool1"):
                size, output = 4, 3
            elif fn in ("JSON_SetIntArray", "JSON_AddToIntArray") and mode in ("counters", "damage", "bool0", "bool1"):
                size, output = 4, 3
            else:
                continue
            args = step.get("args", [])
            if len(args) != size or not args[output].get("var"):
                raise ValueError(f"签名不明 {fn} @ {step.get('i')}")
            if step.get("outs") and [out.get("param") for out in step["outs"]] != [output]:
                raise ValueError(f"输出槽未匹配 {fn} @ {step.get('i')}")
            step["outs"] = [{"param": output, "slot": args[output]["var"]}]


def probe_experimental(names, programs, home=None, seed=1, *, mode="both", repair_dispatch=True,
                       dependencies=(), static_dependencies=(), scene=None):
    """Explicit trial only. Every result is experimental regardless of the observed outcome.

    mode='baseline' uses an unmodified dispatcher for same-source A/B comparisons.
    'bool0' and 'bool1' add isolated return-value perturbations to 'damage' only.
    They do not change the meaning of the legacy API or enable the spawn trial.
    'spawn0' and 'spawn1' keep the 'both' ledger and fixture while changing
    unused results. Their evidence is reviewed separately from ordinary probes.
    Dependencies are additional declared IR definitions for e.g. a spawned unit.
    Static dependencies are explicitly requested legacy definitions only. No
    program is provided for them. The caller audits their static-only status.
    """
    names = bridge._explicit_names(names, seed)
    dependencies = bridge._explicit_names(dependencies, seed)
    static = set(bridge._explicit_names(static_dependencies, seed))
    if static.intersection([*names, *dependencies]):
        raise ValueError("静态依赖不能与源卡或可执行依赖重叠")
    if mode not in ("baseline", "damage", "spawn", "both", "bool0", "bool1", "counters",
                    "spawn0", "spawn1", "display0", "display1"):
        raise ValueError("试验模式无效")
    home = bridge._home(home)
    info = experimental_info(home)
    definitions = json.loads((home / "BotData/cards.live.json").read_bytes())
    if any(definitions.get(name, {}).get("name") != name for name in static):
        raise ValueError("静态依赖缺少同名 KLink 定义")
    if not names:
        return []
    driver = _build(home, info["experiment_sha256"])
    if scene:
        from ..scenes import validate
        validate(scene, static)
    rows = _observe(names, programs, seed, mode, repair_dispatch, driver, definitions, dependencies, static,
                    scene=scene)
    if experimental_info(home) != info:
        raise ValueError("试验期间来源发生变化")
    return rows


def _observe(names, programs, seed, mode, repair_dispatch, driver, definitions, dependencies, static,
             *, event=None, scene=None):
    """Stage an isolated library containing only the caller's explicit programs."""
    valid, results = {}, {}
    for name in dict.fromkeys([*names, *dependencies]):
        try:
            definition, ir = bridge._candidate_input(name, programs, definitions)
            ir = deepcopy(ir)
            _bind_outputs(ir, mode)
            valid[name] = definition, ir
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            results[name] = bridge._single_failure(name, seed, "unbound_input", str(exc))
    if any(dep not in valid for dep in dependencies):
        raise ValueError("试验要求的显式依赖缺少有效定义")
    with TemporaryDirectory(prefix="KardsJJ-ExperimentCases-") as folder:
        root = Path(folder)
        (root / "mode.txt").write_text(mode, encoding="utf8")
        if event is not None:
            (root / "event.txt").write_text("\n".join(event), encoding="utf8")
        if scene:
            (root / "fixture.json").write_text(json.dumps(scene, allow_nan=False), encoding="utf8")
        for filename in ("card-effects.json", "deck_code_ids.json"):
            (root / filename).write_text("{}", encoding="utf8")

        def prepare(group):
            selected = list(dict.fromkeys([*group, *dependencies]))
            cards = {k: definitions[k] for k in bridge.INERT}
            cards.update({k: definitions[k] for k in sorted(static)})
            cards.update({k: valid[k][0] for k in selected})
            rules = {k: valid[k][1] for k in selected}
            (root / "cards.json").write_text(json.dumps(cards, allow_nan=False), encoding="utf8")
            (root / "card-ir.json").write_text(json.dumps(rules, allow_nan=False), encoding="utf8")

        ready = [n for n in dict.fromkeys(names) if n in valid]
        for start in range(0, len(ready), 256):
            batch = ready[start:start + 256]
            for row in bridge._legacy_batch(driver, root, batch, seed, repair_dispatch, prepare):
                results[row["name"]] = row
    out = []
    for name in names:
        row = deepcopy(results[name])
        row.update(experimental=True, eligible=False, mode=mode, repairDispatch=repair_dispatch,
                   definitionSource="legacy" if name in definitions else "candidate",
                   definitionOverrides=sorted(programs[name].get("definition", {})) if name in valid else [])
        row.setdefault("evidence", [])
        generated = set(row.get("dependencies", []))
        requested = set(row.setdefault("requestedSpawns", []))
        row["staticDependencies"] = sorted(static.intersection(generated | requested))
        missing = (generated - set(bridge.INERT) | requested) - set(dependencies) - static - {name}
        if missing:
            row["missingDependencies"] = sorted(missing)
            row["observedWithoutDiagnostic"] = False
            if row["ok"]:
                row.update(ok=False, status="missing_dependency")
        out.append(row)
    return out
