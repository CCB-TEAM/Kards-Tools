"""User-launched foreground worker. No service, autostart or background schedule.

The worker saves its own control state separately from the pipeline's durable
per-card jobs. An OS lock makes a second watch harmless, even after a crash.
"""
from contextlib import closing, contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import time

from . import viewer
from .alignment import HOME
from .catalog_update import ensure_catalog
from .demo import SEED
from .inventory import STEAM
from .jobs import _connect, _runner_lock, _transaction, BusyError, JobQueue, resource_check
from .pipeline import code_identity, run_batch
from .sources import _hash as _file_hash, check_sources
from .storage import DATA, digest, fingerprint, read


DB = "worker.sqlite3"
LOCK = ".worker.lock"
POLL = .3
INITIAL = dict(state="active", phase="starting", checks=0, batches=0, last_run_id=None,
               last_error=None, reason=None, last_check=None, next_check=None, viewer=None)
STATES = {"pause": "paused", "resume": "active", "stop": "stopped"}


def _local(path):
    raw = os.fspath(path).replace("\\", "/")
    if not raw.strip() or raw.startswith("//") or "://" in raw:
        raise ValueError("执行器只接受本机路径")
    return Path(path).resolve()


def _directory(data, manifest=STEAM, home=HOME):
    root = _local(data)
    protected = (home, manifest.parent / "common/KARDS", HOME, STEAM.parent / "common/KARDS")
    if any(root.is_relative_to(p.resolve()) for p in protected):
        raise ValueError("任务目录不得位于游戏或内核目录内")
    for name in (DB, LOCK, "tasks.sqlite3", "active.json", "settings.json"):
        if not (root / name).resolve().is_relative_to(root):
            raise ValueError("任务文件路径超出工作目录")
    return root


def _record(root, *, if_active=None, **updates):
    """Merge only changed fields so a progress write never loses an operator command."""
    file = root / DB
    if not updates:
        if not file.is_file():
            return None
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT body FROM worker WHERE id=1").fetchone()
            return json.loads(row[0]) if row else None
    with closing(_connect(file)) as db, _transaction(db):
        db.execute("CREATE TABLE IF NOT EXISTS worker(id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        old = db.execute("SELECT body FROM worker WHERE id=1").fetchone()
        info = json.loads(old[0]) if old else INITIAL.copy()
        if if_active is not None and (info["state"] != "active"
                                      or info.get("_command") != if_active.get("_command")):
            return info
        info.update(updates)
        db.execute("INSERT OR REPLACE INTO worker VALUES(1,?)",
                   (json.dumps(info, ensure_ascii=False, allow_nan=False),))
        return info


def is_running(data=DATA):
    """Check the live lock, not an old process ID or stale status."""
    root = _directory(data)
    if not (root / LOCK).is_file():
        return False
    try:
        with _runner_lock(root / LOCK):
            return False
    except BusyError:
        return True


def _pending(root):
    path = root / "active.json"
    if path.is_file():
        active = read(path)
        if active.get("phase") != "complete":
            return active["run_id"]
    return None


def _settings_id(root):
    # The one-shot CLI writes settings before a run, even for a fresh batch
    # with otherwise identical options. This worker never rewrites that file.
    file = root / "settings.json"
    if not file.is_file():
        return None
    return digest([file.stat().st_mtime_ns, fingerprint(file.read_bytes())])


def _owns(root, info, pending):
    if not info or not pending:
        return False
    if "_settings_id" not in info:  # Earlier workers recorded only the exact paused run.
        return info.get("pending_run_id") == pending
    if info["_settings_id"] != _settings_id(root):
        return False
    # During a cold scan (including abrupt process death) the exact queue ID
    # becomes known only when run_batch publishes the first active pointer.
    return info.get("pending_run_id") == pending or info.get("_claiming") is True


def _forward(root, action, command):
    if not (root / "tasks.sqlite3").is_file():
        return None
    # Serialize the final command check and forwarding. A delayed relay cannot
    # pause a newer resume, or apply a stale control to a replacement queue.
    with closing(_connect(root / DB)) as db, _transaction(db):
        info = json.loads(db.execute("SELECT body FROM worker WHERE id=1").fetchone()[0])
        if info.get("_command") != command or info["state"] != STATES[action]:
            return None
        pending = _pending(root)
        if not _owns(root, info, pending):
            return None
        with JobQueue(root / "tasks.sqlite3", pending) as queue:
            getattr(queue, action)()
            return queue.status()


def control(data=DATA, action="status"):
    """Persist a command without starting any process or external service."""
    if action not in (*STATES, "status"):
        raise ValueError("只支持 status、pause、resume 和 stop")
    root = _directory(data)
    info = _record(root)
    if info is None:
        if action != "status":
            raise ValueError("此目录还没有前台执行记录")
        return dict(INITIAL, running=False, state="stopped", phase="not_started")
    if action != "status":
        reason = {"pause": "手动暂停", "resume": None, "stop": "手动停止，进度已保存"}[action]
        info = _record(root, state=STATES[action], reason=reason,
                       _command=time.time_ns(), next_check=None)
        _forward(root, action, info["_command"])
    running = is_running(root)
    result = {k: v for k, v in info.items() if not k.startswith("_")}
    result["running"] = running
    if not running and result["phase"] in ("batch", "checking", "waiting", "starting"):
        result["phase"] = "interrupted"
    if result["state"] == "active" and result["phase"] in ("paused", "stopped"):
        result["phase"] = "waiting" if running else "interrupted"
    if info["state"] != "active" and (not running or result["phase"] != "batch"):
        result["phase"] = info["state"]
    return result


@contextmanager
def _sync_controls(root):
    # During a cold inventory scan the batch ID is not known yet. Forward a
    # pending pause/stop again when the new queue pointer appears.
    done = threading.Event()
    def follow():
        last = None
        while not done.wait(POLL):
            try:
                info = _record(root)
                if info["state"] == "active" or not (root / "active.json").exists():
                    continue
                key = (info.get("_command"), read(root / "active.json")["run_id"])
                if key != last and _forward(root, "pause" if info["state"] == "paused" else "stop", key[0]):
                    last = key
            except (OSError, ValueError, KeyError, sqlite3.Error):
                # A pointer replacement can overlap a poll. The command remains durable.
                continue
    relay = threading.Thread(target=follow, name="KardsJJ-local-controls", daemon=True)
    relay.start()
    try:
        yield
    finally:
        done.set()
        relay.join()


def _missing_catalog(root, manifest, home, observed, info, log):
    """Try a new Steam installation immediately, then back off on repeated failures."""
    key = digest({k: v for k, v in observed["fingerprints"].items() if k.startswith("steam.")})
    if info.get("_catalog_key") == key and 0 < info.get("_catalog_retry", 0) - time.time() <= 300:
        return observed
    cancelled = lambda: _record(root)["state"] != "active"
    if cancelled():
        return observed
    result = ensure_catalog(manifest, online=True, cancelled=cancelled)
    if cancelled():
        return observed
    _record(root, catalog_update=result, _catalog_key=key,
            _catalog_retry=0 if result["ok"] else time.time() + 300)
    if info.get("catalog_update") != result:
        log(result["reason"])
    if not result["ok"]:
        return observed
    # Re-read the installed identity, retaining public checks made this cycle.
    fresh = check_sources(manifest, home, previous=observed, online=False)
    fresh["upstream"] = observed["upstream"]
    fresh["changes"] = sorted(set(fresh["changes"]) | set(observed["changes"]))
    fresh["errors"].extend(e for e in observed["errors"] if not e.startswith("Steam ")
                           and e not in fresh["errors"])
    return fresh


def _cached_report(root, info):
    """Require a stable, streamed full-file digest even when size and dates agree."""
    if not info.get("_report_sha256") or not info.get("viewer"):
        return False
    try:
        page = _local(info["viewer"])
        report = page.parent / "report.json"
        return (page.is_relative_to(root) and page.is_file() and not report.is_symlink()
                and report.is_file() and _file_hash(report) == info["_report_sha256"])
    except (OSError, TypeError, ValueError):
        return False


def _check(root, manifest, home, seed, online, code, log, info):
    reason = resource_check(root)
    if reason:
        state = _record(root, if_active=info, state="paused", phase="paused", reason=reason)
        if state.get("reason") == reason:
            log(reason)
        return
    if code_identity() != code:
        raise RuntimeError("运行期间解析代码发生变化，请重启执行器以加载新版")
    observed = check_sources(manifest, home, previous=info.get("_sources"), online=online)
    if online and observed["steam"].get("catalog_available") is False and observed["steam"]["build"]:
        observed = _missing_catalog(root, manifest, home, observed, info, log)
    changed = observed["changes"]
    state = _record(root, _sources=observed, changes=changed, build=observed["steam"]["build"],
                    source_errors=observed["errors"])
    if state["state"] != "active":
        return
    if not observed["klink"]["ok"] or not observed["steam"]["build"]:
        raise ValueError("，".join(observed["errors"]) or "本机来源暂不可用")
    if any(k.startswith("upstream.") for k in changed):
        log("公开上游版本标识变化。保留本机锁定内核，不下载或执行上游代码。")
    signature = digest(dict(sources=observed["fingerprints"], code=code, seed=seed,
                            template=fingerprint(viewer.TEMPLATE.read_bytes()),
                            exporter=fingerprint(Path(viewer.__file__).read_bytes())))
    pending = _pending(root)
    if pending and not _owns(root, info, pending):
        raise ValueError("已有独立批次未完成。请先用 kards_batch.py resume 恢复原任务。")
    if not pending and info.get("_completed") == signature and _cached_report(root, info):
        return
    state = _record(root, if_active=info, phase="batch", batches=info["batches"]+1,
                    _claiming=True, _settings_id=_settings_id(root))
    if state["state"] != "active" or info.get("_command") != state.get("_command"):
        return
    if pending:
        _forward(root, "resume", state.get("_command"))
    with _sync_controls(root):
        report = run_batch(manifest, home, root, seed=seed, log=log, online=False,
                           refresh=any(k.startswith("steam.") for k in changed), force_tag="")
    if "progress" in report:
        q = report["progress"]
        if q["state"] in ("paused", "stopped"):
            _record(root, if_active=info, state=q["state"], reason=q.get("reason"))
        _record(root, pending_run_id=q.get("run_id"), _claiming=False)
        return
    path = viewer.export_report(root, report)
    failed = len(report.get("failed_tasks", {}))
    _record(root, _completed=signature, last_run_id=report["run_id"], pending_run_id=None, _claiming=False,
            last_summary=report.get("summary"), failed_tasks=failed, viewer=str(path),
            _report_sha256=_file_hash(path.parent / "report.json"))
    log(f"批次 {report['run_id']} 完成，已隔离 {failed} 项失败任务。报告位于 {path}")


def _loop(root, manifest, home, seed, log, online, interval, cycles):
    code = code_identity()
    count, due = 0, 0.0
    # A fresh user invocation is an explicit restart. A live paused worker is
    # protected by the process lock and resumes only on a separate command.
    previous, pending = _record(root), _pending(root)
    owner = digest([os.path.normcase(str(manifest)), os.path.normcase(str(home)), seed])
    if pending:
        if not _owns(root, previous, pending):
            raise ValueError("已有独立批次未完成。请先用 kards_batch.py resume 恢复原任务。")
        if previous.get("_owner", owner) != owner or previous.get("seed") != seed:
            raise ValueError(f"待恢复的前台任务使用其他路径或种子。请按原路径和 --seed {previous.get('seed')} 启动。")
    info = _record(root, phase="starting", state="active", reason=None,
                   next_check=None, online=online, interval=interval, seed=seed,
                   _owner=owner, pending_run_id=pending, _claiming=False, _settings_id=_settings_id(root))
    command = info.get("_command")
    while cycles is None or count < cycles:
        info = _record(root)
        if info["state"] == "stopped":
            break
        if info["state"] == "paused":
            if info["phase"] != "paused":
                _record(root, phase="paused", next_check=None)
            if cycles is not None:
                break
            time.sleep(POLL)
            continue
        if command != info.get("_command"):
            command, due = info.get("_command"), 0.0
        delay = due - time.monotonic()
        if delay > 0:
            time.sleep(min(delay, POLL))
            continue
        count += 1
        info = _record(root, phase="checking", checks=info["checks"]+1, last_check=time.time(), next_check=None)
        error = None
        try:
            _check(root, manifest, home, seed, online, code, log, info)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:1000]
            if error != info["last_error"]:
                log("检查未通过，保留之前的结果。" + error)
        due = time.monotonic() + interval
        _record(root, phase="error" if error else "waiting", last_error=error,
                next_check=time.time()+interval)


def watch(manifest=STEAM, home=HOME, data=DATA, *, seed=SEED, log=None,
          online=False, interval=300, cycles=None):
    """Poll the local installation while this foreground process remains open.

    cycles is the number of checks in this invocation, not the number of
    expensive batches. A completed, unchanged snapshot is reused.
    """
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("需要无符号 64 位随机种子")
    if cycles is not None and (type(cycles) is not int or cycles < 1):
        raise ValueError("检查轮数必须为正整数")
    if (type(interval) not in (int, float) or not math.isfinite(interval)
            or interval < 0 or (cycles is None and interval < 1)):
        raise ValueError("检查间隔无效，持续运行时至少为 1 秒")
    manifest, home = _local(manifest), _local(home)
    root = _directory(data, manifest, home)
    root.mkdir(parents=True, exist_ok=True)
    with _runner_lock(root / LOCK):
        try:
            _loop(root, manifest, home, seed, log or (lambda _: None), online is True, interval, cycles)
        except KeyboardInterrupt:
            _record(root, phase="interrupted", next_check=None)
            raise
        else:
            final = _record(root)
            phase = "error" if final.get("last_error") else "finished"
            _record(root, next_check=None, phase=phase if final["state"] == "active" else final["state"])
    return control(root, "status")
