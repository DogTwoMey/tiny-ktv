"""Download only model weights, never user media. Atomic promotion + SHA-256 checks."""
import hashlib
from pathlib import Path
import requests


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_file(path, url, size, digest):
    path = Path(path)
    if path.exists() and path.stat().st_size == size and sha256(path) == digest:
        return
    partial = path.with_suffix(path.suffix + ".part")
    start = partial.stat().st_size if partial.exists() else 0
    if start > size:
        partial.unlink()
        start = 0
    if start < size:
        with requests.get(url, headers={"Range": f"bytes={start}-"} if start else {},
                          stream=True, timeout=(20, 60)) as response:
            response.raise_for_status()
            if start and response.status_code == 206:
                if response.headers.get("Content-Range") != f"bytes {start}-{size-1}/{size}":
                    raise RuntimeError("模型下载范围校验失败")
                mode = "ab"
            else:
                mode = "wb"
            with partial.open(mode) as output:
                for block in response.iter_content(262144):
                    output.write(block)
    if partial.stat().st_size != size or sha256(partial) != digest:
        partial.unlink(missing_ok=True)
        raise RuntimeError("模型完整性校验失败，请重试下载")
    partial.replace(path)
