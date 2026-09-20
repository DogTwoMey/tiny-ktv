"""Persistent resource library and cancellable, serialized media jobs."""
import copy
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .pipeline import make_ktv, render
from .preferences import Preferences
from .runtime import Bridge, Cancelled, Runner
from .subtitles import cue_text, load_project, save_project, validate


class Conflict(ValueError):
    pass


class StudioBusy(RuntimeError):
    """Another worker owns this studio directory."""


# Retain the native lock handle for the worker lifetime; lock files are never removed.
def _worker_lock(path):
    handle = path.open('a+b')
    try:
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError as error:
        handle.close()
        if error.errno in (errno.EACCES, errno.EAGAIN):
            raise StudioBusy('该数据目录已有处理服务运行，请打开已有工作台或使用其他数据目录') from None
        raise


class Studio:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.output = self.root / "library"
        self.uploads = self.root / "uploads"
        self.lock = threading.RLock()
        self._close_lock = threading.Lock()
        self._closed = self._closing = False
        self.db = self.executor = None
        self.runners = {}
        self.futures = {}
        self.bridges = {}
        self.busy_assets = set()
        self._worker_lock = _worker_lock(self.root / 'worker.lock')
        try:
            self.output.mkdir(exist_ok=True)
            self.uploads.mkdir(exist_ok=True)
            self.db = sqlite3.connect(self.root / "studio.sqlite3", check_same_thread=False)
            self.db.execute("CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id))")
            # NOTE: One worker owns the GPU; requests remain responsive while inference runs.
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ktv-media")
            for job in self.records("job"):
                if job["status"] in ("queued", "running"):
                    job.update(status="failed", stage="处理服务已重启，请重新提交任务", error="任务中断")
                    self.put("job", job)
        except BaseException:
            self.close()
            raise

    def put(self, kind, record):
        """Atomically replace one durable library, job or settings record."""
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?)",
                            (kind, record["id"], json.dumps(record, ensure_ascii=False)))
        return record

    def get(self, kind, identifier):
        """Resolve opaque identifiers without exposing arbitrary file paths."""
        with self.lock:
            row = self.db.execute("SELECT data FROM records WHERE kind=? AND id=?", (kind, identifier)).fetchone()
        if row is None:
            raise KeyError(identifier)
        return json.loads(row[0])

    def records(self, kind):
        """List records newest first using their durable creation times."""
        with self.lock:
            rows = self.db.execute("SELECT data FROM records WHERE kind=?", (kind,)).fetchall()
        return sorted((json.loads(row[0]) for row in rows), key=lambda x: x.get("created_at", 0), reverse=True)

    def settings(self, value=None):
        """Load defaults or save a completely validated preference snapshot."""
        if value is not None:
            settings = Preferences.model_validate(value).model_dump()
            self.put("settings", {"id": "default", "value": settings})
            return settings
        try:
            return Preferences.model_validate(self.get("settings", "default")["value"]).model_dump()
        except KeyError:
            return Preferences().model_dump()

    def state(self):
        """Return client-safe state without paths, upload metadata or secrets."""
        return {"settings": self.settings(), "jobs": self.records("job"),
                "library": [{k: v for k, v in a.items() if k != "path"} for a in self.records("asset")]}

    def register(self, path, title=None):
        """Register a completed video or a validated editable lyric project."""
        path = Path(path).resolve()
        if not path.is_file():
            raise ValueError("资源文件不存在")
        kind = "project" if path.suffix.lower() == ".json" else "video"
        if kind == "project":
            project = load_project(path)
            self.project_media(path, project, "video")
            self.project_media(path, project, "audio")
            title = title or project["title"]
        record = {"id": uuid.uuid4().hex, "title": title or path.stem, "kind": kind,
                  "path": str(path), "created_at": time.time()}
        return self.put("asset", record)

    @staticmethod
    def project_media(path, project, name):
        """Keep editable project media within its own directory."""
        folder = Path(path).resolve().parent
        target = (folder / project[name]).resolve()
        if target.parent != folder or not target.is_file():
            raise ValueError("工程媒体缺失或路径不在工程目录中")
        return target

    def project(self, identifier):
        """Load an editable project with an optimistic concurrency revision."""
        with self.lock:
            asset = self.get("asset", identifier)
            if asset["kind"] != "project":
                raise ValueError("该资源没有可编辑的歌词工程")
            path = Path(asset["path"])
            result = load_project(path)
            result["revision"] = hashlib.sha256(path.read_bytes()).hexdigest()
            return result

    def save(self, identifier, project):
        """Save only the current revision, preserving immutable media references."""
        with self.lock:
            if identifier in self.busy_assets:
                raise Conflict("工程正在对齐或导出，请等待任务完成")
            current = self.project(identifier)
            updated = copy.deepcopy(project)
            if updated.pop("revision", None) != current["revision"]:
                raise Conflict("工程已被其他窗口修改，请重新载入后再保存")
            for key in ("video", "audio", "duration", "key", "version"):
                if updated.get(key) != current[key]:
                    raise ValueError("不能修改工程媒体引用、时长或音轨升降调")
            shape = copy.deepcopy(updated)
            if isinstance(shape.get("cues"), list):
                for cue in shape["cues"]:
                    if isinstance(cue, dict):
                        cue.pop("words", None)
            validate(shape)
            from .subtitles import invalidate_word_timing
            originals = {(cue["start"], cue["end"], cue_text(cue)): cue for cue in current["cues"]}
            for cue in updated["cues"]:
                original = originals.get((cue["start"], cue["end"], cue_text(cue)))
                invalidate_word_timing(cue, original)
                if original and cue.get("words") != original.get("words"):
                    cue["reviewed"] = False
            validate(updated)
            path = Path(self.get("asset", identifier)["path"])
            shutil.copy2(path, path.with_suffix(".backup.json"))
            save_project(path, updated)
            return self.project(identifier)

    def media(self, identifier, audio=False):
        """Resolve a registered playable resource, never an arbitrary path."""
        asset = self.get("asset", identifier)
        path = Path(asset["path"])
        if asset["kind"] == "project":
            name = "review.wav" if audio else "preview.mp4"
            return self.project_media(path, {"playback": name}, "playback")
        if not path.is_file():
            raise ValueError("播放资源尚未生成或已被移动")
        return path

    def preview(self, path, runner):
        """Create a browser-compatible preview with the processed accompaniment."""
        project = load_project(path)
        folder = Path(path).resolve().parent
        preview = (folder / "preview.mp4").resolve()
        if preview.parent != folder:
            raise ValueError("预览路径不在工程目录中")
        if not preview.exists():
            render(self.project_media(path, project, "video"), self.project_media(path, project, "audio"),
                   preview, project["key"], runner, compatible=True)

    def submit(self, title, action, asset_id=None):
        """Queue cancellable work and persist every terminal outcome."""
        with self.lock:
            if self._closing:
                raise RuntimeError('处理服务正在关闭')
            if len(self.runners) >= 32:
                raise ValueError("队列已满，请等待或取消部分任务")
            if asset_id and asset_id in self.busy_assets:
                raise Conflict("该工程已有对齐或导出任务")
            identifier = uuid.uuid4().hex
            job = {"id": identifier, "title": title[:200], "status": "queued", "stage": "等待处理",
                   "created_at": time.time()}
            self.put("job", job)
            runner = Runner()
            self.runners[identifier] = runner
            if asset_id:
                self.busy_assets.add(asset_id)

            def progress(stage):
                with self.lock:
                    job["stage"] = stage
                    self.put("job", job)

            def work():
                try:
                    with self.lock:
                        runner.check()
                        job.update(status="running", stage="准备处理")
                        self.put("job", job)
                    asset = action(runner, progress, identifier)
                    runner.check()
                    job.update(status="review" if asset["kind"] == "project" else "completed",
                               stage="等待歌词审核" if asset["kind"] == "project" else "已完成", asset_id=asset["id"])
                except Cancelled:
                    job.update(status="cancelled", stage="已取消")
                except (ValueError, Conflict) as error:
                    job.update(status="failed", stage="处理失败", error=str(error)[:300])
                except Exception:
                    job.update(status="failed", stage="处理失败", error="媒体处理失败，请检查组件、模型、网络及可用空间")
                finally:
                    with self.lock:
                        self.put("job", job)
                        self.runners.pop(identifier, None)
                        self.futures.pop(identifier, None)
                        bridge = self.bridges.pop(identifier, None)
                        if bridge:
                            bridge.close()
                        self.busy_assets.discard(asset_id)

            self.futures[identifier] = (self.executor.submit(work), asset_id)
            return dict(job)

    def generate(self, request):
        """Feed registered local media or a canonical Bilibili link into the pipeline."""
        from .links import parse_share, resolve_short_link
        if bool(request.link) == bool(request.upload_id):
            raise ValueError("请选择一个链接或一个已上传的视频")
        upload = self.get("upload", request.upload_id) if request.upload_id else None
        link = parse_share(request.link, resolve_short_link) if not upload else None
        preferences = self.settings()

        def action(runner, progress, identifier):
            bridge = Bridge()
            with self.lock:
                self.bridges[identifier] = bridge
            runner.check()
            options = None if request.lyrics_source == "none" else {
                "source": request.lyrics_source, "model": request.model,
                "language": None if request.language == "auto" else request.language}
            path = make_ktv(bridge, link, request.page, request.mode, request.key, self.output, progress,
                            runner, local_video=upload["path"] if upload else None,
                            subtitle_options=options, compatible=True)
            runner.check()
            if path.suffix == ".json":
                project = load_project(path)
                if upload:
                    project["title"] = upload["title"]
                project["subtitle_style"] = {"mode": "karaoke", "font_size": preferences["lyric_font_size"],
                    "color": preferences["lyric_color"], "bottom": 110,
                    "next_line": preferences["show_next_line"], "countdown": True}
                save_project(path, project)
                progress("准备练唱预览…")
                self.preview(path, runner)
            return self.register(path, upload["title"] if upload else None)

        return self.submit(upload["title"] if upload else link.id, action)

    def export(self, identifier):
        """Export a reviewed snapshot while locking edits to that project."""
        from .subtitles import export_project
        with self.lock:
            project = self.project(identifier)
            validate(project, reviewed=True)
            path = self.get("asset", identifier)["path"]

            def action(runner, progress, _):
                progress("烧录歌词并生成 KTV 视频…")
                result = export_project(path, runner)
                return self.register(result, project["title"])

            return self.submit(project["title"], action, identifier)

    def align(self, identifier):
        """Align the saved lyric text and retain a recovery copy before replacement."""
        from .alignment import align_project
        with self.lock:
            project = self.project(identifier)
            path = Path(self.get("asset", identifier)["path"])

            def action(runner, progress, _):
                result = align_project(project, path.parent, runner, progress)
                runner.check()
                with self.lock:
                    shutil.copy2(path, path.with_suffix(".backup.json"))
                    result.pop("revision", None)
                    save_project(path, result)
                return self.get("asset", identifier)

            return self.submit(project["title"] + " · 歌词对齐", action, identifier)

    def import_lyrics(self, identifier, text):
        """Seed a manual lyric draft; estimated line times remain unreviewed."""
        from .subtitles import annotate, replace_lyrics
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 10000:
            raise ValueError("歌词需要包含文字，整首最多 10000 字")
        with self.lock:
            project = self.project(identifier)
            project["reference"] = {"text": text, "sources": [], "status": "lyrics_found"}
            if project["cues"]:
                project, _ = replace_lyrics(project, text)
            else:
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                duration = project["duration"] / len(lines)
                project["cues"] = [{"start": round(i * duration, 3), "end": round((i + 1) * duration, 3),
                                     "tokens": annotate(line, project["language"]), "reviewed": False}
                                    for i, line in enumerate(lines)]
            return self.save(identifier, project)

    def cancel(self, identifier):
        """Stop one queued/running job and its owned download subprocess."""
        with self.lock:
            job = self.get("job", identifier)
            runner = self.runners.get(identifier)
            if runner:
                runner.cancelled.set()
                future, asset_id = self.futures.get(identifier, (None, None))
                if future and future.cancel():
                    self.runners.pop(identifier, None)
                    self.futures.pop(identifier, None)
                    self.busy_assets.discard(asset_id)
                    job.update(status="cancelled", stage="已取消")
                    self.put("job", job)
                    return job
                bridge = self.bridges.get(identifier)
                if bridge:
                    bridge.close()
                job["stage"] = "正在取消…"
                self.put("job", job)
            return job

    def close(self):
        """Cancel owned work before releasing the database and single-worker lock."""
        with self._close_lock:
            if self._closed:
                return
            try:
                with self.lock:
                    self._closing = True
                    for runner in self.runners.values():
                        runner.cancelled.set()
                    for bridge in self.bridges.values():
                        bridge.close()
            finally:
                try:
                    if self.executor is not None:
                        self.executor.shutdown(wait=True)
                finally:
                    try:
                        if self.db is not None:
                            self.db.close()
                    finally:
                        self._worker_lock.close()
                        self._closed = True
