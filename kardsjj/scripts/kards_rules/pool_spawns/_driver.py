"""Extend the catalog probe in a private scratch project; keep all results native."""
from pathlib import Path

from ..catalog_contexts import _driver as base
from ..experimental.probe import _stage
from .. import kernel_bridge as bridge
from ..storage import digest

ROOT = Path(__file__).parent
CS = ROOT / "Generation.cs"


def signature(home):
    return digest([base.signature(home), bridge._sha(CS), bridge._sha(Path(__file__))])


def _extend(tmp, project):
    vm = tmp / "KLink.Bot/Effects/Blueprint/KismetVm.cs"
    api = tmp / "KLink.Bot/Effects/CardApi.cs"
    observed = "frame.Set(slotExpr, result);"
    marker = "// Older generated calls can lack out metadata (including the differently"
    _stage(vm, vm, {
        marker: "CatalogRun.Emission(ctx, step, args, result);\n        " + marker,
        observed: observed + "\n                CatalogRun.ObservedPin(ctx, step, frame.Get(slot, slotExpr.Scope));",
    })
    invocation = 'CatalogRun.Invocation(ctx, "OnPlayedFromHand");'
    _stage(api, api, {
        invocation: "if (!CatalogRun.StartEffect(ctx, program)) return;\n            " + invocation,
    })
    script = tmp / "CatalogRun.cs"
    _stage(script, script, {
        "static class CatalogRun": "static partial class CatalogRun",
        "if (ctx.Self?.CardId != 31 || !ReferenceEquals(program, active))":
            "Trace(ctx, program, step);\n        if (ctx.Self?.CardId != 31 || !ReferenceEquals(program, active))",
        "handled && ReferenceEquals(result, stored) && active.Steps.Contains(step)":
            "handled && ReferenceEquals(result, stored) && ctx.Self?.CardId == 31",
        "public static void Main(string[] args)": "public static void NormalMain(string[] args)",
    })
    _stage(CS, tmp / CS.name, {"void PlacementMain(": "void Main("})
    _stage(project, project, {";CatalogRun.cs": ";CatalogRun.cs;Generation.cs"})


def invoke(home, entries, trials, programs):
    import sys
    return base.invoke(home, entries, trials, programs, extension=sys.modules[__name__])
