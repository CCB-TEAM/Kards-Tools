"""Join a verified list-producing draw call to a typed append fragment."""
from dataclasses import dataclass

from .. import class_fields, compiler, flow, novel_candidates as novel, result_slots
from ..bytecode import require
from ..entry_extensions import recovery
from . import project


def _skeleton(fn):
    names = {"push": "pushFlow", "pop": "popFlow", "pop_unless": "popFlowIfNot",
             "unless": "jumpIfNot", "jump": "jump", "return": "return"}
    rows = []
    for pc, node in fn.steps.items():
        row = dict(bo=pc, i=pc, op=names.get(node[0], "unbound"))
        if node[0] in ("push", "jump", "unless"):
            row["to"] = node[1]
        rows.append(row)
    return rows


def _entry(fn, method, name, path, instructions):
    require(instructions.keys() <= {r["bo"] for r in path}, "incomplete_draw_path")
    first = next(iter(fn.steps))
    require(fn.steps[first][0] == "push" and method["entry"] != first, "no_event_return")
    rows = [dict(bo=first, i=first, op="pushFlow", to=fn.steps[first][1])]
    for row in path:
        pc = row["bo"]
        if pc in instructions:
            rows.append(instructions[pc])
            continue
        node = fn.steps[pc]
        require(node[0] in ("pop", "jump") or node == ("return", ("const", None)), "unresolved_event")
        rows.append(row)
    require(sum(r["op"] == "return" for r in rows) == 1, "missing_event_exit")
    program = dict(steps=rows, entrypoints={name: method["entry"]}, locals={}, local_inputs={}, local_outputs={})
    actual = flow.scope(program, name)
    require(actual["included"] == [name] and actual["statements"] == len(path), "unexpected_draw_scope")
    return program


@dataclass
class Draw:
    key: str
    site: int
    count: int
    support: int
    producer: dict
    candidates: list
    entry: dict | None
    definition: dict

    def report(self):
        return dict(producer=self.producer["fn"], producer_pc=self.site, output_index=5, count=self.count,
                    exact_call_support=self.support, callers=self.candidates,
                    closed_event=next(iter(self.entry["entrypoints"])) if self.entry else None,
                    entry_sha256=novel._digest(self.entry) if self.entry else None,
                    full_combination_holdout=False, whole_card=False, execution_verified=False,
                    caller_trigger_verified=False, member_default_verified=False, trial=dict(status="not_run"))

    def stage(self, projection):
        staged, pins = projection.trial_program()
        c = projection.cursor
        if self.entry:
            # Retain every addressed instruction. One adapter jump runs the
            # event at its real PC after the shared graph's return prologue.
            rows = list(self.entry["steps"])
            entry = next(iter(self.entry["entrypoints"].values()))
            rows.insert(1, dict(i=-1, bo=-1, op="jump", to=entry))
            order = {v["bo"]: i for i, v in enumerate(rows)}
            require(len(rows) == len(order) and order[c.append] == order[c.read] + 1, "cursor_reordered")
            pins.update(item_pc=order[c.append], condition_pc=order[c.branch])
        else:
            # No unknown caller branches or downstream map operations are
            # run. Only the producer and cursor have a known connection.
            rows = [dict(self.producer, bo=-1, i=-1), *staged["steps"]]
            order = {v["bo"]: i for i, v in enumerate(rows)}
            pins.update(item_pc=pins["item_pc"] + 1, condition_pc=pins["condition_pc"] + 1)
        steps = [dict(row, i=i, bo=i, **({"to": order[row["to"]]} if "to" in row else {}))
                 for i, row in enumerate(rows)]
        return dict(steps=steps, entrypoints={"CursorProbe": 0}), pins


def connect(export, projection, rules, options):
    """No test-card aliases or old card program participate in this join."""
    c = projection.cursor
    require(projection.body == "append_item" and projection.kind == "Int"
            and not c.break_pin and c.array[0] == "var", "not_integer_append")
    fn = export.routines[c.owner]
    pcs = list(fn.steps)
    require(fn.graph and pcs.index(c.start) > 0, "no_immediate_producer")
    pc = pcs[pcs.index(c.start) - 1]
    node = fn.steps[pc]
    require(node[0] == "on" and node[2][0] == "call", "unknown_producer")
    call = node[2]
    match = options.get(call[1:3])
    proof = rules.verified.get(result_slots.DRAW)
    require(proof and match and match["name"] == result_slots.DRAW and match["exclusive"]
            and match["shared_slots"] == [proof["routine"]] and proof["slots"] == [5]
            and not any(proof["may_skip"]) and call[3][5] == c.array, "unknown_draw_output")
    skeleton = _skeleton(fn)
    producers, candidates, closed = [], [], []
    for method in export.fields["methods"]:
        if method.get("graph") != c.owner:
            continue
        path = flow.reachable(skeleton, method["entry"])
        if pc not in {row["bo"] for row in path}:
            continue
        name = class_fields._suggest(method, export.fields, rules.schema.methods)["name"]
        if not name:
            continue
        builder = recovery.Extended(rules, export, method, name, options, None)
        draw = builder._effect(pc, node)
        args = draw["args"]
        require(args[:2] == [dict(var=k, scope="instance") for k in ("cardID", "side")]
                and args[3:5] == [{"bool": False}] * 2 and args[5]["element_type"] == "Int"
                and [v["param"] for v in draw["outs"]] == [5] and 1 <= args[2]["int"] <= 3,
                "unsupported_draw")
        args[5]["var"] = draw["outs"][0]["slot"] = project._alias(c.array)
        producers.append(dict(draw, bo=pc, i=pc))
        candidates.append(name)
        try:
            entry = _entry(fn, method, name, path, {pc: producers[-1], **projection.rows})
        except ValueError:
            continue
        closed.append(entry)
    require(producers and len({novel._digest(v) for v in producers}) == 1, "inconsistent_draw")
    require(len(closed) <= 1, "ambiguous_closed_event")
    key = export.item["id"]
    return Draw(key, pc, producers[0]["args"][2]["int"], match["exact_support"], producers[0],
                sorted(candidates), closed[0] if closed else None, dict(compiler.definition(export.item), name=key))
