"""Persistent resource library and cancellable, serialized media jobs."""
import copy
import errno
import hashlib
import json
import logging
import math
import os
import shutil
import sqlite3
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .pipeline import make_ktv, render, safe_name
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
        self.db = self.executor = self.media_executor = None
        self.runners = {}
        self.futures = {}
        self.bridges = {}
        self.busy_assets = set()
        self._fingerprints = {}
        self._worker_lock = _worker_lock(self.root / 'worker.lock')
        try:
            self.output.mkdir(exist_ok=True)
            self.uploads.mkdir(exist_ok=True)
            self.db = sqlite3.connect(self.root / "studio.sqlite3", check_same_thread=False)
            self.db.execute("CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id))")
            # NOTE: Model jobs share one GPU lane; independent media jobs use a bounded lane.
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ktv-model")
            self.media_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ktv-media")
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
        assets = self.records("asset")
        titles = {asset["id"]: asset["title"] for asset in assets}
        jobs = self.records("job")
        by_id = {asset["id"]: asset for asset in assets}
        for job in jobs:
            source = by_id.get(job.get("source_asset_id"))
            output = by_id.get(job.get("asset_id"))
            if source and output and source["kind"] == "project" and source["id"] != output["id"]:
                output.setdefault("source_asset_id", source["id"])
        for asset in assets:
            asset["project_id"] = self.project_id(asset["id"], by_id)
        for job in jobs:
            job.setdefault("project_id", self.project_id(job.get("source_asset_id") or job.get("asset_id"), by_id) if job.get("source_asset_id") or job.get("asset_id") else job["id"])
            if job.get("operation") == "generate" and job["status"] == "completed":
                job["title"] = titles.get(job.get("asset_id"), job["title"])[:200]
        library = []
        for asset in assets:
            public = {key: value for key, value in asset.items() if key != "path"}
            public["readiness"] = []
            if asset["kind"] == "project":
                try:
                    project = load_project(asset["path"])
                    playable = Path(asset["path"]).parent / project.get("preview", "preview.mp4")
                    public["readiness"] = ["可编辑"] + (["可播放"] if playable.is_file() else ["媒体不可用"])
                    segments = ((project.get("harmony") or {}).get("analysis") or {}).get("segments", [])
                    public["todo"] = {
                        "import": int(not project["cues"]),
                        "align": sum(bool((cue.get("alignment") or {}).get("estimated")) for cue in project["cues"]),
                        "lyrics-review": sum(not cue.get("reviewed") for cue in project["cues"]),
                        "harmony-review": sum(not segment.get("reviewed") for segment in segments),
                    }
                    if not project["cues"]:
                        public["readiness"].append("待添加歌词")
                    elif any(cue.get("alignment", {}).get("estimated") for cue in project["cues"]):
                        public["readiness"].append("待对齐")
                    if any(not cue.get("reviewed") for cue in project["cues"]) or any(not segment.get("reviewed") for segment in ((project.get("harmony") or {}).get("analysis") or {}).get("segments", [])):
                        public["readiness"].append("待复核")
                    outputs = [item for item in assets if item.get("project_id") == asset["id"] and item.get("source_revision")]
                    if outputs and outputs[0]["source_revision"] != hashlib.sha256(Path(asset["path"]).read_bytes()).hexdigest():
                        public["readiness"].append("输出过期")
                        public["todo"]["output"] = 1
                except (ValueError, OSError):
                    public["readiness"] = ["工程不可用"]
            elif Path(asset["path"]).is_file():
                public["readiness"] = ["可下载" if asset["kind"] == "bundle" else "可播放"]
            else:
                public["readiness"] = ["媒体不可用"]
            library.append(public)
        return {"settings": self.settings(), "jobs": jobs, "library": library}

    @staticmethod
    def ai_dependencies():
        """Inspect optional AI modules without importing their GPU runtimes."""
        import importlib.util
        groups = {"separation": ("torch", "audio_separator", "onnxruntime"),
                  "transcription": ("torch", "whisper", "stable_whisper"),
                  "alignment": ("torch", "stable_whisper"), "kana": ("torch", "transformers")}
        return {kind: all(importlib.util.find_spec(name) is not None for name in names) for kind, names in groups.items()}

    def require_ai(self, *kinds):
        """Explain the optional AI installation before queueing an unavailable job."""
        from .model_registry import dependency_blockers
        if dependency_blockers(self.ai_dependencies(), kinds):
            raise ValueError("当前核心安装尚未包含所需 AI 组件；请在工作室主机运行 install-ai 安装完整环境")

    def register(self, path, title=None, **metadata):
        """Register a completed video or a validated editable lyric project."""
        path = Path(path).resolve()
        if not path.is_file():
            raise ValueError("资源文件不存在")
        kind = {".json": "project", ".wav": "audio", ".flac": "audio", ".zip": "bundle"}.get(path.suffix.lower(), "video")
        if kind == "project":
            project = load_project(path)
            self.project_media(path, project, "video")
            self.project_media(path, project, "audio")
            title = title or project["title"]
        record = {"id": uuid.uuid4().hex, "title": title or path.stem, "kind": kind,
                  "path": str(path), "created_at": time.time(), **metadata}
        with self.lock:
            canonical = os.path.normcase(str(path))
            for existing in self.records("asset"):
                if os.path.normcase(str(Path(existing["path"]).resolve())) == canonical:
                    return existing
            return self.put("asset", record)

    def asset_busy(self, identifier):
        """Share the project lease across historical library aliases of one file."""
        with self.lock:
            project_id = self.project_id(identifier)
            path = os.path.normcase(str(Path(self.get("asset", identifier)["path"]).resolve()))
            return any(self.project_id(active) == project_id or os.path.normcase(str(Path(self.get("asset", active)["path"]).resolve())) == path
                       for active in self.busy_assets)

    def project_id(self, identifier, assets=None):
        if assets is None:
            assets = {asset["id"]: asset for asset in self.records("asset")}
            for job in self.records("job"):
                source = assets.get(job.get("source_asset_id"))
                output = assets.get(job.get("asset_id"))
                if source and output and source["kind"] == "project" and source["id"] != output["id"]:
                    output.setdefault("source_asset_id", source["id"])
        seen = set()
        while identifier in assets and identifier not in seen:
            seen.add(identifier)
            asset = assets[identifier]
            if asset["kind"] == "project":
                return identifier
            parent = asset.get("project_id") or asset.get("source_asset_id")
            if parent not in assets:
                break
            identifier = parent
        return identifier

    def open_workspace(self, identifier):
        with self.lock:
            asset = self.get("asset", identifier)
            root = self.get("asset", self.project_id(identifier))
            if root["kind"] == "project":
                return {"asset": {key: value for key, value in root.items() if key != "path"}}
            if asset["kind"] != "video":
                raise ValueError("请导入可编辑工程或视频素材")
            sidecar = Path(asset["path"]).parent / "subtitles.json"
            if sidecar.is_file():
                try:
                    value = load_project(sidecar)
                    related = {value["video"], value.get("preview", "preview.mp4"), "ktv.mp4"}
                    if Path(asset["path"]).name in related:
                        project = self.register(sidecar)
                        self.put("asset", {**asset, "project_id": project["id"]})
                        return {"asset": {key: value for key, value in project.items() if key != "path"}}
                except (ValueError, OSError):
                    pass

            def action(runner, progress, job_id):
                path = make_ktv(None, None, 1, "none", 0, self.output, progress, runner,
                                local_video=asset["path"], compatible=True, keep_project=True)
                project = load_project(path)
                project["title"] = asset["title"]
                save_project(path, project)
                self.preview(path, runner)
                runner.check()
                with self.lock:
                    project_asset = self.register(path, id=job_id)
                    self.put("asset", {**asset, "project_id": project_asset["id"]})
                return project_asset

            return {"job": self.submit(asset["title"] + " · 准备编辑工程", action, identifier,
                                       {"operation": "workspace", "asset_id": identifier})}

    def check_revision(self, identifier, expected):
        """Reject asynchronous writeback when another editor changed the project."""
        if self.project(identifier)["revision"] != expected:
            raise Conflict("工程在处理期间已被修改，请重新载入后再重试任务")

    @staticmethod
    def project_media(path, project, name):
        """Keep editable project media within its own directory."""
        folder = Path(path).resolve().parent
        target = (folder / project[name]).resolve()
        if not target.is_relative_to(folder) or target == folder or not target.is_file():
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
            try:
                source = self.project_media(path, result.get("stems", {}), "source") if result.get("stems", {}).get("source") else self.project_media(path, result, "video")
                result["source_fingerprint"] = self.source_fingerprint(source)
            except (ValueError, OSError):
                result["source_fingerprint"] = None
            return result

    def edit_project(self, identifier, edits):
        editable = {"revision", "title", "language", "cues", "reference", "singers", "role_colors",
                    "singer_mode", "subtitle_style", "lyrics_search", "mix_settings", "practice_bookmarks"}
        if not isinstance(edits, dict) or set(edits) - editable:
            raise ValueError("编辑请求包含不可修改的字段")
        with self.lock:
            current = self.project(identifier)
            if edits.get("revision") != current["revision"]:
                raise Conflict("工程已被其他窗口修改，请重新载入后再保存")
            return self.save(identifier, {**current, **copy.deepcopy(edits)}, keep_estimated=True)

    def save(self, identifier, project, *, keep_estimated=False):
        """Save only the current revision, preserving immutable media references."""
        with self.lock:
            if self.asset_busy(identifier):
                raise Conflict("工程正在对齐或导出，请等待任务完成")
            current = self.project(identifier)
            updated = copy.deepcopy(project)
            updated.pop("source_fingerprint", None)
            current.pop("source_fingerprint", None)
            if updated.pop("revision", None) != current["revision"]:
                raise Conflict("工程已被其他窗口修改，请重新载入后再保存")
            for key in ("harmony", "harmony_records", "singer_identity"):
                if key not in updated and key in current:
                    updated[key] = copy.deepcopy(current[key])
            for key in ("video", "audio", "duration", "key", "version", "stems", "inference", "preview", "separation_mode", "separation_quality", "harmony", "harmony_records", "singer_identity"):
                if updated.get(key) != current.get(key):
                    raise ValueError("不能修改工程媒体引用、时长或音轨升降调")
            shape = copy.deepcopy(updated)
            if isinstance(shape.get("cues"), list):
                for cue in shape["cues"]:
                    if isinstance(cue, dict):
                        cue.pop("words", None)
            validate(shape)
            from .subtitles import invalidate_word_timing, validate_words
            originals = {(cue["start"], cue["end"], cue_text(cue), cue.get("role", "lead")): cue for cue in current["cues"]}
            timed_originals = {}
            for old in current["cues"]:
                timed_originals.setdefault((old["start"], old["end"], cue_text(old)), []).append(old)
            for cue in updated["cues"]:
                original = originals.get((cue["start"], cue["end"], cue_text(cue), cue.get("role", "lead")))
                if original is None:
                    original = next((old for old in timed_originals.get((cue["start"], cue["end"], cue_text(cue)), [])
                                     if cue.get("words") == old.get("words")), None)
                manual = cue.get("word_timing_source") == "manual" and "words" in cue
                shifted = original is None and self.shifted_words(cue, current["cues"])
                if manual or shifted:
                    validate_words(cue)
                    if original is None or cue.get("words") != original.get("words") or cue["tokens"] != original["tokens"]:
                        cue.pop("alignment", None)
                        cue["reviewed"] = False
                else:
                    provisional = cue.get("alignment") if keep_estimated and (cue.get("alignment") or {}).get("estimated") else None
                    invalidate_word_timing(cue, original)
                    if provisional and "alignment" not in cue:
                        cue["alignment"] = provisional
                if original and (cue.get("words") != original.get("words") or cue.get("role", "lead") != original.get("role", "lead")):
                    cue["reviewed"] = False
            validate(updated)
            path = Path(self.get("asset", identifier)["path"])
            shutil.copy2(path, path.with_suffix(".backup.json"))
            if self.identity_cue_digest(updated) != self.identity_cue_digest(current):
                updated.pop("singer_identity", None)
            save_project(path, updated)
            return self.project(identifier)

    @staticmethod
    def shifted_words(cue, originals):
        """Recognize whole-line offsets that preserve every existing word interval."""
        words = cue.get("words")
        if not isinstance(words, list) or not words:
            return False
        for original in originals:
            previous = original.get("words", [])
            if cue_text(cue) != cue_text(original) or cue.get("role", "lead") != original.get("role", "lead") or len(words) != len(previous):
                continue
            delta = cue["start"] - original["start"]
            if not math.isclose(cue["end"] - original["end"], delta, abs_tol=1e-6):
                continue
            if all(isinstance(word, dict) and word.get("text") == old["text"]
                   and all(type(word.get(edge)) in (int, float) and math.isfinite(word[edge])
                           and math.isclose(word[edge] - old[edge], delta, abs_tol=1e-6) for edge in ("start", "end"))
                   for word, old in zip(words, previous)):
                return True
        return False

    def media(self, identifier, audio=False):
        """Resolve a registered playable resource, never an arbitrary path."""
        asset = self.get("asset", identifier)
        path = Path(asset["path"])
        if asset["kind"] == "project":
            name = "review.wav" if audio else load_project(path).get("preview", "preview.mp4")
            return self.project_media(path, {"playback": name}, "playback")
        if audio and asset["kind"] != "audio":
            raise ValueError("该资源没有独立的原声试听音轨")
        if not path.is_file():
            raise ValueError("播放资源尚未生成或已被移动")
        return path

    def track_audio(self, identifier, track_id):
        """Resolve an available project stem for authenticated playback."""
        from .production import STEM_LABELS, stem_paths
        if track_id not in STEM_LABELS:
            raise ValueError("未知音轨")
        project = self.project(identifier)
        folder = Path(self.get("asset", identifier)["path"]).parent
        path = stem_paths(project, folder).get(track_id)
        if path is None:
            raise ValueError("所选音轨尚未生成")
        return path

    def preview(self, path, runner):
        """Create a browser-compatible preview with the processed accompaniment."""
        project = load_project(path)
        folder = Path(path).resolve().parent
        preview = (folder / project.get("preview", "preview.mp4")).resolve()
        if preview.parent != folder:
            raise ValueError("预览路径不在工程目录中")
        if not preview.exists():
            render(self.project_media(path, project, "video"), self.project_media(path, project, "audio"),
                   preview, project["key"], runner, compatible=True)

    def submit(self, title, action, asset_id=None, recipe=None):
        """Queue cancellable work and persist every terminal outcome."""
        with self.lock:
            if self._closing:
                raise RuntimeError('处理服务正在关闭')
            if len(self.runners) >= 32:
                raise ValueError("队列已满，请等待或取消部分任务")
            if asset_id and self.asset_busy(asset_id):
                raise Conflict("该工程已有对齐或导出任务")
            identifier = uuid.uuid4().hex
            job = {"id": identifier, "title": title[:200], "status": "queued", "stage": "等待处理",
                   "created_at": time.time(), "retryable": recipe is not None,
                   "project_id": self.project_id(asset_id) if asset_id and (recipe or {}).get("operation") != "workspace" else identifier}
            if asset_id:
                job["asset_id"] = asset_id
                job["source_asset_id"] = asset_id
            if recipe:
                job["operation"] = recipe["operation"]
            if recipe is not None:
                self.put("recipe", {"id": identifier, **recipe})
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
                    job.update(status="completed", stage="工程已就绪" if asset["kind"] == "project" else "已完成",
                               asset_id=asset["id"], project_id=self.project_id(asset["id"]))
                    if job.get("operation") == "generate":
                        job["title"] = asset["title"][:200]
                except Cancelled:
                    job.update(status="cancelled", stage="已取消")
                except (ValueError, Conflict) as error:
                    job.update(status="failed", stage="处理失败", error=str(error)[:300])
                except Exception as error:
                    # Keep diagnostic categories without persisting URLs, paths or credentials.
                    logging.getLogger(__name__).error("Media job %s failed: %s", identifier, type(error).__name__)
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

            operation = recipe.get("operation") if recipe else None
            request = recipe.get("request", {}) if operation == "generate" else {}
            media_only = operation in ("export", "import", "produce", "preview_mix", "stem", "workspace") or (
                operation == "harmony" and recipe.get("model", "spectral") == "spectral") or (
                operation == "generate" and request.get("mode") == "none" and
                request.get("lyrics_source") not in ("online", "transcribe"))
            executor = self.media_executor if media_only else self.executor
            self.futures[identifier] = (executor.submit(work), asset_id)
            return dict(job)

    def generate(self, request):
        """Feed registered local media or a canonical Bilibili link into the pipeline."""
        from .links import parse_share, resolve_short_link
        request = request.model_copy(update={"key": 0})
        if bool(request.link) == bool(request.upload_id):
            raise ValueError("请选择一个链接或一个已上传的视频")
        upload = self.get("upload", request.upload_id) if request.upload_id else None
        if upload and upload.get("kind") == "project":
            raise ValueError("工程包请使用工程导入")
        if request.lyrics_format and (request.lyrics_source != "import" or not request.lyrics_text.strip()):
            raise ValueError("导入歌词需要选择歌词来源并提供文字")
        link = parse_share(request.link, resolve_short_link) if not upload else None
        if request.mode != "none" or request.lyrics_source == "transcribe":
            from .separate import separation_model
            if request.singer_mode == "voices" and request.separation_model == "vocal":
                raise ValueError("多角色识别需要选择男女声分离模型")
            if request.separation_model:
                separation_model(request.mode if request.mode in ("male", "female") else "all", request.separation_model)
            self.require_ai("separation")
        if request.lyrics_source == "transcribe":
            self.require_ai("transcription")
        preferences = self.settings()

        def action(runner, progress, identifier):
            bridge = Bridge()
            with self.lock:
                self.bridges[identifier] = bridge
            runner.check()
            options = None if request.lyrics_source == "none" else {
                "source": request.lyrics_source, "model": request.model,
                "language": None if request.language == "auto" else request.language,
                "singer_mode": request.singer_mode}
            path = make_ktv(bridge, link, request.page, request.mode, request.key, self.output, progress,
                            runner, local_video=upload["path"] if upload else None,
                            subtitle_options=options, compatible=True, keep_project=True,
                            separation_quality=request.separation_quality,
                            **({"separation_model": request.separation_model} if request.separation_model else {}))
            runner.check()
            if path.suffix == ".json":
                project = load_project(path)
                if upload:
                    project["title"] = upload["title"]
                project["subtitle_style"] = {"mode": "karaoke", "font_size": preferences["lyric_font_size"],
                    "color": preferences["lyric_color"], "bottom": 110,
                    "next_line": preferences["show_next_line"], "countdown": True}
                save_project(path, project)
                if request.lyrics_source == "online":
                    from .lyrics_api import load_config, search_reference
                    import re
                    progress("正在搜索歌词…")
                    try:
                        title = request.lyrics_song.strip() or re.sub(r"^(?:[【\[].+?[】\]]\s*)+", "", project["title"]).strip() or project["title"]
                        title = re.sub(r"(?<=[^\x00-\x7f])\s+(?=[^\x00-\x7f])", "", title)
                        artist = request.lyrics_artist.strip()
                        found = search_reference(load_config(), title, artist, check=runner.check)
                        candidates = found.get("candidates", [])
                        lyric = next((item.get("text", "") for item in candidates if item.get("status") == "lyrics_found"), "")
                        if not lyric and found.get("status") == "lyrics_found" and found.get("sources"):
                            lyric = found.get("text", "")
                        if lyric.strip():
                            from .subtitles import annotate
                            lines = [line.strip() for line in lyric.splitlines() if line.strip()]
                            duration = project["duration"] / len(lines)
                            project["cues"] = [{"start": round(i * duration, 3), "end": round((i + 1) * duration, 3),
                                                "tokens": annotate(line, project["language"]), "reviewed": False,
                                                "alignment": {"uncertain": True, "estimated": True, "probability": 0}}
                                               for i, line in enumerate(lines)]
                            project["reference"] = {"text": lyric, "sources": found.get("sources", []),
                                                    "status": "lyrics_found", "song": found.get("song", project["title"]),
                                                    "artist": found.get("artist", artist), "provider": found.get("provider", "")}
                            from .alignment import alignment_model_cached, align_project
                            try:
                                if alignment_model_cached(project) and self.ai_dependencies()["alignment"]:
                                    progress("歌词已找到，正在与音轨对齐…")
                                    project = align_project(project, path.parent, runner, progress, separate_source=False)
                                    runner.check()
                            except (RuntimeError, ValueError, OSError):
                                runner.check()
                                progress("声学对齐未完成，请在歌词时间轴中重新对齐")
                            save_project(path, project)
                            progress("歌词已找到，可在工程中试听校准时间轴")
                        else:
                            project["lyrics_search"] = {"status": "not_found", "message": "没有找到可用歌词，请查看相关来源或调整歌名后再搜索。"}
                            project["reference"] = {"text": "", "sources": found.get("sources", []),
                                                    "status": found.get("status", "not_found"), "song": title, "artist": artist}
                            save_project(path, project)
                    except (RuntimeError, ValueError) as error:
                        runner.check()
                        project = load_project(path)
                        project["lyrics_search"] = {"status": "error", "message": str(error)[:300]}
                        project["reference"] = {"text": "", "sources": [], "status": "error",
                                                "song": title, "artist": artist}
                        save_project(path, project)
                if request.lyrics_source == "import" and request.lyrics_text.strip():
                    from .subtitles import imported_cues
                    project["cues"] = imported_cues(request.lyrics_text, project["duration"], project["language"],
                                                     request.lyrics_format or "txt")
                    project["reference"] = {"text": request.lyrics_text, "sources": [], "status": "lyrics_found", "reviewed": False}
                    save_project(path, project)
                progress("准备练唱预览…")
                self.preview(path, runner)
            asset = self.register(path, upload["title"] if upload else None, id=identifier)
            if path.suffix == ".json" and request.singer_mode == "voices":
                project = load_project(path)
                ready = any(not cue.get("alignment", {}).get("estimated") for cue in project["cues"])
                stems = project.get("stems", {})
                if ready and project.get("singer_mode") == "gender" and "male" in stems and "female" in stems:
                    try:
                        self.identify_singers(asset["id"], "voices")
                    except (ValueError, Conflict, RuntimeError) as error:
                        logging.getLogger(__name__).warning("Could not queue singer analysis: %s", error)
            return asset

        return self.submit(upload["title"] if upload else (request.resolved_title or "").strip() or link.id, action,
                           recipe={"operation": "generate", "request": request.model_dump()})

    def export(self, identifier):
        """Export the current saved lyric timeline while locking project edits."""
        from .subtitles import export_project
        with self.lock:
            project = self.project(identifier)
            validate(project)
            path = self.get("asset", identifier)["path"]

            def action(runner, progress, _):
                progress("烧录歌词并生成 KTV 视频…")
                result = export_project(path, runner)
                return self.register(result, project["title"], source_asset_id=identifier, source_revision=project["revision"], project_id=identifier)

            return self.submit(project["title"], action, identifier,
                               {"operation": "export", "asset_id": identifier})

    def align(self, identifier, options=None):
        """Align the saved lyric text and retain a recovery copy before replacement."""
        from .alignment import align_project, alignment_model_cached
        options = options or {}
        if (not isinstance(options, dict) or set(options) - {"indices", "role", "cached_only", "trust_master"}
                or type(options.get("cached_only", False)) is not bool
                or options.get("trust_master") is not None and type(options["trust_master"]) is not bool):
            raise ValueError("歌词对齐选项无效")
        with self.lock:
            project = self.project(identifier)
            if options.get("cached_only") and not alignment_model_cached(project):
                raise ValueError("所选对齐模型尚未完整缓存，请先在本地模型中准备，或使用手动对齐")
            self.require_ai("alignment")
            path = Path(self.get("asset", identifier)["path"])
            align_options = {key: value for key, value in options.items() if key not in ("cached_only", "trust_master")}
            if options.get("cached_only"):
                align_options["separate_source"] = False

            def action(runner, progress, _):
                if options.get("cached_only") and not alignment_model_cached(project):
                    raise ValueError("所选对齐模型缓存已改变，请刷新本地模型状态后重试")
                request = copy.deepcopy(project)
                if options.get("trust_master") is not None:
                    request["reference"] = {**(request.get("reference") or {
                        "text": "\n".join(cue_text(cue) for cue in request["cues"]), "sources": [], "status": "lyrics_found"}),
                        "reviewed": options["trust_master"]}
                result = align_project(request, path.parent, runner, progress, **align_options)
                if options.get("trust_master") is not None:
                    if "reference" in project:
                        result["reference"] = copy.deepcopy(project["reference"])
                    else:
                        result.pop("reference", None)
                runner.check()
                with self.lock:
                    self.check_revision(identifier, project["revision"])
                    shutil.copy2(path, path.with_suffix(".backup.json"))
                    result.pop("revision", None)
                    save_project(path, result)
                return self.get("asset", identifier)

            return self.submit(project["title"] + " · 歌词对齐", action, identifier,
                               {"operation": "align", "asset_id": identifier, "options": options})

    def match_singers(self, identifier):
        from .singer_identity import analyze_identities
        from .model_catalog import model_path
        from .production import stem_paths
        with self.lock:
            project = self.project(identifier)
            path = Path(self.get("asset", identifier)["path"])
            folder = path.parent.resolve()
            vocals = stem_paths(project, folder).get("vocals")
            if vocals is None:
                raise ValueError("请先准备完整人声音轨，再匹配参考身份")
            library = folder / "singer-references" / "library.json"
            if not library.is_file():
                raise ValueError("请在工程 singer-references/library.json 准备已确认的身份参考库")
            model_root = Path(os.environ.get("BILIKTV_SINGER_IDENTITY_ROOT", str(model_path("singer-identity/byol/model.ts").parent.parent)))

            def action(runner, progress, _):
                digest = self.source_fingerprint(vocals, runner, refresh=True)
                result = analyze_identities(project, vocals, library, model_root, runner, progress, reference_root=folder)
                result["binding"] = {"vocals_sha256": digest, "cues_sha256": self.identity_cue_digest(project)}
                if self.source_fingerprint(vocals, runner, refresh=True) != digest:
                    raise Conflict("人声音轨在身份匹配期间改变，请重新匹配")
                with self.lock:
                    runner.check()
                    self.check_revision(identifier, project["revision"])
                    updated = copy.deepcopy(project)
                    updated.pop("revision", None)
                    updated["singer_identity"] = result
                    shutil.copy2(path, path.with_suffix(".backup.json"))
                    save_project(path, updated)
                return self.get("asset", identifier)

            return self.submit(project["title"] + " · 参考身份匹配", action, identifier,
                               {"operation": "singers", "asset_id": identifier, "mode": "references"})

    @staticmethod
    def identity_cue_digest(project):
        cues = [(c["start"], c["end"], c.get("role", "lead"), bool((c.get("alignment") or {}).get("estimated")), c.get("overlap_state"))
                for c in project.get("cues", [])]
        return hashlib.sha256(json.dumps(cues).encode()).hexdigest()

    def identify_singers(self, identifier, mode="gender"):
        """Identify lyric singers from saved stems, preparing gender stems when needed."""
        from .production import stem_paths
        from .runtime import media_environment, separator_command
        from .singers import identify_singers
        import tempfile
        if mode == "references":
            return self.match_singers(identifier)
        if mode not in ("gender", "voices"):
            raise ValueError("演唱者识别方式无效")
        with self.lock:
            project = self.project(identifier)
            if not project["cues"]:
                raise ValueError("工程尚无可识别的歌词")
            path = Path(self.get("asset", identifier)["path"])

            def action(runner, progress, _):
                folder = path.parent.resolve()
                paths = stem_paths(project, folder)
                destination = None
                try:
                    result = copy.deepcopy(project)
                    if "male" not in paths or "female" not in paths:
                        source = paths.get("source") or (paths.get("processed") if project.get("separation_mode") == "none" else None)
                        if source is None:
                            raise ValueError("工程缺少原声音轨，无法识别演唱者")
                        self.require_ai("separation")
                        with tempfile.TemporaryDirectory(prefix=".singer-stems-", dir=folder) as temporary:
                            work = Path(temporary)
                            progress("分离男声与女声音轨…")
                            runner.run(separator_command(source, work, "roles",
                                                         project.get("separation_quality", "standard")), env=media_environment())
                            runner.check()
                            destination = folder / ("stems-singers-" + uuid.uuid4().hex[:12])
                            destination.mkdir()
                            for name in ("male", "female"):
                                source = work / (name + ".wav")
                                if not source.is_file():
                                    raise RuntimeError("分离器未生成男声与女声音轨")
                                shutil.copy2(source, destination / source.name)
                                result.setdefault("stems", {})[name] = (destination.relative_to(folder) / source.name).as_posix()
                            paths = {**paths, "male": destination / "male.wav", "female": destination / "female.wav"}
                    progress("判断每行演唱角色…" if mode == "gender" else "判断演唱角色并聚类音色…")
                    result = identify_singers(result, paths["male"], paths["female"], mode)
                    result["singer_mode"] = mode
                    runner.check()
                    result.pop("revision", None)
                    validate(result)
                    with self.lock:
                        self.check_revision(identifier, project["revision"])
                        shutil.copy2(path, path.with_suffix(".backup.json"))
                        save_project(path, result)
                    return self.get("asset", identifier)
                except BaseException:
                    if destination and destination.resolve().parent == folder and destination.name.startswith("stems-singers-"):
                        shutil.rmtree(destination)
                    raise

            return self.submit(project["title"] + " · 演唱者识别", action, identifier,
                               {"operation": "singers", "asset_id": identifier, "mode": mode})

    def retry(self, identifier):
        """Revalidate and enqueue the saved request of a failed or cancelled job."""
        from .preferences import JobRequest
        with self.lock:
            job = self.get("job", identifier)
            if job["status"] not in ("failed", "cancelled"):
                raise Conflict("只能重试失败或已取消的任务")
            recipe = self.get("recipe", identifier)
            operation = recipe.get("operation")
            if operation == "generate":
                return self.generate(JobRequest.model_validate(recipe["request"]))
            if operation == 'example':
                from .example import create_example
                return create_example(self)
            if operation == "export":
                return self.export(recipe["asset_id"])
            if operation == "workspace":
                result = self.open_workspace(recipe["asset_id"])
                if "job" not in result:
                    raise Conflict("编辑工程已就绪，请打开工程")
                return result["job"]
            if operation == "align":
                return self.align(recipe["asset_id"], recipe.get("options"))
            if operation == "singers":
                return self.identify_singers(recipe["asset_id"], recipe.get("mode", "gender"))
            if operation == "produce":
                return self.produce(recipe["asset_id"], recipe["request"])
            if operation == "separate":
                return self.separate(recipe["asset_id"], recipe["mode"], recipe.get("quality", "standard"), recipe.get("model_id"))
            if operation == "import":
                return self.import_asset(recipe["path"])
            if operation == "stem":
                return self.attach_stem(recipe["asset_id"], recipe["upload_id"], recipe["name"])
            if operation == "preview_mix":
                return self.preview_mix(recipe["asset_id"], recipe["mix"], recipe["start"])
            if operation == "harmony":
                return self.analyze_harmony(recipe["asset_id"], recipe.get("source", "auto"), recipe.get("model", "spectral"), recipe.get("meter_sections", []))
            if operation in ('practice_recording', 'practice_pitch'):
                from .recordings import PracticeRecordings
                recordings = PracticeRecordings(self)
                if operation == 'practice_pitch':
                    return recordings.analyze(recipe['recording_id'])
                return recordings.attach(recipe['asset_id'], {k: recipe[k] for k in ('revision', 'upload_id', 'offset')})
            raise ValueError("该历史任务没有可重试的制作请求")

    # region Song harmony
    @staticmethod
    def harmony_model_id(record):
        from .harmony_models import MODELS

        method = record["analysis"]["method"]
        if method in MODELS:
            return method
        if method.startswith("spectral-"):
            return "spectral"
        raise ValueError("和声分析方法无效")

    @staticmethod
    def checked_harmony_record(record):
        from .harmony import validate_analysis

        if (not isinstance(record, dict) or not isinstance(record.get("binding"), dict)
                or record["binding"].get("selector") not in ("instrumental", "source", "review", "media")
                or not isinstance(record["binding"].get("fingerprint"), str)
                or len(record["binding"]["fingerprint"]) != 64
                or any(char not in "0123456789abcdef" for char in record["binding"]["fingerprint"])):
            raise ValueError("工程和声记录无效，请重新分析歌曲")
        auxiliary = record['binding'].get('auxiliary', {})
        if (not isinstance(auxiliary, dict) or any(name not in ('source', 'review', 'media', 'vocals')
                or not isinstance(digest, str) or len(digest) != 64
                or any(char not in '0123456789abcdef' for char in digest) for name, digest in auxiliary.items())):
            raise ValueError('和声辅助音轨记录无效')
        return {"analysis": validate_analysis(record.get("analysis")), "binding": record["binding"]}

    def harmony_records(self, project, key, current):
        from .harmony_models import MODEL_LABELS

        if project is not None:
            saved = project.get("harmony_records", {})
        else:
            try:
                saved = self.get("harmony", key).get("records", {})
            except KeyError:
                saved = {}
        if not isinstance(saved, dict) or len(saved) > len(MODEL_LABELS) or any(model not in MODEL_LABELS for model in saved):
            raise ValueError("工程和声模型记录无效")
        records = {model: self.checked_harmony_record(value) for model, value in saved.items()}
        if any(self.harmony_model_id(value) != model for model, value in records.items()):
            raise ValueError("工程和声模型记录无效")
        if current is not None:
            records[self.harmony_model_id(current)] = current
        return records

    def harmony_context(self, identifier):
        """Load a canonical asset's source-bound analysis and edit revision."""
        with self.lock:
            asset = self.get("asset", identifier)
            if asset["kind"] not in ("project", "audio", "video"):
                raise ValueError("请选择歌曲音频、视频或制作工程")
            key = hashlib.sha256(os.path.normcase(str(Path(asset["path"]).resolve())).encode()).hexdigest()
            project = self.project(identifier) if asset["kind"] == "project" else None
            if project is not None:
                record, revision = project.get("harmony"), project["revision"]
            else:
                try:
                    record = self.get("harmony", key)["value"]
                except KeyError:
                    record = None
                revision = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if record is not None:
                record = self.checked_harmony_record(record)
            return asset, project, key, record, revision

    def harmony_source(self, asset, project, source="auto"):
        """Select original-pitch media using fixed source names, never client paths."""
        if source not in ("auto", "instrumental", "source", "review", "media"):
            raise ValueError("和声分析音源无效")
        path = Path(asset["path"])
        if project is None:
            if source not in ("auto", "source", "media"):
                raise ValueError("该资源没有独立伴奏音轨")
            if not path.is_file():
                raise ValueError("歌曲音源不存在")
            return path, "media"
        stems = project.get("stems", {})
        candidates = ("instrumental", "source", "review", "media") if source == "auto" else (("source", "review", "media") if source == "source" else (source,))
        for selector in candidates:
            name = stems.get(selector) if selector in ("source", "instrumental") else "review.wav" if selector == "review" else project["video"]
            if not name:
                continue
            try:
                return self.project_media(path, {"source": name}, "source"), selector
            except ValueError:
                if source not in ("auto", "source"):
                    raise
        raise ValueError("歌曲音源缺失，请导入原曲或先分离伴奏")

    @staticmethod
    def source_signature(path):
        """Snapshot filesystem identity before queueing expensive content reads."""
        stat = path.stat()
        return (str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)

    def source_fingerprint(self, path, runner=None, refresh=False):
        """Hash content so a source binding survives portable-project relocation."""
        key = self.source_signature(path)
        with self.lock:
            cached = self._fingerprints.get(key)
        if cached and not refresh:
            return cached
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while block := handle.read(1024 * 1024):
                if runner:
                    runner.check()
                digest.update(block)
        if self.source_signature(path) != key:
            raise Conflict("歌曲音源在读取期间发生变化，请重新分析")
        result = digest.hexdigest()
        with self.lock:
            if len(self._fingerprints) >= 128:
                self._fingerprints.clear()
            self._fingerprints[key] = result
        return result

    def harmony_auxiliary_path(self, asset, project, selector):
        if selector == 'vocals':
            if project is None or not project.get('stems', {}).get('vocals'):
                raise ValueError('人声音轨不存在')
            return self.project_media(Path(asset['path']), project['stems'], 'vocals')
        return self.harmony_source(asset, project, selector)[0]

    def harmony_changed(self, asset, project, record):
        """Detect a moved, replaced or missing analyzed source."""
        try:
            path, selector = self.harmony_source(asset, project, record["binding"]["selector"])
            return (selector != record["binding"]["selector"] or self.source_fingerprint(path) != record["binding"]["fingerprint"]
                    or any(self.source_fingerprint(self.harmony_auxiliary_path(asset, project, name)) != digest
                           for name, digest in record['binding'].get('auxiliary', {}).items()))
        except (ValueError, OSError):
            return True

    def harmony(self, identifier):
        """Expose analysis, stale-source state and a resumable queue identifier."""
        asset, project, key, record, revision = self.harmony_context(identifier)
        records = self.harmony_records(project, key, record)
        versions = {}
        for model, saved in records.items():
            analysis = copy.deepcopy(saved["analysis"])
            kind = "instrumental" if saved["binding"]["selector"] == "instrumental" else "source"
            analysis["source"] = {"kind": kind, "label": "分离伴奏（原调原速）" if kind == "instrumental" else "原曲音轨（原调原速）"}
            versions[model] = {"analysis": analysis, "fingerprint": saved["binding"]["fingerprint"], "source_changed": self.harmony_changed(asset, project, saved),
                               "same_source": bool(record and all(saved['binding'][field] == record['binding'][field]
                                                                 for field in ('selector', 'fingerprint')))}
        current_model = self.harmony_model_id(record) if record else None
        active = {job["id"] for job in self.records("job") if job["status"] in ("queued", "running")}
        job_id = None
        for recipe in self.records("recipe"):
            if recipe["id"] not in active or recipe.get("operation") != "harmony":
                continue
            other = self.get("asset", recipe["asset_id"])
            if os.path.normcase(str(Path(other["path"]).resolve())) == os.path.normcase(str(Path(asset["path"]).resolve())):
                job_id = recipe["id"]
                break
        from .harmony_models import model_status
        return {"analysis": versions[current_model]["analysis"] if current_model else None,
                "analyses": versions, "current_model": current_model, "revision": revision, "models": model_status(),
                "source_changed": versions[current_model]["source_changed"] if current_model else False, "job_id": job_id}

    def store_harmony(self, identifier, record, expected):
        """Commit a completed analysis or correction only at its original revision."""
        with self.lock:
            asset, project, key, current, revision = self.harmony_context(identifier)
            if revision != expected:
                raise Conflict("歌曲工程或和声分析已被修改，请重新载入")
            if self.harmony_changed(asset, project, record):
                raise Conflict("歌曲音源已改变，请重新分析")
            records = self.harmony_records(project, key, current)
            records[self.harmony_model_id(record)] = record
            if project is not None:
                path = Path(asset["path"])
                shutil.copy2(path, path.with_suffix(".backup.json"))
                project.pop("revision", None)
                project["harmony"] = record
                project["harmony_records"] = records
                save_project(path, project)
            else:
                self.put("harmony", {"id": key, "value": record, "records": records})

    def select_harmony(self, identifier, revision, model):
        with self.lock:
            if self.asset_busy(identifier):
                raise Conflict("该歌曲正在处理，请等待任务完成")
            _, project, key, current, expected = self.harmony_context(identifier)
            if revision != expected:
                raise Conflict("和声分析版本已更新，请重新载入")
            records = self.harmony_records(project, key, current)
            if model not in records:
                raise ValueError("该模型尚无保存的和声分析")
            self.store_harmony(identifier, records[model], expected)
            return self.harmony(identifier)

    def analyze_harmony(self, identifier, source="auto", model="spectral", meter_sections=None):
        """Queue cancellable song analysis with revision and source-content guards."""
        if source not in ("auto", "source", "instrumental"):
            raise ValueError("和声分析音源无效")
        from .harmony_models import MODEL_LABELS
        if model not in MODEL_LABELS:
            raise ValueError("和声分析模型无效")
        from .harmony import validate_meter_sections
        meter_sections = validate_meter_sections(meter_sections or [])
        if meter_sections and model != 'structured':
            raise ValueError('分段拍号仅用于结构化和声')
        with self.lock:
            asset, project, _, _, revision = self.harmony_context(identifier)
            path, selector = self.harmony_source(asset, project, source)
            signature = self.source_signature(path)
            auxiliary_paths = {}
            rhythm_selector = None
            if model == 'structured':
                rhythm, rhythm_selector = self.harmony_source(asset, project, 'source')
                auxiliary_paths[rhythm_selector] = rhythm
                if project is not None and project.get('stems', {}).get('vocals'):
                    auxiliary_paths['vocals'] = self.harmony_auxiliary_path(asset, project, 'vocals')
            auxiliary_signatures = {name: self.source_signature(value) for name, value in auxiliary_paths.items()}

            def action(runner, progress, job_id):
                from .harmony import analyze_harmony, validate_analysis
                runner.check()
                if self.source_signature(path) != signature or self.harmony_context(identifier)[4] != revision:
                    raise Conflict("歌曲音源已改变，请重新提交分析")
                progress("核验歌曲音源")
                fingerprint = self.source_fingerprint(path, runner, refresh=True)
                if any(self.source_signature(value) != auxiliary_signatures[name] for name, value in auxiliary_paths.items()):
                    raise Conflict('旋律或节拍音轨已改变，请重新分析')
                auxiliary_hashes = {name: self.source_fingerprint(value, runner, refresh=True) for name, value in auxiliary_paths.items()}
                extra = ({'rhythm_path': auxiliary_paths[rhythm_selector], 'melody_path': auxiliary_paths.get('vocals'),
                          'meter_sections': meter_sections}
                         if model == 'structured' else {})
                result = validate_analysis(analyze_harmony(path, runner, progress, model=model, **extra) if model != "spectral"
                                           else analyze_harmony(path, runner, progress))
                runner.check()
                record = {"analysis": result, "binding": {"selector": selector, "fingerprint": fingerprint}}
                if auxiliary_hashes:
                    record['binding']['auxiliary'] = auxiliary_hashes
                target = self.harmony_audio_path(asset, record)
                part = None
                try:
                    if not target.is_file():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        part = target.with_name(job_id + ".partial.wav")
                        progress("准备原调歌曲试听音轨")
                        runner.ffmpeg("-i", path, "-map", "0:a:0", "-vn", "-t", str(result["duration"]),
                                      "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", part)
                    else:
                        progress("复用原调歌曲试听音轨")
                    if self.source_fingerprint(path, runner, refresh=True) != fingerprint:
                        raise Conflict("歌曲音源在分析期间发生变化，请重新分析")
                    if any(self.source_fingerprint(value, runner, refresh=True) != auxiliary_hashes[name]
                           for name, value in auxiliary_paths.items()):
                        raise Conflict('旋律或节拍音轨在分析期间发生变化，请重新分析')
                    with self.lock:
                        runner.check()
                        if self.harmony_context(identifier)[4] != revision:
                            raise Conflict("歌曲工程或和声分析已被修改，请重新载入")
                        self.harmony_audio_path(asset, record)
                        if part is not None:
                            part.replace(target)
                        elif not target.is_file():
                            raise Conflict("歌曲试听音轨在分析期间消失，请重新分析")
                        self.store_harmony(identifier, record, revision)
                finally:
                    if part is not None:
                        part.unlink(missing_ok=True)
                return self.get("asset", identifier)

            return self.submit(asset["title"] + " · 歌曲和声分析", action, identifier,
                               {"operation": "harmony", "asset_id": identifier, "source": source, "model": model,
                                "meter_sections": meter_sections})

    def save_harmony(self, identifier, revision, analysis):
        """Validate manual key and chord edits while preserving source provenance."""
        from .harmony import validate_analysis
        with self.lock:
            if self.asset_busy(identifier):
                raise Conflict("该歌曲正在处理，请等待任务完成")
            _, _, _, record, current = self.harmony_context(identifier)
            if revision != current:
                raise Conflict("歌曲工程或和声分析已被修改，请重新载入")
            if not record:
                raise ValueError("请先分析歌曲，再修订和弦")
            public = self.harmony(identifier)["analysis"]
            if any(value != public.get(key) for key, value in analysis.items() if key not in ("key", "segments", "structure_correction")):
                raise ValueError("只能修订调性与和弦片段，不能修改分析音源或方法")
            updated = copy.deepcopy(record)
            updated["analysis"] = validate_analysis({**record["analysis"],
                "key": analysis.get("key", record["analysis"]["key"]),
                "segments": analysis.get("segments", record["analysis"]["segments"]),
                "structure_correction": analysis.get("structure_correction", record["analysis"].get("structure_correction"))}, duration=record["analysis"]["duration"])
            correction = updated['analysis'].get('structure_correction')
            previous = record['analysis'].get('structure_correction')
            if correction and correction != previous:
                correction['revision'] = (previous or {}).get('revision', 0) + 1
            self.store_harmony(identifier, updated, revision)
            return self.harmony(identifier)

    def harmony_audio(self, identifier, revision=None):
        """Return the exact unshifted source used by the saved chord timeline."""
        asset, project, _, record, current = self.harmony_context(identifier)
        if revision is not None and revision != current:
            raise Conflict("和声分析版本已更新，请重新载入")
        if not record:
            raise ValueError("请先分析歌曲")
        if self.harmony_changed(asset, project, record):
            raise Conflict("歌曲音源已改变，请重新分析")
        path = self.harmony_audio_path(asset, record)
        if not path.is_file():
            raise ValueError("歌曲试听音轨缺失，请重新分析")
        return path

    @staticmethod
    def harmony_audio_name(record):
        """Derive a portable audio name from a validated content digest."""
        binding = record.get("binding", {}) if isinstance(record, dict) else {}
        digest = binding.get("fingerprint") if isinstance(binding, dict) else None
        if not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("工程和声音轨标识无效")
        return "harmony/" + digest + ".wav"

    def harmony_audio_path(self, asset, record):
        """Keep normalized listening audio inside its project or studio cache."""
        folder = Path(asset["path"]).resolve().parent if asset["kind"] == "project" else self.root
        expected = folder / self.harmony_audio_name(record)
        target = expected.resolve()
        if target != expected or not target.is_relative_to(folder) or any(
                part.is_symlink() for part in (expected, *expected.parents) if part != folder and part.is_relative_to(folder)):
            raise ValueError("歌曲试听音轨不在工程目录中")
        return target
    # endregion

    @staticmethod
    def bundle_names(project):
        """Validate the media names before reading or extracting a project bundle."""
        from .harmony_models import MODEL_LABELS

        stems = project.get("stems", {})
        if not isinstance(stems, dict) or any(not isinstance(name, str) for name in stems.values()):
            raise ValueError("工程音轨清单无效")
        names = {project["video"], project["audio"], *stems.values()}
        if project.get("harmony") is not None:
            names.add(Studio.harmony_audio_name(project["harmony"]))
        records = project.get("harmony_records", {})
        if not isinstance(records, dict) or len(records) > len(MODEL_LABELS) or any(model not in MODEL_LABELS for model in records):
            raise ValueError("工程和声模型记录无效")
        names.update(Studio.harmony_audio_name(record) for record in records.values())
        return names

    @staticmethod
    def bundle_files(path, project):
        """Collect only project-owned media references and useful review sidecars."""
        folder = Path(path).resolve().parent
        names = Studio.bundle_names(project)
        names.update(name for name in ("review.wav", "vocals.wav", "inference.json") if (folder / name).is_file())
        result = {}
        for name in names:
            relative = Path(name)
            target = (folder / relative).resolve()
            if (relative.is_absolute() or ".." in relative.parts or ":" in name or "\\" in name
                    or not target.is_relative_to(folder) or target == folder or not target.is_file()
                    or any(part.is_symlink() for part in (folder / relative, *(folder / relative).parents) if part != folder and part.is_relative_to(folder))):
                raise ValueError("工程媒体缺失或路径不在工程目录中")
            result[relative.as_posix()] = target
        return result

    def export_bundle(self, path, project, target, runner):
        """Write a portable editable project with only its referenced local media."""
        files = self.bundle_files(path, project)
        snapshot = copy.deepcopy(project)
        snapshot.pop("revision", None)
        snapshot.pop("preview", None)
        part = target.with_suffix(".partial.zip")
        try:
            with zipfile.ZipFile(part, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as archive:
                archive.writestr("project.json", json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8"))
                for name, source in sorted(files.items()):
                    if name == "project.json":
                        raise ValueError("工程媒体文件名与工程描述冲突")
                    with source.open("rb") as incoming, archive.open(name, "w", force_zip64=True) as outgoing:
                        while block := incoming.read(1024 * 1024):
                            runner.check()
                            outgoing.write(block)
            runner.check()
            part.rename(target)
            return target
        finally:
            part.unlink(missing_ok=True)

    def import_asset(self, source):
        """Import existing media or unpack a bounded portable project for editing."""
        path = Path(source).expanduser().resolve()
        if path.suffix.lower() not in (".json", ".mp4", ".zip") or not path.is_file():
            raise ValueError("请选择工程 JSON、工程 ZIP 或 MP4 成品")
        if path.suffix.lower() == ".json":
            self.bundle_files(path, load_project(path))

        def action(runner, progress, _):
            imported = path
            if path.suffix.lower() == ".zip":
                import tempfile
                progress("检查并解包工程…")
                with tempfile.TemporaryDirectory(prefix=".import-", dir=self.output) as temp:
                    folder = Path(temp)
                    with zipfile.ZipFile(path) as archive:
                        entries = archive.infolist()
                        names = [entry.filename for entry in entries]
                        if (len(entries) > 64 or len(set(names)) != len(names) or "project.json" not in names
                                or sum(entry.file_size for entry in entries) > 20 * 1024**3
                                or archive.getinfo("project.json").file_size > 2_000_000):
                            raise ValueError("工程包内容或大小无效")
                        project = json.loads(archive.read("project.json").decode("utf-8-sig"))
                        project.pop("preview", None)
                        validate(project)
                        expected = {"project.json", *self.bundle_names(project),
                                    "review.wav", "vocals.wav", "inference.json"}
                        for entry in entries:
                            relative = Path(entry.filename)
                            target = (folder / relative).resolve()
                            if (entry.filename not in expected or relative.is_absolute() or ".." in relative.parts
                                    or ":" in entry.filename or "\\" in entry.filename or entry.is_dir()
                                    or not target.is_relative_to(folder) or target == folder):
                                raise ValueError("工程包包含无效路径或未引用文件")
                            target.parent.mkdir(parents=True, exist_ok=True)
                            with archive.open(entry) as incoming, target.open("xb") as outgoing:
                                size = 0
                                while block := incoming.read(1024 * 1024):
                                    runner.check()
                                    size += len(block)
                                    if size > entry.file_size:
                                        raise ValueError("工程包文件大小无效")
                                    outgoing.write(block)
                    self.bundle_files(folder / "project.json", project)
                    save_project(folder / "project.json", project)
                    runner.check()
                    self.preview(folder / "project.json", runner)
                    destination = self.output / (safe_name(project["title"]) + "_project_" + uuid.uuid4().hex[:8])
                    folder.rename(destination)
                    imported = destination / "project.json"
            elif path.suffix.lower() == ".json":
                progress("准备工程播放预览…")
                self.preview(path, runner)
            return self.register(imported)

        return self.submit(path.stem, action, recipe={"operation": "import", "path": str(path)})

    def produce(self, identifier, request):
        """Queue an audio, video, DAW or portable-project export from saved media."""
        from .production import MixSettings, export_daw_bundle, render_mix
        from .subtitles import write_ass
        import tempfile
        if (not isinstance(request, dict) or set(request) - {"format", "mix", "burn_subtitles", "revision"}
                or request.get("format") not in ("audio", "video", "stems", "project")
                or type(request.get("burn_subtitles", False)) is not bool):
            raise ValueError("制作导出选项无效")
        settings = MixSettings.model_validate(request.get("mix", {}))
        format = request["format"]
        with self.lock:
            project = self.project(identifier)
            if request.get("revision") is not None and request["revision"] != project["revision"]:
                raise Conflict("工程已更新，请重新载入后导出")
            path = Path(self.get("asset", identifier)["path"])
            if request.get("burn_subtitles") and format == "video":
                validate(project)
            harmony = (project.get('harmony') or {}).get('analysis') or {}
            if (settings.click and settings.click_source == 'structure') or (format == 'stems' and (harmony.get('structure') or harmony.get('structure_correction'))):
                if self.harmony(identifier)['source_changed']:
                    raise Conflict("歌曲音源已改变，请重新分析后使用结构")
            request = {"format": format, "mix": settings.model_dump(), "burn_subtitles": request.get("burn_subtitles", False)}

            def action(runner, progress, _):
                suffix = {"audio": ".wav", "video": ".mp4", "stems": ".zip", "project": ".zip"}[format]
                target = self.output / (safe_name(project["title"]) + "_" + format + "_" + uuid.uuid4().hex[:8] + suffix)
                progress({"audio": "生成无损混音…", "video": "生成演唱视频…", "stems": "生成 DAW 分轨工程包…", "project": "打包可携带工程…"}[format])
                if format == "project":
                    self.export_bundle(path, project, target, runner)
                elif format == "stems":
                    export_daw_bundle(project, path.parent, target, settings, runner)
                elif format == "audio":
                    render_mix(project, path.parent, target, settings, runner)
                else:
                    with tempfile.TemporaryDirectory(prefix=".render-", dir=self.output) as folder:
                        mixed = Path(folder) / "mix.wav"
                        render_mix(project, path.parent, mixed, settings, runner)
                        subtitles = None
                        if request["burn_subtitles"]:
                            snapshot = copy.deepcopy(project)
                            snapshot["duration"] /= settings.tempo
                            for cue in snapshot["cues"]:
                                cue["start"] /= settings.tempo
                                cue["end"] /= settings.tempo
                                for word in cue.get("words", []):
                                    word["start"] /= settings.tempo
                                    word["end"] /= settings.tempo
                            subtitles = Path(folder) / "lyrics.ass"
                            write_ass(snapshot, subtitles)
                        from .subtitles import font_path, subtitle_style
                        fontsdir = font_path(project["language"], subtitle_style(project)["font_family"]).parent if subtitles else None
                        render(self.project_media(path, project, "video"), mixed, target, 0, runner,
                               subtitles=subtitles, compatible=True, tempo=settings.tempo, sample_rate=settings.sample_rate, fontsdir=fontsdir)
                runner.check()
                return self.register(target, project["title"], source_asset_id=identifier, source_revision=project["revision"], production=request)

            return self.submit(project["title"] + " · 制作导出", action, identifier,
                               {"operation": "produce", "asset_id": identifier, "request": request})

    def preview_mix(self, identifier, mix, start=0, revision=None):
        """Queue a short excerpt so a mix can be auditioned before full export."""
        from .production import MixSettings, render_mix
        import math
        settings = MixSettings.model_validate(mix)
        with self.lock:
            project = self.project(identifier)
            path = Path(self.get("asset", identifier)["path"])
            if revision is not None and revision != project["revision"]:
                raise Conflict("工程已更新，请重新载入后试听")
            if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or not 0 <= start < project["duration"]:
                raise ValueError("试听起点需要位于歌曲时长之内")
            if settings.click and settings.click_source == 'structure' and self.harmony(identifier)['source_changed']:
                raise Conflict("歌曲音源已改变，请重新分析后使用结构")
            length = min(20, project["duration"] - start)

            def action(runner, progress, _):
                progress("生成混音试听片段…")
                target = self.output / (safe_name(project["title"]) + "_preview_" + uuid.uuid4().hex[:8] + ".wav")
                render_mix(project, path.parent, target, settings, runner, start=start, length=length)
                return self.register(target, project["title"] + f" · {length:g} 秒试听", source_asset_id=identifier, source_revision=project["revision"],
                                     production={"format": "preview", "mix": settings.model_dump(), "start": start, "length": length})

            return self.submit(project["title"] + " · 混音试听", action, identifier,
                               {"operation": "preview_mix", "asset_id": identifier, "mix": settings.model_dump(), "start": start})

    def separate(self, identifier, mode, quality="standard", model_id=None):
        """Reprocess retained source audio and replace project metadata atomically."""
        from .production import separate_project
        from .separate import separation_model
        separation_model(mode, model_id)
        if mode not in ("all", "male", "female") or quality not in ("standard", "quality"):
            raise ValueError("分离模式或质量无效")
        with self.lock:
            project = self.project(identifier)
            self.require_ai("separation")
            path = Path(self.get("asset", identifier)["path"])

            def action(runner, progress, _):
                options = {"quality": quality, **({"model_id": model_id} if model_id else {})}
                result = separate_project(project, path.parent, mode, runner, progress, **options)
                runner.check()
                progress("准备新伴奏预览…")
                result["preview"] = "preview-" + uuid.uuid4().hex[:12] + ".mp4"
                render(self.project_media(path, result, "video"), self.project_media(path, result, "audio"),
                       path.parent / result["preview"], result["key"], runner, compatible=True)
                runner.check()
                with self.lock:
                    self.check_revision(identifier, project["revision"])
                    shutil.copy2(path, path.with_suffix(".backup.json"))
                    result.pop("revision", None)
                    save_project(path, result)
                return self.get("asset", identifier)

            return self.submit(project["title"] + " · 更新分轨", action, identifier,
                               {"operation": "separate", "asset_id": identifier, "mode": mode, "quality": quality, "model_id": model_id})

    def attach_stem(self, identifier, upload_id, name):
        """Add an imported band stem on the project's original zero-based timeline."""
        if name not in ("drums", "bass", "other", "guitar", "keys", "harmony"):
            raise ValueError("请选择鼓、贝斯、其他乐器、吉他、键盘或和声")
        with self.lock:
            project = self.project(identifier)
            path = Path(self.get("asset", identifier)["path"])
            upload = self.get("upload", upload_id)

            def action(runner, progress, _):
                progress("对齐并保存乐队音轨…")
                folder = path.parent / ("stems-" + uuid.uuid4().hex[:12])
                folder.mkdir()
                target = folder / (name + ".wav")
                try:
                    runner.ffmpeg("-i", upload["path"], "-vn", "-af", "apad", "-t", str(project["duration"]),
                                  "-ac", "2", "-ar", "44100", "-c:a", "pcm_f32le", target)
                    runner.check()
                    result = copy.deepcopy(project)
                    result.setdefault("stems", {})[name] = target.relative_to(path.parent).as_posix()
                    result.pop("revision", None)
                    with self.lock:
                        self.check_revision(identifier, project["revision"])
                        shutil.copy2(path, path.with_suffix(".backup.json"))
                        save_project(path, result)
                    return self.get("asset", identifier)
                except BaseException:
                    if folder.resolve().parent == path.parent.resolve():
                        shutil.rmtree(folder)
                    raise

            return self.submit(project["title"] + " · 导入乐队音轨", action, identifier,
                               {"operation": "stem", "asset_id": identifier, "upload_id": upload_id, "name": name})

    def waveform(self, identifier, bins=800, source="review", revision=None):
        """Read a compact peak envelope from review audio or a bound harmony mix."""
        import wave
        import numpy as np
        if type(bins) is not int or not 256 <= bins <= 2048:
            raise ValueError("波形采样数需要介于 256 与 2048")
        if source not in ("review", "harmony"):
            raise ValueError("波形音源无效")
        if source == "harmony" and not revision:
            raise ValueError("和声波形需要当前分析版本")
        path = self.harmony_audio(identifier, revision) if source == "harmony" else self.media(identifier, audio=True)
        stat = path.stat()
        cache_id = f"{identifier}:{source}:{path.name}:{bins}:{stat.st_size}:{stat.st_mtime_ns}"
        try:
            return self.get("waveform", cache_id)["value"]
        except KeyError:
            pass
        with wave.open(str(path), "rb") as audio:
            if audio.getsampwidth() != 2 or audio.getnchannels() not in (1, 2):
                raise ValueError("波形预览需要 16 位单声道或立体声试听音轨")
            total, rate = audio.getnframes(), audio.getframerate()
            peaks = []
            consumed = 0
            for index in range(bins):
                end = (index + 1) * total // bins
                values = np.frombuffer(audio.readframes(end - consumed), dtype="<i2").astype(np.int32)
                peaks.append(round(float(np.abs(values).max(initial=0)) / 32768, 4))
                consumed = end
        value = {"duration": total / rate, "peaks": peaks}
        self.put("waveform", {"id": cache_id, "value": value})
        return value

    def track_waveform(self, identifier, track_id, bins=800):
        """Return exact, bounded-memory peaks for an available project stem."""
        import numpy as np
        import soundfile as sf
        if type(bins) is not int or not 256 <= bins <= 2048:
            raise ValueError("波形采样数需要介于 256 与 2048")
        path = self.track_audio(identifier, track_id)
        stat = path.stat()
        cache_id = f"{identifier}:track:{track_id}:{path}:{bins}:{stat.st_size}:{stat.st_mtime_ns}"
        try:
            return self.get("waveform", cache_id)["value"]
        except KeyError:
            pass
        try:
            with sf.SoundFile(path) as audio:
                total, rate = len(audio), audio.samplerate
                peaks = []
                consumed = 0
                for index in range(bins):
                    end = (index + 1) * total // bins
                    peak = 0.0
                    while consumed < end:
                        samples = audio.read(min(65536, end - consumed), dtype="float32", always_2d=True)
                        peak = max(peak, float(np.max(np.abs(samples), initial=0)))
                        consumed += len(samples)
                    peaks.append(round(min(peak, 1.0), 4))
        except (RuntimeError, OSError) as error:
            raise ValueError("无法读取音轨波形") from error
        value = {"duration": total / rate, "peaks": peaks}
        self.put("waveform", {"id": cache_id, "value": value})
        return value

    def import_lyrics(self, identifier, text, reference=None, trust_master=False):
        """Apply a lyric source to the editable timeline."""
        from .subtitles import annotate, replace_lyrics
        from .lyrics_api import source_list
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 10000:
            raise ValueError("歌词需要包含文字，整首最多 10000 字")
        with self.lock:
            project = self.project(identifier)
            provisional = bool(project["cues"]) and all(
                (cue.get("alignment") or {}).get("estimated") for cue in project["cues"])
            metadata = {"text": text, "sources": [], "status": "lyrics_found", "reviewed": trust_master}
            if reference is not None:
                if not isinstance(reference, dict):
                    raise ValueError("歌词来源信息无效")
                sources = reference.get("sources", [])
                if not isinstance(sources, list) or len(sources) > 100 or any(not isinstance(item, dict) for item in sources):
                    raise ValueError("歌词来源列表无效")
                metadata["sources"] = source_list(sources)[:25]
                for field in ("retrieved_text", "song", "artist", "version", "provider", "retrieved_at"):
                    value = reference.get(field)
                    if value is not None:
                        if not isinstance(value, str) or len(value) > (20000 if field == "retrieved_text" else 1000):
                            raise ValueError("歌词来源信息无效或过长")
                        metadata[field] = value
            project["reference"] = metadata
            if project["cues"]:
                project, _ = replace_lyrics(project, text)
                if provisional:
                    for cue in project["cues"]:
                        cue["alignment"] = {"uncertain": True, "estimated": True, "probability": 0}
            else:
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                duration = project["duration"] / len(lines)
                project["cues"] = [{"start": round(i * duration, 3), "end": round((i + 1) * duration, 3),
                                     "tokens": annotate(line, project["language"]), "reviewed": trust_master,
                                     "alignment": {"uncertain": True, "estimated": True, "probability": 0}}
                                    for i, line in enumerate(lines)]
            if trust_master:
                for cue in project["cues"]:
                    cue["reviewed"] = True
            project.pop("lyrics_search", None)
            return self.save(identifier, project, keep_estimated=True)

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
        """Cancel owned work before releasing the database and worker lock."""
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
                    if self.media_executor is not None:
                        self.media_executor.shutdown(wait=True)
                finally:
                    try:
                        if self.db is not None:
                            self.db.close()
                    finally:
                        self._worker_lock.close()
                        self._closed = True
