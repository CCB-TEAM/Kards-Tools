"""Local source checkpoints. Never import archived modules or copy game/kernel files."""
import ast
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sqlite3

from .storage import DRIVER_PACKAGES, ROOT, digest, fingerprint, read, save


SCOPE = "primitive:ordinary-transfer"
TAKE = "TakeControlOfEnemyUnit"
FORMAT = "kardsjj-local-source-v1"
SHA = re.compile(r"[0-9a-f]{64}")
RUN = re.compile(r"[1-9][0-9]{0,17}-[0-9a-f]{20}")
PACKAGE = "scripts/kards_rules/"
RUNTIME = PACKAGE + "runtime.py"
# Reviewed runtime.py, independent of any hash supplied by a checkpoint.
APPROVED_RUNTIME = "7f3ac29b615c53ee2c4be834a5c9f34df026c84cc9ea8136ca6ca12b848ebdbb"
EXTRAS = ("__init__.py", "catalog_update.py", "checkpoints.py", "jobs.py", "panel.py",
          "storage.py", "viewer.py", "viewer.html", "worker.py", "event_scenes/__init__.py",
          "event_scenes/EventScene.cs", "event_scenes/probe.py")
KERNEL = ("dll_sha256", "cards_sha256", "driver_sha256", "data_commit")
SOURCES = frozenset(("steam.manifest", "steam.catalog", "steam.pak", "klink.lock", "klink.dll",
                     "klink.core", "klink.extensions", "klink.bridge",
                     *("klink.data." + n + ".json" for n in (
                         "cards.live", "card-effects", "card-ir", "card-vectors",
                         "event-contracts", "deck_code_ids.live"))))


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _local(path):
    raw = os.fspath(path).replace("\\", "/")
    _require(raw.strip() and not raw.startswith("//") and "://" not in raw, "仅支持本机目录")
    path = Path(path).absolute()
    _require(path.resolve() == path, "检查点路径不能经过链接或父目录跳转")
    return path


def _source_path(key):
    if re.fullmatch(r"[a-z][a-z0-9_]*", key):
        return PACKAGE + key + ".py"
    package, _, name = key.partition("/")
    _require(package in DRIVER_PACKAGES and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.(py|cs|csproj)", name),
             "不允许归档未知的编译输入路径")
    return PACKAGE + key


def _paths(code):
    # Never recurse through project data, logs, build outputs, or old installation scripts.
    names = {_source_path(k) for k in code}
    names.update(PACKAGE + name for name in EXTRAS)
    names.update(("Start-KardsJJ-Offline.cmd", "scripts/kards_batch.py"))
    modules = {Path(name).stem for name in names} | {"cross", "kernel"}
    modules.update(Path(key).parent.name for key in code if "/" in key)
    names.update(f"tests/kards_rules/test_{m}.py" for m in modules if re.fullmatch(r"[a-z][a-z0-9_]*", m))
    return names


def _text(relative):
    file = _local(ROOT / relative)
    if not file.is_file():
        return None
    stat = file.stat()
    _require(stat.st_size < 2_000_000 and stat.st_nlink == 1, "不接受过大的源文件或硬链接")
    text = file.read_bytes().decode("utf-8")
    _require("\x00" not in text and Path.home().as_posix().lower() not in text.replace("\\", "/").lower(),
             "源码含二进制或本机用户目录，不能归档")
    return text


def _sha(text):
    return fingerprint(text.encode("utf-8"))


def _check_files(archive):
    code, files = archive["code"], archive["files"]
    _require({"runtime", "demo", "pipeline", "kernel/Program.cs"} <= code.keys(), "缺少必要的源码身份")
    _require(files.keys() <= _paths(code) and len({n.lower() for n in files}) == len(files),
             "归档包含非项目源码或同名文件")
    for name, stamp in code.items():
        path = _source_path(name)
        _require(path in files and _sha(files[path]) == stamp, f"批次源码指纹不符 {path}")


def _proof(data, report, control):
    """Check the existing selected contract without opening a writable version store."""
    selection = report.get("primitive_version") or {}
    run = report["run_id"]
    _require(selection.get("version_id") == run and selection.get("accepted") is True
             and report["local_verified"] is True and not report["failed_tasks"], "没有通过的普通转移版本")
    db = _local(data / "tasks.sqlite3")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT report,digest FROM jj_versions WHERE version_id=?", (run,)).fetchone()
    _require(row and _sha(row[0]) == row[1], "历史版本记录缺失或损坏")
    v = json.loads(row[0])
    checks = {"boards", "attempts", "atomic", "trace", "parity", "source", "complete"}
    rule = dict(action=TAKE, ordinary_units_only=True, support_capacity=4,
                preserve_lone_front=True, existing_cards_first=True)
    expected = {SCOPE: digest(rule), "primitive": report["code"]["runtime"],
                "contract": report["code"]["demo"], "fixtures": control["trace_sha256"],
                "engine": digest(control["kernel"])}
    _require(v["version_id"] == run and v["build"] == report["build"] and v["accepted"] is True
             and v["grades"].get(SCOPE) == "blue" and v["rules"].get(SCOPE) == rule
             and checks <= set(v["required"][SCOPE]) and all(v["checks"].get(k) is True for k in checks)
             and all(v["fingerprints"].get(k) == value for k, value in expected.items()),
             "普通转移的代码、来源或蓝级证据不符")
    if "verified_primitives" in selection:
        from . import deployment
        _require(sorted(v["rules"]) == selection["verified_primitives"], "版本规则与已验证范围不符")
        if deployment.SCOPE in v["rules"]:
            results, hashes = deployment.contract(report)
            _require(v["grades"].get(deployment.SCOPE) == "blue"
                     and v["rules"][deployment.SCOPE] == deployment.RULE and all(results.values())
                     and set(results) <= set(v["required"][deployment.SCOPE])
                     and all(v["checks"].get(k) is True for k in results)
                     and all(v["fingerprints"].get(k) == digest for k, digest in hashes.items()),
                     "基础部署的边界、使用范围或来源不符")
    return row[1]


def _board(raw):
    board = {key: raw[key] for key in ("actor", "kredits", "zone")}
    _require(board["zone"] in ("hand", "discard") and type(board["actor"]) is int
             and type(board["kredits"]) is int and len(raw["units"]) <= 13, "非普通离线局面")
    units = [{k: u[k] for k in ("id", "owner", "location", "slot")} for u in raw["units"]]
    _require(all(re.fullmatch(r"[ABF][0-4]?", unit["id"]) and all(type(unit[k]) is int
                 for k in ("owner", "location", "slot")) for unit in units), "局面含非测试单位")
    return dict(board, units=units)


def _cases(control, *, external=False):
    """Keep only anonymous board states and already resolved calls. Never keep the raw report."""
    _require(control["live_games"] == 0 and control["common_primitive"] == TAKE, "仅支持离线普通控制权转移")
    cases = {}
    for name, card in control["cards"].items():
        _require(re.fullmatch(r"card_[a-zA-Z0-9_]{1,100}", name) and card["id"] == name
                 and SHA.fullmatch(card["sha256"]) and type(card["cost"]) is int, "测试卡牌身份不符")
        normal = card["normal"]
        steps = []
        for step in normal["trace"]:
            fn, target, site = step["fn"], step["target"], step["site"]
            if external:
                # Unknown observed instructions are discrepancies, never replay inputs.
                fn = fn if fn in (TAKE, "PlayCard") else "unknown"
                target = target if target in ("A", "B", None) else "unknown"
            _require((external or (fn in (TAKE, "PlayCard") and target in ("A", "B", None)))
                     and (site is None or isinstance(site, (list, tuple)) and len(site) == 2
                          and all(type(n) is int for n in site)),
                     "未核验的历史指令")
            steps.append(dict(fn=fn, target=target, site=list(site) if site else None,
                              state=_board(step["state"])))
        cases[name] = dict(cost=card["cost"], card_sha256=card["sha256"], before=_board(normal["before"]),
                           trace=steps, after=_board(normal["after"]))
    _require(external or len(cases) >= 2, "缺少跨卡普通转移样本")
    return cases


def _check_identity(archive):
    build, run = archive["build"], archive["run_id"]
    _require(archive["format"] == FORMAT and RUN.fullmatch(run) and SHA.fullmatch(archive["inputs_sha256"])
             and run == f"{build}-{archive['inputs_sha256'][:20]}", "检查点的批次身份不符")
    _require(all(SHA.fullmatch(archive[k]) for k in ("report_digest", "version_digest", "trace_sha256")),
             "检查点的版本依据不完整")
    sources, kernel = archive["sources"], archive["kernel"]
    _require(sources.keys() == SOURCES and all(SHA.fullmatch(s) for s in sources.values())
             and kernel.keys() == set(KERNEL) and re.fullmatch("[a-f0-9]{40}", kernel["data_commit"])
             and kernel["dll_sha256"] == sources["klink.dll"]
             and kernel["cards_sha256"] == sources["klink.data.cards.live.json"]
             and kernel["driver_sha256"] == archive["code"]["kernel/Program.cs"], "独立内核来源不符")
    _check_files(archive)


def _path(data, key):
    _require(isinstance(key, str) and (RUN.fullmatch(key) or SHA.fullmatch(key)), "检查点编号格式无效")
    return _local(data / "checkpoints" / f"{key}.json")


def _load(data, key):
    path = _path(_local(data), key)
    if RUN.fullmatch(key):
        identity = read(path)["checkpoint_id"]
        _require(SHA.fullmatch(identity), "检查点索引损坏")
        path = _path(_local(data), identity)
    else:
        identity = key
    raw = path.read_bytes()
    _require(fingerprint(raw) == identity, "检查点文件摘要不符")
    archive = json.loads(raw)
    _require(digest(archive) == identity, "检查点内容摘要不符")
    _check_identity(archive)
    _require(key in (identity, archive["run_id"]), "检查点索引指向不同批次")
    return identity, archive


def _info(identity, archive):
    return dict(checkpoint_id=identity, run_id=archive["run_id"], build=archive["build"],
                files=len(archive["files"]), primitive=SCOPE, grade="blue",
                replayable=_sha(archive["files"][RUNTIME].replace("\r\n", "\n")) == APPROVED_RUNTIME)


def create_checkpoint(data, report):
    """After the report commit, publish immutable source and a run-to-content index."""
    data = _local(data)
    run = report["run_id"]
    index = _path(data, run)
    _require(RUN.fullmatch(run), "批次编号格式无效")
    if index.exists():
        identity, archive = _load(data, run)
        _require(archive["report_digest"] == report["report_digest"], "同一批次已有不同检查点")
        return _info(identity, archive)
    from .pipeline import code_identity, get_run
    stored = get_run(data, run)
    _require(report["report_digest"] == stored["report_digest"], "请先保存与当前批次对应的完整报告")
    inputs, code, control = stored["inputs"], stored["code"], stored["control"]
    build = stored["build"]
    _require(control and stored["live_games"] == 0 and control["passed"] is True
             and build == control["build"] == control["source"]["steam_build"] == inputs["source"]["steam.build"]
             and control["source"]["manifest_sha256"] == inputs["source"]["steam.manifest"]
             and control["index_sha256"] == inputs["source"]["klink.data.card-ir.json"]
             and type(stored["seed"]) is int and 0 <= stored["seed"] < 2**64
             and stored["seed"] == inputs["seed"] == control["seed"]
             and inputs["code"] == code == code_identity(), "当前代码或构建与保存的报告不符")
    version_digest = _proof(data, stored, control)
    files = {path: content for path in sorted(_paths(code)) if (content := _text(path)) is not None}
    archive = dict(format=FORMAT, build=build, run_id=run, seed=stored["seed"], report_digest=stored["report_digest"],
                   inputs_sha256=digest(inputs), code=code, files=files, version_digest=version_digest,
                   sources={k: inputs["source"][k] for k in SOURCES},
                   kernel={k: control["kernel"][k] for k in KERNEL}, trace_sha256=control["trace_sha256"],
                   cases=_cases(control))
    _check_identity(archive)
    identity = digest(archive)
    save(_path(data, identity), archive, immutable=True, compact=True)
    save(index, dict(checkpoint_id=identity), immutable=True)
    return _info(identity, archive)


def _changes(archive):
    changes = {}
    for name, original in archive["files"].items():
        try:
            current = _text(name)
        except (ValueError, OSError):
            current = None
        if current == original:
            continue
        if current is None:
            changes[name] = {"status": "unavailable"}
        else:
            old, new = original.splitlines(True), current.splitlines(True)
            first = next((i for i, (a, b) in enumerate(zip(old, new), 1) if a != b),
                         min(len(old), len(new)) + 1)
            changes[name] = dict(status="changed", first_line=first)
    return changes


def verify_checkpoint(data, checkpoint_id):
    identity, archive = _load(data, checkpoint_id)
    return dict(_info(identity, archive), ok=True, changed_files=_changes(archive),
                sources=archive["sources"], kernel=archive["kernel"])


def restore_checkpoint(data, checkpoint_id, destination):
    """Export text files only into an empty directory. Never run a restored file."""
    identity, archive = _load(data, checkpoint_id)
    target = _local(destination)
    target.mkdir(parents=True, exist_ok=True)
    _require(not any(target.iterdir()), "请使用全新的空目录，已有内容不会被覆盖")
    for name, contents in archive["files"].items():
        file = _local(target / name)
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("xb") as stream:
            stream.write(contents.encode("utf-8"))
        _require(file.read_bytes() == contents.encode("utf-8"), "导出的源码与原检查点不同")
    return dict(_info(identity, archive), ok=True, destination=str(target))


def _approved_operations(source):
    """Select only reviewed, pure operations. No trust in the archive's own digest.

    The entire normalized source must equal our independently reviewed revision
    before parsing. Never load its imports, module initialization or interpreter.
    """
    source = source.replace("\r\n", "\n")
    _require(_sha(source) == APPROVED_RUNTIME, "旧算法尚未独立审定，仅允许读取，不执行")
    defs = {node.name: node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}
    allowed = [defs[k] for k in ("support", "position_key", "validate_board", "transfer")]
    # The verified play() commits this one update after its guard succeeds.
    # Historical normal cases already supply legal, ordered targets.
    play = ast.parse("def pay(board, cost): pass").body[0]
    play.body = [node for node in ast.walk(defs["play"])
                 if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                 and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "update"
                 and isinstance(node.value.func.value, ast.Name) and node.value.func.value.id == "board"]
    _require(len(play.body) == 1, "无法唯一确认历史费用和牌区更新")
    program = ast.Module(body=allowed + [play], type_ignores=[])
    env = {"__builtins__": dict(all=all, len=len, sorted=sorted, list=list, range=range), "require": _require}
    exec(compile(program, "<approved-ordinary-transfer>", "exec", dont_inherit=True), env)
    return env["validate_board"], env["pay"], env["transfer"]


def _reconstruct(case, operations):
    validate, pay, transfer = operations
    board = deepcopy(case["before"])
    validate(board)
    _require(0 <= case["cost"] <= board["kredits"] and len(case["trace"]) >= 2,
             "历史普通局面费用或步数无效")
    trace = []
    for index, action in enumerate(case["trace"]):
        fn, target = action["fn"], action["target"]
        if index == 0:
            _require(fn == "PlayCard" and target is None, "历史轨迹缺少出牌步骤")
            pay(board, case["cost"])
        else:
            selected = [u for u in board["units"] if u["id"] == target]
            _require(fn == TAKE and len(selected) == 1, "未核验的转移指令或目标")
            transfer(board, selected[0])
        trace.append(dict(fn=fn, target=target, site=action["site"], state=deepcopy(board)))
    return dict(case, trace=trace, after=board)


def _first_difference(actual, expected):
    if not expected:
        return dict(step=0, field="card")
    for key in ("card_sha256", "cost", "before"):
        if actual[key] != expected[key]:
            return dict(step=0, field=key)
    for step, (got, old) in enumerate(zip(actual["trace"], expected["trace"]), 1):
        for key in ("fn", "target", "site"):
            if got[key] != old[key]:
                return dict(step=step, field=key)
        for key in ("actor", "kredits", "zone", "units"):
            if got["state"][key] != old["state"][key]:
                return dict(step=step, field=key)
    length = min(len(actual["trace"]), len(expected["trace"]))
    if len(actual["trace"]) != len(expected["trace"]):
        return dict(step=length + 1, field="length")
    if actual["after"] != expected["after"]:
        return dict(step=length, field="after")
    return None


def replay_control(data, checkpoint_id, control=None):
    """Replay the archived *resolved* ordinary operations, never inferred card logic."""
    identity, archive = _load(data, checkpoint_id)
    operations = _approved_operations(archive["files"][RUNTIME])
    sources = []
    reference = archive["cases"]
    if control is not None:
        if not isinstance(control, dict):
            path = _local(control)
            control = read(path)
            if path.name != f"control-{digest(control)[:16]}.json":
                sources.append("record_digest")
        _require(control["build"] == archive["build"], "历史局面与检查点的构建号不同")
        reference = _cases(control, external=True)
        sources.extend(k for k in KERNEL if control["kernel"][k] != archive["kernel"][k])
        if "seed" in archive and control["seed"] != archive["seed"]:
            sources.append("seed")
        if control["index_sha256"] != archive["sources"]["klink.data.card-ir.json"]:
            sources.append("index_sha256")
        if control["source"]["manifest_sha256"] != archive["sources"]["steam.manifest"]:
            sources.append("manifest_sha256")
        if control["trace_sha256"] != archive["trace_sha256"]:
            sources.append("trace_sha256")
    cards, first, steps, matched = {}, None, 0, 0
    for name, case in sorted(archive["cases"].items()):
        generated = _reconstruct(case, operations)
        diff = _first_difference(generated, case) or _first_difference(generated, reference.get(name))
        cards[name] = dict(matched=diff is None, first_difference=diff, before=generated["before"],
                           trace=generated["trace"], after=generated["after"])
        steps += len(generated["trace"])
        matched += int(diff is None)
        if first is None and diff:
            first = dict(card=name, **diff)
    if first is None and reference.keys() != cards.keys():
        first = dict(step=0, field="card_set")
    # An older probe build alone does not change the deterministic fixture.
    ok = bool(cards) and first is None and not set(sources).difference({"driver_sha256"})
    return dict(_info(identity, archive), ok=ok, total=len(cards), matched=matched, steps=steps,
                first_difference=first, cards=cards, card_grade="yellow", live_games=0,
                source_differences=sources, changed_files=_changes(archive))
