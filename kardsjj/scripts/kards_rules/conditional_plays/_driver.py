"""Isolated entry actions with exact resource limits and optional hand-edge marking."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import kernel_bridge as bridge
from ..targeted_contexts import _driver as base
from ..experimental.probe import _stage
from ..storage import canonical, digest


def signature(home):
    return digest([base.signature(home), bridge._sha(Path(__file__))])


def _prepare(home,tmp):
    project = base._prepare(home,tmp)
    probe = tmp/"VeteranProbe.cs"
    _stage(probe,probe,{"int OwnHq, int EnemyHq, int Prior, int Move);":
                       "int OwnHq, int EnemyHq, int Prior, int Move, int Limit, int Rival, "
                       "bool Mark, int Prepaid, int Navy);"})
    deck = tmp/"Deck.cs"
    _stage(deck,deck,{
        "int cap=scene.Prior>0 && side==owner ? scene.Slots-1 : 12;":
            "int cap=side==owner ? scene.Limit : scene.Rival;",
        "state.SetKredits(side,side==owner ? (scene.Prior>0 ? cap:scene.Slots) : 10);":
            "state.SetKredits(side,side==owner ? scene.Slots : scene.Rival);",
        "if(c.Id==scene.Receiver) obj.Defense-=scene.Amount;":
            "if(c.Id==scene.Receiver) obj.Defense-=scene.Amount;\n"
            "            if(c.Id==scene.Navy) api.AddCustomGameplayTag(obj, \"subtype.navy\");",
        "if (staged) {":
            "if (scene.Prepaid>0) {\n"
            "                var payment=state.ById(scene.Prepaid)!;\n"
            "                priorLegal=engine.CanPlay(payment,out _);\n"
            "                priorActed=engine.PlayCard(payment);\n"
            "                prepared=Snapshot(); priorPosition=Position;\n"
            "            }\n"
            "            if (staged) {",
        "before=Snapshot();":
            "if(legal && scene.Mark) api.SetHandEdgesWhenPlayed(source);\n"
            "            before=Snapshot();",
    })
    return project


@bridge.serialized_build
@lru_cache(maxsize=2)
def _build(home, stamp):
    work = TemporaryDirectory(prefix="KardsJJ-Conditions-")
    try:
        tmp = Path(work.name)
        project = _prepare(home,tmp)
        p = bridge.quiet_process(["dotnet","build",str(project),"--artifacts-path",str(tmp),
                                   "-p:Scratch="+str(tmp),"-c","Release","--nologo","-v:q"],
                                 cwd=tmp,capture_output=True,timeout=150,
                                 env={**os.environ,"DOTNET_CLI_TELEMETRY_OPTOUT":"1"})
        if p.returncode:
            raise RuntimeError((p.stdout+p.stderr).decode("utf8","replace")[-1600:])
        if signature(home)!=stamp:
            raise ValueError("conditional_driver_changed")
        atexit.register(work.cleanup)
        return tmp/"bin/VeteranContexts/release/VeteranContexts.dll"
    except BaseException:
        work.cleanup()
        raise


def invoke(home,seed,profiles,scenes,programs,*,modes=("native","native")):
    bridge._explicit_names(programs,seed)
    stamp = signature(home)
    driver = _build(home,stamp)
    runs = []
    with TemporaryDirectory(prefix="KardsJJ-Threshold-") as folder:
        (Path(folder)/"programs.json").write_bytes(canonical(programs))
        for mode in modes:
            payload = canonical(dict(seed=seed,profiles=profiles,programs=sorted(programs),cases=scenes,variant=mode))
            p = bridge.quiet_process(["dotnet",str(driver)],cwd=folder,input=payload,capture_output=True,
                    timeout=110,env={k:v for k,v in os.environ.items() if not k.upper().startswith("KLINK_")}
                    | {"KLINK_GCS_NOCACHE":"1"})
            if p.returncode:
                raise RuntimeError(p.stderr.decode("utf8","replace")[:800])
            runs.append(json.loads(p.stdout))
    if signature(home)!=stamp:
        raise ValueError("conditional_driver_changed")
    return runs,stamp
