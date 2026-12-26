"""Workspace library, project concurrency, and cancellable media job orchestrator."""
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
import copy
import hashlib
import importlib.util
import json
import logging
import math
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import uuid
import wave
import zipfile

from ..harmony.analyzer import validate_analysis
from ..harmony.service import HarmonyService
from ..lyrics import subtitles as _subtitles
from ..lyrics.subtitles import (
    annotate,
    cue_text,
    imported_cues,
    invalidate_word_timing,
    load_project,
    replace_lyrics,
    save_project,
    validate,
    validate_words,
    validate_lyrics_text,
)
from ..lyrics.vision import guess_language
from ..media.pipeline import export_project, make_ktv, render, safe_name
from ..media.sources import SourceProviderError, SourceRegistry, lyric_query
from .config import Cancelled, Runner, media_environment, separator_command
from .events import EventBus
from .models import dependency_blockers
from .preferences import JobRequest, Preferences
from .store import Conflict, ProjectSummaryCache, RecordStore, StudioBusy, acquire_worker_lock

logger = logging.getLogger(__name__)

_EDITABLE_PROJECT_FIELDS = {
    "revision",
    "title",
    "language",
    "cues",
    "reference",
    "singers",
    "role_colors",
    "singer_mode",
    "subtitle_style",
    "lyrics_search",
    "mix_settings",
    "practice_bookmarks",
}

_IMMUTABLE_PROJECT_FIELDS = (
    "song",
    "artist",
    "video",
    "audio",
    "duration",
    "key",
    "bpm",
    "version",
    "stems",
    "inference",
    "preview",
    "separation_mode",
    "separation_quality",
    "harmony",
    "harmony_records",
    "singer_identity",
)


class Studio:
    """Coordinate persistent song projects, exports, and bounded GPU/media workers."""

    def __init__(self, directory: str | Path, events: EventBus | None = None, sources: SourceRegistry | None = None):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.output = self.root / "library"
        self.uploads = self.root / "uploads"
        self.lock = threading.RLock()
        self._close_lock = threading.Lock()
        self._closed = self._closing = False
        self.store: RecordStore | None = None
        self.executor: ThreadPoolExecutor | None = None
        self.media_executor: ThreadPoolExecutor | None = None
        self.runners: dict[str, Runner] = {}
        self.futures: dict[str, tuple] = {}
        self.closers: dict[str, Callable[[], None]] = {}
        self.busy_assets: set[str] = set()
        self._fingerprints: dict[tuple, str] = {}
        self.summary_cache = ProjectSummaryCache()
        self.events = events or EventBus()
        self.sources = sources if sources is not None else SourceRegistry()
        self.harmony_service = HarmonyService(self)
        self._worker_lock = acquire_worker_lock(self.root / "worker.lock")
        try:
            self.output.mkdir(exist_ok=True)
            self.uploads.mkdir(exist_ok=True)
            self.store = RecordStore(self.root / "studio.sqlite3", self.lock)
            self.store.relocate_media(self.root)
            # NOTE: Model jobs share one GPU lane; media-only jobs run in a bounded parallel lane.
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ktv-model")
            self.media_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ktv-media")
            for job in self.records("job"):
                if job["status"] in ("queued", "running"):
                    job.update(status="failed", stage="处理服务已重启，请重新提交任务", error="任务中断")
                    self.put("job", job)
        except BaseException:
            self.close()
            raise

    # region Persistence & state
    def notify(self, topic: str = "state", payload: dict | None = None) -> None:
        self.events.publish(topic, payload)

    def put(self, kind: str, record: dict) -> dict:
        return self.store.put(kind, record)

    def get(self, kind: str, identifier: str) -> dict:
        return self.store.get(kind, identifier)

    def records(self, kind: str) -> list[dict]:
        return self.store.records(kind)

    def settings(self, value: dict | None = None) -> dict:
        if value is not None:
            saved = Preferences.model_validate(value).model_dump()
            self.put("settings", {"id": "default", "value": saved})
            self.notify("state")
            return saved
        try:
            return Preferences.model_validate(self.get("settings", "default")["value"]).model_dump()
        except KeyError:
            return Preferences().model_dump()

    def _linked_assets(self, jobs: list[dict]) -> dict[str, dict]:
        by_id = {asset["id"]: asset for asset in self.records("asset")}
        for job in jobs:
            source = by_id.get(job.get("source_asset_id"))
            output = by_id.get(job.get("asset_id"))
            if source and output and source["kind"] == "project" and source["id"] != output["id"]:
                output.setdefault("source_asset_id", source["id"])
        return by_id

    def state(self) -> dict:
        jobs = self.records("job")
        by_id = self._linked_assets(jobs)
        assets = by_id.values()
        titles = {asset["id"]: asset["title"] for asset in assets}
        for asset in assets:
            asset["project_id"] = self.project_id(asset["id"], by_id)
        for job in jobs:
            ref = job.get("source_asset_id") or job.get("asset_id")
            job.setdefault("project_id", self.project_id(ref, by_id) if ref else job["id"])
            if job.get("operation") == "generate" and job["status"] == "completed":
                job["title"] = titles.get(job.get("asset_id"), job["title"])[:200]

        outputs_by_project: dict[str, list[dict]] = {}
        for item in assets:
            if item.get("source_revision") and item.get("project_id"):
                outputs_by_project.setdefault(item["project_id"], []).append(item)

        library = []
        for asset in assets:
            public = {k: v for k, v in asset.items() if k != "path"}
            if asset["kind"] == "project":
                summary = self.summary_cache.summarize(asset["path"])
                if summary is None:
                    public["readiness"] = ["工程不可用"]
                else:
                    readiness = list(summary["readiness"])
                    todo = dict(summary["todo"])
                    related_outputs = outputs_by_project.get(asset["id"], [])
                    if related_outputs and related_outputs[0]["source_revision"] != summary["revision"]:
                        readiness.append("输出过期")
                        todo["output"] = 1
                    public.update(
                        readiness=readiness,
                        todo=todo,
                        edited_at=summary["edited_at"],
                        duration=summary["duration"],
                        language=summary["language"],
                        song=summary["song"],
                        artist=summary["artist"],
                        cue_count=summary["cue_count"],
                        word_timed_count=summary["word_timed_count"],
                        reviewed_count=summary["reviewed_count"],
                        has_stems=summary["has_stems"],
                        stem_kinds=summary["stem_kinds"],
                        singers=summary["singers"],
                        singer_count=summary["singer_count"],
                        has_harmony=summary["has_harmony"],
                        musical_key=summary["musical_key"],
                        mix_key=summary["mix_key"],
                        mix_tempo=summary["mix_tempo"],
                    )
            elif Path(asset["path"]).is_file():
                public["readiness"] = ["可下载" if asset["kind"] == "bundle" else "可播放"]
            else:
                public["readiness"] = ["媒体不可用"]
            library.append(public)
        return {"settings": self.settings(), "jobs": jobs, "library": library}

    @staticmethod
    def ai_dependencies() -> dict[str, bool]:
        groups = {
            "separation": ("torch", "audio_separator", "onnxruntime"),
            "transcription": ("torch", "whisper", "stable_whisper"),
            "alignment": ("torch", "stable_whisper"),
            "vision": ("rapidocr", "onnxruntime", "cv2"),
        }
        return {kind: all(importlib.util.find_spec(name) is not None for name in names) for kind, names in groups.items()}

    def require_ai(self, *kinds: str) -> None:
        if dependency_blockers(self.ai_dependencies(), kinds):
            raise ValueError("当前核心安装尚未包含所需 AI 组件；请在工作室主机运行 install-ai 安装完整环境")

    def register(self, path: str | Path, title: str | None = None, **metadata) -> dict:
        path = Path(path).resolve()
        if not path.is_file():
            raise ValueError("资源文件不存在")
        kind = {".json": "project", ".wav": "audio", ".flac": "audio", ".zip": "bundle"}.get(path.suffix.lower(), "video")
        if kind == "project":
            project = load_project(path)
            self.project_media(path, project, "video")
            self.project_media(path, project, "audio")
            title = title or project["title"]
            self.summary_cache.invalidate(path)
        record = {
            "id": uuid.uuid4().hex,
            "title": title or path.stem,
            "kind": kind,
            "path": str(path),
            "created_at": time.time(),
            **metadata,
        }
        with self.lock:
            canonical = os.path.normcase(str(path))
            for existing in self.records("asset"):
                if os.path.normcase(str(Path(existing["path"]).resolve())) == canonical:
                    return existing
            saved = self.put("asset", record)
        self.notify("state")
        return saved

    def delete_asset(self, identifier: str) -> None:
        with self.lock:
            if self.asset_busy(identifier):
                raise Conflict("该歌曲正在执行任务，请等待完成或取消任务后再删除")
            asset = self.get("asset", identifier)
            related = [item for item in self.records("asset") if item["id"] == identifier or self.project_id(item["id"]) == identifier]
            for item in related:
                with self.store.db:
                    self.store.db.execute("DELETE FROM records WHERE kind='asset' AND id=?", (item["id"],))
                path = Path(item["path"]).resolve()
                self.summary_cache.invalidate(path)
                if item["kind"] == "project" and path.parent.resolve().is_relative_to(self.output.resolve()) and path.parent != self.output.resolve():
                    shutil.rmtree(path.parent, ignore_errors=True)
                elif path.is_relative_to(self.output.resolve()) and path.is_file():
                    path.unlink(missing_ok=True)
        self.notify("state")

    def delete_exports(self, project_id: str, identifiers: list[str]) -> list[str]:
        with self.lock:
            if self.get("asset", project_id)["kind"] != "project" or not identifiers:
                raise ValueError("请选择工程及其成品")
            if self.asset_busy(project_id):
                raise Conflict("工程正在处理，请稍后再删除成品")
            assets = self._linked_assets(self.records("job"))
            targets = {}
            for identifier in identifiers:
                item = assets[identifier]
                path = Path(item["path"])
                if (item["kind"] not in ("audio", "video", "bundle")
                        or item.get("source_asset_id") != project_id or self.project_id(identifier, assets) != project_id
                        or path.parent.resolve() != self.output.resolve() or path.is_symlink()):
                    raise ValueError("只能删除该工程在曲库中生成的成品")
                targets[identifier] = path

            failed = []
            with self.store.db:
                for identifier, path in targets.items():
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        failed.append(identifier)
                        continue
                    self.store.db.execute("DELETE FROM records WHERE kind='asset' AND id=?", (identifier,))
        self.notify("state")
        return failed

    def asset_busy(self, identifier: str) -> bool:
        with self.lock:
            assets = {asset["id"]: asset for asset in self.records("asset")}
            project_id = self.project_id(identifier, assets)
            target_path = os.path.normcase(str(Path(assets[identifier]["path"]).resolve()))
            return any(
                self.project_id(active, assets) == project_id
                or (active in assets and os.path.normcase(str(Path(assets[active]["path"]).resolve())) == target_path)
                for active in self.busy_assets
            )

    def project_id(self, identifier: str, assets: dict[str, dict] | None = None) -> str:
        if assets is None:
            assets = self._linked_assets(self.records("job"))
        seen: set[str] = set()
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
    # endregion

    # region Project workspace & editing
    def open_workspace(self, identifier: str) -> dict:
        with self.lock:
            asset = self.get("asset", identifier)
            root = self.get("asset", self.project_id(identifier))
            if root["kind"] == "project":
                return {"asset": {k: v for k, v in root.items() if k != "path"}}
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
                        return {"asset": {k: v for k, v in project.items() if k != "path"}}
                except (ValueError, OSError):
                    pass

            def action(runner, progress, job_id):
                path = make_ktv(
                    1, "none", 0, self.output, progress, runner,
                    local_video=asset["path"], compatible=True, keep_project=True,
                )
                project = load_project(path)
                project["title"] = asset["title"]
                save_project(path, project)
                self.preview(path, runner)
                runner.check()
                with self.lock:
                    project_asset = self.register(path, id=job_id)
                    self.put("asset", {**asset, "project_id": project_asset["id"]})
                return project_asset

            return {
                "job": self.submit(
                    asset["title"] + " · 准备编辑工程",
                    action,
                    identifier,
                    {"operation": "workspace", "asset_id": identifier},
                )
            }

    def write_project_file(self, path: Path, project: dict, *, validated: bool = False) -> None:
        if path.is_file():
            shutil.copy2(path, path.with_suffix(".backup.json"))
        project.pop("revision", None)
        project.pop("source_fingerprint", None)
        save_project(path, project, validated=validated)
        self.summary_cache.invalidate(path)
    def check_revision(self, identifier: str, expected: str) -> None:
        if self.project(identifier)["revision"] != expected:
            raise Conflict("工程在处理期间已被修改，请重新载入后再重试任务")

    @staticmethod
    def project_media(path: str | Path, project: dict, name: str) -> Path:
        folder = Path(path).resolve().parent
        target = (folder / project[name]).resolve()
        if not target.is_relative_to(folder) or target == folder or not target.is_file():
            raise ValueError("工程媒体缺失或路径不在工程目录中")
        return target

    def project(self, identifier: str) -> dict:
        with self.lock:
            asset = self.get("asset", identifier)
            if asset["kind"] != "project":
                raise ValueError("该资源没有可编辑的歌词工程")
            path = Path(asset["path"])
            result = load_project(path)
            result["revision"] = hashlib.sha256(path.read_bytes()).hexdigest()
            try:
                stems = result.get("stems", {})
                source = self.project_media(path, stems, "source") if stems.get("source") else self.project_media(path, result, "video")
                result["source_fingerprint"] = self.source_fingerprint(source)
            except (ValueError, OSError):
                result["source_fingerprint"] = None
            return result

    def edit_project(self, identifier: str, edits: dict) -> dict:
        if not isinstance(edits, dict) or set(edits) - _EDITABLE_PROJECT_FIELDS:
            raise ValueError("编辑请求包含不可修改的字段")
        with self.lock:
            current = self.project(identifier)
            if edits.get("revision") != current["revision"]:
                raise Conflict("工程已被其他窗口修改，请重新载入后再保存")
            return self.save(identifier, {**current, **edits}, keep_estimated=True)

    def save(self, identifier: str, project: dict, *, keep_estimated: bool = False, detect_language: bool = False) -> dict:
        with self.lock:
            if self.asset_busy(identifier):
                raise Conflict("工程正在对齐或导出，请等待任务完成")
            current = self.project(identifier)
            updated = copy.deepcopy(project)
            updated.pop("source_fingerprint", None)
            current.pop("source_fingerprint", None)
            if updated.pop("revision", None) != current["revision"]:
                raise Conflict("工程已被其他窗口修改，请重新载入后再保存")
            for key in ("song", "artist", "harmony", "harmony_records", "singer_identity", "bpm"):
                if key not in updated and key in current:
                    updated[key] = current[key]
            if "language_auto" in current:
                updated["language_auto"] = current["language_auto"] and (detect_language or updated.get("language") == current["language"])
            for key in _IMMUTABLE_PROJECT_FIELDS:
                if updated.get(key) != current.get(key):
                    raise ValueError("不能修改工程媒体引用、时长或音轨升降调")
            if not isinstance(updated.get("cues"), list):
                raise ValueError("字幕行数无效")

            single_singer = updated.get("singer_mode") == "off" and not updated.get("singers") and all(
                isinstance(cue, dict) and cue.get("role", "lead") == "lead" for cue in updated["cues"]
            )
            originals = {(c["start"], c["end"], cue_text(c), c.get("role", "lead")): c for c in current["cues"]}
            timed_originals: dict[tuple, list[dict]] = {}
            for old in current["cues"]:
                timed_originals.setdefault((old["start"], old["end"], cue_text(old)), []).append(old)

            for cue in updated["cues"]:
                if not isinstance(cue, dict) or not isinstance(cue.get("tokens"), list) or any(not isinstance(t, dict) or not isinstance(t.get("text"), str) for t in cue["tokens"]):
                    raise ValueError("字幕行格式无效")
                if any(type(cue.get(edge)) not in (int, float) or not math.isfinite(cue[edge]) for edge in ("start", "end")):
                    raise ValueError("时间必须是有限的秒数")
                original = originals.get((cue["start"], cue["end"], cue_text(cue), cue.get("role", "lead")))
                if original is None:
                    original = next(
                        (old for old in timed_originals.get((cue["start"], cue["end"], cue_text(cue)), []) if cue.get("words") == old.get("words")),
                        None,
                    )
                supplied = cue.get("word_timing_source") in ("manual", "synced_lrc") and "words" in cue
                shifted = original is None and self.shifted_words(cue, current["cues"])
                filled_words = (
                    original and original.get("reviewed") and not original.get("words") and not original.get("timing_blocks")
                    and cue.get("words") and cue.get("word_timing_source") == "aligned" and not cue.get("timing_blocks")
                )
                if supplied or shifted:
                    validate_words(cue)
                    if original is None or cue.get("words") != original.get("words") or cue["tokens"] != original["tokens"]:
                        cue.pop("alignment", None)
                        cue["reviewed"] = False
                elif not filled_words:
                    provisional = cue.get("alignment") if keep_estimated and (cue.get("alignment") or {}).get("estimated") else None
                    invalidate_word_timing(cue, original)
                    if provisional and "alignment" not in cue:
                        cue["alignment"] = provisional
                if original and (
                    (cue.get("words") != original.get("words") and not filled_words)
                    or (not single_singer and cue.get("role", "lead") != original.get("role", "lead"))
                ):
                    cue["reviewed"] = False

            analysis = updated.get("singer_analysis")
            if isinstance(analysis, dict) and isinstance(analysis.get("stem_by_singer"), dict):
                active = {cue.get("singer_id") for cue in updated["cues"] if isinstance(cue.get("singer_id"), str)}
                analysis["stem_by_singer"] = {k: v for k, v in analysis["stem_by_singer"].items() if k in active}
            validate(updated)
            asset = self.get("asset", identifier)
            path = Path(asset["path"])
            if single_singer:
                updated.pop("singer_analysis", None)
            if (single_singer and current.get("singer_mode") != "off") or self.identity_cue_digest(updated) != self.identity_cue_digest(current):
                updated.pop("singer_identity", None)
            self.write_project_file(path, updated, validated=True)
            if asset["title"] != updated["title"]:
                self.put("asset", {**asset, "title": updated["title"]})
            saved = self.project(identifier)
        self.notify("state")
        return saved

    @staticmethod
    def shifted_words(cue: dict, originals: list[dict]) -> bool:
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
            if all(
                isinstance(word, dict)
                and word.get("text") == old["text"]
                and all(
                    type(word.get(edge)) in (int, float)
                    and math.isfinite(word[edge])
                    and math.isclose(word[edge] - old[edge], delta, abs_tol=1e-6)
                    for edge in ("start", "end")
                )
                for word, old in zip(words, previous)
            ):
                return True
        return False
    # endregion

    # region Media & waveforms
    def media(self, identifier: str, audio: bool = False) -> Path:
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

    def track_audio(self, identifier: str, track_id: str) -> Path:
        from ..media.production import STEM_LABELS, stem_paths

        if track_id not in STEM_LABELS:
            raise ValueError("未知音轨")
        project = self.project(identifier)
        folder = Path(self.get("asset", identifier)["path"]).parent
        path = stem_paths(project, folder).get(track_id)
        if path is None:
            raise ValueError("所选音轨尚未生成")
        return path

    def preview(self, path: str | Path, runner: Runner) -> None:
        project = load_project(path)
        folder = Path(path).resolve().parent
        preview = (folder / project.get("preview", "preview.mp4")).resolve()
        if preview.parent != folder:
            raise ValueError("预览路径不在工程目录中")
        if not preview.exists():
            render(
                self.project_media(path, project, "video"),
                self.project_media(path, project, "audio"),
                preview,
                project["key"],
                runner,
                compatible=True,
            )

    @staticmethod
    def source_signature(path: Path) -> tuple:
        stat = path.stat()
        return (str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)

    def source_fingerprint(self, path: Path, runner: Runner | None = None, refresh: bool = False) -> str:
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

    def waveform(self, identifier: str, bins: int = 800, source: str = "review", revision: str | None = None) -> dict:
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

    def track_waveform(self, identifier: str, track_id: str, bins: int = 800) -> dict:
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
    # endregion

    # region Job queue & operations
    def submit(self, title: str, action, asset_id: str | None = None, recipe: dict | None = None) -> dict:
        with self.lock:
            if self._closing:
                raise RuntimeError("处理服务正在关闭")
            if len(self.runners) >= 32:
                raise ValueError("队列已满，请等待或取消部分任务")
            if asset_id and self.asset_busy(asset_id):
                raise Conflict("该工程已有对齐或导出任务")
            identifier = uuid.uuid4().hex
            job = {
                "id": identifier,
                "title": title[:200],
                "status": "queued",
                "stage": "等待处理",
                "created_at": time.time(),
                "retryable": recipe is not None,
                "project_id": self.project_id(asset_id) if asset_id and (recipe or {}).get("operation") != "workspace" else identifier,
            }
            if asset_id:
                job["asset_id"] = asset_id
                job["source_asset_id"] = asset_id
            if recipe:
                job["operation"] = recipe["operation"]
                if recipe["operation"] == "align" and (recipe.get("options") or {}).get("words_only"):
                    job["word_timing_index"] = recipe["options"]["indices"][0]
                self.put("recipe", {"id": identifier, **recipe})
            self.put("job", job)
            runner = Runner()
            self.runners[identifier] = runner
            if asset_id:
                self.busy_assets.add(asset_id)

            def progress(stage: str):
                with self.lock:
                    job["stage"] = stage
                    self.put("job", job)
                self.notify("jobs", {"job_id": identifier})

            def work():
                try:
                    with self.lock:
                        runner.check()
                        job.update(status="running", stage="准备处理")
                        self.put("job", job)
                    self.notify("jobs", {"job_id": identifier})
                    asset = action(runner, progress, identifier)
                    runner.check()
                    job.update(
                        status="completed",
                        stage="工程已就绪" if asset["kind"] == "project" else "已完成",
                        asset_id=asset["id"],
                        project_id=self.project_id(asset["id"]),
                    )
                    if job.get("operation") == "generate":
                        job["title"] = asset["title"][:200]
                except Cancelled:
                    job.update(status="cancelled", stage="已取消")
                except (ValueError, Conflict, SourceProviderError) as error:
                    if runner.cancelled.is_set():
                        job.update(status="cancelled", stage="已取消")
                    else:
                        job.update(status="failed", stage="处理失败", error=str(error)[:300])
                except Exception as error:
                    if runner.cancelled.is_set():
                        job.update(status="cancelled", stage="已取消")
                    else:
                        logger.exception("Media job %s (%s) failed: %s", identifier, job.get("operation"), type(error).__name__)
                        job.update(status="failed", stage="处理失败", error="媒体处理失败，请检查组件、模型、网络及可用空间")
                finally:
                    with self.lock:
                        self.put("job", job)
                        self.runners.pop(identifier, None)
                        self.futures.pop(identifier, None)
                        closer = self.closers.pop(identifier, None)
                        if closer:
                            closer()
                        self.busy_assets.discard(asset_id)
                        if asset_id:
                            try:
                                self.summary_cache.invalidate(self.get("asset", asset_id)["path"])
                            except KeyError:
                                pass
                    self.notify("state")

            operation = recipe.get("operation") if recipe else None
            request = recipe.get("request", {}) if operation == "generate" else {}
            media_only = (
                operation in ("export", "import", "produce", "preview_mix", "stem", "workspace")
                or (operation == "harmony" and recipe.get("model", "spectral") == "spectral")
                or (operation == "generate" and request.get("mode") == "none" and request.get("lyrics_source") not in ("online", "transcribe", "video"))
            )
            executor = self.media_executor if media_only else self.executor
            self.futures[identifier] = (executor.submit(work), asset_id)
            snapshot = dict(job)
        self.notify("jobs", {"job_id": identifier})
        return snapshot

    # Replace project lyrics with hard-coded subtitles recognized from video frames, then align when possible.
    def recognize_video_lyrics(self, path: Path, project: dict, runner, progress, *, detect_language: bool = True) -> dict:
        from ..lyrics.subtitles import annotate
        from ..lyrics.vision import cues_text, video_lyric_cues

        project = copy.deepcopy(project)
        progress("正在识别画面歌词…")
        video = self.project_media(path, project, "video")
        cues = video_lyric_cues(video, project["duration"], "auto" if detect_language else project["language"], runner, progress)
        runner.check()
        if not cues:
            project["lyrics_search"] = {"status": "not_found", "message": "画面中没有识别到稳定的歌词字幕，可改用听写打轴或导入歌词。"}
            progress("未识别到画面歌词")
            return project
        text = cues_text(cues)
        language = guess_language(text) if detect_language else None
        if language:
            project["language"] = language
            for cue in cues:
                cue["tokens"] = annotate("".join(token["text"] for token in cue["tokens"]), language)
        project["cues"] = cues
        project["reference"] = {"text": text, "sources": [], "status": "lyrics_found", "provider": "video_ocr", "reviewed": False}
        project.pop("lyrics_search", None)
        validate(project)
        progress(f"已从画面识别 {len(cues)} 行歌词")
        return self._align_new_lyrics(project, path, runner, progress)

    def video_lyrics(self, identifier: str) -> dict:
        from ..lyrics.vision import vision_available

        if not vision_available():
            raise ValueError("当前安装缺少画面文字识别组件（rapidocr）；请运行 install-ai 或 uv pip sync 安装完整环境")
        with self.lock:
            project = self.project(identifier)
            path = Path(self.get("asset", identifier)["path"])

            def action(runner, progress, _):
                result = self.recognize_video_lyrics(path, project, runner, progress, detect_language=bool(project.get("language_auto")))
                if (result.get("lyrics_search") or {}).get("status") == "not_found":
                    raise ValueError("画面中没有识别到稳定的歌词字幕")
                result.pop("revision", None)
                result.pop("source_fingerprint", None)
                with self.lock:
                    self.check_revision(identifier, project["revision"])
                    self.write_project_file(path, result)
                return self.get("asset", identifier)

            return self.submit(project["title"] + " · 识别画面歌词", action, identifier, {"operation": "video_lyrics", "asset_id": identifier})

    def _align_new_lyrics(self, project, path, runner, progress):
        from ..lyrics.alignment import align_project, alignment_model_cached, has_detailed_timing

        if project["cues"] and all(has_detailed_timing(c) for c in project["cues"]):
            progress("已采用歌词自带的逐字时间")
            return project
        try:
            if self.ai_dependencies().get("alignment") and alignment_model_cached(project):
                progress("正在将歌词与音轨对齐…")
                aligned = align_project(project, path.parent, runner, progress, separate_source=False)
                runner.check()
                return aligned
        except (RuntimeError, ValueError, OSError):
            runner.check()
            progress("已保留歌词，可在工作台重新对齐")
        return project

    @staticmethod
    def _search_terms(project, request):
        song = request.lyrics_song.strip()
        artist = request.lyrics_artist.strip()
        return song or project["song"], artist if song or artist else project.get("artist", "")

    def _online_lyrics(self, project, path, request, runner, progress, pending=None):
        from ..lyrics.lyrics_api import load_config, search_reference, select_lyrics

        progress("正在搜索歌词…")
        song, artist = self._search_terms(project, request)
        try:
            found = None
            if pending is not None:
                while not pending.done():
                    runner.check()
                    runner.cancelled.wait(.1)
                found = pending.result()
            runner.check()
            if not found:
                catalog = {"catalog_checked": True} if pending is not None else {}
                found = search_reference(load_config(), song, artist, check=runner.check,
                                         duration=project["duration"], **catalog)
            runner.check()
            selected = select_lyrics(found, project["duration"])
            if not selected:
                project["lyrics_search"] = {"status": "not_found", "message": "未能确定匹配的歌词，请在工作台核对歌名、歌手和版本。"}
                project["reference"] = {"text": "", "sources": found.get("sources", []), "status": "not_found", "song": song, "artist": artist}
                return project
            text = selected["text"]
            language = (guess_language(text) or project["language"]) if request.language == "auto" else request.language
            try:
                cues = imported_cues(selected["synced_lrc"], project["duration"], language, "lrc") if selected.get("synced_lrc") else None
            except ValueError:
                cues = None
            reference = {
                "text": text, "sources": selected["sources"], "status": "lyrics_found",
                "song": selected.get("song") or song, "artist": selected.get("artist") or artist,
                "version": selected.get("version", ""), "provider": found.get("provider", ""),
            }
            if cues:
                reference["timing"] = "synced_lrc"
            else:
                cues = imported_cues(text, project["duration"], language)
            updated = {**project, "language": language, "cues": cues, "reference": reference}
            validate(updated)
        except (RuntimeError, ValueError) as error:
            runner.check()
            project["lyrics_search"] = {"status": "error", "message": str(error)[:300]}
            project["reference"] = {"text": "", "sources": [], "status": "error", "song": song, "artist": artist}
            return project
        return self._align_new_lyrics(updated, path, runner, progress)

    def generate(self, request: JobRequest) -> dict:
        request = request.model_copy(update={"key": 0})
        if bool(request.link) == bool(request.upload_id):
            raise ValueError("请选择一个链接或一个已上传的视频")
        upload = self.get("upload", request.upload_id) if request.upload_id else None
        if upload and upload.get("kind") == "project":
            raise ValueError("工程包请使用工程导入")
        if request.lyrics_format and (request.lyrics_source != "import" or not request.lyrics_text.strip()):
            raise ValueError("导入歌词需要选择歌词来源并提供文字")
        source_label = ""
        if not upload:
            source_label, probe_session = self.sources.prepare(request.link)
            probe_session.close()
        if request.mode != "none" or request.lyrics_source == "transcribe":
            from ..media.separate import separation_model

            if request.singer_mode == "voices" and request.separation_model == "vocal":
                raise ValueError("多角色识别需要选择男女声分离模型")
            if request.separation_model:
                separation_model(request.mode if request.mode in ("male", "female") else "all", request.separation_model)
            self.require_ai("separation")
        if request.lyrics_source == "transcribe":
            self.require_ai("transcription")
        if request.lyrics_source == "video":
            if not self.ai_dependencies()["vision"]:
                raise ValueError("当前安装缺少画面文字识别组件（rapidocr）；请运行 install-ai 或 uv pip sync 安装完整环境")
        preferences = self.settings()

        def action(runner, progress, identifier):
            source_session = None
            if not upload:
                _, source_session = self.sources.prepare(request.link)
                with self.lock:
                    self.closers[identifier] = source_session.close
            runner.check()
            options = (
                None
                if request.lyrics_source == "none"
                else {
                    "source": request.lyrics_source,
                    "model": request.model,
                    "language": None if request.language == "auto" else request.language,
                    "singer_mode": request.singer_mode,
                }
            )
            pending = None

            def metadata(source):
                title = upload["title"] if upload else source["title"]
                query = lyric_query(title)
                return {"title": title, "song": source.get("song") or query["song"] or title,
                        "artist": source.get("artist") or query["artist"]}

            search_stopped = threading.Event()

            def check_search():
                runner.check()
                if search_stopped.is_set():
                    raise Cancelled()

            def start_search(source, duration):
                from ..lyrics.lyrics_api import lrclib_reference

                nonlocal pending
                terms = self._search_terms(metadata(source), request)
                if all(len(term) <= 300 for term in terms):
                    pending = self.media_executor.submit(lrclib_reference, *terms, duration=duration, check=check_search)

            try:
                path = make_ktv(
                    request.page,
                    request.mode,
                    request.key,
                    self.output,
                    progress,
                    runner,
                    local_video=upload["path"] if upload else None,
                    source_provider=source_session,
                    subtitle_options=options,
                    compatible=True,
                    keep_project=True,
                    on_media_ready=start_search if request.lyrics_source == "online" and request.mode != "none" else None,
                    separation_quality=request.separation_quality,
                    **({"separation_model": request.separation_model} if request.separation_model else {}),
                )
            except Exception:
                search_stopped.set()
                if pending is not None:
                    pending.cancel()
                raise
            runner.check()
            queue_voices = False
            if path.suffix == ".json":
                project = load_project(path)
                project.update(metadata(project))
                project["subtitle_style"] = {
                    "mode": "karaoke",
                    "font_size": preferences["lyric_font_size"],
                    "color": preferences["lyric_color"],
                    "bottom": 110,
                    "next_line": preferences["show_next_line"],
                    "countdown": True,
                }
                project["language_auto"] = request.language == "auto"
                if request.language != "auto":
                    project["language"] = request.language
                if request.lyrics_source == "online":
                    project = self._online_lyrics(project, path, request, runner, progress, pending)
                elif request.lyrics_source == "video":
                    project = self.recognize_video_lyrics(path, project, runner, progress, detect_language=request.language == "auto")
                elif request.lyrics_source == "import" and request.lyrics_text.strip():
                    if request.language == "auto":
                        project["language"] = guess_language(request.lyrics_text) or project["language"]
                    project["cues"] = imported_cues(request.lyrics_text, project["duration"], project["language"], request.lyrics_format or "txt")
                    project["reference"] = {"text": request.lyrics_text, "sources": [], "status": "lyrics_found", "reviewed": False}
                    if request.lyrics_format == "lrc":
                        project["reference"].update(timing="synced_lrc", format="lrc")
                    if request.mode != "none":
                        project = self._align_new_lyrics(project, path, runner, progress)
                stems = project.get("stems", {})
                ready = "male" in stems and "female" in stems and any(
                    not cue.get("alignment", {}).get("estimated") for cue in project["cues"]
                )
                queue_voices = ready and request.singer_mode == "voices" and project.get("singer_mode") == "gender"
                if ready and request.singer_mode == "gender" and not project.get("singer_analysis"):
                    from ..media.production import stem_paths
                    from ..media.singers import identify_singers

                    progress("识别歌词中的男声与女声…")
                    paths = stem_paths(project, path.parent)
                    project = identify_singers(project, paths["male"], paths["female"], "gender")
                    runner.check()
                save_project(path, project)
                progress("准备练唱预览…")
                self.preview(path, runner)
            asset = self.register(path, upload["title"] if upload else None, id=identifier)
            if queue_voices:
                try:
                    self.identify_singers(asset["id"], "voices")
                except (ValueError, Conflict, RuntimeError) as error:
                    logger.warning("Could not queue singer analysis: %s", error)
            return asset

        return self.submit(
            upload["title"] if upload else (request.resolved_title or "").strip() or source_label,
            action,
            recipe={"operation": "generate", "request": request.model_dump()},
        )

    def create_example(self) -> dict:
        import numpy as np
        import soundfile as sf

        def action(runner, progress, _):
            progress("生成离线练习示例…")
            with tempfile.TemporaryDirectory(prefix=".example-", dir=self.output) as temporary:
                folder = Path(temporary)
                rate = 22050
                t = np.arange(rate * 4) / rate
                chords = [(0, [0, 4, 7]), (9, [0, 3, 7]), (5, [0, 4, 7]), (7, [0, 4, 7, 10])]
                chunks = []
                for root, intervals in chords:
                    frequencies = 440 * 2 ** ((48 + root + np.array(intervals) - 69) / 12)
                    signal = sum(np.sin(2 * np.pi * f * t) for f in frequencies) * 0.1
                    signal[:220] *= np.linspace(0, 1, 220)
                    signal[-220:] *= np.linspace(1, 0, 220)
                    chunks.append(signal)
                sf.write(folder / "audio.wav", np.concatenate(chunks), rate, subtype="PCM_16")
                shutil.copy2(folder / "audio.wav", folder / "review.wav")
                runner.ffmpeg(
                    "-f", "lavfi", "-i", "color=c=0x20333c:s=640x360:r=25:d=16",
                    "-i", folder / "audio.wav", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", folder / "video.mp4",
                )
                shutil.copy2(folder / "video.mp4", folder / "preview.mp4")
                analysis = validate_analysis({
                    "version": 1,
                    "duration": 16.0,
                    "hop_seconds": 0.2,
                    "method": "spectral-example",
                    "key": {"root": 0, "mode": "major", "confidence": 1.0, "reviewed": True},
                    "segments": [
                        {
                            "start": float(i * 4),
                            "end": float((i + 1) * 4),
                            "root": root,
                            "quality": quality,
                            "confidence": 1.0,
                            "reviewed": True,
                        }
                        for i, ((root, _), quality) in enumerate(zip(chords, ("maj", "min", "maj", "7")))
                    ],
                    "chroma": [],
                    "warnings": ["合成示例和弦由生成器定义，可修改练习。"],
                })
                fingerprint = self.source_fingerprint(folder / "audio.wav")
                record = {"analysis": analysis, "binding": {"selector": "source", "fingerprint": fingerprint}}
                (folder / "harmony").mkdir()
                shutil.copy2(folder / "audio.wav", folder / HarmonyService.audio_name(record))
                save_project(
                    folder / "project.json",
                    {
                        "version": 1,
                        "title": "离线练习示例",
                        "language": "zh",
                        "duration": 16.0,
                        "key": 0,
                        "video": "video.mp4",
                        "audio": "audio.wav",
                        "stems": {"source": "audio.wav"},
                        "harmony": record,
                        "practice_bookmarks": [
                            {
                                "id": "example-loop",
                                "name": "第二句循环",
                                "start": 4.0,
                                "end": 8.0,
                                "rate": 1.0,
                                "repeats": 3,
                                "count_in": 4,
                                "bpm": 120.0,
                                "rest": 1.0,
                            }
                        ],
                        "cues": [
                            {"start": float(i * 4), "end": float(i * 4 + 3), "tokens": [{"text": text, "ruby": ""}], "reviewed": True}
                            for i, text in enumerate(("从这一句开始练习", "选中第二句循环试听", "保存歌词再检查和弦", "导出之后继续编辑"))
                        ],
                    },
                )
                runner.check()
                target = self.output / ("example_" + uuid.uuid4().hex[:12])
                folder.rename(target)
            return self.register(target / "project.json", example_license="CC0-1.0")

        return self.submit("离线练习示例", action, recipe={"operation": "example"})

    def export(self, identifier: str) -> dict:
        with self.lock:
            project = self.project(identifier)
            validate(project)
            path = self.get("asset", identifier)["path"]

            def action(runner, progress, _):
                progress("烧录歌词并生成 KTV 视频…")
                result = export_project(path, runner)
                return self.register(result, project["title"], source_asset_id=identifier, source_revision=project["revision"], project_id=identifier)

            return self.submit(project["title"], action, identifier, {"operation": "export", "asset_id": identifier})

    def suggest_word_timing(self, identifier: str, index: int, revision: str) -> Future[dict]:
        from ..lyrics.alignment import align_project, whisper_model_cached, get_confirmed_line

        with self.lock:
            if self._closing or not self.executor or len(self.runners) >= 32:
                raise Conflict("暂时无法安排逐字打点，请稍后重试")
            project = self.project(identifier)
            if revision != project["revision"]:
                raise Conflict("歌词已改变，请重新确认")
            cue = get_confirmed_line(project, [index], None)
            if cue.get("words") or cue.get("timing_blocks") or cue.get("word_timing_source") == "manual":
                raise ValueError("本句已有逐字时间或手动色块")
            self.require_ai("alignment")
            folder = Path(self.get("asset", identifier)["path"]).parent
            key, runner = uuid.uuid4().hex, Runner()

            def predict():
                runner.check()
                if not whisper_model_cached(project):
                    raise ValueError("自动逐字打点需要已缓存的对齐模型")
                runner.check()
                result = align_project(project, folder, runner, indices=[index], words_only=True, separate_source=False)
                return result["cues"][index]

            def release(_):
                with self.lock:
                    self.runners.pop(key, None)

            future = self.executor.submit(predict)
            self.runners[key] = runner
            future.add_done_callback(release)
            return future

    def align(self, identifier: str, options: dict | None = None) -> dict:
        from ..lyrics.alignment import align_project, alignment_model_cached, get_confirmed_line, whisper_model_cached

        options = options or {}
        if (
            not isinstance(options, dict)
            or set(options) - {"indices", "role", "cached_only", "trust_master", "words_only", "revision"}
            or type(options.get("words_only", False)) is not bool
            or type(options.get("cached_only", False)) is not bool
            or (options.get("trust_master") is not None and type(options["trust_master"]) is not bool)
        ):
            raise ValueError("歌词对齐选项无效")
        with self.lock:
            project = self.project(identifier)
            if options.get("revision") is not None and options["revision"] != project["revision"]:
                raise Conflict("歌词已改变，请重新载入后再打点")
            if options.get("words_only"):
                get_confirmed_line(project, options.get("indices"), options.get("role"))
            cached = whisper_model_cached if options.get("words_only") else alignment_model_cached
            if options.get("cached_only") and not cached(project):
                raise ValueError("所选对齐模型尚未完整缓存，请先在本地模型中准备，或使用手动对齐")
            self.require_ai("alignment")
            path = Path(self.get("asset", identifier)["path"])
            align_options = {k: v for k, v in options.items() if k not in ("cached_only", "trust_master", "revision")}
            if options.get("cached_only"):
                align_options["separate_source"] = False

            def action(runner, progress, _):
                if options.get("cached_only") and not cached(project):
                    raise ValueError("所选对齐模型缓存已改变，请刷新本地模型状态后重试")
                request = copy.deepcopy(project)
                if options.get("trust_master") is not None:
                    request["reference"] = {
                        **(
                            request.get("reference")
                            or {"text": "\n".join(cue_text(cue) for cue in request["cues"]), "sources": [], "status": "lyrics_found"}
                        ),
                        "reviewed": options["trust_master"],
                    }
                result = align_project(request, path.parent, runner, progress, **align_options)
                if options.get("words_only"):
                    from ..lyrics.alignment import detect_project_bpm

                    detect_project_bpm(result, path.parent, runner, progress)
                if options.get("trust_master") is not None:
                    if "reference" in project:
                        result["reference"] = copy.deepcopy(project["reference"])
                    else:
                        result.pop("reference", None)
                runner.check()
                with self.lock:
                    self.check_revision(identifier, project["revision"])
                    self.write_project_file(path, result, validated=True)
                return self.get("asset", identifier)

            label = f"第 {options['indices'][0] + 1} 句逐字打点" if options.get("words_only") else "歌词对齐"
            return self.submit(f"{project['title']} · {label}", action, identifier,
                               {"operation": "align", "asset_id": identifier, "options": options})

    def match_singers(self, identifier: str) -> dict:
        from ..media import singer_identity
        from ..media.production import stem_paths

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

            def action(runner, progress, _):
                digest = self.source_fingerprint(vocals, runner, refresh=True)
                result = singer_identity.analyze_identities(project, vocals, library, None, runner, progress, reference_root=folder)
                result["binding"] = {"vocals_sha256": digest, "cues_sha256": self.identity_cue_digest(project)}
                if self.source_fingerprint(vocals, runner, refresh=True) != digest:
                    raise Conflict("人声音轨在身份匹配期间改变，请重新匹配")
                with self.lock:
                    runner.check()
                    self.check_revision(identifier, project["revision"])
                    updated = copy.deepcopy(project)
                    updated["singer_identity"] = result
                    self.write_project_file(path, updated)
                return self.get("asset", identifier)

            return self.submit(project["title"] + " · 参考身份匹配", action, identifier, {"operation": "singers", "asset_id": identifier, "mode": "references"})

    @staticmethod
    def identity_cue_digest(project: dict) -> str:
        cues = [
            (c["start"], c["end"], c.get("role", "lead"), bool((c.get("alignment") or {}).get("estimated")), c.get("overlap_state"))
            for c in project.get("cues", [])
        ]
        return hashlib.sha256(json.dumps(cues).encode()).hexdigest()

    @staticmethod
    def _prepare_timbre(runner, progress):
        from ..media.timbre import ensure_timbre_models

        progress("正在准备演唱者音色模型…")
        try:
            if ensure_timbre_models(check=runner.check):
                return
        except (RuntimeError, ValueError, OSError) as error:
            runner.check()
            logger.warning("Could not prepare both timbre models: %s", error)
        progress("双声纹模型不可用，将使用本地可用的音色特征")

    def identify_singers(self, identifier: str, mode: str = "gender") -> dict:
        from ..media.production import stem_paths
        from ..media.singers import identify_singers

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
                        vocals = paths.get("vocals")
                        source = vocals or paths.get("source") or (paths.get("processed") if project.get("separation_mode") == "none" else None)
                        if source is None:
                            raise ValueError("工程缺少原声音轨，无法识别演唱者")
                        self.require_ai("separation")
                        with tempfile.TemporaryDirectory(prefix=".singer-stems-", dir=folder) as temporary:
                            work = Path(temporary)
                            progress("分离男声与女声音轨…")
                            split = "singers" if vocals else "roles"
                            runner.run(separator_command(source, work, split, project.get("separation_quality", "standard")), env=media_environment())
                            runner.check()
                            destination = folder / ("stems-singers-" + uuid.uuid4().hex[:12])
                            destination.mkdir()
                            paths = dict(paths)
                            for name in (("male", "female") if vocals else ("male", "female", "vocals")):
                                stem_src = work / (name + ".wav")
                                if not stem_src.is_file():
                                    raise RuntimeError("分离器未生成男声与女声音轨")
                                paths[name] = stem_src.replace(destination / stem_src.name)
                                result.setdefault("stems", {})[name] = (destination.relative_to(folder) / stem_src.name).as_posix()
                    if mode == "voices":
                        self._prepare_timbre(runner, progress)
                    progress("判断每行演唱角色…" if mode == "gender" else "判断演唱角色并按音色区分同性别演唱者…")
                    extra = {"vocals_path": paths["vocals"]} if mode == "voices" and "vocals" in paths else {}
                    result = identify_singers(result, paths["male"], paths["female"], mode, **extra)
                    result["singer_mode"] = mode
                    runner.check()
                    result.pop("revision", None)
                    result.pop("source_fingerprint", None)
                    validate(result)
                    with self.lock:
                        self.check_revision(identifier, project["revision"])
                        self.write_project_file(path, result, validated=True)
                    return self.get("asset", identifier)
                except BaseException:
                    if destination and destination.resolve().parent == folder and destination.name.startswith("stems-singers-"):
                        shutil.rmtree(destination)
                    raise

            return self.submit(project["title"] + " · 演唱者识别", action, identifier, {"operation": "singers", "asset_id": identifier, "mode": mode})

    def retry(self, identifier: str) -> dict:
        with self.lock:
            job = self.get("job", identifier)
            if job["status"] not in ("failed", "cancelled"):
                raise Conflict("只能重试失败或已取消的任务")
            recipe = self.get("recipe", identifier)
            operation = recipe.get("operation")
            if operation == "generate":
                return self.generate(JobRequest.model_validate(recipe["request"]))
            if operation == "example":
                return self.create_example()
            if operation == "export":
                return self.export(recipe["asset_id"])
            if operation == "workspace":
                result = self.open_workspace(recipe["asset_id"])
                if "job" not in result:
                    raise Conflict("编辑工程已就绪，请打开工程")
                return result["job"]
            if operation == "align":
                return self.align(recipe["asset_id"], recipe.get("options"))
            if operation == "video_lyrics":
                return self.video_lyrics(recipe["asset_id"])
            if operation == "singers":
                return self.identify_singers(recipe["asset_id"], recipe.get("mode", "gender"))
            if operation == "produce":
                return self.produce(recipe["asset_id"], recipe["request"])
            if operation == "separate":
                return self.separate(
                    recipe["asset_id"],
                    recipe["mode"],
                    recipe.get("quality", "standard"),
                    recipe.get("model_id"),
                    recipe.get("split_voices", False),
                    recipe.get("split_harmony", False),
                )
            if operation == "import":
                return self.import_asset(recipe["path"])
            if operation == "stem":
                return self.attach_stem(recipe["asset_id"], recipe["upload_id"], recipe["name"])
            if operation == "preview_mix":
                return self.preview_mix(recipe["asset_id"], recipe["mix"], recipe["start"])
            if operation == "harmony":
                return self.analyze_harmony(recipe["asset_id"], recipe.get("source", "auto"), recipe.get("model", "spectral"), recipe.get("meter_sections", []))
            if operation in ("practice_recording", "practice_pitch"):
                from ..media.recordings import PracticeRecordings
                recordings = PracticeRecordings(self)
                if operation == "practice_pitch":
                    return recordings.analyze(recipe["recording_id"])
                return recordings.attach(recipe["asset_id"], {k: recipe[k] for k in ("revision", "upload_id", "offset")})
            raise ValueError("该历史任务没有可重试的制作请求")
    # endregion

    # region Harmony delegation
    def harmony(self, identifier: str) -> dict:
        return self.harmony_service.snapshot(identifier)

    def analyze_harmony(self, identifier: str, source: str = "auto", model: str = "spectral", meter_sections=None) -> dict:
        return self.harmony_service.analyze(identifier, source, model, meter_sections)

    def save_harmony(self, identifier: str, revision: str, analysis: dict) -> dict:
        return self.harmony_service.save(identifier, revision, analysis)

    def select_harmony(self, identifier: str, revision: str, model: str) -> dict:
        return self.harmony_service.select(identifier, revision, model)

    def harmony_audio(self, identifier: str, revision: str | None = None) -> Path:
        return self.harmony_service.listening_audio(identifier, revision)
    # endregion

    # region Portable bundles & production exports
    @staticmethod
    def bundle_names(project: dict) -> set[str]:
        from ..harmony.external import MODEL_LABELS

        stems = project.get("stems", {})
        if not isinstance(stems, dict) or any(not isinstance(name, str) for name in stems.values()):
            raise ValueError("工程音轨清单无效")
        names = {project["video"], project["audio"], *stems.values()}
        if project.get("harmony") is not None:
            names.add(HarmonyService.audio_name(project["harmony"]))
        records = project.get("harmony_records", {})
        if not isinstance(records, dict) or len(records) > len(MODEL_LABELS) or any(m not in MODEL_LABELS for m in records):
            raise ValueError("工程和声模型记录无效")
        names.update(HarmonyService.audio_name(rec) for rec in records.values())
        return names

    @staticmethod
    def bundle_files(path: str | Path, project: dict) -> dict[str, Path]:
        folder = Path(path).resolve().parent
        names = Studio.bundle_names(project)
        names.update(name for name in ("review.wav", "vocals.wav", "inference.json") if (folder / name).is_file())
        result = {}
        for name in names:
            relative = Path(name)
            target = (folder / relative).resolve()
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or ":" in name
                or "\\" in name
                or not target.is_relative_to(folder)
                or target == folder
                or not target.is_file()
                or any(part.is_symlink() for part in (folder / relative, *(folder / relative).parents) if part != folder and part.is_relative_to(folder))
            ):
                raise ValueError("工程媒体缺失或路径不在工程目录中")
            result[relative.as_posix()] = target
        return result

    def export_bundle(self, path: str | Path, project: dict, target: Path, runner: Runner) -> Path:
        files = self.bundle_files(path, project)
        snapshot = copy.deepcopy(project)
        snapshot.pop("revision", None)
        snapshot.pop("source_fingerprint", None)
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

    def import_asset(self, source: str | Path) -> dict:
        path = Path(source).expanduser().resolve()
        if path.suffix.lower() not in (".json", ".mp4", ".zip") or not path.is_file():
            raise ValueError("请选择工程 JSON、工程 ZIP 或 MP4 成品")
        if path.suffix.lower() == ".json":
            self.bundle_files(path, load_project(path))

        def action(runner, progress, _):
            imported = path
            if path.suffix.lower() == ".zip":
                progress("检查并解包工程…")
                with tempfile.TemporaryDirectory(prefix=".import-", dir=self.output) as temp:
                    folder = Path(temp)
                    with zipfile.ZipFile(path) as archive:
                        entries = archive.infolist()
                        names = [entry.filename for entry in entries]
                        if (
                            len(entries) > 64
                            or len(set(names)) != len(names)
                            or "project.json" not in names
                            or sum(entry.file_size for entry in entries) > 20 * 1024**3
                            or archive.getinfo("project.json").file_size > 2_000_000
                        ):
                            raise ValueError("工程包内容或大小无效")
                        project = json.loads(archive.read("project.json").decode("utf-8-sig"))
                        project.pop("preview", None)
                        validate(project)
                        expected = {"project.json", *self.bundle_names(project), "review.wav", "vocals.wav", "inference.json"}
                        for entry in entries:
                            relative = Path(entry.filename)
                            target = (folder / relative).resolve()
                            if (
                                entry.filename not in expected
                                or relative.is_absolute()
                                or ".." in relative.parts
                                or ":" in entry.filename
                                or "\\" in entry.filename
                                or entry.is_dir()
                                or not target.is_relative_to(folder)
                                or target == folder
                            ):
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
                    save_project(folder / "project.json", project, validated=True)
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

    def produce(self, identifier: str, request: dict) -> dict:
        from ..lyrics.subtitles import font_path, subtitle_style
        from ..media.production import MixSettings, count_in_timing, export_daw_bundle, render_mix

        if (
            not isinstance(request, dict)
            or set(request) - {"format", "mix", "burn_subtitles", "revision", "count_in"}
            or request.get("format") not in ("audio", "video", "stems", "project")
            or type(request.get("burn_subtitles", False)) is not bool
        ):
            raise ValueError("制作导出选项无效")
        settings = MixSettings.model_validate(request.get("mix", {}))
        fmt = request["format"]
        intro = request.get("count_in")
        if intro is not None and fmt not in ("audio", "video"):
            raise ValueError("预备拍仅适用于 MP4 和 WAV 导出")
        with self.lock:
            project = self.project(identifier)
            if request.get("revision") is not None and request["revision"] != project["revision"]:
                raise Conflict("工程已更新，请重新载入后导出")
            if isinstance(intro, dict) and intro.get("mode") == "bars":
                intro = {"bpm": project.get("bpm") or settings.bpm, **intro}
            count_in = count_in_timing(intro, settings.tempo)
            path = Path(self.get("asset", identifier)["path"])
            if request.get("burn_subtitles") and fmt == "video":
                validate(project)
            harmony = (project.get("harmony") or {}).get("analysis") or {}
            if (settings.click and settings.click_source == "structure") or (fmt == "stems" and (harmony.get("structure") or harmony.get("structure_correction"))):
                if self.harmony(identifier)["source_changed"]:
                    raise Conflict("歌曲音源已改变，请重新分析后使用结构")
            saved_req = {"format": fmt, "mix": settings.model_dump(), "burn_subtitles": request.get("burn_subtitles", False)}
            if count_in.seconds:
                saved_req["count_in"] = dict(intro)
                if count_in.beats:
                    saved_req["count_in"]["metronome"] = count_in.metronome

            def action(runner, progress, _):
                suffix = {"audio": ".wav", "video": ".mp4", "stems": ".zip", "project": ".zip"}[fmt]
                target = self.output / (safe_name(project["title"]) + "_" + fmt + "_" + uuid.uuid4().hex[:8] + suffix)
                progress({"audio": "生成无损混音…", "video": "生成演唱视频…", "stems": "生成 DAW 分轨工程包…", "project": "打包可携带工程…"}[fmt])
                if fmt == "project":
                    self.export_bundle(path, project, target, runner)
                elif fmt == "stems":
                    export_daw_bundle(project, path.parent, target, settings, runner)
                elif fmt == "audio":
                    render_mix(project, path.parent, target, settings, runner, count_in=count_in)
                else:
                    with tempfile.TemporaryDirectory(prefix=".render-", dir=self.output) as folder:
                        mixed = Path(folder) / "mix.wav"
                        render_mix(project, path.parent, mixed, settings, runner, count_in=count_in)
                        subtitles = fontsdir = None
                        if saved_req["burn_subtitles"] or count_in.seconds:
                            if saved_req["burn_subtitles"]:
                                snapshot = _subtitles.export_timeline(project, settings.tempo)
                            else:
                                snapshot = {**project, "cues": [], "subtitle_style": {}}
                            subtitles = Path(folder) / "lyrics.ass"
                            _subtitles.write_ass(snapshot, subtitles, count_in=count_in)
                            fontsdir = font_path(snapshot["language"], subtitle_style(snapshot)["font_family"]).parent
                        render(
                            self.project_media(path, project, "video"),
                            mixed,
                            target,
                            0,
                            runner,
                            subtitles=subtitles,
                            compatible=True,
                            tempo=settings.tempo,
                            sample_rate=settings.sample_rate,
                            fontsdir=fontsdir,
                            lead_seconds=count_in.seconds,
                        )
                runner.check()
                return self.register(
                    target, project["title"], source_asset_id=identifier, source_revision=project["revision"],
                    singers=project.get("singers") or {}, production=saved_req,
                    stem_by_singer=project.get("singer_analysis", {}).get("stem_by_singer", {}),
                )

            return self.submit(project["title"] + " · 制作导出", action, identifier, {"operation": "produce", "asset_id": identifier, "request": saved_req})

    def preview_mix(self, identifier: str, mix: dict, start: float = 0, revision: str | None = None) -> dict:
        from ..media.production import MixSettings, render_mix

        settings = MixSettings.model_validate(mix)
        with self.lock:
            project = self.project(identifier)
            path = Path(self.get("asset", identifier)["path"])
            if revision is not None and revision != project["revision"]:
                raise Conflict("工程已更新，请重新载入后试听")
            if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or not 0 <= start < project["duration"]:
                raise ValueError("试听起点需要位于歌曲时长之内")
            if settings.click and settings.click_source == "structure" and self.harmony(identifier)["source_changed"]:
                raise Conflict("歌曲音源已改变，请重新分析后使用结构")
            length = min(20, project["duration"] - start)

            def action(runner, progress, _):
                progress("生成混音试听片段…")
                target = self.output / (safe_name(project["title"]) + "_preview_" + uuid.uuid4().hex[:8] + ".wav")
                render_mix(project, path.parent, target, settings, runner, start=start, length=length)
                return self.register(
                    target,
                    project["title"] + f" · {length:g} 秒试听",
                    source_asset_id=identifier,
                    source_revision=project["revision"],
                    production={"format": "preview", "mix": settings.model_dump(), "start": start, "length": length},
                )

            return self.submit(
                project["title"] + " · 混音试听",
                action,
                identifier,
                {"operation": "preview_mix", "asset_id": identifier, "mix": settings.model_dump(), "start": start},
            )

    def separate(
        self,
        identifier: str,
        mode: str,
        quality: str = "standard",
        model_id: str | None = None,
        split_voices: bool = False,
        split_harmony: bool = False,
    ) -> dict:
        from ..media.production import separate_project, stem_paths
        from ..media.separate import separation_model

        if split_voices and model_id in ("vocal", "karaoke"):
            raise ValueError("拆分男女多角色声线需要使用男女声分离引擎")
        effective_model = (
            "gender"
            if split_voices and model_id is None
            else ("karaoke" if (split_harmony or mode == "harmony") and model_id is None and mode in ("all", "harmony") else model_id)
        )
        separation_model(mode, effective_model)
        if mode not in ("all", "male", "female", "harmony") or quality not in ("standard", "quality"):
            raise ValueError("分离模式或质量无效")
        with self.lock:
            project = self.project(identifier)
            self.require_ai("separation")
            path = Path(self.get("asset", identifier)["path"])

            def action(runner, progress, _):
                folder = path.parent.resolve()
                options = {
                    "quality": quality,
                    **({"model_id": effective_model} if effective_model else {}),
                    **({"split_harmony": True} if split_harmony else {}),
                }
                result = separate_project(project, folder, mode, runner, progress, **options)
                runner.check()
                if split_voices and result.get("cues"):
                    from ..media.singers import identify_singers

                    new_paths = stem_paths(result, folder)
                    if "male" in new_paths and "female" in new_paths:
                        self._prepare_timbre(runner, progress)
                        progress("正在拆分男女多角色声线…")
                        extra = {"vocals_path": new_paths["vocals"]} if "vocals" in new_paths else {}
                        result = identify_singers(result, new_paths["male"], new_paths["female"], "voices", **extra)
                        result["singer_mode"] = "voices"
                        runner.check()
                progress("准备新伴奏预览…")
                result["preview"] = "preview-" + uuid.uuid4().hex[:12] + ".mp4"
                render(
                    self.project_media(path, result, "video"),
                    self.project_media(path, result, "audio"),
                    folder / result["preview"],
                    result["key"],
                    runner,
                    compatible=True,
                )
                runner.check()
                with self.lock:
                    self.check_revision(identifier, project["revision"])
                    self.write_project_file(path, result)
                return self.get("asset", identifier)

            return self.submit(
                project["title"] + (" · 更新分轨与角色声线" if split_voices else " · 更新分轨"),
                action,
                identifier,
                {
                    "operation": "separate",
                    "asset_id": identifier,
                    "mode": mode,
                    "quality": quality,
                    "model_id": effective_model,
                    "split_voices": split_voices,
                    "split_harmony": split_harmony,
                },
            )

    def attach_stem(self, identifier: str, upload_id: str, name: str) -> dict:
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
                    runner.ffmpeg(
                        "-i", upload["path"], "-vn", "-af", "apad", "-t", str(project["duration"]),
                        "-ac", "2", "-ar", "44100", "-c:a", "pcm_f32le", target,
                    )
                    runner.check()
                    result = copy.deepcopy(project)
                    result.setdefault("stems", {})[name] = target.relative_to(path.parent).as_posix()
                    result.pop("revision", None)
                    result.pop("source_fingerprint", None)
                    with self.lock:
                        self.check_revision(identifier, project["revision"])
                        self.write_project_file(path, result)
                    return self.get("asset", identifier)
                except BaseException:
                    if folder.resolve().parent == path.parent.resolve():
                        shutil.rmtree(folder)
                    raise

            return self.submit(
                project["title"] + " · 导入乐队音轨",
                action,
                identifier,
                {"operation": "stem", "asset_id": identifier, "upload_id": upload_id, "name": name},
            )

    def import_lyrics(self, identifier: str, text: str, reference: dict | None = None, trust_master: bool = False,
                      *, format: str = "txt", revision: str | None = None) -> dict:
        from ..lyrics.lyrics_api import source_list

        validate_lyrics_text(text, format)
        with self.lock:
            project = self.project(identifier)
            if revision is not None and revision != project["revision"]:
                raise Conflict("工程已被其他窗口修改，请重新载入后再导入")
            provisional = bool(project["cues"]) and all((cue.get("alignment") or {}).get("estimated") for cue in project["cues"])
            metadata: dict = {"text": text, "sources": [], "status": "lyrics_found", "reviewed": trust_master}
            if reference is not None:
                if not isinstance(reference, dict):
                    raise ValueError("歌词来源信息无效")
                sources = reference.get("sources", [])
                if not isinstance(sources, list) or len(sources) > 100 or any(not isinstance(item, dict) for item in sources):
                    raise ValueError("歌词来源列表无效")
                metadata["sources"] = source_list(sources)[:25]
                if format == "lrc" and metadata["sources"] and reference.get("timing") == "synced_lrc":
                    metadata["timing"] = "synced_lrc"
                for field in ("retrieved_text", "song", "artist", "version", "provider", "retrieved_at"):
                    val = reference.get(field)
                    if val is not None:
                        if not isinstance(val, str) or len(val) > (20000 if field == "retrieved_text" else 1000):
                            raise ValueError("歌词来源信息无效或过长")
                        metadata[field] = val
            if format == "lrc" and not metadata["sources"]:
                metadata.update(timing="synced_lrc", format="lrc")
            project["reference"] = metadata
            if project.get("language_auto") and (not project["cues"] or provisional or format == "lrc"):
                project["language"] = guess_language(text) or project["language"]
            if format == "lrc" or not project["cues"]:
                project["cues"] = imported_cues(text, project["duration"], project["language"], format)
            else:
                project, _ = replace_lyrics(project, text)
                if provisional:
                    for cue in project["cues"]:
                        cue["alignment"] = {"uncertain": True, "estimated": True, "probability": 0}
            if trust_master:
                for cue in project["cues"]:
                    cue["reviewed"] = True
            project.pop("lyrics_search", None)
            return self.save(identifier, project, keep_estimated=True, detect_language=True)

    def cancel(self, identifier: str) -> dict:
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
                    self.notify("state")
                    return job
                closer = self.closers.get(identifier)
                if closer:
                    closer()
                job["stage"] = "正在取消…"
                self.put("job", job)
        self.notify("jobs", {"job_id": identifier})
        return job

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            try:
                with self.lock:
                    self._closing = True
                    for runner in self.runners.values():
                        runner.cancelled.set()
                    for closer in self.closers.values():
                        closer()
            finally:
                try:
                    if self.executor is not None:
                        self.executor.shutdown(wait=True)
                    if self.media_executor is not None:
                        self.media_executor.shutdown(wait=True)
                finally:
                    try:
                        if self.store is not None:
                            self.store.close()
                    finally:
                        self._worker_lock.close()
                        self._closed = True
    # endregion
