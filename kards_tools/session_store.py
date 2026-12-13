from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

from .crypto import decrypt_json, encrypt_json
from .models import AccountProfile
from .vault import get_data_dir

EXPIRY_SAFETY_MARGIN_SECONDS = 60
DEFAULT_SESSION_TTL_SECONDS = 23 * 3600

_store_lock = threading.Lock()
_loaded_dir: Path | None = None
# In-memory map: device_id -> {"jwt": str, "exp": float, "profile": dict}
_sessions: dict[str, dict[str, Any]] = {}


def _sessions_path(data_dir: Path) -> Path:
    return data_dir / "sessions.enc.json"


def _extract_jwt_exp(jwt: str) -> float:
    """Decode JWT payload `exp` claim without verification; fallback to +23h."""
    try:
        parts = jwt.split(".")
        if len(parts) >= 2:
            b64 = parts[1]
            padding = "=" * (-len(b64) % 4)
            payload = json.loads(base64.urlsafe_b64decode(b64 + padding).decode("utf-8"))
            exp = payload.get("exp")
            if isinstance(exp, (int, float)) and exp > 0:
                return float(exp)
    except Exception:
        pass
    return time.time() + DEFAULT_SESSION_TTL_SECONDS


def _ensure_loaded_unlocked() -> tuple[Path, dict[str, dict[str, Any]]]:
    global _loaded_dir, _sessions
    data_dir = get_data_dir()
    if _loaded_dir == data_dir:
        return data_dir, _sessions

    path = _sessions_path(data_dir)
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8")
            parsed = decrypt_json(data_dir, raw)
            if isinstance(parsed, dict):
                _sessions = {
                    str(k): v
                    for k, v in parsed.items()
                    if isinstance(v, dict) and isinstance(v.get("jwt"), str)
                }
            else:
                _sessions = {}
        except Exception:
            _sessions = {}
    else:
        _sessions = {}

    _loaded_dir = data_dir
    return data_dir, _sessions


def _persist_unlocked(data_dir: Path, sessions: dict[str, dict[str, Any]]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = _sessions_path(data_dir)
    tmp_path = data_dir / "sessions.enc.json.tmp"
    encrypted = encrypt_json(data_dir, sessions)
    tmp_path.write_text(encrypted, encoding="utf-8")
    os.replace(tmp_path, path)


def get_saved_session(device_id: str) -> tuple[str, AccountProfile] | None:
    key = device_id.strip()
    now = time.time()
    with _store_lock:
        data_dir, sessions = _ensure_loaded_unlocked()
        entry = sessions.get(key)
        if not entry:
            return None
        exp = float(entry.get("exp") or 0)
        if now >= exp - EXPIRY_SAFETY_MARGIN_SECONDS:
            sessions.pop(key, None)
            try:
                _persist_unlocked(data_dir, sessions)
            except Exception:
                pass
            return None
        try:
            profile = AccountProfile.model_validate(entry["profile"])
            return str(entry["jwt"]), profile
        except Exception:
            sessions.pop(key, None)
            return None


def save_session(device_id: str, jwt: str, profile: AccountProfile) -> None:
    key = device_id.strip()
    exp = _extract_jwt_exp(jwt)
    with _store_lock:
        data_dir, sessions = _ensure_loaded_unlocked()
        sessions[key] = {
            "jwt": jwt,
            "exp": exp,
            "profile": profile.model_dump(by_alias=False),
        }
        _persist_unlocked(data_dir, sessions)


def update_saved_profile(device_id: str, profile: AccountProfile) -> None:
    key = device_id.strip()
    with _store_lock:
        data_dir, sessions = _ensure_loaded_unlocked()
        entry = sessions.get(key)
        if not entry:
            return
        entry["profile"] = profile.model_dump(by_alias=False)
        _persist_unlocked(data_dir, sessions)


def clear_saved_session(device_id: str | None = None) -> None:
    with _store_lock:
        data_dir, sessions = _ensure_loaded_unlocked()
        if device_id is None:
            if not sessions:
                return
            sessions.clear()
        else:
            if device_id.strip() not in sessions:
                return
            sessions.pop(device_id.strip(), None)
        _persist_unlocked(data_dir, sessions)
