"""Single-process account reservations shared by AFK, scripts and interactive changes."""

import inspect
import threading
from contextlib import contextmanager
from functools import wraps

from fastapi import HTTPException

_lock = threading.RLock()
_owners: dict[str, str] = {}


def reserve(account_id: str, owner: str) -> bool:
    with _lock:
        if account_id in _owners:
            return False
        _owners[account_id] = owner
        return True


def release(account_id: str) -> None:
    with _lock:
        _owners.pop(account_id, None)


def occupied():
    with _lock:
        return _owners.copy()


@contextmanager
def exclusive(account_id: str):
    if not reserve(account_id, "账号操作"):
        raise HTTPException(409, "账号正在挂机或执行其他任务，请稍后重试")
    try:
        yield
    finally:
        release(account_id)


def guarded(fn):
    @wraps(fn)
    async def wrapped(account_id: str, *args, **kwargs):
        with exclusive(account_id):
            return await fn(account_id, *args, **kwargs)

    wrapped.__signature__ = inspect.signature(fn, eval_str=True)
    return wrapped
