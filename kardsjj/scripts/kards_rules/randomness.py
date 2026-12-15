"""Deterministic diagnostics for candidate randomness, not estimates of game probabilities."""
from collections import Counter
from .analysis import recompile
from .bytecode import require
from .random_trials import probe_random
from .storage import digest


METHODS = {"GetRandomCard", "RandomIntFromRangeWithStream", "DrawCardsFromDeckBySide",
           "DrawSpecificCardFromDeckBySide", "ShuffleDeckBySide", "DiscardRandomCardFromHand",
           "GiveRandomCombatKeyword"}


def plan(rows):
    subjects = {c["id"]: c["program_sha256"] for c in rows
                if c["has_hand_entry"] and METHODS.intersection(c.get("dependencies", []))}
    # One fixed registry for all seeds. Never compare results across different
    # sets of card definitions as if the random seed were the only difference.
    ordered = sorted(subjects)
    return {f"random/{i // 256}": {k: subjects[k] for k in ordered[i:i+256]}
            for i in range(0, len(ordered), 256)}


def sample_info(row):
    fields = ("seed", "status", "seedBefore", "seedAfter", "cursorBefore", "cursorAfter",
              "registry", "missingDependencies", "randomAudit", "truncated", "randomTruncated")
    return dict({k: row[k] for k in fields if k in row}, trace_sha256=digest(row.get("randomTrace", [])),
                state_sha256=digest([row.get("before"), row.get("after")]))


def summarize(group):
    samples = group["samples"]
    require(len(samples) == 5 and samples[0]["seed"] == samples[1]["seed"], "缺少同种子对照")
    repeatable = digest(samples[0]) == digest(samples[1])
    unique = [samples[0], *samples[2:]]
    registries = {digest(s.get("registry")) for s in unique}
    same = bool(unique[0].get("registry")) and len(registries) == 1
    verified = repeatable and same
    elig = [s for s in unique if verified and s["randomAudit"]["traceConsistent"]]
    paths = {digest(dict(pools=x["randomAudit"]["pools"], draws=x["randomAudit"]["draws"],
                         board=x.get("after"))) for x in elig}
    return dict(eligible=False, experimental=True, repeatable=repeatable, same_registry=same,
                consistent=len(elig), varied=len(paths) > 1, samples=[sample_info(v) for v in unique],
                status=("checked" if elig else "no_auditable_trace" if verified else
                        "repeat_mismatch" if not repeatable else "registry_unconfirmed"))


def run(subjects, items, manifest, index, home, seed, helpers):
    programs, failed = {}, {}
    for key, expected in subjects.items():
        try:
            programs[key] = recompile(items[key], manifest, index, expected, helpers=helpers)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            failed[key] = dict(status="compile_changed", error=str(exc), eligible=False, samples=[])
    tests = list(dict.fromkeys([seed & 0xffffffff, 0, 1, 2, 3]))[:4]
    keys = sorted(programs)
    results = probe_random(keys, programs, home, seeds=[tests[0], *tests])
    require([g["name"] for g in results] == keys, "随机试验卡牌次序异常")
    return {**failed, **{g["name"]: summarize(g) for g in results}}


def attach(cards, batches):
    totals = Counter(cards=0, tested=0, consistent=0, repeated=0, varied=0, errors=0,
                     ranges=0, draws=0, shuffles=0, pools=0, complete_zones=0)
    for row in cards:
        key = row["id"]
        if key not in batches:
            continue
        trial = row["randomness"] = batches[key]
        totals["tested"] += 1
        totals["cards"] += int(bool(trial.get("consistent")))
        totals["repeated"] += int(bool(trial.get("repeatable") and trial.get("same_registry")))
        totals["varied"] += int(bool(trial.get("varied")))
        totals["errors"] += int(trial["status"] in ("repeat_mismatch", "compile_changed"))
        for sample in trial["samples"]:
            info = sample.get("randomAudit", {})
            if trial["status"] != "checked" or not info.get("traceConsistent"):
                continue
            totals["consistent"] += 1
            totals["ranges"] += info["ranges"]
            totals["draws"] += len(info["draws"])
            totals["shuffles"] += info["shuffles"]
            totals["pools"] += len(info["pools"])
            totals["complete_zones"] += int(bool(info["fullZonePools"]))
    return dict(totals)
