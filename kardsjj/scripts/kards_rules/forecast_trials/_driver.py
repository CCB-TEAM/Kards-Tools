"""Read-only traces inside a temporary build of the isolated catalog engine."""
from pathlib import Path
import sys

from .. import kernel_bridge as bridge
from ..catalog_contexts import _driver as base
from ..experimental.probe import _stage
from ..storage import digest

CS = Path(__file__).with_name("Weather.cs")


def signature(home):
    return digest([base.signature(home), bridge._sha(CS), bridge._sha(Path(__file__))])


def _extend(tmp, project):
    script = tmp / "CatalogRun.cs"
    _stage(script, script, {
        "static class CatalogRun": "static partial class CatalogRun",
        'if (ctx.Self?.CardId != 31 || !ReferenceEquals(program, active))':
            'if (ctx.Self?.CardId == 32) watchSteps.Add(step.Index);\n        '
            'if (ctx.Self?.CardId != 31 || !ReferenceEquals(program, active))',
        "public static void Main(string[] args)": "public static void RegularMain(string[] args)",
        'fn is not ("GetRandomCard" or "WhichChooseOne")':
            'fn is not ("GetRandomCard" or "WhichChooseOne" or "Forecast")',
    })
    pool = tmp / "PoolProbe.cs"
    _stage(pool, pool, {
        "string ImportId, Profile? Profile);": "string ImportId, Profile? Profile, string[]? Events);",
        "Range = e.Profile?.Range ?? 0": "UsedTriggers = e.Events ?? [], Range = e.Profile?.Range ?? 0",
    })
    dispatch = tmp / "KLink.Bot/Effects/CardApiDispatch.cs"
    marker = "DevelopChosenCard(triggering, picked.Name);"
    complete = 'if (completion is not null) FireTrigger(completion, created, side,'
    _stage(dispatch, dispatch, {
        complete: "CatalogRun.Completed(selecting, created, completion);\n        " + complete,
        marker: "CatalogRun.Picked(triggering, picked);\n            " + marker,
    })
    _stage(CS, tmp / CS.name, {})
    _stage(project, project, {";CatalogRun.cs": ";CatalogRun.cs;Weather.cs"})


def invoke(home, entries, trials, programs):
    return base.invoke(home, entries, trials, programs, extension=sys.modules[__name__])
