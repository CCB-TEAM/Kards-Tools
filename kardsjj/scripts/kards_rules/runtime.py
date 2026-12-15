"""Bounded evaluation of offline target checks and ordinary-unit operations.

Only decoded control flow is traversed. Unsupported calls block the current path.
All changes are staged in a private state until the final checks succeed.
"""
from copy import deepcopy
from dataclasses import dataclass

from .bytecode import require
from .linker import TRANSFER


class Blocked(ValueError):
    """A missing dependency, different from an illegal game move."""


def support(side):
    return 4 + side


def position_key(unit):
    return unit["location"], unit["slot"], unit["id"]


def ordinary_board(actor=1, left=1, right=1, front="-", extra=0, kredits=12):
    """Left/right count friendly/enemy support units relative to the actor."""
    units = []
    for key, side, count in (("A", actor, left), ("B", 3 - actor, right)):
        if front == key:
            units.append(dict(id=key, owner=side, location=7, slot=0))
            for i in range(extra):
                units.append(dict(id=f"F{i}", owner=side, location=7, slot=i + 1))
        for slot in range(1, count + 1):
            label = key if slot == 1 and front != key else f"{key}{slot}"
            units.append(dict(id=label, owner=side, location=support(side), slot=slot))
    return dict(actor=actor, kredits=kredits, zone="hand", units=sorted(units, key=position_key))


def validate_board(board):
    require(board["actor"] in (1, 2) and 0 <= board["kredits"] <= 24, "行动方或指挥点无效")
    require(board["zone"] == "hand", "牌不在手牌区")
    units = board["units"]
    ids = {u["id"] for u in units}
    require(len(ids) == len(units) and not ids.intersection({"HQ1", "HQ2"}), "单位编号冲突")
    require(all(u["owner"] in (1, 2) and u["location"] in (support(u["owner"]), 7)
                for u in units), "单位控制权与阵线不一致")
    for line in (5, 6, 7):
        row = [u for u in units if u["location"] == line]
        first = 0 if line == 7 else 1
        require(len(row) + first <= 5 and len({u["owner"] for u in row}) <= 1
                and sorted(u["slot"] for u in row) == list(range(first, first + len(row))),
                "阵线格位无效")


def transfer(board, target):
    """Shared ordinary-unit primitive, also checked with KLink's independent implementation."""
    units = board["units"]
    line = target["location"]
    others = [u for u in units if u["location"] == line and u["id"] != target["id"]]
    new_owner = 3 - target["owner"]
    destination = 7 if line == 7 and not others else support(new_owner)
    residents = [u for u in units if u["location"] == destination and u["id"] != target["id"]]
    require(destination == 7 or len(residents) < 4, "接收方阵线已满，不能部分结算")
    for other in others:
        if other["slot"] > target["slot"]:
            other["slot"] -= 1
    target.update(owner=new_owner, location=destination, slot=0 if destination == 7 else len(residents) + 1)
    units.sort(key=position_key)
    validate_board({**board, "zone": "hand"})


@dataclass
class Interpreter:
    program: object
    board: dict
    selection: tuple
    cost: int

    def __post_init__(self):
        self.frame = {}
        self.trace = []
        self.path = []
        self.calls = []
        self.actor = self.board["actor"]
        self.budget = 4096
        self.depth = 0
        self.symbols = self.program.symbols
        self.helpers = {name: k for k, name in self.symbols.functions.items()}

    def record(self, name, target=None, source=None):
        self.trace.append(dict(fn=name, target=target, site=source, state=deepcopy(self.board)))

    def call(self, number, args):
        self.depth += 1
        require(self.depth <= 32, "超过离线调用深度")
        fn = self.program.code[number]
        require(len(fn.inputs) == len(args), f"段 {number} 入参数量不符")
        local = dict(zip(fn.inputs, args))
        if fn.graph:
            local.update(self.frame)
        stack = []
        steps = fn.steps
        following = dict(zip(steps, list(steps)[1:]))
        pc = 0

        def setvar(ref, value):
            require(ref[0] == "var", "赋值目标不是局部变量")
            local[ref[1]] = value

        def read(node, recv=None):
            op = node[0]
            if op == "var":
                return local[node[1]]
            if op in ("const", "object"):
                return node[1]
            if op == "self":
                return "source_card"
            if op == "member":
                member = self.symbols.members.get(node[1:])
                if member == "side":
                    return self.actor if recv is None else recv["owner"]
                if member == "location":
                    return recv["location"]
                if member in ("cardID", "cardFunction"):
                    return member
                raise Blocked(f"段 {number} 地址 {pc} 未知字段 {node[1:]}")
            if op in ("on", "safe_on"):
                return read(node[2], read(node[1]))
            if op == "switch":
                value = read(node[1])
                for case, _, result in node[2]:
                    if read(case) == value:
                        return read(result)
                return read(node[3])
            if op == "set":
                return setvar(node[1], read(node[2]))
            if op == "save":
                self.frame[node[1]] = read(node[2])
                return
            if op != "call":
                raise Blocked(f"段 {number} 地址 {pc} 不支持表达式 {op}")
            _, kind, anonymous, params = node
            if kind == 0x46 and anonymous == self.program.graph:
                self.call(anonymous, [read(x) for x in params])
                return
            name = self.symbols.name(node)
            if name is None:
                raise Blocked(f"段 {number} 地址 {pc} 未知调用 {kind:#x}/{anonymous}")
            self.calls.append((number, pc, name))
            if name in self.helpers:
                callee = self.helpers[name]
                size = len(self.program.code[callee].inputs)
                res = self.call(callee, [read(x) for x in params[:size]])
                if len(res) == 1 and len(params) == size:
                    return res[0]
                for ref, val in zip(params[size:], res, strict=True):
                    setvar(ref, val)
                return
            if name in ("GetTargetedCards", "GetTargetedCard"):
                require(read(params[0]) == "source_card", "目标请求来源不符")
                values = [True] * len(self.selection) + list(self.selection)
                for ref, val in zip(params[1:], values, strict=True):
                    setvar(ref, val)
                return
            if name == "GetOppositeSide":
                return setvar(params[0], 3 - self.actor)
            if name in ("IsUnit", "IsLocatedOnBoard", "OrdinaryUnitOnBoard"):
                require(isinstance(recv, dict), "单位条件缺少接收对象")
                return setvar(params[0], recv["id"] not in ("HQ1", "HQ2") and recv["location"] in (5, 6, 7))
            if name == "GetSupportLineLocationBySide":
                return setvar(params[1], support(read(params[0])))
            if name == "GetCardsInFrontlineBySide":
                side = read(params[0])
                require(read(params[1]) is True, "未支持的前线筛选")
                return setvar(params[2], [u for u in self.board["units"]
                                          if u["location"] == 7 and u["owner"] == side])
            if name == "IsLocationFull":
                line = read(params[0])
                require(line in (5, 6, 7), "未知阵线")
                count = sum(u["location"] == line for u in self.board["units"])
                return setvar(params[1], count >= (5 if line == 7 else 4))
            if name == TRANSFER:
                target = read(params[0])
                require(recv == "cardFunction" and read(params[1]) == "cardID", "控制权调用的参数来源变化")
                require(self.board["zone"] == "discard" and any(target is u for u in self.selection),
                        "控制权操作没有有效出牌来源")
                transfer(self.board, target)
                self.record(name, target["id"], [number, pc])
                return
            funcs = {"Array_Length": len, "IsValid": lambda a: a is not None,
                     "Not_PreBool": lambda a: not a, "EqualEqual_ByteByte": lambda a, b: a == b,
                     "Greater_IntInt": lambda a, b: a > b, "BooleanAND": lambda a, b: a and b,
                     "BooleanOR": lambda a, b: a or b}
            if name not in funcs:
                raise Blocked(f"段 {number} 地址 {pc} 未实现调用 {name}")
            return funcs[name](*(read(x) for x in params))

        while self.budget:
            self.budget -= 1
            self.path.append((number, pc))
            stmt = steps[pc]
            op = stmt[0]
            if op == "return":
                self.depth -= 1
                return tuple(local[key] for key in fn.outputs)
            if op == "dispatch":
                pc = read(stmt[1])
            elif op == "jump" or (op == "unless" and not read(stmt[2])):
                pc = stmt[1]
            elif op == "pop" or (op == "pop_unless" and not read(stmt[1])):
                require(stack, "执行流栈为空")
                pc = stack.pop()
            else:
                if op == "push":
                    stack.append(stmt[1])
                elif op not in ("unless", "pop_unless"):
                    read(stmt)
                pc = following[pc]
        raise Blocked(f"段 {number} 执行超出步数上限")


def play(program, cost, initial, targets):
    """Return a trace on success, or leave both state and committed trace untouched."""
    vm = None
    def outcome(status, reason="", after=None):
        return dict(status=status, reason=reason, before=initial, after=after or initial,
                    trace=vm.trace if after is not None else [],
                    path=vm.path if vm else [], calls=vm.calls if vm else [])

    try:
        require(type(cost) is int and 0 <= cost <= 99, "费用不可核实")
        validate_board(initial)
        if initial["kredits"] < cost:
            return outcome("illegal", "insufficient_kredits")
        if len(targets) != len(program.targets):
            return outcome("illegal", "target_count")
        board = deepcopy(initial)
        by_id = {u["id"]: u for u in board["units"]}
        by_id.update({f"HQ{s}": dict(id=f"HQ{s}", owner=s, location=support(s), slot=0) for s in (1, 2)})
        if any(key not in by_id for key in targets):
            return outcome("illegal", "missing_target")
        selected = tuple(by_id[key] for key in targets)
        vm = Interpreter(program, board, selected, cost)
        ok, reason, _, _, chosen = vm.call(program.guard, ())
        if program.check_pair:
            pair_ok, _ = vm.call(program.check_pair, selected)
            require(ok == pair_ok, "两处合法性检查结论不一致")
        if not ok:
            return outcome("illegal", reason)
        require(chosen is selected[-1] and len(set(targets)) == len(targets), "目标选择返回值异常")
        board.update(kredits=board["kredits"] - cost, zone="discard")
        vm.record("PlayCard")
        slots = len(program.code[program.wrapper].inputs)
        vm.call(program.wrapper, (*selected, *([None] * (slots - len(selected)))))
        affected = [step["target"] for step in vm.trace if step["fn"] == TRANSFER]
        require(sorted(affected) == sorted(targets), "控制权转移没有逐一覆盖目标")
        return outcome("ok", after=board)
    except (ValueError, KeyError, IndexError, TypeError, RecursionError) as exc:
        return outcome("blocked", str(exc))
