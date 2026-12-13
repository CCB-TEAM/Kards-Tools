from __future__ import annotations

from typing import Any

try:
    import winreg
except ImportError:  # Linux / Android / non-Windows
    winreg = None  # type: ignore[assignment]

from .models import RegistrySnapshot

KARDS_REG_PATH = r"SOFTWARE\Kards"


def read_kards_registry() -> RegistrySnapshot:
    """Read device_id and device_password from HKCU\\SOFTWARE\\Kards."""
    if winreg is None:
        return RegistrySnapshot(exists=False, device_id=None, device_password=None)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KARDS_REG_PATH, 0, winreg.KEY_READ) as key:
            device_id = _read_str_value(key, "device_id")
            device_password = _read_str_value(key, "device_password")
            return RegistrySnapshot(
                exists=True,
                device_id=device_id,
                device_password=device_password,
            )
    except FileNotFoundError:
        return RegistrySnapshot(exists=False, device_id=None, device_password=None)


def _read_str_value(key: Any, name: str) -> str | None:
    try:
        value, _ = winreg.QueryValueEx(key, name)
        return str(value) if value is not None else None
    except FileNotFoundError:
        return None


def write_kards_registry(device_id: str, device_password: str) -> None:
    """Write device_id and device_password as REG_SZ to HKCU\\SOFTWARE\\Kards."""
    if winreg is None:
        raise RuntimeError("当前非 Windows 系统，不支持写入 KARDS 注册表")
    if not device_id.strip() or not device_password:
        raise ValueError("device_id 和 device_password 不能为空")

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        KARDS_REG_PATH,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, "device_id", 0, winreg.REG_SZ, device_id)
        winreg.SetValueEx(key, "device_password", 0, winreg.REG_SZ, device_password)
