"""Pick general game actions from current entry names and literal tag predicates."""
from copy import deepcopy

from .. import analysis, alignment, static_evidence, veteran_trials as vt
from ..bytecode import require
from ..event_contexts.probe import _conditions
from ..experimental import events, probe
from ..storage import digest


TRIGGER = "OnOtherCardPlayedFromHand"
SPAWN = "SpawnCardOnBattlefield"
HAND = "SpawnCardInHandBySide"


def scenes(keys, audit, profiles, programs):
    """Arms differ only by the presence of the explicitly named upgrade definition."""
    cases = []
    for key in keys:
        if key not in programs:
            continue
        pg = programs[key]
        entries = pg["entrypoints"].keys()
        scenarios = []
        if profiles[key]["stats"]["kind"] == "order":
            if "OnPlayedFromHand" in entries:
                for target in sorted(audit["results"]):
                    if target in programs and audit["results"][target]["identity"]:
                        scenarios.append(("order", "hand", target))
                scenarios.append(("order", "hand", audit["control"]))
        else:
            if "OnPlayedFromHand" in entries:
                scenarios.append(("play", "target" if profiles[key]["select_target"] else "hand", None))
            if "OnMoveToFrontline" in entries:
                scenarios.append(("move", "hq", None))
            if entries & {"OnAfterAttack", "OnSurvivedCombat"}:
                scenarios.extend((op, zone, None) for op, zone in (
                    ("attack", "normal"), ("attack", "air"), ("attack_hq", "front")))
            if "OnFullyRepaired" in entries:
                scenarios.append(("heal", "wounded", None))
            if "OnDestroyed" in entries:
                scenarios.append(("destroy", "hq", None))
            if "OnOtherCardDestroyed" in entries:
                scenarios.append(("destroy_enemy", "enemy_front", None))
            if "OnStartOfTurn" in entries:
                scenarios.extend(("start", zone, None) for zone in ("hq", "front", "wounded"))
            if TRIGGER in entries:
                _, tags, _ = _conditions(pg, TRIGGER)
                scenarios.extend(("observe", tag, None) for tag in
                                 ["tank", "infantry", *(x for x in tags if x.startswith("subtype."))])
        for action, zone, witness in scenarios:
            for side in (1, 2):
                for enabled in (True, False):
                    cases.append(vt._scene(key, action, side, zone, witness, enabled))
    return cases


def _extra_dependencies(keys, profiles, programs, rows, manifest, home, helpers, build):
    """Bind all literal direct spawn requests. Never silently load an old card program."""
    index, _ = alignment.load_index(home)
    reference = static_evidence.load_reference(home)
    for key in keys:
        if key not in programs:
            continue
        pg = programs[key]
        for sequence in (pg["steps"], *pg.get("locals", {}).values()):
            for call in sequence:
                fn = call.get("fn")
                if fn not in (SPAWN, HAND):
                    continue
                name = call["args"][2 if fn == SPAWN else 1].get("name")
                if not name or name in profiles or name not in rows:
                    continue
                record = dict(rows[name], steam_build=build)
                try:
                    body = analysis.read_record(record, manifest)
                    static = static_evidence.compare_record(record, body, reference)
                    if (not static["reference_match"] or not static["reference_pinned"] or static["differing_fields"]
                            or static["trigger_count"] or static["suppression_trigger_count"]
                            or static["custom_name_indices"] or static["sha256"] != record["sha256"]
                            or any(digest(static[k]) != digest(v) for k, v in record["static"].items())):
                        continue
                    if record.get("compiled"):
                        programs[name] = analysis.recompile(record, manifest, index, record["program_sha256"],
                                                            helpers=helpers)
                    elif not record.get("is_data_only") or static["has_local_functions"]:
                        continue
                except (KeyError, ValueError, TypeError, IndexError):
                    continue
                profiles[name] = static


def _bind(programs):
    result = deepcopy(programs)
    for pg in result.values():
        probe._bind_outputs(pg, "spawn")
        for sequence in (pg.get("steps", []), *pg.get("locals", {}).values()):
            for call in sequence:
                if call.get("fn") == HAND and not call.get("outs") and len(call["args"]) == 10:
                    out = call["args"][9]
                    if out.get("var") and out.get("scope") == "local":
                        call["outs"] = [dict(param=9, slot=out["var"])]
    return result


def prepare(keys, audit, profiles, programs, rows, helpers, manifest, home):
    names = set(keys) | {case["witness"] for case in scenes(keys, audit, profiles, programs) if case["witness"]}
    # A target can create a child during its own becoming-veteran callback.
    # Include its literal dependencies even when it is not another batch's caller.
    _extra_dependencies(sorted(names), profiles, programs, rows, manifest, home, helpers, audit["build"])
    metadata = static_evidence.load_reference(home)
    definitions = vt._definitions(profiles, programs, home)
    for item in definitions:
        name = item["id"]
        tags = metadata["live"].get(name, {}).get("usedTriggers", [])
        profile = profiles[name]
        pg = programs.get(name, {})
        # Only inferred registrations also present as actual current entrypoints.
        item["observers"] = []
        if name in names and profile.get("reference_match") and len(tags) == profile["trigger_count"]:
            current = set(pg.get("entrypoints", {})) | set(pg.get("locals", {}))
            item["observers"] = sorted(t for t in tags if t in current and tags.count(t) == 1)
    staged = _bind(programs)
    # Explicit anonymous legal actions with a read-only program.
    for kind in ("order", "infantry", "tank", "fighter"):
        key = "fixture_" + kind
        require(key not in profiles and key not in staged, "fixture_collision")
        attack, defense = {"order": (0, 0), "tank": (5, 6)}.get(kind, (1, 2))
        item = dict(id=key, stats=dict(kind=kind, faction="USA", card_set="Basic", rarity="Common",
                                       cost=6 if kind == "tank" else 2, attack=attack, defense=defense, operation_cost=1,
                                       range=0 if kind == "order" else 1),
                    heavy_armor=0, effect_type=0, cipher=0, target_tax=0, keywords=[],
                    innate_abilities={}, select_target=False, wait_for_hand_target=False,
                    choice_targets=[], observers=[])
        definitions.append(item)
        if kind in ("order", "tank", "infantry"):
            pg = events._stimulus()
            pg.pop("definition")
            staged[key] = pg
    for key in programs:
        require(digest(programs[key]) == rows[key]["program_sha256"], "program_changed")
    return definitions, staged
