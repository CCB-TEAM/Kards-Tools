from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timezone
import os
from pathlib import Path
import threading
import uuid

from .crypto import decrypt_json, encrypt_json, hash_device_id, mask_device_id
from .models import (
    PublicAccount,
    PublicBackup,
    RegistryBackup,
    StoredAccount,
    VaultData,
)

MAX_BACKUPS = 50
vault_lock = threading.RLock()


def get_data_dir() -> Path:
    env_dir = os.environ.get("KARDS_TOOLS_DATA_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    return (Path.cwd() / "data").resolve()


def _vault_path(data_dir: Path) -> Path:
    return data_dir / "vault.enc.json"


def load_vault(data_dir: Path | None = None) -> VaultData:
    target_dir = data_dir or get_data_dir()
    path = _vault_path(target_dir)
    if not path.exists():
        empty = VaultData()
        empty._snapshot = empty.model_dump()
        return empty
    raw = path.read_text(encoding="utf-8")
    parsed = decrypt_json(target_dir, raw)
    vault = VaultData.model_validate(parsed)
    if vault.settings.build == "Kards 1.61.27589.launcher":
        vault.settings.build = "Kards 1.62.28752.launcher"
    vault._snapshot = vault.model_dump()
    vault._revision = hashlib.sha256(raw.encode()).digest()
    return vault


def save_vault(vault: VaultData, data_dir: Path | None = None) -> None:
    target_dir = data_dir or get_data_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = _vault_path(target_dir)
    with vault_lock:
        # Requests can hold a vault snapshot across network awaits. Only apply
        # changed fields to the latest revision, never revive a deleted ID.
        data = vault.model_dump()
        before = vault._snapshot
        revision = hashlib.sha256(path.read_bytes()).digest() if path.exists() else None
        if before is not None and revision != vault._revision:
            if revision is None:
                raise RuntimeError("账号库已被移除，请重新载入")
            latest = load_vault(target_dir).model_dump()
            for section in ("accounts", "backups"):
                old = {a["id"]:a for a in before[section]}
                new = {a["id"]:a for a in data[section]}
                merged = [a for key,a in new.items() if key not in old]
                for entry in latest[section]:
                    key = entry["id"]
                    if key not in old:
                        if key not in new:
                            merged.append(entry)
                    elif key in new:
                        entry.update({k:v for k,v in new[key].items() if v != old[key].get(k)})
                        merged.append(entry)
                latest[section] = merged if section=="accounts" else merged[:MAX_BACKUPS]
            latest["settings"].update({k:v for k,v in data["settings"].items() if v!=before["settings"].get(k)})
            data = latest
        tmp_path = target_dir / "vault.enc.json.tmp"
        encrypted = encrypt_json(target_dir, data)
        tmp_path.write_text(encrypted, encoding="utf-8")
        os.replace(tmp_path, path)
        vault._snapshot = vault.model_dump()
        vault._revision = hashlib.sha256(encrypted.encode()).digest() if vault._snapshot == data else None


def to_public_account(
    account: StoredAccount,
    active_device_id: str | None,
    active_device_password: str | None,
) -> PublicAccount:
    is_active = bool(
        active_device_id
        and active_device_password
        and account.device_id == active_device_id
        and account.device_password == active_device_password
    )
    return PublicAccount(
        id=account.id,
        alias=account.alias,
        note=account.note,
        tags=account.tags,
        device_id_masked=mask_device_id(account.device_id),
        device_id_hash=hash_device_id(account.device_id),
        has_password=bool(account.device_password),
        is_active=is_active,
        created_at=account.created_at,
        updated_at=account.updated_at,
        last_switched_at=account.last_switched_at,
        profile=account.profile,
    )


def to_public_backup(backup: RegistryBackup) -> PublicBackup:
    return PublicBackup(
        id=backup.id,
        created_at=backup.created_at,
        reason=backup.reason,
        device_id_masked=mask_device_id(backup.device_id),
        account_alias=backup.account_alias,
    )


def add_backup_record(
    vault: VaultData,
    device_id: str,
    device_password: str,
    reason: str,
) -> RegistryBackup:
    matched = next(
        (
            a
            for a in vault.accounts
            if a.device_id == device_id and a.device_password == device_password
        ),
        None,
    )
    record = RegistryBackup(
        id=str(uuid.uuid4()),
        created_at=datetime.now(timezone.utc).isoformat(),
        reason=reason,
        device_id=device_id,
        device_password=device_password,
        account_alias=matched.alias if matched else None,
    )
    vault.backups.insert(0, record)
    if len(vault.backups) > MAX_BACKUPS:
        vault.backups = vault.backups[:MAX_BACKUPS]
    return record


def generate_device_credentials() -> tuple[str, str]:
    uid = uuid.uuid4().hex.upper()
    device_id = f"device:Windows-{uid}"
    device_password = base64.urlsafe_b64encode(os.urandom(24)).decode("ascii").rstrip("=")
    return device_id, device_password
