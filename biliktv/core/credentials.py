"""Cross-platform OS credential storage (Windows DPAPI, macOS Keychain, Linux Secret Service)."""
import ctypes
from ctypes import wintypes
import hashlib
import importlib
import os
from pathlib import Path
import sys

_PLATFORM = sys.platform
_MAX_SECRET = 1024 * 1024
_PURPOSES = ("cookies", "lyrics-api")


class CredentialStoreError(RuntimeError):
    """The native user credential store is unavailable or locked."""


# region Windows DPAPI
# Encrypt or decrypt bytes with the current Windows user's DPAPI key.
def protect(data: bytes, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        raise CredentialStoreError("此平台不支持 Windows DPAPI")

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise CredentialStoreError("凭据加解密失败，请使用保存时的 Windows 账户")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)
# endregion


# region POSIX Keyring
# Select an OS-backed keyring explicitly without third-party fallback plugins.
def _backend():
    module = {"darwin": "keyring.backends.macOS", "linux": "keyring.backends.SecretService"}.get(_PLATFORM)
    if not module:
        raise CredentialStoreError("此平台没有可用的系统凭据存储")
    try:
        backend = importlib.import_module(module).Keyring()
        if backend.priority <= 0:
            raise CredentialStoreError("系统凭据存储不可用")
        return backend
    except Exception:
        raise CredentialStoreError("请安装 keyring 并解锁系统钥匙串；Linux 需要运行 Secret Service") from None


# Scope each secret to its purpose and workspace digest without exposing paths as labels.
def secret_key(kind: str, path: str | Path) -> str:
    if kind not in _PURPOSES:
        raise ValueError("Unknown credential purpose")
    return kind + ":" + hashlib.sha256(str(Path(path).resolve()).encode("utf-8")).hexdigest()


# Read, replace, or remove one credential in the native OS store.
def secret(operation: str, kind: str, path: str | Path, value: str = "") -> str:
    if operation not in ("get", "set", "delete") or not isinstance(value, str) or len(value.encode("utf-8")) > _MAX_SECRET:
        raise ValueError("Invalid credential request")
    account = secret_key(kind, path)
    backend = _backend()
    try:
        if operation == "get":
            return backend.get_password("BiliKTV", account) or ""
        if operation == "set":
            backend.set_password("BiliKTV", account, value)
        elif backend.get_password("BiliKTV", account) is not None:
            backend.delete_password("BiliKTV", account)
        return ""
    except Exception:
        raise CredentialStoreError("无法访问系统凭据存储，请解锁系统钥匙串后重试") from None
# endregion


# region Subprocess pipe CLI
# Exchange secrets with isolated child helpers over private stdin/stdout pipes.
def main() -> int:
    try:
        if len(sys.argv) != 4:
            raise ValueError("Invalid credential command")
        operation, kind, path = sys.argv[1:]
        data = sys.stdin.buffer.read(_MAX_SECRET + 1) if operation == "set" else b""
        if len(data) > _MAX_SECRET:
            raise ValueError("Credential too large")
        result = secret(operation, kind, path, data.decode("utf-8"))
        sys.stdout.buffer.write(result.encode("utf-8"))
        return 0
    except Exception:
        sys.stderr.write("Secure credential storage is unavailable.\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
# endregion
