"""Build a temporary copy of the physical-source driver with explicit targeted plays and legal setup actions."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..summon_contexts import _driver as source
from ..experimental.probe import _stage
from ..storage import canonical, digest


ROOT = Path(__file__).resolve().parent


def signature(home):
    return digest([source.signature(home),
                   {p.name: bridge._sha(p) for p in ROOT.iterdir() if p.suffix in (".cs",".py")}])



def _prepare(home,tmp):
    project=source._prepare(home,tmp)
    probe=tmp/"VeteranProbe.cs"
    _stage(probe,probe,{"DeckEntity[] Entities);":
                       "DeckEntity[] Entities, int OwnHq, int EnemyHq, int Prior, int Move);"})
    flow=tmp/"Deck.cs"
    _stage(flow,flow,{
        "state.Turn=7;":
            "bool staged=scene.Prior>0 || scene.Move>0;\n        state.Turn=scene.Prior>0?6:7;",
        "state.SetMaxKredits(side,12);":
            "int cap=scene.Prior>0 && side==owner ? scene.Slots-1 : 12;\n"
            "            state.SetMaxKredits(side,cap);",
        "state.SetKredits(side,side==owner ? scene.Slots : 10);":
            "state.SetKredits(side,side==owner ? (scene.Prior>0 ? cap:scene.Slots) : 10);",
        "state.SetHqDefense(side,20);":
            "state.SetHqDefense(side,side==owner ? scene.OwnHq : scene.EnemyHq);",
        "Side side=c.Player==1 ? owner : other;":
            "if(staged && c.Id==31) continue;\n            Side side=c.Player==1 ? owner : other;",
        "var initial=Snapshot();":
            "var initial=Snapshot();\n        object? prepared=null,preparation=null;\n"
            "        int priorPosition=0; bool priorLegal=false,priorActed=false;",
        "if (source.Name!=scene.Name":
            "if (staged) {\n"
            "                var obj=state.ById(scene.Prior>0?scene.Prior:scene.Move)!;\n"
            "                if(scene.Prior>0) {\n"
            "                    priorLegal=engine.CanPlay(obj,out _);\n"
            "                    priorActed=engine.PlayCard(obj);\n"
            "                    prepared=Snapshot();\n"
            "                    engine.EndTurn(other);\n"
            "                } else {\n"
            "                    priorActed=engine.MoveUnit(obj,0);\n"
            "                    prepared=Snapshot();\n"
            "                }\n"
            "                preparation=Snapshot(); priorPosition=Position;\n"
            "                var fixture=scene.Entities.Single(c=>c.Id==31);\n"
            "                source=state.CreateWithId(fixture.Name,owner,31,owner.HandOf(),fixture.Slot);\n"
            "            }\n"
            "            if (source.Name!=scene.Name",
        "object Snapshot()=>new {":
            "object Snapshot()=>new {\n"
            "            spent=state.OperationKreditsSpentThisTurn,\n"
            "            previous=state.CardsPlayedFromHandByTurn.GetValueOrDefault(state.Turn-1)"
            "?.Select(v=>v.CardId).ToArray()??Array.Empty<int>(),\n"
            "            played=state.CardsPlayedThisTurn.Select(v=>v.CardId).ToArray(),",
        "scene,initial,before,after=Snapshot(),":
            "scene,initial,prepared,preparation,priorPosition,priorActed,priorLegal,before,after=Snapshot(),",
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, identity):
    scratch = TemporaryDirectory(prefix="KardsJJ-Targeted-")
    try:
        tmp = Path(scratch.name)
        project = _prepare(home, tmp)
        p = bridge.quiet_process(["dotnet", "build", str(project), "--artifacts-path", str(tmp),
                                 "-p:Scratch="+str(tmp), "-c", "Release", "--nologo", "-v:q"],
                                 cwd=tmp, capture_output=True, timeout=150,
                                 env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if p.returncode:
            raise RuntimeError((p.stdout+p.stderr).decode("utf8", "replace")[-1700:])
        if signature(home) != identity:
            raise ValueError("targeted_driver_changed")
        atexit.register(scratch.cleanup)
        return tmp/"bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        scratch.cleanup()
        raise


def invoke(home, seed, profiles, scenes, programs, *, modes=("native", "native")):
    bridge._explicit_names(programs, seed)
    identity = signature(home)
    driver = _build(home, identity)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-TargetedCases-") as tmp:
        (Path(tmp)/"programs.json").write_bytes(canonical(programs))
        for mode in modes:
            payload = canonical(dict(seed=seed, profiles=profiles, programs=sorted(programs), cases=scenes, variant=mode))
            p = bridge.quiet_process(["dotnet", str(driver)], cwd=tmp, input=payload, capture_output=True,
                timeout=100, env={k: v for k, v in os.environ.items() if not k.upper().startswith("KLINK_")}
                              | {"KLINK_GCS_NOCACHE": "1"})
            if p.returncode:
                raise RuntimeError(p.stderr.decode("utf8", "replace")[:620])
            runs.append(json.loads(p.stdout))
    if signature(home) != identity:
        raise ValueError("targeted_driver_changed")
    return runs, identity
