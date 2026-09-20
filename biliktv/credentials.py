"""Native macOS Keychain and Linux Secret Service storage, also used by the bridge."""

import hashlib
import importlib
from pathlib import Path
import sys


_PLATFORM = sys.platform
_MAX_SECRET = 1024 * 1024


class CredentialStoreError(RuntimeError):
    """The native user credential store is unavailable or locked."""


# Select an OS-backed implementation explicitly, bypassing configured fallback plugins.
def _backend():
    module = {'darwin': 'keyring.backends.macOS', 'linux': 'keyring.backends.SecretService'}.get(_PLATFORM)
    if not module:
        raise CredentialStoreError('此平台没有可用的系统凭据存储')
    try:
        backend = importlib.import_module(module).Keyring()
        if backend.priority <= 0:
            raise CredentialStoreError('系统凭据存储不可用')
        return backend
    except Exception:
        raise CredentialStoreError('请安装 keyring 并解锁系统钥匙串；Linux 需要运行 Secret Service') from None


# Scope each secret to its purpose and local workspace without exposing paths as labels.
def secret_key(kind: str, path) -> str:
    if kind not in ('cookies', 'lyrics-api'):
        raise ValueError('Unknown credential purpose')
    return kind + ':' + hashlib.sha256(str(Path(path).resolve()).encode('utf-8')).hexdigest()


# Read, replace or remove one credential; failures never fall back to a file.
def secret(operation: str, kind: str, path, value: str = '') -> str:
    if operation not in ('get', 'set', 'delete') or not isinstance(value, str) or len(value.encode('utf-8')) > _MAX_SECRET:
        raise ValueError('Invalid credential request')
    account = secret_key(kind, path)
    backend = _backend()
    try:
        if operation == 'get':
            return backend.get_password('BiliKTV', account) or ''
        if operation == 'set':
            backend.set_password('BiliKTV', account, value)
        elif backend.get_password('BiliKTV', account) is not None:
            backend.delete_password('BiliKTV', account)
        return ''
    except Exception:
        raise CredentialStoreError('无法访问系统凭据存储，请解锁系统钥匙串后重试') from None


# Exchange secrets with the .NET bridge over its private standard-input/output pipes.
def main() -> int:
    try:
        if len(sys.argv) != 4:
            raise ValueError('Invalid credential command')
        operation, kind, path = sys.argv[1:]
        data = sys.stdin.buffer.read(_MAX_SECRET + 1) if operation == 'set' else b''
        if len(data) > _MAX_SECRET:
            raise ValueError('Credential too large')
        result = secret(operation, kind, path, data.decode('utf-8'))
        sys.stdout.buffer.write(result.encode('utf-8'))
        return 0
    except Exception:
        sys.stderr.write('Secure credential storage is unavailable.\n')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
