"""Leave every previous card result intact and attach only proven hand action differences."""
from collections import Counter

from .. import alignment, inventory, kernel_bridge as bridge, more_helpers, pool, static_evidence
from ..bytecode import require
from ..damage_contexts import _group
from ..storage import digest
from ..veteran_contexts import _restores
from . import _driver, evidence, fixtures


MODES = ("native","native")
VARIANTS = ("display0","display1","display0")
LEGACY = ("legacy","legacy")


def context_info(home=alignment.HOME):
    return dict(driver_sha256=_driver.signature(bridge._home(home)), modes=list(MODES),
                perturbation_order=list(VARIANTS), callbacks=list(fixtures.EVENTS))


def summary(batch):
    groups = batch["groups"]
    samples = [s for g in groups.values() for s in g["samples"]]
    positive = [s for s in samples if s["accepted"]]
    return dict(tested=len(groups),cases=len(samples),accepted=len(positive),mirrors=len(positive)//2,
                effect_cards=sum(g["accepted"] for g in groups.values()),
                checked=sum(s["checked"] for s in samples),observed=sum(s["transition_observed"] for s in samples),
                negative=sum(s["negative_verified"] for s in samples),
                insufficient=sum(s.get("negative")=="insufficient" for s in samples),
                current_witness=sum(not s["scene"]["witness"].startswith("fixture_") for s in positive),
                synthetic_tag=sum(bool(s["scene"]["tag"]) for s in positive),
                cost_paid=sum(s["payment"]["paid"]>0 for s in positive),
                bindings=dict(Counter(k for s in positive for k in s["experiment"]["bindings"])),
                methods=dict(Counter(op["fn"] for s in positive for op in s["settlement"]["operations"])),
                events=dict(Counter(s["scene"]["event"] for s in positive)),
                unpaired=sum(s["checked"] and not s["accepted"] for s in samples),
                issues=dict(Counter(i for s in samples for i in s["issues"])),
                unavailable={name:g["status"] for name,g in groups.items() if not g["samples"]},
                effect_verified=False,output_verified=False)


def _execute(home, seed, data, cases):
    identity = _driver.signature(home)
    profiles = list(data["definitions"].values())
    result, restored = [], {}
    if not cases:
        return result, identity, restored
    prior = {**data["staged"],**data["programs"]}

    def run(subjects, modes, inputs):
        batch, stamp = _driver.invoke(home,seed,profiles,subjects,inputs,modes=modes)
        require(stamp==identity and len(batch)==len(modes)
                and all(len(row["cases"])==len(subjects) for row in batch), "payment_incomplete")
        returns = _restores(batch, inputs)
        require(not restored or restored==returns,"payment_return_address_changed")
        restored.update(returns)
        return [row["cases"] for row in batch]

    # Limit peak memory. Every subprocess constructs a distinct match and seed per scene.
    for begin in range(0,len(cases),72):
        scenes = cases[begin:begin+72]
        arms = [r for c in scenes for r in (c,dict(c,enabled=False))]
        main = run(arms,MODES,data["staged"])
        trials = run(arms,VARIANTS,data["staged"])
        original = run([dict(s,alternate=None) for s in scenes],LEGACY,prior)
        for j,scene in enumerate(scenes):
            i = 2*j
            result.append(evidence.assess(scene,[r[i:i+2] for r in main],[r[i:i+2] for r in trials],
                                           [r[j] for r in original],data,seed))
    return result,identity,restored


def observe(cards,catalog,helpers,*,seed,manifest=inventory.STEAM,home=alignment.HOME,targets=None):
    manifest,home = pool._local(manifest),pool._local(home)
    rows = {r["id"]:r for r in cards}
    db = pool.build_pool(cards,catalog,home=home)
    require(db["complete"] and inventory._build(manifest)==db["build"]==helpers["source"]["steam_build"],
            "wrong_payment_source")
    available = {n for n,r in rows.items() if r.get("compiled") and r.get("official_id") and fixtures.entries(r)}
    if targets is None:
        targets = [n for n in available if not rows[n].get("executable")]
    names = sorted(bridge._explicit_names(targets,seed))
    require(len(set(names))==len(names) and set(names)<=available, "unbound_observer")
    groups = {k:_group(k,rows) for k in names}
    data = fixtures.prepare(names,rows,db,helpers,manifest,home,catalog)
    scenes = fixtures.plan(names,rows,data)
    samples,identity,restored = _execute(home,seed,data,scenes)
    for name,g in groups.items():
        g.update(status=data["failures"].get(name,"unsupported_callback"),unsupported=data["unsupported"].get(name,{}))
    for sample in samples:
        g = groups[sample["scene"]["name"]]
        g.update(status="sampled")
        g["samples"].append(sample)
    for group in groups.values():
        evidence.pair(group)
    require(inventory._build(manifest)==db["build"] and static_evidence.load_reference(home)["pinned"]
            and alignment.load_index(home)[1]==more_helpers.IR_DIGEST and _driver.signature(home)==identity,
            "payment_inputs_changed")
    batch = dict(build=db["build"],seed=seed,source=helpers["source"],catalog_sha256=db["catalog_sha256"],
                 groups=groups,driver_sha256=identity,restored_returns=restored,mode_order=list(MODES),
                 perturbation_order=list(VARIANTS),originals=list(LEGACY),programs_sha256=digest(data["programs"]),
                 staged_sha256=digest(data["staged"]),definitions_sha256=digest(data["definitions"]),
                 witnesses=data["actors"],categories=data["categories"],tag_sites=data["tag_sites"],
                 exile=data["exile"],registration_inferred=True,eligible=False,live_verified=False,
                 output_verified=False,effect_verified=False)
    batch["summary"]=summary(batch)
    return batch
