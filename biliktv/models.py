"""Download only model weights, never user media. Atomic promotion + SHA-256 checks."""
import hashlib
import errno
import os
import time
from contextlib import contextmanager
from pathlib import Path
import requests


def sha256(path, check=lambda: None):
    """Hash a local file while allowing a download task to stop."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            check()
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def model_lock(path, check=lambda: None):
    """Serialize writers across the server, inference children and pack tools."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + '.lock')
    if any(item.is_symlink() for item in (path, lock, path.with_suffix(path.suffix + '.part'))):
        raise ValueError('模型文件不能使用符号链接')
    with lock.open('a+b') as handle:
        if not lock.stat().st_size:
            handle.write(b'0')
            handle.flush()
        while True:
            check()
            handle.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                time.sleep(.1)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def ensure_file(path, url, size, digest, *, progress=lambda *_: None, check=lambda: None):
    """Resume, verify and atomically install one pinned model file."""
    path = Path(path)
    progress(0, size, 'waiting')
    with model_lock(path, check):
        _download(path, url, size, digest, progress, check)


def _download(path, url, size, digest, progress, check):
    progress(0, size, 'verifying')
    if path.exists() and path.stat().st_size == size and sha256(path, check) == digest:
        progress(size, size, 'ready')
        return
    partial = path.with_suffix(path.suffix + ".part")
    start = partial.stat().st_size if partial.exists() else 0
    if start > size:
        partial.unlink()
        start = 0
    if start < size:
        check()
        progress(start, size, 'downloading')
        with requests.get(url, headers={"Range": f"bytes={start}-"} if start else {},
                          stream=True, timeout=(10, 10)) as response:
            response.raise_for_status()
            if start and response.status_code == 206:
                if response.headers.get("Content-Range") != f"bytes {start}-{size-1}/{size}":
                    raise RuntimeError("模型下载范围校验失败")
                mode = "ab"
            else:
                mode = "wb"
                start = 0
            with partial.open(mode) as output:
                for block in response.iter_content(262144):
                    check()
                    if start + len(block) > size:
                        raise RuntimeError("模型下载超过预期大小")
                    output.write(block)
                    start += len(block)
                    progress(start, size, 'downloading')
    check()
    progress(size, size, 'verifying')
    if partial.stat().st_size != size or sha256(partial, check) != digest:
        partial.unlink(missing_ok=True)
        raise RuntimeError("模型完整性校验失败，请重试下载")
    check()
    partial.replace(path)
    progress(size, size, 'ready')
