"""Version-to-version impact accounting. Structural fingerprints are not symbol proof."""
from collections import defaultdict
from . import helper_evidence, relocation
from .bytecode import require
from .storage import digest
from .versions import affected


def mechanism_index(manifest, helpers):
    if helpers.get("status") == "limited":
        # This index only routes retests. Program admission checks each call.
        return helpers["mechanisms"]
    if not helpers.get("source"):
        # The old numeric labels may no longer be valid, even if a replacement
        # body has a similar size. Report structural candidates separately.
        try:
            found = relocation.locate_helper(manifest)
            return dict(status=found["status"], structural_candidates=len(found.get("candidates", [])),
                        inferred=False, graph={}, fingerprints={})
        except (OSError, ValueError, KeyError) as exc:
            return dict(status="unavailable", reason=str(exc), graph={}, fingerprints={})
    body, source = helper_evidence.reviewed_export(manifest)
    if source != helpers["source"]:
        raise ValueError("共享函数在依赖分析期间变化")
    graph = relocation.dependency_graph(body)
    control = helpers["control"]
    spawn = helpers["spawn"]
    labels = {key: decl["routine"] for key, decl in helpers["helpers"].items()}
    labels.update({key: decl["routine"] for key, decl in spawn["wrappers"].items()})
    labels.update(DamageCard=helpers["damage"]["routine"], ApplyDamage=helpers["damage"]["apply_routine"],
                  GetTargetedCard=control["single_target"], GetTargetedCards=control["two_targets"],
                  TakeControlOfEnemyUnit=control["take_routine"], ReleaseControlOfEnemyUnit=control["release_routine"],
                  ChangeUnitOwnership=control["change_routine"], SpawnOnBoard=spawn["board_routine"],
                  SpawnCardInHandBySide=spawn["hand_routine"])
    labels.update((k, v["routine"]) for k, v in helpers.get("result_slots", {}).items())
    dependencies = defaultdict(set)
    for name, index in labels.items():
        dependencies[name].add("routine/" + str(index))
    for fn in graph["routines"]:
        for site in fn["sites"]:
            if (target := site.get("dispatch_routine", site.get("local_routine"))) is not None:
                dependencies[f"routine/{fn['index']}"].add("routine/" + str(target))
    for name in ("TakeControlOfEnemyUnit", "ReleaseControlOfEnemyUnit"):
        dependencies[name].add("ChangeUnitOwnership")
    dependencies["DamageCard"].add("ApplyDamage")
    for name in ("SpawnCardOnBattlefield", "SpawnCardInFrontline", "SpawnNextToCard"):
        dependencies[name].add("SpawnOnBoard")
    signatures = {f"routine/{fn['index']}": digest([fn[k] for k in
                  ("sha256", "signature_sha256", "declaration_sha256", "sites_sha256")])
                  for fn in graph["routines"]}
    for k, value in labels.items():
        binding = (value, helpers.get("helpers", {}).get(k))
        if k in helpers.get("result_slots", {}):
            binding += (helpers["result_slots"][k],)
        signatures[k] = digest(binding)
    return dict(status="relocated_exact" if source.get("rescanned") else "same_build_checked",
                inferred=True, bindings=labels, summary=graph["summary"],
                fingerprints=signatures, graph={k: sorted(v) for k, v in dependencies.items()})


def add_review_routes(index, symbols, *, reference, shared):
    """Index probable dependencies for retests only. Never change runtime bindings."""
    if not symbols or not index.get("fingerprints"):
        return
    source = symbols["source"]
    require(source["reference_sha256"] == reference and source["helper_sha256"] == shared
            and symbols["bindings_reusable"] is False and symbols["execution_verified"] is False,
            "推断的依赖与本次对照来源不符")
    occupied = {v: k for k, v in index["bindings"].items()}
    grouped = defaultdict(list)
    rejected = {}
    errors = {x[k] for x in symbols.get("validation", {}).get("errors", [])
              for k in ("expected", "predicted")}
    for name, record in symbols["shared"].items():
        if name in index["bindings"]:
            if record["routines"] != [index["bindings"][name]]:
                rejected[name] = "direct_binding_differs"
            continue
        if record["status"] != "inferred" or len(record["routines"]) != 1 or not record["support"]:
            rejected[name] = "not_unique"
            continue
        routine = record["routines"][0]
        key = f"routine/{routine}"
        if routine in occupied or key not in index["fingerprints"] or record["execution_verified"] is not False:
            rejected[name] = "unavailable"
            continue
        grouped[key].append(name)
    review = {}
    for routine, names in grouped.items():
        if len(names) > 1:
            rejected.update({name: "collision" for name in names})
        elif names[0] in errors:
            rejected[names[0]] = "heldout_disagreement"
        else:
            review[names[0]] = [routine]
    index["review"] = dict(graph=review, rejected=rejected, reference_sha256=reference, helper_sha256=shared,
                           execution_verified=False, bindings_reusable=False)


def dependency_routes(index):
    return {**index.get("review", {}).get("graph", {}), **index.get("graph", {})}


def changed_functions(previous, current):
    old = previous.get("mechanisms", {}) if previous else {}
    a, b = old.get("fingerprints", {}), current.get("fingerprints", {})
    old_edges, new_edges = old.get("graph", {}), current.get("graph", {})
    nodes = a.keys() | b.keys() | old_edges.keys() | new_edges.keys()
    changes = {k for k in nodes if a.get(k) != b.get(k) or old_edges.get(k) != new_edges.get(k)}
    # An inferred alias is never a source change by itself. Its previous
    # consumers still need retesting if the underlying declaration changes.
    old_routes, new_routes = dependency_routes(old), dependency_routes(current)
    graph = {k: set(old_routes.get(k, ())) | set(new_routes.get(k, ()))
             for k in old_routes.keys() | new_routes.keys()}
    return sorted(affected(changes, graph))


def dependencies(c):
    deps = set(c.get("dependencies", [])) | set(c.get("literal_cards", []))
    deps.update(c.get("declared_cards", []))
    # A changed declaration only schedules a review, it never resolves an alias.
    for site in c.get("external_signatures", {}).get("methods", {}).values():
        if site.get("compiler_candidate"):
            deps.add("routine/" + str(site["declaration"]))
            deps.add(site["name"])
    for site in c.get("native_signatures", {}).get("methods", {}).values():
        if site.get("compiler_candidate"):
            deps.add(site["name"])
    query = c.get("entry_guard", {})
    direct = list(c.get("signature_bodies", {}).get("entries", {}).values())
    if query.get("entry"):
        direct.append(query["entry"])
    for entry in direct:
        deps.add(entry["name"])
        for call in entry["effects"]:
            deps.add(call["name"])
            if call.get("declaration") is not None:
                deps.add("routine/" + str(call["declaration"]))
    if query.get("dual"):
        deps.update(c.get("pair_dependencies", ()))
        for branch in query["dual"].get("dependencies", ()):
            deps.update(call["name"] for call in branch["calls"] if call.get("name"))
    if base := c.get("inherited_actions", {}).get("lookup", {}).get("base"):
        deps.add(base)
    deps.update(c.get("response", {}).get("dependencies", {}))
    deps.update(c.get("child_inputs", []))
    if site := c.get("receiver_scenarios", {}).get("site"):
        deps.update((site["method"], site["consumer"]))
    for reply in c.get("selection_contexts", {}).get("paths", []):
        deps.update(reply.get("dependencies", {}))
        deps.update(t["name"] for t in reply.get("records", []))
    for sample in c.get("choice_sources", {}).get("cases", []):
        deps.update(sample.get("observed", {}).get("names", []))
        deps.update(sample.get("unresolved", []))
    for group in ("hand_replies", "predicate_tests", "conversions"):
        for result in c.get(group, {}).get("samples", []):
            deps.update(result.get("dependencies", []))
            deps.update(result.get("missingDependencies", []))
            deps.update(s["name"] for s in result.get("offers", []) if s.get("name"))
    if c.get("upgrades"):
        from . import upgrade_checks
        deps.update(upgrade_checks.dependencies(c))
    for family in ("damage_contexts", "reveal_contexts", "counter_contexts", "turn_contexts", "draw_contexts", "paid_contexts", "self_draw_contexts", "deck_contexts",
                "hand_target_contexts", "movement_contexts", "hand_catalog_contexts", "combat_contexts", "targeted_contexts", "progress_contexts", "forecast_contexts", "entry_contexts", "conditional_contexts", "weather_contexts", "battlefield_contexts", "catalog_delivery_contexts", "catalog_battle_contexts", "exit_contexts", "summon_contexts", "pool_spawn_contexts"):
        deps.update(c.get(family, {}).get("dependencies", []))
        for trial in c.get(family, {}).get("samples", []):
            scene = trial.get("scene", {})
            deps.update(trial.get("settlement", {}).get("dependencies", []))
            deps.update(trial.get("settlement", {}).get("candidate_dependencies", []))
            if family == "catalog_delivery_contexts":
                for pool in ("official", "client"):
                    for arm in trial.get("settlement", {}).get(pool, {}).values():
                        if not isinstance(arm, dict):
                            continue
                        deps.update(v["name"] for v in arm.get("selected", []) if v.get("name"))
                        for prompt in arm.get("choices", []):
                            deps.update(v["name"] for v in prompt.get("offered", []) if v.get("name"))
            if family == "deck_contexts":
                deps.update(v["name"] for v in scene.get("entities", []) if v["name"].startswith("card_"))
            if family == "self_draw_contexts":
                deps.update(v for v in scene.get("deck", []) if v.startswith("card_"))
            deps.update(scene[k] for k in ("parent", "counter", "witness", "receiving", "dealing")
                        if isinstance(scene.get(k), str) and scene[k].startswith("card_"))
    for test in c.get("conversions", {}).get("samples", []):
        if witness := test.get("scene", {}).get("witness"):
            deps.add(witness)
    for label, entry in c.get("operand_sources", {}).get("entries", {}).items():
        deps.add(label)
        for candidate in entry["variants"]:
            deps.update(candidate["operators"])
            deps.update(candidate["destinations"])
            deps.update(row["name"] for row in candidate["effects"])
    for family in ("entry_extensions", "entry_conditions"):
        for entry in c.get(family, {}).values():
            deps.update(entry.get("destinations", []))
    for test in c.get("veteran_tests", []):
        if test.get("witness"):
            deps.add(test["witness"])
    for group in c.get("catalog_tests", {}).values():
        for path in group["paths"]:
            deps.update(path.get("offered", []))
            deps.update(path.get("missing", {}))
            deps.update(path.get("dependencies", {}))
            deps.update(v["name"] for v in path.get("creations", []))
    for path in c.get("offers", {}).get("paths", []):
        deps.update(path.get("offered", []))
        deps.update(path.get("dependencies", {}))
    for group in c.get("contexts", {}).values():
        for trial in group.get("samples", []):
            deps.update(trial.get("dependencies", []))
            deps.update(trial.get("missingDependencies", []))
    for trial in (c.get("trial", {}), *c.get("triggers", {}).values(), *c.get("scenes", {}).values(),
                  *c.get("histories", {}).values(), *c.get("actions", {}).values(),
                  *c.get("choices", {}).get("paths", []), *c.get("picker", {}).get("paths", []),
                  *c.get("reaction", {}).get("samples", []), *c.get("response", {}).get("samples", [])):
        deps.update(trial.get("dependencies", []))
        deps.update(trial.get("missingDependencies", []))
        deps.update(trial.get("setupDependencies", []))
        deps.update(t for t in (trial.get("fixture"), trial.get("upgrade")) if t)
    return deps


def dependents(cards, functions):
    graph = {c["id"]: dependencies(c) for c in cards}
    return affected(set(functions), graph) & graph.keys()


def official_counts(report):
    """Do not remove missing official IDs from the denominator after a client change."""
    catalog = report["catalog"]
    stats = report["official"]
    if not catalog.get("available"):
        report["catalog_scope"] = "unavailable"
        return
    absent = catalog["total"] - stats["total"]
    missing = [x for x in catalog["issues"] if not any(c.get("official_id") and c["id"] == x["id"]
                                                       for c in report["cards"])]
    if (absent < 0 or absent != len(missing) or stats["matched"] != catalog["matched"] or
            any(row["status"] not in ("missing", "conflict") for row in missing)):
        raise ValueError("官网身份快照计数不闭合")
    for row in missing:
        stats[row["status"]] += 1
        stats["total"] += 1
        stats["red"] += 1
    if any(stats[k] != catalog[k] for k in ("matched", "conflict", "missing", "total")):
        raise ValueError("身份核对与覆盖统计不一致")
    report.update(catalog_scope="snapshot", unlocated_official=missing)
