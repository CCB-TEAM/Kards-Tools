"""Local, resumable work queue. One callback runner per database and run ID.

Each completed callback and its JSON result commit in the same transaction.
A process killed mid-callback can repeat that callback, so handlers must be
pure or idempotent. No external job scheduler, service or network is required.
"""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time


class BusyError(RuntimeError):
    """The run already has a worker. Status and controls remain available."""


class RetryableError(RuntimeError):
    """A transient callback failure that can be retried."""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA foreign_keys=ON")
    return db


@contextmanager
def _transaction(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


@contextmanager
def _runner_lock(path):
    # A real OS lock is released on process death. A stale lock file by itself
    # never prevents recovery, and a slow callback cannot outlive a time lease.
    if os.name == "nt":
        import msvcrt
    else:
        import fcntl
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BusyError("此批次已有执行器，请查看进度或暂停现有任务") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def _thermal_zone():
    """Best-effort Windows thermal-zone reading, not a CPU/GPU core sensor."""
    if os.name != "nt":
        return None

    class Value(ct.Structure):
        _fields_ = [("status", ct.c_ulong), ("value", ct.c_double)]

    class Counter(ct.Structure):
        _fields_ = [("name", ct.c_void_p), ("reading", Value)]

    pdh = ct.WinDLL("pdh.dll")
    handle, counter = ct.c_void_p(), ct.c_void_p()
    if pdh.PdhOpenQueryW(None, 0, ct.byref(handle)):
        return None
    try:
        path = r"\Thermal Zone Information(*)\Temperature"
        if pdh.PdhAddEnglishCounterW(handle, path, 0, ct.byref(counter)) or pdh.PdhCollectQueryData(handle):
            return None
        size, count = ct.c_ulong(), ct.c_ulong()
        args = (counter, 0x200, ct.byref(size), ct.byref(count))  # PDH_FMT_DOUBLE
        pdh.PdhGetFormattedCounterArrayW(*args, None)
        if not 0 < size.value < 1_000_000:
            return None
        buffer = ct.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(*args, buffer) or ct.sizeof(Counter) * count.value > len(buffer):
            return None
        readings = (row.reading for row in (Counter * count.value).from_buffer(buffer))
        return max((r.value - 273.15 for r in readings if r.status in (0, 1) and 220 < r.value < 450),
                   default=None)
    finally:
        pdh.PdhCloseQuery(handle)


def resource_check(path, *, memory_mb=256, disk_mb=128):
    """Return a pause reason at a job boundary, or None when work can continue."""
    if shutil.disk_usage(path).free < disk_mb * 1024**2:
        return f"任务目录磁盘空间低于 {disk_mb} MiB"
    if os.name == "nt":
        # MEMORYSTATUSEX has two DWORDs followed by seven ULONGLONGs.
        memory = (ct.c_ulonglong * 8)()
        memory[0] = ct.sizeof(memory)
        if ct.windll.kernel32.GlobalMemoryStatusEx(ct.byref(memory)) and memory[2] < memory_mb * 1024**2:
            return f"可用物理内存低于 {memory_mb} MiB"
        try:
            temp = _thermal_zone()
        except (OSError, AttributeError):
            temp = None
        if temp is not None and temp >= 85:
            return f"系统温区达到 {temp:.1f} °C，降温后可恢复"
    return None


class JobQueue:
    """Use one object per thread. Controllers may open the same path independently."""

    def __init__(self, db_path, run_id):
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("批次编号不能为空")
        self.run_id = run_id
        path = Path(db_path).resolve()
        self.directory = path.parent
        key = hashlib.sha256(run_id.encode()).hexdigest()[:20]
        self.lock = path.with_name(f"{path.name}.{key}.lock")
        self.db = _connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS jj_runs(
              run_id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'active', reason TEXT);
            CREATE TABLE IF NOT EXISTS jj_jobs(
              seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES jj_runs(run_id),
              key TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
              attempts INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
              result TEXT, error TEXT, ready_at REAL NOT NULL DEFAULT 0, updated REAL NOT NULL,
              UNIQUE(run_id, key));
            CREATE INDEX IF NOT EXISTS jj_pending ON jj_jobs(run_id, status, ready_at, seq);
            CREATE TABLE IF NOT EXISTS jj_errors(
              seq INTEGER NOT NULL REFERENCES jj_jobs(seq), attempt INTEGER NOT NULL,
              message TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(seq, attempt));
        """)
        self.db.execute("INSERT OR IGNORE INTO jj_runs(run_id) VALUES (?)", (run_id,))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.db.close()

    def enqueue(self, tasks):
        """Atomically add a mapping of stable task keys to JSON inputs."""
        count = 0
        with _transaction(self.db):
            for key, value in tasks.items():
                if not isinstance(key, str) or not key:
                    raise ValueError("任务编号不能为空")
                payload = _json(value)
                cursor = self.db.execute(
                    "INSERT INTO jj_jobs(run_id,key,payload,updated) VALUES (?,?,?,?) "
                    "ON CONFLICT(run_id,key) DO NOTHING", (self.run_id, key, payload, time.time()))
                if cursor.rowcount:
                    count += 1
                else:
                    old = self.db.execute("SELECT payload FROM jj_jobs WHERE run_id=? AND key=?",
                                          (self.run_id, key)).fetchone()
                    if old["payload"] != payload:
                        raise ValueError(f"任务 {key} 的输入已变化，请使用新批次编号")
        return count

    def _control(self, state, reason=None):
        self.db.execute("UPDATE jj_runs SET state=?, reason=? WHERE run_id=?", (state, reason, self.run_id))

    def pause(self, reason="手动暂停"):
        self._control("paused", reason)

    def resume(self):
        self._control("active")

    def stop(self):
        self._control("stopped", "手动停止，已保留进度")

    def retry_failed(self):
        return self.db.execute(
            "UPDATE jj_jobs SET status='pending', failures=0, ready_at=0, updated=? "
            "WHERE run_id=? AND status='failed'", (time.time(), self.run_id)).rowcount

    def status(self):
        data = dict(self.db.execute("""
            SELECT r.run_id, state, reason, COUNT(j.seq) AS total,
              COUNT(*) FILTER (WHERE status='pending') AS pending,
              COUNT(*) FILTER (WHERE status='running') AS running,
              COUNT(*) FILTER (WHERE status='done') AS done,
              COUNT(*) FILTER (WHERE status='failed') AS failed
            FROM jj_runs r LEFT JOIN jj_jobs j USING(run_id) WHERE r.run_id=?
        """, (self.run_id,)).fetchone())
        data["complete"] = bool(data["total"]) and not (data["running"] or data["pending"])
        return data

    def rows(self):
        return list(self.iter_rows())

    def iter_rows(self, *, prefixes=(), exclude=(), payload=True):
        """Stream only the current phase. Prefixes are literal, not SQL patterns."""
        conditions, args = ["run_id=?"], [self.run_id]
        for items, op in ((prefixes, ""), (exclude, "NOT ")):
            if items:
                conditions.append(op + "(" + " OR ".join("instr(key, ?)=1" for _ in items) + ")")
                args.extend(items)
        fields = ("payload," if payload else "") + "key,status,result,error,attempts,updated"
        sql = f"SELECT {fields} FROM jj_jobs WHERE {' AND '.join(conditions)} ORDER BY seq"
        for row in self.db.execute(sql, args):
            item = dict(row)
            if payload:
                item["payload"] = json.loads(item["payload"])
            if item["result"] is not None:
                item["result"] = json.loads(item["result"])
            yield item

    def reserve_for_report(self):
        total = self.db.execute("SELECT COALESCE(SUM(length(CAST(result AS BLOB))),0) "
                                "FROM jj_jobs WHERE run_id=?", (self.run_id,)).fetchone()[0]
        mb = (total + 1024**2-1) // 1024**2
        reason = resource_check(self.directory, memory_mb=max(512, 13 * mb + 128), disk_mb=max(256, 3 * mb + 64))
        if reason:
            self.db.execute("UPDATE jj_runs SET state='paused', reason=? WHERE run_id=? AND state='active'",
                            (reason, self.run_id))
        return self.status()

    def errors(self):
        return [dict(row) for row in self.db.execute(
            "SELECT key, attempt, message, at FROM jj_errors JOIN jj_jobs USING(seq) "
            "WHERE run_id=? ORDER BY at, seq", (self.run_id,))]

    def _recover(self):
        self.db.execute("UPDATE jj_jobs SET status='pending', ready_at=0, updated=? "
                        "WHERE run_id=? AND status='running'", (time.time(), self.run_id))

    def _claim(self):
        with _transaction(self.db):
            row = self.db.execute("""
                SELECT j.* FROM jj_jobs j JOIN jj_runs r USING(run_id)
                WHERE j.run_id=? AND r.state='active' AND j.status='pending'
                ORDER BY ready_at, seq LIMIT 1
            """, (self.run_id,)).fetchone()
            if row and row["ready_at"] <= time.time():
                self.db.execute("UPDATE jj_jobs SET status='running', attempts=attempts+1, updated=? "
                                "WHERE seq=?", (time.time(), row["seq"]))
                return row, 0
            return None, max(0.001, row["ready_at"] - time.time()) if row else 0

    def _fail(self, row, exc, retries):
        error = f"{type(exc).__name__}: {exc}"[:2000]
        retry = isinstance(exc, (OSError, RetryableError)) and row["failures"] < retries
        now = time.time()
        delay = .1 * 2 ** min(row["failures"], 4)
        with _transaction(self.db):
            self.db.execute("INSERT INTO jj_errors VALUES(?,?,?,?)",
                            (row["seq"], row["attempts"] + 1, error, now))
            self.db.execute("UPDATE jj_jobs SET status=?, failures=failures+1, error=?, ready_at=?, "
                            "updated=? WHERE seq=?", ("pending" if retry else "failed", error,
                                                      now + delay if retry else 0, now, row["seq"]))

    def _settle(self, row, resolve, retries):
        try:
            result = resolve()
        except Exception as exc:
            self._fail(row, exc, retries)
        else:
            self.db.execute("UPDATE jj_jobs SET status='done', result=?, error=NULL, updated=? "
                            "WHERE seq=?", (result, time.time(), row["seq"]))

    def run(self, handler, *, limit=None, retries=2, guard=None, workers=1):
        """Run ready tasks, checking controls between callbacks. Limit counts attempts.

        An optional guard() can return an additional resource pause reason.
        Reopening a stopped batch requires resume() before run().
        With workers > 1 only thread-safe callbacks run in the pool. Claims,
        controls and commits stay on the caller thread. No speculative backlog.
        """
        if (limit is not None and (type(limit) is not int or limit < 0)
                or type(retries) is not int or retries < 0):
            raise ValueError("次数须为非负整数")
        if type(workers) is not int or not 1 <= workers <= 8:
            raise ValueError("并发数须为 1 到 8 的整数")
        with _runner_lock(self.lock):
            self._recover()
            executor = (ThreadPoolExecutor(workers, thread_name_prefix="KardsJJ-task")
                        if workers > 1 else nullcontext())
            try:
                with executor as pool:
                    calls = self._dispatch(handler, pool, workers, limit, retries, guard)
            except BaseException:
                # Do not requeue work while a callback may still be executing.
                self._recover()
                raise
            return dict(self.status(), attempts_this_run=calls)

    def _dispatch(self, handler, pool, workers, limit, retries, guard):
        def invoke(key, payload):
            return _json(handler(key, json.loads(payload)))

        running = {}
        checks_due = calls = 0
        halt, interrupted = False, None
        while True:
            delay = 0
            try:
                while not halt and len(running) < workers and (limit is None or calls < limit):
                    # Concurrent jobs may each spawn a new kernel process. Check
                    # resource headroom before launching another one.
                    if pool or time.monotonic() >= checks_due:
                        progress = self.status()
                        if progress["state"] != "active":
                            halt = True
                            break
                        if not progress["pending"]:
                            break
                        reason = resource_check(self.directory) or (guard and guard())
                        if reason:
                            self.db.execute("UPDATE jj_runs SET state='paused', reason=? "
                                            "WHERE run_id=? AND state='active'", (str(reason), self.run_id))
                            halt = True
                            break
                        checks_due = time.monotonic() + 5
                    row, delay = self._claim()
                    if row is None:
                        break
                    calls += 1
                    if pool:
                        future = pool.submit(invoke, row["key"], row["payload"])
                        running[future] = row
                    else:
                        self._settle(row, lambda: invoke(row["key"], row["payload"]), retries)
                if running:
                    # A delayed retry can become runnable while other jobs are busy.
                    ready, _ = wait(running, timeout=delay or None, return_when=FIRST_COMPLETED)
                    for future in ready:
                        self._settle(running.pop(future), future.result, retries)
                elif delay:
                    time.sleep(min(delay, .1))
                else:
                    break
            except BaseException as exc:
                # Ctrl+C also drains the other in-flight results. The interrupted
                # row remains running until the outer recovery step.
                interrupted, halt = interrupted or exc, True
        if interrupted is not None:
            raise interrupted
        return calls
