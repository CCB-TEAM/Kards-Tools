from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

CRYPTPROTECT_UI_FORBIDDEN = 0x01
PORTABLE_KDF_ITERATIONS = 310_000

_cached_master_keys: dict[Path, bytes] = {}

if os.name == "nt":
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL

    _kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    _kernel32.LocalFree.restype = wintypes.HLOCAL

    def _to_blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array[ctypes.c_ubyte]]:
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        blob = _DATA_BLOB(cbData=len(data), pbData=buf)
        return blob, buf

    def dpapi_protect(raw_bytes: bytes) -> bytes:
        in_blob, _buf = _to_blob(raw_bytes)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "kards-tools",
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)

    def dpapi_unprotect(protected_bytes: bytes) -> bytes:
        in_blob, _buf = _to_blob(protected_bytes)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)
else:
    def dpapi_protect(raw_bytes: bytes) -> bytes:
        return raw_bytes

    def dpapi_unprotect(protected_bytes: bytes) -> bytes:
        return protected_bytes


def get_master_key(data_dir: Path) -> bytes:
    resolved = data_dir.resolve()
    if resolved in _cached_master_keys:
        return _cached_master_keys[resolved]

    resolved.mkdir(parents=True, exist_ok=True)
    key_path = resolved / "master.key"
    if key_path.exists():
        protected_b64 = key_path.read_text(encoding="utf-8").strip()
        if protected_b64:
            if protected_b64.startswith("raw:"):
                unwrapped = base64.b64decode(protected_b64[4:])
            else:
                unwrapped = dpapi_unprotect(base64.b64decode(protected_b64))
            if len(unwrapped) == 32:
                _cached_master_keys[resolved] = unwrapped
                return unwrapped

    fresh_key = os.urandom(32)
    if os.name == "nt":
        protected_b64 = base64.b64encode(dpapi_protect(fresh_key)).decode("ascii")
    else:
        protected_b64 = "raw:" + base64.b64encode(fresh_key).decode("ascii")
    tmp_path = resolved / "master.key.tmp"
    tmp_path.write_text(protected_b64, encoding="utf-8")
    if os.name != "nt":
        os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, key_path)
    _cached_master_keys[resolved] = fresh_key
    return fresh_key


def encrypt_json(data_dir: Path, payload: Any) -> str:
    key = get_master_key(data_dir)
    nonce = os.urandom(12)
    plaintext = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, None)
    envelope = {
        "v": 1,
        "alg": "aes-256-gcm",
        "iv": base64.b64encode(nonce).decode("ascii"),
        "data": base64.b64encode(ciphertext).decode("ascii"),
    }
    return json.dumps(envelope, indent=2, ensure_ascii=False)


def decrypt_json(data_dir: Path, raw_text: str) -> Any:
    key = get_master_key(data_dir)
    envelope = json.loads(raw_text)
    if envelope.get("v") != 1 or envelope.get("alg") != "aes-256-gcm":
        raise ValueError("Unsupported encrypted vault format")

    nonce = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["data"])
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, None)
    return json.loads(plaintext.decode("utf-8"))


def _derive_portable_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_portable_json(payload: Any, passphrase: str) -> str:
    if len(passphrase) < 4:
        raise ValueError("迁移密码长度至少需要 4 个字符")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_portable_key(passphrase, salt, PORTABLE_KDF_ITERATIONS)
    plaintext = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, None)
    envelope = {
        "v": 1,
        "kind": "kards-tools-portable-vault",
        "kdf": "pbkdf2-sha256",
        "iter": PORTABLE_KDF_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(nonce).decode("ascii"),
        "data": base64.b64encode(ciphertext).decode("ascii"),
    }
    return json.dumps(envelope, indent=2, ensure_ascii=False)


def decrypt_portable_json(raw_text: str, passphrase: str) -> Any:
    envelope = json.loads(raw_text)
    if envelope.get("v") != 1 or envelope.get("kind") != "kards-tools-portable-vault":
        raise ValueError("无效的迁移备份文件格式")
    iterations = int(envelope.get("iter") or PORTABLE_KDF_ITERATIONS)
    salt = base64.b64decode(envelope["salt"])
    nonce = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["data"])
    key = _derive_portable_key(passphrase, salt, iterations)
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, None)
    return json.loads(plaintext.decode("utf-8"))


def mask_device_id(device_id: str) -> str:
    trimmed = device_id.strip()
    if len(trimmed) <= 12:
        return trimmed[:4] + "****"
    return f"{trimmed[:14]}****{trimmed[-4:]}"


def hash_device_id(device_id: str) -> str:
    return hashlib.sha256(device_id.strip().encode("utf-8")).hexdigest()[:16]
