"""Stage deferred catalog responses only in a disposable, offline source copy."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..choice_sources import _driver as chooser
from ..experimental.probe import _source_sha, _stage
from ..pool_choices import _driver as play
from ..storage import canonical, digest


from ..hand_catalog import _driver as catalog

ROOT = Path(__file__).resolve().parent
BODY = ROOT / "Delivery.cs"
MULTI = "frame.Set(step.Args[step.OutParams[i]], i < multi.Length ? multi[i] : null);"


def hooks():
    edits = catalog.hooks()
    edits[play.VM][MULTI] = MULTI + (
        "\n                    Selection.Record(ctx,step,slot,receiver,i<multi.Length ? multi[i] : null,"
        "frame.Get(slot,step.Args[step.OutParams[i]].Scope),handled);")
    edits[play.VM][play.VM_ASSIGN] += (
        "\n                Selection.Record(ctx,step,slot,receiver,result,frame.Get(slot,slotExpr.Scope),handled);")
    completion = "if (completion is not null) FireTrigger(completion, created, side,"
    edits[play.API][completion] = "Selection.Completion(selecting,created,completion);\n        " + completion
    tag = "if (HasInstanceGameplayTag(card, tag))"
    edits[play.API][tag] = "if (Selection.Lookup(card,tag,HasInstanceGameplayTag(card, tag)))"
    return edits


def signature(home):
    return digest([catalog.signature(home), hooks(),
                   {k.name: bridge._sha(k) for k in ROOT.iterdir() if k.suffix in (".py", ".cs")}])


def stage(tmp):
    catalog.stage(tmp)
    _stage(BODY, tmp/BODY.name, {})
    _stage(tmp / "PoolProbe.cs", tmp / "PoolProbe.cs", {
        "string ImportId, Profile? Profile);": "string ImportId, Profile? Profile, string[] Observers);",
        "Range = e.Profile?.Range ?? 0,": "UsedTriggers = e.Observers, Range = e.Profile?.Range ?? 0,",
    })
    source = tmp / "Selection.cs"
    _stage(source, source, {
        "string Variant, bool Hand);": "string Variant, bool Hand, string? Label, string[] Extra);",
        "s.CreateWithId(scene.Id, owner, 31, owner.HandOf(), 0);":
            's.CreateWithId(scene.Id, owner, 31, owner.HandOf(), scene.Mode == "last_slot" ? 8 : 0);',
        "Reset(scene);": "Reset(scene); ResetDelivery();",
        "scene, before, after=Status(s),": "scene, before, after=Status(s), writes, menus, completions, altered, "
                                           "final=Snapshot(s),",
        "var before = Status(s);": "var before = Status(s); var initial = Snapshot(s);",
        "engine.LastPick, db.Count, offers,": "initial, engine.LastPick, db.Count, offers,",
        "offers.Add(new {": "Menu(selecting,cards,chosen);\n            offers.Add(new {",
        "foreach (var name in batch.Trials.Select(t => t.Id).Distinct())":
            "foreach (var name in batch.Trials.Select(t => t.Id).Distinct()"
            ".Union(batch.Entries.Where(e=>e.Observers.Length>0).Select(e=>e.Id)))",
    })


@bridge.serialized_build
@lru_cache(maxsize=2)
def build(home, token):
    work = TemporaryDirectory(prefix="KardsJJ-deliveries-")
    try:
        tmp = Path(work.name)
        src, dst = home / "KLink.Bot", tmp / "KLink.Bot"
        for p in src.rglob("*.cs"):
            path = p.relative_to(src)
            if path.parts[0] in ("obj", "bin"):
                continue
            if not p.resolve().is_relative_to(home):
                raise ValueError("unexpected_engine_source")
            (dst / path).parent.mkdir(parents=True, exist_ok=True)
            (dst / path).write_bytes(p.read_bytes())
        _source_sha(tmp)
        for file, replacements in hooks().items():
            _stage(dst / file, dst / file, replacements)
        play._stage_driver(tmp)
        _stage(tmp / "ChoiceRun.cs", tmp / "ChoiceRun.cs", {
            "static object Read(CardInstance c)": "internal static object Read(CardInstance c)"})
        _stage(tmp / "ChoiceRun.csproj", tmp / "Selection.csproj", {
            "<StartupObject>ChoiceRun</StartupObject>": "<StartupObject>Selection</StartupObject>",
            ";LegacyProbe.cs": ";LegacyProbe.cs;Selection.cs;QueryInputs.cs;CatalogReply.cs;Delivery.cs",
        })
        _stage(chooser.BODY, tmp / chooser.BODY.name, {})
        stage(tmp)
        result = bridge.quiet_process(
            ["dotnet", "build", str(tmp / "Selection.csproj"), "--artifacts-path", str(tmp),
             "-p:Scratch=" + str(tmp), "-c", "Release", "--nologo", "-v:q"],
            cwd=tmp, timeout=150, capture_output=True, env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if result.returncode:
            out = (result.stdout + result.stderr).decode("utf8", "replace")
            raise RuntimeError(("\n".join(r for r in out.splitlines() if "error " in r) or out)[-1900:])
        if signature(home) != token:
            raise ValueError("deliveries_driver_changed")
        atexit.register(work.cleanup)
        return tmp / "bin/Selection/release/Selection.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, seed, entries, trials, programs, tags):
    bridge._explicit_names(programs, seed)
    token = signature(home)
    driver = build(home, token)
    inputs = canonical(dict(entries=entries, trials=trials, tags=sorted(tags)))
    results = []
    with TemporaryDirectory(prefix="KardsJJ-deliveries-ir-") as folder:
        path = Path(folder) / "card-ir.json"
        path.write_bytes(canonical(programs))
        for _ in range(2):
            proc = bridge.quiet_process(["dotnet", str(driver), str(path)], cwd=folder, capture_output=True,
                timeout=180, env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                | {"KLINK_GCS_NOCACHE": "1"}, input=inputs)
            if proc.returncode:
                raise RuntimeError(proc.stderr.decode("utf8", "replace")[:900])
            results.append(json.loads(proc.stdout))
    if signature(home) != token:
        raise ValueError("deliveries_driver_changed")
    return results, token
