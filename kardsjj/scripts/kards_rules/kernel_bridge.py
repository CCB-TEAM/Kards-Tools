"""Replay resolved calls through the local KLink engine without a game or server.

The caller owns target selection and branch interpretation. This bridge only
checks the supplied primitive operations, play costs, zones and unit positions.
No old card-specific entry points, effect tables or test results are loaded.
"""
import atexit
from copy import deepcopy
from functools import lru_cache, wraps
import hashlib
import json
import os
from pathlib import Path
import subprocess
from threading import Lock
from tempfile import TemporaryDirectory


DEFAULT_HOME = Path.home() / "Documents/KardsTest/KLink-offline-27198077"
PROJECT = Path(__file__).resolve().parent / "kernel/RuleProbe.csproj"
TAKE = "TakeControlOfEnemyUnit"
INERT = ("card_location_berlin", "card_unit_30th_regiment")


def serialized_build(fn):
    """Multiple cases starting together should not race the same SDK build."""
    lock = Lock()
    @wraps(fn)
    def build(*args, **kwargs):
        with lock:
            return fn(*args, **kwargs)
    return build


def quiet_process(*args, **kwargs):
    kwargs.setdefault("creationflags", getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return subprocess.run(*args, **kwargs)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _home(home):
    return Path(home or os.environ.get("KARDS_KLINK_HOME") or DEFAULT_HOME).resolve()


def _library(home):
    return home / "Trial/bin/Release/net10.0/KLink.Bot.dll"


def kernel_info(home=None):
    """Identify the actual assembly and the only upstream data used by this probe."""
    home = _home(home)
    data = home / "BotData"
    lock = json.loads((data / "upstream.lock.json").read_bytes())
    cards = _sha(data / "cards.live.json")
    if cards != lock["data"]["cards.live.json"]:
        raise ValueError("KLink 卡牌定义与锁定清单不符")
    return {"dll_sha256": _sha(_library(home)), "cards_sha256": cards,
            "data_commit": lock["commit"], "driver_sha256": _sha(PROJECT.with_name("Program.cs"))}


@serialized_build
@lru_cache(maxsize=4)
def _compile(home, dll_sha, driver_sha, project_sha, inspect=False):
    # Keep builds private to a worker process. No writes to either KLink tree.
    work = TemporaryDirectory(prefix="KardsJJ-Probe-")
    try:
        root = Path(work.name)
        # Copy the pinned assembly before building, so a concurrent update
        # cannot silently replace the dependency in this batch.
        dll = root / "KLink.Bot.dll"
        dll.write_bytes(_library(home).read_bytes())
        if _sha(dll) != dll_sha:
            raise ValueError("KLink 内核在验证期间发生变化")
        build = quiet_process(
            ["dotnet", "build", str(PROJECT), "-c", "Release", "--nologo", "-v:q",
             "--artifacts-path", str(root), f"-p:KernelDir={root}", f"-p:Inspect={str(inspect).lower()}"],
            cwd=root, capture_output=True, timeout=120,
            env={**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("utf-8", "replace")[-2000:])
        atexit.register(work.cleanup)
        return root / "bin/RuleProbe/release/RuleProbe.dll"
    except BaseException:
        work.cleanup()
        raise


def _reject(case, error=None):
    return dict(id=case.get("id"), ok=False, kredits=case.get("kredits"), zone="hand",
                units=deepcopy(case.get("units", [])), trace=[], error=error)


def _validate(case):
    for key, lo, hi in (("actor", 1, 2), ("cost", 0, 99), ("kredits", 0, 24), ("seed", 0, 2**64 - 1)):
        value = case.get(key, 1 if key == "seed" else None)
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError(f"无效字段 {key}")
    if not isinstance(case["id"], str) or type(case["allowed"]) is not bool:
        raise ValueError("局面编号或合法性标记无效")
    if not isinstance(case["units"], list) or not isinstance(case["actions"], list):
        raise ValueError("units 和 actions 应为列表")
    ids = {}
    slots = {5: [], 6: [], 7: []}
    owners = set()
    for i, unit in enumerate(case["units"]):
        name, owner, location, slot = (unit[k] for k in ("id", "owner", "location", "slot"))
        if not isinstance(name, str) or not name or name in ids:
            raise ValueError("单位编号为空或重复")
        if (any(type(v) is not int for v in (owner, location, slot))
                or owner not in (1, 2) or location not in (owner + 4, 7)):
            raise ValueError(f"单位 {name} 位置与阵营不符")
        if location == 7:
            owners.add(owner)
        slots[location].append(slot)
        ids[name] = i + 2  # 1/41 are HQs, 31 is the order card.
    for location, numbers in slots.items():
        first = 0 if location == 7 else 1
        if len(numbers) > 5 - first or sorted(numbers) != list(range(first, first + len(numbers))):
            raise ValueError(f"阵线 {location} 容量或格位异常")
    if len(owners) > 1:
        raise ValueError("前线存在多方控制")
    targets = []
    for i, action in enumerate(case["actions"], 1):
        if action["fn"] != TAKE:
            raise ValueError(f"第 {i} 步无法执行 {action['fn']}")
        target = action["target"]
        if target not in ids or ids[target] in targets:
            raise ValueError(f"第 {i} 步目标缺失或重复 {target}")
        targets.append(ids[target])
    if case["allowed"] and not targets:
        raise ValueError("缺少执行步骤")
    return targets


def _program(targets):
    # Bind resolved targets as isolated fixture identifiers. KLink runs the
    # normal OnPlayedFromHand chain, including calls through its VM dispatcher.
    steps = [dict(i=i, bo=i, op="call", fn=TAKE, args=[{"int": target}, {"int": 31}])
             for i, target in enumerate(targets, 1)]
    steps.append(dict(i=len(steps) + 1, bo=len(steps) + 1, op="return"))
    return {"entrypoints": {"OnPlayedFromHand": 1}, "steps": steps}


def run_kernel(cases, home=None):
    """Return one observation per case in input order. A failed trial never commits."""
    pending, results, programs, orders = [], [], {}, {}
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            results.append(_reject({}, "缺少输入局面"))
            continue
        try:
            targets = _validate(case)
            if not case["allowed"]:
                # Do not let the generic order bypass the client guard.
                results.append(_reject(case))
                continue
            name = f"probe_order_{case['cost']}_" + "_".join(map(str, targets))
            if name not in programs:
                programs[name] = _program(targets)
                orders[name] = {"name": name, "type": "order", "kredits": case["cost"]}
            item = {k: case[k] for k in ("id", "units", "actor", "kredits", "cost", "actions")}
            pending.append((index, dict(item, program=name, seed=case.get("seed", 1))))
            results.append(None)
        except (KeyError, ValueError, TypeError) as exc:
            results.append(_reject(case, str(exc)))
    if not pending:
        return results
    home = _home(home)
    info = kernel_info(home)
    driver = _compile(home, info["dll_sha256"], info["driver_sha256"], _sha(PROJECT))
    raw = (home / "BotData/cards.live.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != info["cards_sha256"]:
        raise ValueError("KLink 卡牌数据在读取期间变化")
    source = json.loads(raw)
    # Only the inert HQ and ordinary unit numeric definitions enter the trial.
    for name in INERT:
        orders[name] = {k: source[name][k] for k in
                        ("name", "type", "attack", "defense", "operationcost", "kredits", "faction")}
    with TemporaryDirectory(prefix="KardsJJ-Case-") as folder:
        for filename, data in (("cards.json", orders), ("programs.json", programs),
                               ("card-effects.json", {}), ("deck_code_ids.json", {})):
            (Path(folder) / filename).write_text(json.dumps(data), encoding="utf-8")
        result = quiet_process(["dotnet", str(driver), folder], cwd=folder, capture_output=True,
                                input=json.dumps([item for _, item in pending]).encode(),
                                timeout=max(60, len(pending) // 20))
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", "replace")[-2000:])
        for (index, case), observed in zip(pending, json.loads(result.stdout), strict=True):
            if observed["id"] != case["id"]:
                raise ValueError("内核输出和局面编号错位")
            results[index] = observed
    return results


def legacy_info(home=None):
    """Check the integrated deployment actually matches the locked BotData files."""
    home = _home(home)
    info = kernel_info(home)
    lock = json.loads((home / "BotData/upstream.lock.json").read_bytes())
    data = _library(home).parent / "Data"
    names = {"cards.live.json": "cards.json", "deck_code_ids.live.json": "deck_code_ids.json"}
    for key in ("cards.live.json", "card-ir.json", "card-effects.json", "deck_code_ids.live.json"):
        if _sha(data / names.get(key, key)) != lock["data"][key]:
            raise ValueError(f"旧版内核部署与数据清单不符 {key}")
    return {**info, "driver_sha256": _sha(PROJECT.with_name("LegacyProbe.cs")),
            "ir_sha256": lock["data"]["card-ir.json"],
            "effect_sha256": lock["data"]["card-effects.json"]}


def _single_failure(name, seed, status, error=None):
    return dict(name=name, seed=seed, ok=False, status=status, before=None, after=None,
                canPlay=None, played=False, target=None, error=error, unimplemented={},
                unsupportedOps={}, calls=[], steps=[], guardCalls=[], warnings=[], events=[],
                restoredReturns={}, dependencies=[], faults=0, entryReached=False, extraChange=False,
                choicePending=False, observedWithoutDiagnostic=False, truncated=False,
                entry=None, outputs=[], localRuns={}, entrypointRuns={}, unresolvedCalls={})


def _legacy_batch(driver, data, names, seed, repair_dispatch, prepare=None):
    # A fatal native runtime failure or timeout must not swallow other cases.
    try:
        if prepare:
            prepare(names)
        result = quiet_process(
            ["dotnet", str(driver), str(data), "legacy"], cwd=driver.parent,
            capture_output=True, input=json.dumps(dict(names=names, seed=seed,
                                                       repairDispatch=repair_dispatch)).encode(),
            timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf8", "replace")[:350])
        observations = json.loads(result.stdout)
        if [row["name"] for row in observations] != names:
            raise ValueError("旧内核结果与请求的卡牌清单不符")
        return observations
    except (RuntimeError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
        if len(names) == 1:
            return [_single_failure(names[0], seed, "runtime_error", str(exc))]
        mid = len(names) // 2
        return (_legacy_batch(driver, data, names[:mid], seed, repair_dispatch, prepare)
                + _legacy_batch(driver, data, names[mid:], seed, repair_dispatch, prepare))


def _explicit_names(names, seed):
    if isinstance(names, (str, bytes)) or type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("需提供明确的卡名列表和有效的随机种子")
    names = list(names)
    if any(not isinstance(n, str) or not n for n in names):
        raise ValueError("卡名不能为空")
    return names


def probe_legacy(names, home=None, seed=1, *, repair_dispatch=False):
    """Run only named historical IR entries. ok means a visible old effect, never a current rule."""
    names = _explicit_names(names, seed)
    if not names:
        return []
    home = _home(home)
    info = legacy_info(home)
    driver = _compile(home, info["dll_sha256"], info["driver_sha256"], _sha(PROJECT), inspect=True)
    data = _library(home).parent / "Data"
    results = []
    for i in range(0, len(names), 256):
        results.extend(_legacy_batch(driver, data, names[i:i + 256], seed, repair_dispatch))
    if legacy_info(home) != info:
        raise ValueError("旧内核或输入记录在试跑期间发生变化")
    for row in results:
        row.update(definitionSource="legacy", programSource="legacy", definitionOverrides=[],
                   repairDispatch=repair_dispatch)
    return results


def _candidate_input(name, programs, definitions):
    if name not in programs:
        raise ValueError("missing_ir")
    obj = programs[name]
    if not isinstance(obj, dict) or not (obj.get("steps") or obj.get("locals")):
        raise ValueError("missing_ir")
    ir = {k: v for k, v in obj.items() if k != "definition"}
    overlay = obj.get("definition", {})
    if not isinstance(overlay, dict) or overlay.get("name", name) != name:
        raise ValueError("definition_conflict")
    if name not in definitions and not {"type", "kredits"} <= overlay.keys():
        raise ValueError("missing_card")
    definition = {**definitions.get(name, {}), **overlay, "name": name}
    if type(definition.get("kredits")) is not int or not 0 <= definition["kredits"] <= 99:
        raise ValueError("invalid_cost")
    if ((ir.get("locals") or {}).get("CanPlayFromHand")
            and not definition.get("selectTargetOnPlayedFromHand")
            and "selectTargetOnPlayedFromHand" not in overlay):
        raise ValueError("ambiguous_target_metadata")
    return definition, ir


def probe_candidates(names, programs, home=None, seed=1, *, repair_dispatch=False):
    """Run freshly supplied KLink-format IR only. Never load the historical IR.

    A source record may add a 'definition' map of current static fields. Old
    metadata is a baseline only, never implicit evidence for unchanged values.
    New definitions must at minimum provide their type and cost. This trial
    covers explicit source effects and inert board fixtures, not a full pool.
    """
    names = _explicit_names(names, seed)
    if not names:
        return []
    if not isinstance(programs, dict):
        raise TypeError("候选程序需按完整卡名提供")
    home = _home(home)
    info = kernel_info(home)
    driver = _compile(home, info["dll_sha256"], _sha(PROJECT.with_name("LegacyProbe.cs")),
                      _sha(PROJECT), inspect=True)
    raw = (home / "BotData/cards.live.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != info["cards_sha256"]:
        raise ValueError("静态定义在候选试跑之前发生变化")
    definitions = json.loads(raw)
    valid, blocked = {}, {}
    for name in dict.fromkeys(names):
        try:
            valid[name] = _candidate_input(name, programs, definitions)
        except ValueError as exc:
            blocked[name] = _single_failure(name, seed, str(exc))

    # Only staged, submitted source rules are present, including when the old
    # engine happened to have a valid implementation of a missing card.
    observations = {}
    with TemporaryDirectory(prefix="KardsJJ-IR-") as scratch:
        root = Path(scratch)
        for filename in ("card-effects.json", "deck_code_ids.json"):
            (root / filename).write_text("{}", encoding="utf8")

        def prepare(group):
            cards = {k: definitions[k] for k in INERT}
            cards.update({k: valid[k][0] for k in group})
            rules = {k: valid[k][1] for k in group}
            (root / "cards.json").write_text(json.dumps(cards, allow_nan=False), encoding="utf8")
            (root / "card-ir.json").write_text(json.dumps(rules, allow_nan=False), encoding="utf8")

        for start in range(0, len(valid), 256):
            chunk = list(valid)[start:start + 256]
            for row in _legacy_batch(driver, root, chunk, seed, repair_dispatch, prepare):
                observations[row["name"]] = row
    out = []
    for name in names:
        row = deepcopy(observations.get(name) or blocked[name])
        row["programSource"] = "candidate" if name in valid else "missing"
        row["definitionSource"] = ("legacy" if name in definitions else
                                   "candidate" if name in valid else "missing")
        row["definitionOverrides"] = sorted(programs[name].get("definition", {})) if name in valid else []
        row["repairDispatch"] = repair_dispatch
        out.append(row)
    return out
