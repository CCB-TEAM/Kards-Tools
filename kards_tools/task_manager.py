from __future__ import annotations

import asyncio
import time
from .coordination import reserve, release

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
from typing import Any
import uuid

from .vault import get_data_dir

MAX_HISTORY_TASKS = 50
_slots = threading.BoundedSemaphore(12)

_tasks_lock = threading.Lock()
_tasks_cache: list[dict[str, Any]] | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _history_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_data_dir()) / "history.json"


def _load_history_unlocked() -> list[dict[str, Any]]:
    global _tasks_cache
    if _tasks_cache is not None:
        return _tasks_cache
    path = _history_path()
    if not path.exists():
        _tasks_cache = []
        return _tasks_cache
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            # Any task that was running before a server restart becomes interrupted/error
            for item in raw:
                if isinstance(item, dict) and item.get("status") == "running":
                    item["status"] = "error"
                    item["currentText"] = "服务重启导致任务中断"
            _tasks_cache = raw[:MAX_HISTORY_TASKS]
        else:
            _tasks_cache = []
    except Exception:
        _tasks_cache = []
    return _tasks_cache


def _save_history_unlocked(tasks: list[dict[str, Any]]) -> None:
    path = _history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(tasks[:MAX_HISTORY_TASKS], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def list_tasks() -> dict[str, Any]:
    with _tasks_lock:
        tasks = _load_history_unlocked()
        snapshot = [dict(t, items=list(t.get("items", []))) for t in tasks]
    active = any(t.get("status") == "running" for t in snapshot)
    return {"active": active, "tasks": snapshot}


def get_task(task_id: str) -> dict[str, Any] | None:
    with _tasks_lock:
        tasks = _load_history_unlocked()
        for t in tasks:
            if t.get("id") == task_id:
                return dict(t, items=list(t.get("items", [])))
    return None


def clear_finished_tasks() -> None:
    with _tasks_lock:
        tasks = _load_history_unlocked()
        remaining = [t for t in tasks if t.get("status") == "running"]
        tasks[:] = remaining
        _save_history_unlocked(tasks)


def submit_multi_account_task(
    *,
    task_type: str,
    title: str,
    targets: list[Any],
    worker_coro_factory: Callable[[Any], Awaitable[dict[str, Any]]],
    on_all_complete: Callable[[list[dict[str, Any]]], None] | None = None,
) -> dict[str, Any]:
    """Bound parallel work and defer busy accounts."""
    task_id = str(uuid.uuid4())[:8]
    total = len(targets)
    task: dict[str, Any] = {
        "id": task_id,
        "type": task_type,
        "title": title,
        "status": "running" if total > 0 else "done",
        "total": total,
        "completed": 0,
        "succeeded": 0,
        "failed": 0,
        "percent": 0 if total > 0 else 100,
        "currentText": f"正在并发处理 {total} 个账号..." if total > 0 else "无可处理目标",
        "createdAt": _now_iso(),
        "finishedAt": None if total > 0 else _now_iso(),
        "items": [],
    }

    with _tasks_lock:
        tasks = _load_history_unlocked()
        tasks.insert(0, task)
        if len(tasks) > MAX_HISTORY_TASKS:
            del tasks[MAX_HISTORY_TASKS:]
        _save_history_unlocked(tasks)
        initial_copy = dict(task, items=[])

    if total == 0:
        return initial_copy

    results_by_idx: list[dict[str, Any] | None] = [None] * total

    def _run_one(idx: int, target: Any) -> None:
        alias = target[0] if isinstance(target, (tuple, list)) and len(target) > 0 else f"账号 {idx + 1}"
        try:
            res = asyncio.run(worker_coro_factory(target))
            raw_res = {"alias": alias, "ok": True, **res}
        except Exception as err:
            raw_res = {
                "alias": alias,
                "ok": False,
                "summary": "执行失败",
                "details": [],
                "error": str(err) or type(err).__name__,
            }

        public_res = {k: v for k, v in raw_res.items() if not k.startswith("_")}
        results_by_idx[idx] = raw_res
        finished_now = False
        raw_items: list[dict[str, Any]] = []

        with _tasks_lock:
            task["completed"] += 1
            if public_res.get("ok"):
                task["succeeded"] += 1
            else:
                task["failed"] += 1
            task["percent"] = round((task["completed"] / total) * 100)
            task["items"].append(public_res)
            task["currentText"] = f"已完成 {task['completed']}/{total} · 最近: {alias}"

            if task["completed"] >= total:
                finished_now = True
                raw_items = [r for r in results_by_idx if r is not None]
                task["items"] = [
                    {k: v for k, v in r.items() if not k.startswith("_")}
                    for r in raw_items
                ]
                if task["failed"] == 0:
                    task["status"] = "done"
                elif task["succeeded"] == 0:
                    task["status"] = "error"
                else:
                    task["status"] = "partial"
                task["finishedAt"] = _now_iso()
                task["currentText"] = (
                    f"全部完成：成功 {task['succeeded']}，失败 {task['failed']}"
                    if task["failed"] > 0
                    else f"全部完成：共 {task['succeeded']} 个账号"
                )
                _save_history_unlocked(_load_history_unlocked())

        if finished_now and on_all_complete is not None:
            try:
                on_all_complete(raw_items)
            except Exception:
                pass

    def run_reserved(idx, target, key):
        try:
            _run_one(idx, target)
        finally:
            release(key)
            _slots.release()

    def dispatch():
        pending = list(enumerate(targets))
        while pending:
            remaining = []
            for idx, target in pending:
                stored = target[3] if len(target) > 3 else None
                key = stored.id if stored else "local:" + target[1]
                _slots.acquire()
                if not reserve(key, task_type):
                    _slots.release()
                    remaining.append((idx, target))
                    continue
                threading.Thread(target=run_reserved, args=(idx, target, key), daemon=True).start()
            pending = remaining
            if pending:
                with _tasks_lock:
                    task["currentText"] = f"等待账号空闲 · {len(pending)} 个"
                time.sleep(1)

    threading.Thread(target=dispatch, daemon=True).start()
    return initial_copy
