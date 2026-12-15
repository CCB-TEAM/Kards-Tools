"""Compare deterministic mirrors with independent predictions and two real offline KLink runs."""
from .. import kernel_bridge as bridge, passive_events as queries
from ..bytecode import require
from ..passive_events.scenes import NATION, PLAY, RARITY, UNITS
from ..storage import digest


def face(key, profile, program):
    stats, definition = profile["stats"], program["definition"]
    require(profile["id"] == key and profile["has_local_functions"] and profile["select_target"] is True
            and stats["kind"] in (*UNITS, "order") and stats["kind"] == definition["type"]
            and stats["faction"] in NATION and stats["faction"] == definition["faction"]
            and stats["rarity"] in RARITY and all(type(stats[k]) is int for k in ("cost", "attack", "defense")),
            "unexpected_query_profile")
    # Source fields were re-read in shared._consumer. Missing old cards have no old reference.
    return dict(name=key, kind=stats["kind"], faction=stats["faction"], rarity=stats["rarity"],
                cost=stats["cost"], attack=stats["attack"], defense=stats["defense"],
                select=True, keywords=[])


def run(plans, seed, home):
    if not plans:
        return None
    profiles, payload, scenes, staged = {}, {}, [], {}
    bridge._explicit_names({k: p["program"] for k, (_, p) in plans.items()}, seed)
    for key, (profile, entry) in sorted(plans.items()):
        program = entry["program"]
        require(digest(program) == entry["program_sha256"], "changed_guard_program")
        try:
            steps = queries.shape(program, PLAY)
            checks, pending = [], []
            for variant, scene in queries.generate(face(key, profile, program), PLAY, steps, profiles):
                prediction = queries.predict(scene, profiles, steps)
                checks.append((len(scenes) + len(pending), variant, prediction))
                pending.append(scene)
            require(len(checks) and all(any(e["before"]["active"] == n and e["target"] is None
                                          for _, _, e in checks) for n in (1, 2)), "missing_null_controls")
            staged[key] = steps, checks
            scenes.extend(pending)
            payload[key] = {k: program[k] for k in ("locals", "local_inputs", "local_outputs")}
        except ValueError as exc:
            entry["trial"] = queries._blocked(str(exc)[:120])
    if not scenes:
        return None
    used = {card["name"] for scene in scenes for card in scene["cards"]}
    runs, signature = queries._driver.invoke(bridge._home(home), seed, payload, [profiles[n] for n in sorted(used)], scenes)
    require(len(runs) == 2 and all(len(run) == len(scenes) for run in runs), "incomplete_guard_replay")
    for key, (steps, checks) in staged.items():
        try:
            evidence = queries._evidence(steps, PLAY, checks, runs, seed)
            if evidence["status"] != "blocked":
                missing, table = [], {}
                for i, variant, _ in checks:
                    receipt = runs[0][i]
                    owner, target = receipt["before"]["active"], receipt["target"]
                    accepted = receipt["returns"][0]["outputs"]["canIt"]
                    if target is None:
                        missing.append(dict(side=owner, accepted=accepted))
                    else:
                        view = "enemy" if variant.get("enemy") else "ally"
                        table.setdefault((view, variant["kind"]), {})[owner] = accepted
                require(len(missing) == 2 and {d["side"] for d in missing} == {1, 2}
                        and all(d["accepted"] is False for d in missing), "null_not_denied")
                require(table and all(v.keys() == {1, 2} and v[1] is v[2] for v in table.values()),
                        "inconsistent_target_mirrors")
                evidence.update(missing_target=missing, outcomes=[
                    dict(owner=o, kind=k, accepted=v[1]) for (o, k), v in sorted(table.items())])
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            evidence = queries._blocked(str(exc)[:120])
        evidence.update(scope="synthetic_direct_query", effect_verified=False, live_verified=False,
                        normal_play_verified=False, depends_on_symbols=True)
        plans[key][1]["trial"] = evidence
    return signature
