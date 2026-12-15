"""One-shot, two-card proof. All card-specific names here select test inputs only."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from itertools import permutations

from . import inventory
from .alignment import HOME, load_index
from .bytecode import decode, calls, require, strings
from .kernel_bridge import run_kernel, kernel_info
from .linker import TRANSFER, FRIEND, ENEMY, link_transfer
from .runtime import play, ordinary_board
from .storage import digest


SELECTION = ("card_event_code_talkers", "card_event_minority_recruits")
SEED = 27198077


def _view(s):
    return dict(kredits=s["kredits"], zone=s["zone"], units=sorted(s["units"], key=lambda u: u["id"]))


def first_difference(actual, independent):
    """Index is 1-based, with 0 reserved for the legality gate."""
    if (actual["status"] == "ok") != independent["ok"]:
        return dict(step=0, field="allowed")
    for index, (a, b) in enumerate(zip(actual["trace"], independent["trace"]), 1):
        for field in ("fn", "target"):
            if a[field] != b[field]:
                return dict(step=index, field=field)
        for key, value in _view(a["state"]).items():
            if value != _view(b)[key]:
                return dict(step=index, field=key)
    if len(actual["trace"]) != len(independent["trace"]):
        return dict(step=min(len(actual["trace"]), len(independent["trace"])) + 1, field="length")
    if _view(actual["after"]) != _view(independent):
        return dict(step=len(actual["trace"]), field="after")
    return None


def _summary(program, item, result):
    from .bytecode import class_names
    from .field_evidence import call_sites
    methods = program.symbols
    unresolved = [{"function": f.index, "pc": pc, "reference": list(node[1:3])}
                  for f in program.code.values() for pc, node in calls(f)
                  if node[1] != 0x46 and not methods.name(node)]
    return dict(id=item["id"], name=item.get("title_zh", item["title"]), cost=item["cost"],
                sha256=item["sha256"], grade="yellow", targets=program.targets,
                guard=program.guard, wrapper=program.wrapper, graph=program.graph, entry=program.entry,
                  function_count=len(program.code), dependencies=methods.dependency_list(),
                  local_calls=[dict(caller=f, pc=pc, ref=call[2], callee=to, name=methods.functions.get(to))
                               for f, pc, call, _, to in call_sites(program.code, class_names(program.code))
                               if to is not None],
                transfer_sites=[{"pc": pc, "target_slot": i + 1,
                                 "ref": list(program.code[program.graph].steps[pc][2][1:3])}
                                for pc, i in program.sites],
                hints=sorted(set().union(*(strings(f) for f in program.code.values()))),
                bindings=methods.reasons, unresolved_other_paths=unresolved,
                normal={k: result[k] for k in ("before", "after", "trace", "path", "calls")})


def _trials(program, actor):
    # Test one shared matrix, independent of the card identity.
    for front in ("-", "A", "B"):
        for extra in range(1 if front == "-" else 2):
            for left in range(int(front != "A"), 5):
                for right in range(int(front != "B"), 5):
                    yield f"{actor}:{front}:{extra}:{left}:{right}", ordinary_board(
                        actor=actor, front=front, extra=extra, left=left, right=right, kredits=10)


def _targets(p):
    return tuple({FRIEND: "A", ENEMY: "B"}[role] for role in p.targets)


def _illegal(p, cost):
    fixed = ordinary_board(left=2, right=2)
    good = _targets(p)
    variants = [(), good + ("missing",)]
    for i, label in enumerate(good):
        for wrong in (("A2" if label == "B" else "B2"), "HQ1", "HQ2", "missing"):
            variants.append(good[:i] + (wrong,) + good[i + 1:])
    if len(good) > 1:
        variants.extend((("A", "A"), ("B", "B"), tuple(reversed(good))))
    trials = [(fixed, bad) for bad in variants]
    if cost:
        trials.append((ordinary_board(kredits=cost - 1), good))
    results = []
    for before, choices in trials:
        state = deepcopy(before)
        result = play(p, cost, before, choices)
        require(result["status"] == "illegal" and result["after"] == state
                and not result["trace"] and before == state, f"非法目标未被无损拒绝 {choices}")
        results.append({"targets": choices, "before": before["kredits"], "after": result["after"]["kredits"],
                        "reason": result["reason"]})
    return results


def _isolation(programs, normal):
    """Inject an unknown call *after* a staged transfer in just one branch."""
    key = next(k for k, (p, _) in programs.items() if len(p.targets) == 2)
    p, cost = programs[key]
    graph = p.code[p.graph]
    _, pc = normal[key]["trace"][-1]["site"]
    expr = graph.steps[pc]
    method = expr[2]
    require(p.symbols.name(method) == TRANSFER, "缺少可验证的注入位置")
    altered = (*expr[:2], ("call", method[1], 2**30, method[3]))
    test_graph = replace(graph, steps={**graph.steps, pc: altered})
    changed = replace(p, code={**p.code, p.graph: test_graph})
    after = play(changed, cost, ordinary_board(kredits=10), _targets(p))
    require(after["status"] == "blocked" and "未知调用" in after["reason"]
            and not after["trace"] and after["after"] == after["before"], "未知调用未隔离或存在部分扣费")
    other = ordinary_board(right=4)
    actual = play(changed, cost, other, _targets(p))
    require(actual["status"] == "ok" and actual == play(p, cost, other, _targets(p)), "无关分支被阻断")
    for name, (program, amount) in programs.items():
        require(normal[name] == play(program, amount, ordinary_board(kredits=10), _targets(program)),
                f"正常运行受测试副本影响 {name}")
    return dict(affected=key, graph=p.graph, pc=pc, reason=after["reason"],
                committed_steps=0, unchanged=True, unaffected_branch="ok", other_cards="ok")


def run_demo(manifest=inventory.STEAM, home=HOME, *, inv=None, seed=SEED):
    if inv is None:
        inv = inventory.scan(manifest)
    rows = {k: [c for c in inv["cards"] if c["id"] == k] for k in SELECTION}
    reference, index_sha = load_index(home)
    programs, normal, details = {}, {}, {}
    trials, checks = [], []
    for key, matches in rows.items():
        require(len(matches) == 1 and matches[0]["status"] == "matched", f"未唯一匹配 {key}")
        item = matches[0]
        require(item["steam_build"] == inv["source"]["steam_build"] and item["kind"] == "order",
                "验证对象版本或牌类不符")
        raw = inventory.read_record(item, manifest)
        program = link_transfer(decode(raw), reference.get(key))
        amount = item["cost"]
        programs[key] = program, amount
        start = ordinary_board(kredits=10)
        example = play(program, amount, start, _targets(program))
        require(example["status"] == "ok", f"{key} 普通出牌失败 {example['reason']}")
        normal[key] = example
        detail = _summary(program, item, example)
        detail["illegal"] = _illegal(program, amount)
        details[key] = detail
        orders = list(permutations(_targets(program)))
        for side in (1, 2):
            for label, board in _trials(program, side):
                run = play(program, amount, board, _targets(program))
                require(run["status"] != "blocked", f"{key} {label} {run['reason']}")
                require(run == play(program, amount, board, _targets(program)), "同一输入重复运行不一致")
                checks.append((key, label, run, len(trials), orders))
                # Ask KLink to attempt all orders independently. It never sees
                # the legality decision or chosen order from the client path.
                for order in orders:
                    trials.append(dict(id=f"{key}/{label}/{''.join(order)}", **board, seed=seed,
                                       allowed=True, cost=amount,
                                       actions=[dict(fn=TRANSFER, target=x) for x in order]))
    recorded = run_kernel(trials, home)
    require(len(recorded) == len(trials) > 0, "内核对照缺失")
    totals = {name: Counter() for name in programs}
    selected, representations = [], []
    for key, label, actual, i, orders in checks:
        batch = recorded[i:i + len(orders)]
        require([x["id"] for x in batch] == [x["id"] for x in trials[i:i + len(orders)]], "对照顺序异常")
        viable = {order: result for order, result in zip(orders, batch) if result["ok"]}
        require((actual["status"] == "ok") == bool(viable), f"基础转移可行性不同 {key}/{label}")
        for result in batch:
            if not result["ok"]:
                require(not result["trace"] and _view(result) == _view(actual["before"]),
                        f"失败的试验不应提交局面 {key}/{label}")
        counts = totals[key]
        counts[actual["status"]] += 1
        counts["boards"] += 1
        counts["orders"] += len(orders)
        if viable:
            choice = tuple(s["target"] for s in actual["trace"] if s["fn"] == TRANSFER)
            require(choice in viable, f"所选顺序不可行 {key}/{label}")
            diff = first_difference(actual, viable[choice])
            require(diff is None, f"首次结算差异 {key}/{label} {diff}")
            counts["matched_steps"] += len(actual["trace"])
            if len(orders) > 1 and len(viable) == 1:
                counts["forced_order"] += 1
            if not selected:
                selected = [actual, viable[choice]]
        representations.append((key, label, actual["status"], actual["trace"]))
    changed = deepcopy(selected[1])
    changed["trace"][1]["units"][0]["slot"] += 1
    first = first_difference(selected[0], changed)
    require(first == {"step": 2, "field": "units"}, "未定位首次位置差异")
    for name in details:
        details[name]["matrix"] = dict(totals[name])
    return dict(build=inv["source"]["steam_build"], source=inv["source"], seed=seed,
                kernel=kernel_info(home), index_sha256=index_sha, live_games=0,
                scope="普通单位、完整目标、无修正的出牌及控制权转移。旧内核按每种顺序独立尝试。",
                passed=True, grade="yellow", cards=details, common_primitive=TRANSFER,
                isolation=_isolation(programs, normal), first_changed_step=first,
                total_boards=len(checks), kernel_attempts=len(recorded),
                trace_sha256=digest(representations))
