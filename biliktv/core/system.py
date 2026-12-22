"""Runtime diagnostics and recoverable storage maintenance."""
from collections import Counter
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import shutil
import stat
import time
import uuid
from pathlib import Path

import requests

from .. import USER_AGENT, __version__
from . import config
from .store import Conflict

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)


def check_windows_update(current: str) -> dict:
    repo = "DogTwoMey/tiny-ktv"
    with requests.get(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        auth=lambda req: req,  # NOTE: Keep proxy settings without sending credentials from .netrc.
        allow_redirects=False, timeout=(4, 8), stream=True,
    ) as response:
        if response.status_code != 200:
            raise ValueError("无法读取 GitHub 正式版")
        body = bytearray()
        for chunk in response.iter_content(65536):
            body.extend(chunk)
            if len(body) > 1024 * 1024:
                raise ValueError("发布信息过大")
    release = json.loads(body)
    if not isinstance(release, dict) or release.get("draft") is not False or release.get("prerelease") is not False:
        raise ValueError("不是正式版")
    tag = release.get("tag_name")
    part = r"(?:0|[1-9][0-9]{0,8})"
    if not isinstance(tag, str) or not re.fullmatch(rf"v{part}\.{part}\.{part}", tag):
        raise ValueError("版本号无效")
    latest = tag[1:]
    base = current.split("-", 1)[0]
    newer = tuple(map(int, latest.split("."))) > tuple(map(int, base.split("."))) or (latest == base and "-" in current)
    name = f"tiny-ktv-Studio-{latest}-win-x64-setup.exe"
    releases = f"https://github.com/{repo}/releases"
    installer = f"{releases}/download/{tag}/{name}"
    assets = release.get("assets")
    available = isinstance(assets, list) and any(
        isinstance(asset, dict) and asset.get("name") == name and asset.get("state") == "uploaded"
        and asset.get("browser_download_url") == installer for asset in assets
    )
    return {
        "latest": latest,
        "newer": newer,
        "release_url": f"{releases}/tag/{tag}",
        "installer_url": installer if newer and available else None,
    }


# region Diagnostics
def diagnostic_report(studio, outputs) -> dict:
    packages = {}
    for name in ("fastapi", "numpy", "soundfile", "torch", "onnxruntime", "imageio-ffmpeg"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    with studio.lock:
        jobs = studio.records("job")
        library = studio.records("asset")
    with outputs.lock:
        sessions = sum(value["expires"] > time.time() for value in outputs.sessions.values())
    return {
        "schema_version": 1,
        "app_version": __version__,
        "runtime": {
            "python": platform.python_version(),
            "system": platform.system(),
            "architecture": platform.machine(),
            "packages": packages,
        },
        "capabilities": {
            "separation": importlib.util.find_spec("audio_separator") is not None,
            "transcription": importlib.util.find_spec("whisper") is not None,
            "sources": [
                {"id": item["id"], "available": item["available"]}
                for item in studio.sources.descriptors()
            ],
        },
        "library_counts": dict(Counter(asset["kind"] for asset in library)),
        "jobs": [
            {
                "id": job["id"],
                "status": job["status"],
                "operation": job.get("operation"),
                "error_category": (
                    next(
                        (
                            name
                            for name in ("CUDA", "FFmpeg", "ONNX", "timeout", "取消", "中断")
                            if name.lower() in job.get("error", "").lower()
                        ),
                        "other",
                    )
                    if job.get("error")
                    else None
                ),
            }
            for job in jobs[:100]
        ],
        "output": {"active_sessions": sessions},
        "acceptance": {"real_device": "pending"},
    }
# endregion


_IGNORED_MODEL_DIRS = {".venv", ".venv-linux", "__pycache__", ".git", "node_modules", "site-packages"}


# region Storage maintenance
def files_inside(directory: str | Path, unreadable: list[str] | None = None, skip_dirs: set[str] | None = None):
    root = Path(directory).resolve()
    unreadable = unreadable if unreadable is not None else []
    if not root.is_dir():
        return
    for folder, directories, files in os.walk(root, followlinks=False, onerror=lambda err: unreadable.append(err.filename)):
        for name in directories[:]:
            if skip_dirs and name in skip_dirs:
                directories.remove(name)
                continue
            try:
                meta = (Path(folder) / name).lstat()
                if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & _REPARSE_POINT:
                    directories.remove(name)
            except OSError:
                directories.remove(name)
                unreadable.append(str(Path(folder) / name))
        for name in files:
            path = Path(folder) / name
            try:
                meta = path.lstat()
                if not stat.S_ISLNK(meta.st_mode) and not getattr(meta, "st_file_attributes", 0) & _REPARSE_POINT and path.resolve().is_relative_to(root):
                    yield path
            except OSError:
                unreadable.append(str(path))


def referenced_files(studio) -> set[Path]:
    from ..lyrics.subtitles import load_project

    protected: set[Path] = set()
    for asset in studio.records("asset"):
        path = Path(asset["path"]).resolve()
        protected.add(path)
        if asset["kind"] == "project":
            try:
                project = load_project(path)
                for relative in studio.bundle_names(project):
                    protected.add((path.parent / relative).resolve())
                protected.add(path.with_suffix(".backup.json"))
            except (ValueError, OSError):
                protected.update(p.resolve() for p in files_inside(path.parent))
    protected.update(Path(upload["path"]).resolve() for upload in studio.records("upload"))
    for entry in studio.records("recipe"):
        if entry.get("path"):
            protected.add(Path(entry["path"]).resolve())
    return protected


def _directory_bytes(directory: str | Path, unreadable: list[str], skip_dirs: set[str] | None = None) -> int:
    root = Path(directory)
    if not root.is_dir():
        return 0
    total = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        meta = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & _REPARSE_POINT:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if not (skip_dirs and entry.name in skip_dirs):
                                stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += meta.st_size
                    except OSError:
                        unreadable.append(entry.path)
        except OSError:
            unreadable.append(str(current))
    return total


def storage_snapshot(studio) -> dict:
    paths = {
        "library": studio.output,
        "uploads": studio.uploads,
        "recordings": studio.root / "recordings",
        "recovery": studio.root / "recovery",
        "models": config.DATA_ROOT / ".models" if config.PACKAGED else config.MODEL_ROOT,
    }
    sizes, unreadable = {}, {}
    for name, directory in paths.items():
        skipped: list[str] = []
        if name == "models":
            sizes[name] = _directory_bytes(directory, skipped, skip_dirs=_IGNORED_MODEL_DIRS)
            unreadable[name] = len(skipped)
            continue
        sizes[name] = 0
        for path in files_inside(directory, skipped):
            try:
                sizes[name] += path.stat().st_size
            except OSError:
                skipped.append(str(path))
        unreadable[name] = len(skipped)
    active = any(job["status"] in ("queued", "running") for job in studio.records("job"))
    candidates = []
    if not active:
        protected = referenced_files(studio)
        for path in files_inside(studio.output):
            temporary = any(parent.name.startswith((".mix-", ".daw-")) for parent in path.parents if parent != studio.output)
            orphan_output = path.parent == studio.output and path.suffix.lower() in (".mp4", ".wav", ".zip")
            if (temporary or orphan_output) and path.resolve() not in protected:
                try:
                    meta = path.stat()
                except OSError:
                    continue
                candidates.append({"path": str(path.relative_to(studio.output)), "bytes": meta.st_size, "modified_ns": meta.st_mtime_ns})
                if len(candidates) == 500:
                    break
    digest = hashlib.sha256(json.dumps(candidates, sort_keys=True).encode()).hexdigest()
    return {
        "version": 1,
        "directories": {name: str(path.resolve()) for name, path in paths.items()},
        "free_bytes": shutil.disk_usage(studio.root).free,
        "bytes": sizes,
        "unreadable": unreadable,
        "busy": active,
        "cleanup_revision": digest,
        "candidates": candidates,
        "recoveries": [{k: rec[k] for k in ("id", "created_at", "status")} for rec in studio.records("cleanup") if rec["status"] != "restored"],
    }


def clean_files(studio, revision: str, selected: list[str]) -> dict:
    if len(set(selected)) != len(selected):
        raise ValueError("清理文件列表不能包含重复项")
    with studio.lock:
        snapshot = storage_snapshot(studio)
        if snapshot["busy"] or snapshot["cleanup_revision"] != revision:
            raise Conflict("存储状态已变化，请重新预览")
        available = {item["path"] for item in snapshot["candidates"]}
        if any(name not in available for name in selected):
            raise ValueError("清理范围必须来自当前未引用文件预览")
        identifier = uuid.uuid4().hex
        recovery = studio.root / "recovery" / identifier
        recovery.mkdir(parents=True)
        record = {
            "id": identifier,
            "created_at": time.time(),
            "status": "moving",
            "files": [{"original": name, "saved": str(index)} for index, name in enumerate(selected)],
        }
        studio.put("cleanup", record)
        try:
            for item in record["files"]:
                source = (studio.output / item["original"]).resolve()
                if not source.is_relative_to(studio.output.resolve()):
                    raise ValueError("清理文件超出资源目录")
                source.rename(recovery / item["saved"])
            record["status"] = "recoverable"
            studio.put("cleanup", record)
        except BaseException:
            restore_files(studio, identifier)
            raise
        return {"id": identifier, "status": record["status"]}


def restore_files(studio, identifier: str) -> dict:
    with studio.lock:
        record = studio.get("cleanup", identifier)
        recovery = (studio.root / "recovery" / record["id"]).resolve()
        if not recovery.is_relative_to((studio.root / "recovery").resolve()):
            raise ValueError("恢复目录无效")
        pairs = []
        for item in record["files"]:
            source = (recovery / item["saved"]).resolve()
            target = (studio.output / item["original"]).resolve()
            if not source.is_relative_to(recovery) or not target.is_relative_to(studio.output.resolve()):
                raise ValueError("恢复文件范围无效")
            if source.exists() and target.exists():
                raise Conflict("原位置已有文件，请先保留该文件后重试恢复")
            if source.exists():
                pairs.append((source, target))
        for source, target in pairs:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
        record["status"] = "restored"
        studio.put("cleanup", record)
        return {"id": identifier, "status": "restored"}
# endregion
