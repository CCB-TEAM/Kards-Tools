"""Small independent interpreter for test assertions. Unknown operations abort a case."""
from collections import Counter
from copy import deepcopy

from ..bytecode import require
from ..novel_candidates import _digest
from . import evidence, project


def _card(value):
    return dict(card=value)


def _equal(left, right, reason):
    require(_digest(left) == _digest(right), reason)


def _inputs(case):
    values = {name: {"bool": False, "num": 0, "byte": 0, "object": None}[typ]
              for name, typ in zip(case["inputs"], case["types"], strict=True)}
    if case["family"] in ("identity", "discard"):
        values[case["inputs"][0]] = _card(43)
    if case["subject_index"] is not None:
        n = 31 if case["layout"] == "same" else 42
        values[case["inputs"][case["subject_index"]]] = None if case["layout"] == "null" else _card(n)
    return values


class Oracle:
    """Predict a deliberately small set of operations from the projected program and fixture."""
    def __init__(self, case, before, program):
        self.case, self.program = case, program
        self.state = deepcopy(before)
        self.cards = {v["id"]: v for v in self.state["cards"]}
        self.own, self.other = (2, 1) if case["mirror"] else (1, 2)
        self.values, self.calls, self.conditions = _inputs(case), [], []
        self.missing = []
        self._check_start()

    def _check_start(self):
        c, cards, s = self.case, self.cards, self.state
        kind, layout = c["family"], c["layout"]
        require(len(cards) == len(s["cards"]) and cards[31]["owner"] == self.own
                and s["entered"] == c["entered"] and s["turn"] == 5, "initial_source")
        for n, side in ((1, self.own), (41, self.other)):
            v = cards[n]
            require(v["owner"] == side and v["slot"] == 0 and v["zone"] == side+4 and v["hp"] == 20,
                    "initial_hq")
        require(s["own"] == s["other"] == 20, "initial_hp")
        if kind == "cost":
            require(cards[31]["zone"] == 7 and s["operation_cost"] == self.program["definition"]["operationcost"],
                    "initial_operation_cost")
            giver = {"same": 31, "foreign": 41}.get(layout)
            _equal(s["buffs"], [dict(id=giver, temp=False, delta=0)] if giver else [], "initial_buff")
        if kind == "discard":
            require(s["flag"] is (layout != "cleared"), "initial_flag")
            for n, side in ((71, self.own), (81, self.other)):
                require(cards[n]["zone"] == side+2 and cards[n]["owner"] == side, "initial_hand")
        if kind == "draw":
            for start, side in ((71, self.own), (81, self.other)):
                for j in range(3):
                    v = cards[start+j]
                    require(v["zone"] == side == v["owner"] and v["slot"] == j, "initial_deck")
        if c["ability"] and layout != "null":
            actor = self.other if c["other"] else self.own
            v = cards[42]
            require(v["owner"] == actor and v["zone"] == {"turn": 7, "draw": 8, "discard": actor+4}[kind],
                    "initial_subject")
            expected = [] if layout in ("absent", "cleared") else [41 if layout == "foreign" else 31]
            _equal(v["ability"], expected, "initial_giver")
        if kind in ("identity", "discard"):
            require(cards[43]["owner"] == self.other and cards[43]["zone"] == self.other+4, "initial_attacker")

    def read(self, arg):
        if "var" in arg:
            name = arg["var"]
            if arg["scope"] == "local":
                return self.values[name]
            require(arg["scope"] == "instance", "unsupported_scope")
            obj = self.read(arg["ctx"])["card"] if "ctx" in arg else 31
            require(obj in self.cards, "missing_object")
            if name == self.case["flag"]:
                return self.state["flag"]
            return {"cardID": obj, "cardFunction": _card(31), evidence.ENTERED: self.state["entered"]}[name]
        if "math" in arg:
            args = [self.read(x) for x in arg["args"]]
            if arg["math"] == "IsValid":
                require(len(args) == 1 and (args[0] is None or args[0]["card"] in self.cards), "unknown_object")
                return args[0] is not None
            require(len(args) == 2 and all(type(n) is int for n in args), "non_integer_comparison")
            x, y = args
            return {project.GREATER: x > y, project.AT_LEAST: x >= y, project.EQUAL: x == y}[arg["math"]]
        if arg == {"self": True}:
            return _card(31)
        require(len(arg) == 1 and set(arg) <= {"bool", "int", "str", "float"}, "unsupported_operand")
        return next(iter(arg.values()))

    def _effect(self, fn, recv, args):
        """KLink-only expectations. Both caller-side and receiver-side hypotheses stay visible."""
        if fn == evidence.TURN:
            return self.state["turn"]
        if fn == evidence.OPPOSITE:
            return self.other
        if fn == project.BUFF:
            require(recv is None and args[0] == 31, "unconfirmed_buff_query")
            return any(buff["id"] == args[0] for buff in self.state["buffs"])
        if fn == project.ABILITY:
            require(recv == _card(42) and args[:2] == [self.case["ability"], 31], "wrong_ability_receiver")
            return args[1] in self.cards[recv["card"]]["ability"]
        require(recv == _card(31), "shared_receiver")
        if fn == "GetLocationCardBySide":
            n = {self.own: 1, self.other: 41}[args[2]]
            return [_card(n), n]
        if fn == "DamageCard":
            n, amount = args[0]["card"], args[1]
            require(n in (1, 41) and type(amount) is int and 0 < amount < 20
                    and args[2] in (31, 42) and all(x is False for x in args[3:6]), "unexpected_damage")
            self.cards[n]["hp"] -= amount
            self.state["own" if n == 1 else "other"] -= amount
            return None
        if fn == "ChangeOperationCost":
            require(args[:2] == [_card(31), 31] and type(args[2]) is int and args[2] < 0
                    and args[3:] == [0, True, False, False], "unexpected_cost")
            self.state["buffs"].append(dict(id=31, temp=True, delta=args[2]))
            self.state["buffs"].sort(key=lambda r: (r["id"], r["temp"]))
            self.state["operation_cost"] = max(0, self.state["operation_cost"] + args[2])
            self.state["total_operation_cost"] = self.state["operation_cost"]
            return None
        if fn == "DiscardRandomCardFromHand":
            hand = [c for c in self.cards.values() if c["owner"] == args[0] and c["zone"] == args[0]+2]
            require(len(hand) == 1 and args[1] == 31, "uncontrolled_discard")
            hand[0]["zone"] = 8
            return hand[0]["id"]
        if fn == "DrawCardsFromDeckBySide":
            owner = args[1]
            deck = sorted((c for c in self.cards.values() if c["owner"] == owner and c["zone"] == owner),
                          key=lambda c: c["slot"])
            require(args[0] == 31 and type(args[2]) is int and 0 < args[2] <= len(deck)
                    and args[3] is False and args[4] is False, "uncontrolled_draw")
            for c in deck[:args[2]]:
                c["zone"] = owner+2
            return [c["id"] for c in deck[:args[2]]]
        raise ValueError("unknown_effect")

    def _unread(self, slot):
        def refs(value):
            if isinstance(value, list):
                return sum(refs(x) for x in value)
            if isinstance(value, dict):
                return int(value.get("var") == slot) + sum(refs(x) for x in value.values())
            return 0
        return refs(self.program["steps"]) == 1

    def _call(self, row):
        fn, outs = row["fn"], row["outs"]
        written = {o["param"] for o in outs}
        args = [None if i in written else self.read(a) for i, a in enumerate(row["args"])]
        receiver = self.read(row["recv"]) if "recv" in row else None
        raw = result = self._effect(fn, receiver, args)
        if fn == evidence.OPPOSITE and receiver:
            require(receiver == _card(42), "unknown_side_receiver")
            if self.case["alternate"]:
                result = 3 - self.cards[receiver["card"]]["owner"]
        self.calls.append(dict(pc=row["bo"], fn=fn, args=args, recv=receiver, raw=raw, result=result, handled=True))
        for j, out in enumerate(outs):
            slot = out["slot"]
            require(row["args"][out["param"]]["var"] == slot, "wrong_return_slot")
            if result is None:
                require(fn == "DamageCard" and self._unread(slot), "missing_consumed_return")
                self.missing.append(row["bo"])
            self.values[slot] = result[j] if len(outs) > 1 else result

    def evaluate(self, graph):
        steps = {r["bo"]: r for r in self.program["steps"]}
        point, pcs = graph.entry, []
        while len(pcs) <= len(steps):
            pc = point[0]
            pcs.append(pc)
            row = steps[pc]
            edges, branch = graph.edges[point], 0
            if row["op"] == "call":
                self._call(row)
            elif row["op"] == "set":
                value = self.read(row["src"])
                if row["dst_scope"] == "local":
                    self.values[row["dst"]] = value
                else:
                    require(row["dst"] == self.case["flag"] and value is False, "unexpected_flag_change")
                    self.state["flag"] = value
            elif row["op"] in ("jumpIfNot", "popFlowIfNot"):
                flag = self.read(row["cond"])
                require(type(flag) is bool and len(edges) == 2, "not_a_boolean_decision")
                self.conditions.append(dict(pc=pc, value=flag))
                branch = 0 if flag else 1
            elif row["op"] == "return":
                require(not edges, "unexpected_return")
                return ([graph.prefix[0]["bo"], -1] if graph.prefix else []) + pcs
            else:
                require(row["op"] in ("pushFlow", "popFlow", "jump"), "unsupported_flow")
            point = edges[branch]
        raise ValueError("nonterminating_trace")


def assess(program, graph, case, row, repeat):
    require("error" not in row, row.get("error", "missing_result"))
    _equal(row, repeat, "different_repeat")
    require(row["programs_executed"] == 1 and not any(row[k] for k in (
        "unresolved_jumps", "step_limit_hits", "faulted_programs", "unsupported_instructions",
        "unsupported_ops", "unimplemented_calls", "engine_gaps")), "engine_gap")
    expected = Oracle(case, row["before"], program)
    pcs = expected.evaluate(graph)
    require(pcs == row["pcs"] and row["steps_executed"] == len(pcs), "unexpected_path")
    require(row["warnings"] == row["damage_warnings"] == len(expected.missing), "unexpected_warning")
    _equal(expected.conditions, row["conditions"], "wrong_branch")
    _equal(expected.calls, row["calls"], "call_mismatch")
    _equal({name: row["values"][name] for name in expected.values}, expected.values, "wrong_output")
    require(not any(value is not None and name not in expected.values for name, value in row["values"].items()),
            "unexplained_output")
    _equal(row["after"], expected.state, "state_mismatch")
    return dict(layout=case["layout"], mirror=case["mirror"], other=case["other"], entered=case["entered"],
                alternate=case["alternate"], conditions=expected.conditions, steps=len(pcs),
                calls=[v["fn"] for v in expected.calls], unfilled_damage_outputs=expected.missing,
                receiver_side=[v["result"] for v in expected.calls if v["fn"] == evidence.OPPOSITE],
                hq=[expected.state["own"], expected.state["other"]], cost=expected.state["operation_cost"],
                flag=expected.state["flag"], zones={str(n): c["zone"] for n, c in expected.cards.items() if n >= 70},
                before_sha256=_digest(row["before"]), after_sha256=_digest(expected.state), trace_sha256=_digest(row))


def compare_receiver(cases):
    totals = Counter()
    if not any(v["alternate"] for v in cases):
        return {}
    require(len(cases) % 2 == 0, "missing_receiver_pair")
    for a, b in zip(cases[::2], cases[1::2], strict=True):
        require(not a["alternate"] and b["alternate"] and all(a[k] == b[k] for k in (
            "layout", "mirror", "other", "entered", "before_sha256", "calls", "conditions", "steps")),
            "different_receiver_control")
        query = bool(a["receiver_side"])
        changed = a["receiver_side"] != b["receiver_side"]
        require(changed == (query and a["other"]), "inconsistent_receiver")
        require(changed == (a["after_sha256"] != b["after_sha256"]), "uncontrolled_effect")
        totals["changed_effect" if changed else "same_side" if query else "skipped"] += 1
    return dict(totals)


def trial(entry, program, graph, observations):
    try:
        cases = [assess(program, graph, scene, raw, repeated) for scene, raw, repeated in observations]
        receivers = compare_receiver(cases)
        edges = {(c["pc"], c["value"]) for result in cases for c in result["conditions"]}
        missing = [(pc, branch) for pc in entry["branches"] for branch in (False, True) if (pc, branch) not in edges]
        require(cases and all(v["mirror"] in (True, False) for v in cases)
                and {v["mirror"] for v in cases} == {True, False}, "missing_mirror")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        return dict(status="unconfirmed", issue=str(exc)[:120])
    return dict(status="observed", repeatable=True, direct_event_only=True, cases=cases,
                original_cases=sum(not v["alternate"] for v in cases),
                alternate_cases=sum(v["alternate"] for v in cases),
                tested_edges=len(edges), missing_edges=missing, receiver_pairs=receivers,
                unfilled_damage_outputs=sum(len(v["unfilled_damage_outputs"]) for v in cases),
                receiver_semantics_verified=False, complete=False)


def compare_operators(variants):
    require(tuple(v["alternative"] for v in variants) == project.PAIR, "unexpected_variants")
    if any(v["trial"]["status"] != "observed" for v in variants):
        return dict(status="unconfirmed", winner=None)
    totals = Counter()
    for a, b in zip(*(v["trial"]["cases"] for v in variants), strict=True):
        require(all(a[k] == b[k] for k in ("layout", "mirror", "other", "entered", "before_sha256", "alternate")),
                "different_operator_control")
        changed = a["after_sha256"] != b["after_sha256"]
        branch = a["conditions"][0]["value"] != b["conditions"][0]["value"]
        require(branch == (a["entered"] == 5) and changed == (branch and a["layout"] == "grant"),
                "unexplained_boundary")
        totals["changed_effect" if changed else "branch_only" if branch else "same"] += 1
    return dict(status="compared", winner=None, totals=dict(totals), execution_verified=False)
