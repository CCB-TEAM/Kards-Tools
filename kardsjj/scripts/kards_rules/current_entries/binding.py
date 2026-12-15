"""Join independently recovered current-client entries by source byte offsets.

Only accepts complete sets of wrappers, local bodies and graph instructions.
A complete graph is a candidate. It does not prove the names or any effect.
"""
from collections import Counter
from copy import deepcopy

from .. import analysis, compiler
from ..bytecode import require
from ..storage import digest


def _covered(routine, steps):
    real = {pc for pc, node in routine.steps.items() if node[0] not in ("dispatch", "end")}
    require([x["i"] for x in steps] == sorted(real) == [x["bo"] for x in steps],
            "uncovered_instructions")
    require(all(s["to"] in real for s in steps if "to" in s), "unknown_destination")
    for s in steps:
        node = routine.steps[s["i"]]
        while node[0] in ("on", "safe_on", "class_on"):
            node = node[2]
        op = {"push": "pushFlow", "pop": "popFlow", "unless": "jumpIfNot", "pop_unless": "popFlowIfNot",
              "set_array": "setArray"}.get(node[0], node[0])
        require(op == s["op"], "instruction_changed")
        if op in ("pushFlow", "jump", "jumpIfNot"):
            require(node[1] == s["to"], "jump_changed")


def _verified(row, name, entry):
    records = [row.get(k, {}).get(name) for k in ("entry_extensions", "entry_conditions")]
    proofs = [p for p in records if p is not None]
    require(len(proofs) == 1, "unconfirmed_or_ambiguous_entry")
    proof, program = proofs[0], entry["program"]
    require(digest({k: v for k, v in entry.items() if k not in ("program", "trial")})
            == digest({k: v for k, v in proof.items() if k != "trial"}), "changed_entry_evidence")
    require(proof["trial"]["status"] == "observed" and proof["trial"]["repeatable"]
            and not entry["external_inputs"] and not entry.get("used_inputs"), "untested_entry_or_input")
    require(program["asset"] == row["asset"] and program["definition"] == compiler.definition(row)
            and digest(program) == entry.get("program_sha256", entry["projected_sha256"]),
            "changed_entry_program")
    return program


def compose(row, routines, entries):
    """Use the identity, offsets, operands and dependencies of this one export only."""
    require(row.get("official_id") and row.get("parsed") and not row.get("generated")
            and row["novel_entries"]["source"] == "new" and row["novel_entries"]["sha256"] == row["sha256"],
            "not_new_client_export")
    graphs = [r for r in routines.values() if r.graph]
    require(len(graphs) == 1, "event_graph_count")
    graph = graphs[0]
    wrappers = [r for r in routines.values() if r.wrapper]
    local_ids = {r.index for r in routines.values() if not r.graph and not r.wrapper}
    combined = dict(asset=row["asset"], definition=compiler.definition(row), entrypoints={},
                    local_inputs={}, local_outputs={}, locals={}, steps=[])
    steps, local_owners = {}, set()
    for name, entry in sorted(entries.items()):
        require(name == entry["name"], "entry_label")
        pg = _verified(row, name, entry)
        if entry["kind"] == "event":
            require(entry["owner"] == graph.index and pg["entrypoints"] == {name: entry["entry"]}
                    and not any(pg[k] for k in ("locals", "local_inputs", "local_outputs")), "event_shape")
        else:
            owner = entry["owner"]
            require(entry["kind"] == "override" and owner in local_ids - local_owners
                    and entry["entry"] == 0 and len(pg["entrypoints"]) == 1, "override_shape")
            for k in ("locals", "local_inputs", "local_outputs"):
                require(set(pg[k]) == {name}, "unowned_local")
                combined[k][name] = pg[k][name]
            _covered(routines[owner], pg["locals"][name])
            local_owners.add(owner)
            caller = digest(dict(pg, locals={}, local_inputs={}, local_outputs={}))
            require(caller == entry["caller_sha256"] and sum(
                p["projected_sha256"] == caller and p["owner"] == graph.index and
                pg["entrypoints"].get(p["name"]) == p["entry"] and not p.get("external_inputs")
                for p in row["novel_entries"]["entries"]) == 1, "missing_caller")
        for label, address in pg["entrypoints"].items():
            require(label not in combined["entrypoints"], "duplicate_event")
            combined["entrypoints"][label] = address
        for step in pg["steps"]:
            prior = steps.setdefault(step["i"], step)
            require(prior == step and (prior is step or step["op"] == "return"), "overlapping_events")
    events = combined["entrypoints"]
    require(events and len(set(events.values())) == len(events) and
            Counter(r.wrapper for r in wrappers) == Counter((graph.index, pc) for pc in events.values()),
            "uncovered_wrappers")
    require(local_ids == local_owners, "uncovered_locals")
    combined["steps"] = [steps[pc] for pc in sorted(steps)]
    _covered(graph, combined["steps"])
    require(compiler.literal_cards(combined) == sorted(row["declared_cards"]), "related_objects")
    require(row["static"].get("stats") and not row["static"]["select_target"]
            and not row["static"]["wait_for_hand_target"], "missing_target_rules")
    analysis._apply_profile(combined, row["static"])
    return deepcopy(combined)
