"""Workspace-bound harmony persistence, source binding, and job scheduling."""
import copy
import hashlib
import json
import os
import shutil
from pathlib import Path

from ..core.store import Conflict
from ..lyrics.subtitles import save_project
from . import analyzer as _analyzer
from . import external as _external
from .analyzer import validate_analysis, validate_meter_sections
from .external import MODEL_LABELS, MODELS


def _valid_sha256(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


class HarmonyService:
    """Manage chord/structure analysis records bound to immutable audio fingerprints."""

    def __init__(self, studio):
        self.studio = studio

    @staticmethod
    def model_id(record: dict) -> str:
        method = record["analysis"]["method"]
        if method in MODELS:
            return method
        if method.startswith("spectral-"):
            return "spectral"
        raise ValueError("和声分析方法无效")

    @staticmethod
    def audio_name(record: dict) -> str:
        binding = record.get("binding") if isinstance(record, dict) else None
        digest = binding.get("fingerprint") if isinstance(binding, dict) else None
        if not _valid_sha256(digest):
            raise ValueError("工程和声音轨标识无效")
        return f"harmony/{digest}.wav"

    def audio_path(self, asset: dict, record: dict) -> Path:
        folder = Path(asset["path"]).resolve().parent if asset["kind"] == "project" else self.studio.root
        expected = folder / self.audio_name(record)
        target = expected.resolve()
        if (
            target != expected
            or not target.is_relative_to(folder)
            or any(part.is_symlink() for part in (expected, *expected.parents) if part != folder and part.is_relative_to(folder))
        ):
            raise ValueError("歌曲试听音轨不在工程目录中")
        return target

    @staticmethod
    def checked_record(record: dict) -> dict:
        binding = record.get("binding") if isinstance(record, dict) else None
        if (
            not isinstance(binding, dict)
            or binding.get("selector") not in ("instrumental", "source", "review", "media")
            or not _valid_sha256(binding.get("fingerprint"))
        ):
            raise ValueError("工程和声记录无效，请重新分析歌曲")
        auxiliary = binding.get("auxiliary", {})
        if not isinstance(auxiliary, dict) or any(
            name not in ("source", "review", "media", "vocals") or not _valid_sha256(digest)
            for name, digest in auxiliary.items()
        ):
            raise ValueError("和声辅助音轨记录无效")
        return {"analysis": validate_analysis(record.get("analysis")), "binding": binding}

    def records_for(self, project: dict | None, key: str, current: dict | None) -> dict[str, dict]:
        if project is not None:
            saved = project.get("harmony_records", {})
        else:
            try:
                saved = self.studio.get("harmony", key).get("records", {})
            except KeyError:
                saved = {}
        if not isinstance(saved, dict) or len(saved) > len(MODEL_LABELS) or any(m not in MODEL_LABELS for m in saved):
            raise ValueError("工程和声模型记录无效")
        records = {m: self.checked_record(val) for m, val in saved.items()}
        if any(self.model_id(val) != m for m, val in records.items()):
            raise ValueError("工程和声模型记录无效")
        if current is not None:
            records[self.model_id(current)] = current
        return records

    def context(self, identifier: str):
        with self.studio.lock:
            asset = self.studio.get("asset", identifier)
            if asset["kind"] not in ("project", "audio", "video"):
                raise ValueError("请选择歌曲音频、视频或制作工程")
            key = hashlib.sha256(os.path.normcase(str(Path(asset["path"]).resolve())).encode()).hexdigest()
            project = self.studio.project(identifier) if asset["kind"] == "project" else None
            if project is not None:
                record, revision = project.get("harmony"), project["revision"]
            else:
                try:
                    record = self.studio.get("harmony", key)["value"]
                except KeyError:
                    record = None
                revision = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if record is not None:
                record = self.checked_record(record)
            return asset, project, key, record, revision

    def resolve_source(self, asset: dict, project: dict | None, source: str = "auto") -> tuple[Path, str]:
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
        candidates = (
            ("instrumental", "source", "review", "media")
            if source == "auto"
            else (("source", "review", "media") if source == "source" else (source,))
        )
        for selector in candidates:
            name = stems.get(selector) if selector in ("source", "instrumental") else ("review.wav" if selector == "review" else project["video"])
            if not name:
                continue
            try:
                return self.studio.project_media(path, {"source": name}, "source"), selector
            except ValueError:
                if source not in ("auto", "source"):
                    raise
        raise ValueError("歌曲音源缺失，请导入原曲或先分离伴奏")

    def auxiliary_path(self, asset: dict, project: dict | None, selector: str) -> Path:
        if selector == "vocals":
            if project is None or not project.get("stems", {}).get("vocals"):
                raise ValueError("人声音轨不存在")
            return self.studio.project_media(Path(asset["path"]), project["stems"], "vocals")
        return self.resolve_source(asset, project, selector)[0]

    def source_changed(self, asset: dict, project: dict | None, record: dict) -> bool:
        try:
            path, selector = self.resolve_source(asset, project, record["binding"]["selector"])
            return (
                selector != record["binding"]["selector"]
                or self.studio.source_fingerprint(path) != record["binding"]["fingerprint"]
                or any(
                    self.studio.source_fingerprint(self.auxiliary_path(asset, project, name)) != digest
                    for name, digest in record["binding"].get("auxiliary", {}).items()
                )
            )
        except (ValueError, OSError):
            return True

    def snapshot(self, identifier: str) -> dict:
        asset, project, key, record, revision = self.context(identifier)
        records = self.records_for(project, key, record)
        versions = {}
        for model, saved in records.items():
            analysis = copy.deepcopy(saved["analysis"])
            kind = "instrumental" if saved["binding"]["selector"] == "instrumental" else "source"
            analysis["source"] = {
                "kind": kind,
                "label": "分离伴奏（原调原速）" if kind == "instrumental" else "原曲音轨（原调原速）",
            }
            versions[model] = {
                "analysis": analysis,
                "fingerprint": saved["binding"]["fingerprint"],
                "source_changed": self.source_changed(asset, project, saved),
                "same_source": bool(
                    record and all(saved["binding"][field] == record["binding"][field] for field in ("selector", "fingerprint"))
                ),
            }
        current_model = self.model_id(record) if record else None
        active = {job["id"] for job in self.studio.records("job") if job["status"] in ("queued", "running")}
        job_id = None
        target_norm = os.path.normcase(str(Path(asset["path"]).resolve()))
        for recipe in self.studio.records("recipe"):
            if recipe["id"] not in active or recipe.get("operation") != "harmony":
                continue
            other = self.studio.get("asset", recipe["asset_id"])
            if os.path.normcase(str(Path(other["path"]).resolve())) == target_norm:
                job_id = recipe["id"]
                break
        return {
            "analysis": versions[current_model]["analysis"] if current_model else None,
            "analyses": versions,
            "current_model": current_model,
            "revision": revision,
            "models": _external.model_status(),
            "source_changed": versions[current_model]["source_changed"] if current_model else False,
            "job_id": job_id,
        }

    def store(self, identifier: str, record: dict, expected: str) -> None:
        with self.studio.lock:
            asset, project, key, current, revision = self.context(identifier)
            if revision != expected:
                raise Conflict("歌曲工程或和声分析已被修改，请重新载入")
            if self.source_changed(asset, project, record):
                raise Conflict("歌曲音源已改变，请重新分析")
            records = self.records_for(project, key, current)
            records[self.model_id(record)] = record
            if project is not None:
                path = Path(asset["path"])
                shutil.copy2(path, path.with_suffix(".backup.json"))
                project.pop("revision", None)
                project.pop("source_fingerprint", None)
                project["harmony"] = record
                project["harmony_records"] = records
                save_project(path, project)
                self.studio.summary_cache.invalidate(path)
            else:
                self.studio.put("harmony", {"id": key, "value": record, "records": records})
        self.studio.notify("state")

    def select(self, identifier: str, revision: str, model: str) -> dict:
        with self.studio.lock:
            if self.studio.asset_busy(identifier):
                raise Conflict("该歌曲正在处理，请等待任务完成")
            _, project, key, current, expected = self.context(identifier)
            if revision != expected:
                raise Conflict("和声分析版本已更新，请重新载入")
            records = self.records_for(project, key, current)
            if model not in records:
                raise ValueError("该模型尚无保存的和声分析")
            self.store(identifier, records[model], expected)
            return self.snapshot(identifier)

    def analyze(self, identifier: str, source: str = "auto", model: str = "spectral", meter_sections=None) -> dict:
        if source not in ("auto", "source", "instrumental"):
            raise ValueError("和声分析音源无效")
        if model not in MODEL_LABELS:
            raise ValueError("和声分析模型无效")
        meter_sections = validate_meter_sections(meter_sections or [])
        if meter_sections and model != "structured":
            raise ValueError("分段拍号仅用于结构化和声")
        with self.studio.lock:
            asset, project, _, _, revision = self.context(identifier)
            path, selector = self.resolve_source(asset, project, source)
            signature = self.studio.source_signature(path)
            auxiliary_paths = {}
            rhythm_selector = None
            if model == "structured":
                rhythm, rhythm_selector = self.resolve_source(asset, project, "source")
                auxiliary_paths[rhythm_selector] = rhythm
                if project is not None and project.get("stems", {}).get("vocals"):
                    auxiliary_paths["vocals"] = self.auxiliary_path(asset, project, "vocals")
            auxiliary_signatures = {name: self.studio.source_signature(val) for name, val in auxiliary_paths.items()}

            def action(runner, progress, job_id):
                runner.check()
                if self.studio.source_signature(path) != signature or self.context(identifier)[4] != revision:
                    raise Conflict("歌曲音源已改变，请重新提交分析")
                progress("核验歌曲音源")
                fingerprint = self.studio.source_fingerprint(path, runner, refresh=True)
                if any(self.studio.source_signature(val) != auxiliary_signatures[name] for name, val in auxiliary_paths.items()):
                    raise Conflict("旋律或节拍音轨已改变，请重新分析")
                auxiliary_hashes = {name: self.studio.source_fingerprint(val, runner, refresh=True) for name, val in auxiliary_paths.items()}
                extra = (
                    {
                        "rhythm_path": auxiliary_paths[rhythm_selector],
                        "melody_path": auxiliary_paths.get("vocals"),
                        "meter_sections": meter_sections,
                    }
                    if model == "structured"
                    else {}
                )
                result = validate_analysis(
                    _analyzer.analyze_harmony(path, runner, progress, model=model, **extra)
                    if model != "spectral"
                    else _analyzer.analyze_harmony(path, runner, progress)
                )
                runner.check()
                record = {"analysis": result, "binding": {"selector": selector, "fingerprint": fingerprint}}
                if auxiliary_hashes:
                    record["binding"]["auxiliary"] = auxiliary_hashes
                target = self.audio_path(asset, record)
                part = None
                try:
                    if not target.is_file():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        part = target.with_name(job_id + ".partial.wav")
                        progress("准备原调歌曲试听音轨")
                        runner.ffmpeg(
                            "-i", path, "-map", "0:a:0", "-vn", "-t", str(result["duration"]),
                            "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", part,
                        )
                    else:
                        progress("复用原调歌曲试听音轨")
                    if self.studio.source_fingerprint(path, runner, refresh=True) != fingerprint:
                        raise Conflict("歌曲音源在分析期间发生变化，请重新分析")
                    if any(self.studio.source_fingerprint(val, runner, refresh=True) != auxiliary_hashes[name] for name, val in auxiliary_paths.items()):
                        raise Conflict("旋律或节拍音轨在分析期间发生变化，请重新分析")
                    with self.studio.lock:
                        runner.check()
                        if self.context(identifier)[4] != revision:
                            raise Conflict("歌曲工程或和声分析已被修改，请重新载入")
                        self.audio_path(asset, record)
                        if part is not None:
                            part.replace(target)
                        elif not target.is_file():
                            raise Conflict("歌曲试听音轨在分析期间消失，请重新分析")
                        self.store(identifier, record, revision)
                finally:
                    if part is not None:
                        part.unlink(missing_ok=True)
                return self.studio.get("asset", identifier)

            return self.studio.submit(
                asset["title"] + " · 歌曲和声分析",
                action,
                identifier,
                {"operation": "harmony", "asset_id": identifier, "source": source, "model": model, "meter_sections": meter_sections},
            )

    def save(self, identifier: str, revision: str, analysis: dict) -> dict:
        with self.studio.lock:
            if self.studio.asset_busy(identifier):
                raise Conflict("该歌曲正在处理，请等待任务完成")
            _, _, _, record, current = self.context(identifier)
            if revision != current:
                raise Conflict("歌曲工程或和声分析已被修改，请重新载入")
            if not record:
                raise ValueError("请先分析歌曲，再修订和弦")
            public = self.snapshot(identifier)["analysis"]
            if any(val != public.get(key) for key, val in analysis.items() if key not in ("key", "segments", "structure_correction")):
                raise ValueError("只能修订调性与和弦片段，不能修改分析音源或方法")
            updated = copy.deepcopy(record)
            updated["analysis"] = validate_analysis(
                {
                    **record["analysis"],
                    "key": analysis.get("key", record["analysis"]["key"]),
                    "segments": analysis.get("segments", record["analysis"]["segments"]),
                    "structure_correction": analysis.get("structure_correction", record["analysis"].get("structure_correction")),
                },
                duration=record["analysis"]["duration"],
            )
            correction = updated["analysis"].get("structure_correction")
            previous = record["analysis"].get("structure_correction")
            if correction and correction != previous:
                correction["revision"] = (previous or {}).get("revision", 0) + 1
            self.store(identifier, updated, revision)
            return self.snapshot(identifier)

    def listening_audio(self, identifier: str, revision: str | None = None) -> Path:
        asset, project, _, record, current = self.context(identifier)
        if revision is not None and revision != current:
            raise Conflict("和声分析版本已更新，请重新载入")
        if not record:
            raise ValueError("请先分析歌曲")
        if self.source_changed(asset, project, record):
            raise Conflict("歌曲音源已改变，请重新分析")
        path = self.audio_path(asset, record)
        if not path.is_file():
            raise ValueError("歌曲试听音轨缺失，请重新分析")
        return path
