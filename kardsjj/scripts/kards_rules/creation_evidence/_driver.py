"""Ephemeral observer of generated card lifetimes. Never change installed KLink sources."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..bytecode import require
from ..catalog_contexts import _driver as catalog
from ..experimental.probe import _stage
from ..storage import canonical, digest


SOURCE = Path(__file__).with_name("CreationMonitor.cs")
FIELDS = {
    "Title", "Text", "Type", "Faction", "Rarity", "CardSet", "Kredits", "OperationCost", "Attack",
    "Defense", "Range", "EffectType", "ChooseOneOptionCount", "ChooseOneSelectTargets",
    "SelectTargetOnPlayedFromHand", "CustomName1", "CustomName2", "Cipher", "TargetTax", "WaitForHandTarget",
    "InnateAbilities", "SuppressionExceptionTriggers", "UsedTriggers", "HeavyArmor", "Keywords", "FactionId",
}


def signature(home):
    return digest([catalog.signature(home), bridge._sha(SOURCE), bridge._sha(Path(__file__))])


def _properties(root):
    definition = root / "Cards/CardDatabase.cs"
    text = definition.read_text("utf-8-sig")
    split = text.index("public int TypeId =>")
    first = text[:split]
    names = set(re.findall(r" (\w+) \{ get; init; \}", first))
    require(names == FIELDS | {"Name"}, "definition_layout_changed")
    for key in sorted(FIELDS):
        old = f" {key} {{ get; init; }}"
        require(first.count(old) == 1, "ambiguous_property")
        first = first.replace(old, f' {key} {{ get {{ CreationMonitor.Read(Name, "{key}"); '
                              'return field; } init; }')
    definition.write_text(first + text[split:], encoding="utf8")
    read = "UsedTriggers.Contains(RegisteredTriggerName(programName), StringComparer.OrdinalIgnoreCase)"
    _stage(definition, definition, {read: "CreationMonitor.Registered(Name, programName, " + read + ")"})
    item = root / "Engine/CardInstance.cs"
    changes = {}
    for declaration, key, value in (
            ("required string", "Name", "value"), ("required CardDefinition", "Definition", "value.Name"),
            ("required Side", "Owner", "(int)value"), ("CardLocation", "Location", "value.ToString()"),
            ("int", "LocationNumber", "value"), ("bool", "UnderEnemyControl", "value")):
        old = f"public {declaration} {key} {{ get; set; }}"
        changes[old] = old.replace("set;", 'set { field = value; CreationMonitor.Write(this, "'
                                   + key + '", ' + value + '); }')
    _stage(item, item, changes)


def _lifecycle(root):
    state = root / "Engine/GameState.cs"
    text = state.read_text("utf-8-sig")
    start = text.index("public CardInstance Create(")
    finish = text.index("public CardInstance CreateWithId(")
    fragment = text[start:finish]
    for anchor, label in (("card.InitializeFromDefinition();", "initialize"),
                          ("CardCreated?.Invoke(card);", "own"),
                          ("if (!skipCreationModifiers) CardCreationModifiers?.Invoke(card);", "modifiers"),
                          ("return card;", "post")):
        require(fragment.count(anchor) == 1, "ambiguous_creation_point")
        fragment = fragment.replace(anchor, f'CreationMonitor.Stage(card, "{label}");\n        ' + anchor)
    state.write_text(text[:start] + fragment + text[finish:], encoding="utf8")
    ir = root / "Effects/Blueprint/KismetIr.cs"
    lookups = {}
    for method, arg, local in (("FindProgram", "programName", "false"), ("FindLocalProgram", "functionName", "true")):
        match = f"public KismetProgram? {method}(string cardName, string {arg})\n    {{"
        lookups[match] = match + f"\n        CreationMonitor.Lookup(cardName, {arg}, {local});"
    _stage(ir, ir, lookups)
    vm = root / "Effects/Blueprint/KismetVm.cs"
    point = "CatalogRun.Step(ctx, program, step);"
    _stage(vm, vm, {point: "CreationMonitor.VmStep(ctx);\n                " + point})
    api = root / "Effects/CardApi.cs"
    point = "CatalogRun.Invocation(ctx, programName);"
    _stage(api, api, {point: "CreationMonitor.Invocation(ctx);\n            " + point})


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, expected):
    work = TemporaryDirectory(prefix="KardsJJ-CreationEvidence-")
    try:
        root = Path(work.name)
        # Copy only source files from the already checked scratch driver.
        # The shared runner and all other tasks keep using their original files.
        original = catalog._build(home, catalog.signature(home)).parents[3]
        paths = [original / p for p in ("ChoiceRun.csproj", "ChoiceRun.cs", "CatalogRun.cs",
                                        "PoolProbe.cs", "LegacyProbe.cs")]
        for source in (*paths, *(original / "KLink.Bot").rglob("*.cs")):
            require(source.resolve().is_relative_to(original.resolve()), "unexpected_compiler_source")
            target = root / source.relative_to(original)
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(source.read_bytes())
        _properties(root / "KLink.Bot")
        _lifecycle(root / "KLink.Bot")
        _stage(SOURCE, root / SOURCE.name, {})
        project = root / "ChoiceRun.csproj"
        _stage(project, project, {";CatalogRun.cs": ";CatalogRun.cs;CreationMonitor.cs"})
        pool = root / "PoolProbe.cs"
        _stage(pool, pool, {"Name = e.Id, CardSet = e.CardSet,":
                            "Name = e.Id, CardSet = e.CardSet, UsedTriggers = CreationMonitor.Triggers(e.Id),"})
        create = "var db = CardDatabase.FromPool(input.Entries);"
        shared = {create: "CreationMonitor.Begin(trial.Id);\n        " + create}
        entry = root / "CatalogRun.cs"
        _stage(entry, entry, {
            **shared,
            'if (args.Length == 2 && args[1] == "offers")':
                'CreationMonitor.Load("watch.json");\n        if (args.Length == 2 && args[1] == "offers")',
            "diagnostics = state.UnimplementedCalls, unsupported = vm.UnsupportedOps, unresolved = vm.UnimplementedCalls":
                "diagnostics = state.UnimplementedCalls, unsupported = vm.UnsupportedOps, "
                "unresolved = vm.UnimplementedCalls, lifetime = CreationMonitor.Finish(state)",
        })
        entry = root / "ChoiceRun.cs"
        _stage(entry, entry, {**shared, "diagnostics = s.UnimplementedCalls":
                              "diagnostics = s.UnimplementedCalls, lifetime = CreationMonitor.Finish(s)"})
        run = bridge.quiet_process(
            ["dotnet", "build", str(project), "--artifacts-path", str(root), "-p:Scratch=" + str(root),
             "-c", "Release", "--nologo", "-v:q"], cwd=root, timeout=150, capture_output=True,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if run.returncode:
            raise RuntimeError((run.stdout + run.stderr).decode("utf8", "replace")[-2200:])
        require(signature(home) == expected, "creation_driver_changed")
        atexit.register(work.cleanup)
        return root / "bin/ChoiceRun/release/ChoiceRun.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home, entries, trials, programs, watch, *, offer_seed=None):
    fingerprint = signature(home)
    binary = _build(home, fingerprint)
    require(len(trials) == len(watch) and trials, "missing_registration_matrix")
    with TemporaryDirectory(prefix="KardsJJ-CreationTests-") as folder:
        path = Path(folder) / "card-ir.json"
        path.write_bytes(canonical(programs))
        (path.parent / "watch.json").write_bytes(canonical(watch))
        command = ["dotnet", str(binary), str(path)]
        payload = dict(entries=entries, trials=trials)
        if offer_seed is not None:
            command.append("offers")
            payload["seed"] = offer_seed
        run = bridge.quiet_process(
            command, cwd=folder, capture_output=True, timeout=150, input=canonical(payload),
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                | {"KLINK_GCS_NOCACHE": "1"})
        if run.returncode:
            raise RuntimeError(run.stderr.decode("utf8", "replace")[:560])
        result = json.loads(run.stdout)
    require(fingerprint == signature(home), "creation_driver_changed")
    return result, fingerprint
