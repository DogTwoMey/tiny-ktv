"""Workspace-bound harmony persistence, source binding, job scheduling, and analysis report export."""
import bisect
import copy
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import zipfile

from ..core.store import Conflict
from . import analyzer as _analyzer
from . import external as _external
from .analyzer import validate_analysis, validate_meter_sections
from .external import MODEL_LABELS, MODELS


def _valid_sha256(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


# region Report & MIDI bundle builders
def rhythm_events(analysis: dict) -> tuple[list[dict], list[dict], list[dict]]:
    structure = analysis.get("structure") or {}
    bars = structure.get("bars", [])
    starts = [bar["start"] for bar in bars]
    meters = structure.get("meter_sections", [])
    points = structure.get("beats", [])[1:-1]
    beats = []
    for position, time in enumerate(points):
        index = bisect.bisect_right(starts, time) - 1
        bar = bars[index] if index >= 0 else None
        beats.append({
            "time_s": time,
            "bar_number": index + 1 if bar else None,
            "beat_in_bar": position - bisect.bisect_left(points, bar["start"]) + 1 if bar else None,
            "is_downbeat": bool(bar and abs(bar["start"] - time) < 1e-6),
            "review_status": "pending",
        })
    tempos = []
    for index, (start, end) in enumerate(zip(points, points[1:])):
        tempos.append({
            "start_s": 0.0 if index == 0 else start,
            "end_s": analysis["duration"] if index == len(points) - 2 else end,
            "bpm": 60 / (end - start),
            "beat_unit": "quarter_note",
            "beat_unit_source": "manual_meter" if meters and start >= meters[0]["start"] else "assumed",
            "interpolation": "constant",
            "review_status": "pending",
        })
    return beats, tempos, [
        {"start_s": m["start"], "numerator": m["numerator"], "denominator": m["denominator"], "review_status": "manual"}
        for m in meters
    ]


def chord_events(segments: list[dict], method: str) -> list[dict]:
    return [
        {
            "start_s": s["start"],
            "end_s": s["end"],
            "root": s["root"],
            "quality": s["quality"],
            "bass": s.get("bass"),
            "label": s.get("symbol"),
            "resolution_status": "no_chord_or_unknown" if s["quality"] == "N" else "candidate",
            "score": s["confidence"],
            "score_type": "uncalibrated_model_score",
            "score_is_probability": False,
            "source_model": method,
            "review_status": "reviewed" if s.get("reviewed") else "pending",
        }
        for s in segments
    ]


def vocal_events(project: dict) -> list[dict]:
    identity = project.get("singer_identity")
    if identity:
        return [{**e, "start_s": e["start"], "end_s": e["end"]} for e in identity["events"]]
    events = []
    for index, cue in enumerate(project.get("cues", [])):
        status = (
            "insufficient_evidence"
            if (cue.get("alignment") or {}).get("estimated")
            else "overlap_detected"
            if cue.get("role") == "duet"
            else "known_identity"
            if cue.get("singer_id") and cue.get("role_source") == "manual"
            else "candidate_identity"
            if cue.get("singer_id")
            else "unknown_identity"
        )
        events.append({
            "cue_index": index,
            "start_s": cue["start"],
            "end_s": cue["end"],
            "singer_id": cue.get("singer_id"),
            "role": cue.get("role", "lead"),
            "status": status,
            "score": cue.get("singer_score"),
            "score_type": "uncalibrated_spectral_similarity",
            "score_is_probability": False,
            "review_status": "reviewed" if cue.get("role_source") == "manual" else "pending",
        })
    return events


def build_report(title: str, revision: str, binding: dict, snapshot: dict, project: dict | None = None) -> dict:
    analysis = snapshot["analysis"]
    structure = analysis.get("structure") or {}
    beats, tempos, meters = rhythm_events(analysis)
    keys = [
        {
            "start_s": b["start"],
            "end_s": b["end"],
            **b["key"],
            "score_type": "uncalibrated_key_margin",
            "score_is_probability": False,
            "review_status": "pending",
        }
        for b in structure.get("bars", [])
        if b.get("key")
    ]
    modulations = [
        {
            "start_s": b["start_s"],
            "from_key": {k: a[k] for k in ("root", "mode")},
            "to_key": {k: b[k] for k in ("root", "mode")},
            "status": "local_key_change_candidate",
            "review_status": "pending",
        }
        for a, b in zip(keys, keys[1:])
        if (a["root"], a["mode"]) != (b["root"], b["mode"])
    ]
    vocals = vocal_events(project or {})
    unresolved = [
        {"start_s": e["start_s"], "end_s": e["end_s"], "reason_codes": [e["status"]]}
        for e in vocals
        if e["status"] in ("unknown_identity", "overlap_detected", "insufficient_evidence")
    ]
    return {
        "schema_version": "1.0",
        "title": title,
        "revision": revision,
        "audio": {
            "duration_s": analysis["duration"],
            "source_sha256": binding["fingerprint"],
            "source_selector": binding["selector"],
        },
        "timebase": {"unit": "seconds", "origin": "original_audio_start", "interval_convention": "[start,end)"},
        "notation_policy": {
            "bar_numbering": "analysis_interval_one_based",
            "beat_indexing": "one_based",
            "pickup_classification": "not_inferred",
        },
        "identity_annotations": [
            {
                "cue_index": i,
                "start_s": c["start"],
                "end_s": c["end"],
                "role": c.get("role", "lead"),
                "singer_id": c.get("singer_id"),
                "source": c.get("role_source"),
                "overlap_state": c.get("overlap_state"),
            }
            for i, c in enumerate((project or {}).get("cues", []))
        ],
        "lyric_singers": (project or {}).get("singers", {}),
        "vocal_events": vocals,
        "identities": (project or {}).get("singer_identity", {}).get("identities", []),
        "beats": beats,
        "tempo_events": tempos,
        "meter_events": meters,
        "bars": structure.get("bars", []),
        "local_key_events": keys,
        "modulation_events": modulations,
        "rhythm_change_events": [],
        "rhythm_change_status": "not_calculated",
        "chord_events": chord_events(analysis["segments"], analysis["method"]),
        "raw_chord_events": chord_events(structure.get("raw_chords", []), analysis["method"]),
        "decoded_chord_events": chord_events(structure.get("decoded_chords", []), analysis["method"]),
        "pitch_trace": structure.get("pitch_trace", []),
        "unresolved_regions": unresolved,
        "provenance": {
            "source_binding": binding,
            "harmony_evidence": structure.get("evidence"),
            "identity_receipt": (project or {}).get("singer_identity", {}).get("receipt"),
            "reviewed_chords": [s for s in analysis["segments"] if s.get("reviewed")],
            "reviewed_key": analysis["key"] if (analysis.get("key") or {}).get("reviewed") else None,
        },
        "harmony_analyses": snapshot["analyses"],
        "warnings": analysis["warnings"],
    }


def tempo_midi(tempos: list[dict], meters: list[dict]) -> bytes:
    if not tempos:
        raise ValueError("没有足够的检测拍点用于导出速度轨")
    ticks_per_quarter = 960
    events = []
    elapsed_ticks = 0.0
    for tempo in tempos:
        microseconds = round(60_000_000 / tempo["bpm"])
        if not 1 <= microseconds <= 0xFFFFFF:
            raise ValueError("速度超出标准 MIDI 范围")
        events.append((round(elapsed_ticks), b"\xff\x51\x03" + microseconds.to_bytes(3, "big")))
        for meter in meters:
            if tempo["start_s"] <= meter["start_s"] < tempo["end_s"]:
                tick = elapsed_ticks + (meter["start_s"] - tempo["start_s"]) * ticks_per_quarter * 1_000_000 / microseconds
                events.append((round(tick), bytes((0xFF, 0x58, 4, meter["numerator"], 2, 24, 8))))
        elapsed_ticks += (tempo["end_s"] - tempo["start_s"]) * ticks_per_quarter * 1_000_000 / microseconds

    def variable(value: int) -> bytes:
        result = [value & 0x7F]
        while value > 0x7F:
            value >>= 7
            result.insert(0, (value & 0x7F) | 0x80)
        return bytes(result)

    track, previous = bytearray(), 0
    for tick, message in sorted(events, key=lambda event: event[0]):
        track.extend(variable(tick - previous) + message)
        previous = tick
    track.extend(variable(max(previous, round(elapsed_ticks)) - previous) + b"\xff\x2f\x00")
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks_per_quarter) + b"MTrk" + struct.pack(">I", len(track)) + track


def _csv_value(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def csv_text(rows: list[dict]) -> bytes:
    buffer = io.StringIO(newline="")
    columns = list(dict.fromkeys(key for row in rows for key in row))
    if columns:
        writer = csv.DictWriter(buffer, fieldnames=columns)
        writer.writeheader()
        writer.writerows({key: _csv_value(value) for key, value in row.items()} for row in rows)
    return buffer.getvalue().encode("utf-8-sig")


def analysis_bundle(report: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("analysis.json", json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
        for field in (
            "vocal_events",
            "identity_annotations",
            "beats",
            "tempo_events",
            "meter_events",
            "bars",
            "chord_events",
            "raw_chord_events",
            "decoded_chord_events",
            "local_key_events",
            "modulation_events",
            "pitch_trace",
        ):
            archive.writestr(field + ".csv", csv_text(report[field]))
        if report["tempo_events"]:
            archive.writestr("tempo-meter.mid", tempo_midi(report["tempo_events"], report["meter_events"]))
        summary = (
            f"# {report['title']}\n\n时间基准为原音频起点，区间为 [start,end)。\n\n"
            f"和弦事件：{len(report['chord_events'])}；检测拍点：{len(report['beats'])}；"
            f"人工拍号段：{len(report['meter_events'])}；身份事件：{len(report['vocal_events'])}。\n\n"
            "analysis.json 保存模型来源、原始证据、当前校正和各模型结果；CSV 按事件类别拆分。\n\n"
            "速度轨逐拍计算，未设置拍号的区间按四分音符解释拍点，首尾延续最近速度；"
            "拍号 MIDI 仅包含人工设置。小节编号表示分析区间，弱起尚待确认。\n\n"
            "局部调性变化输出为待复核候选；分数未校准为正确概率。\n"
        )
        archive.writestr("README.md", summary)
    return buffer.getvalue()
# endregion


# region Harmony service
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
                project["harmony"] = record
                project["harmony_records"] = records
                self.studio.write_project_file(Path(asset["path"]), project)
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

    def preview_structure(self, identifier: str, revision: str, analysis: dict) -> dict:
        snapshot = self.snapshot(identifier)
        if snapshot["revision"] != revision or snapshot["source_changed"]:
            raise Conflict("歌曲版本或音源已变化，请重新载入")
        if set(analysis) != {"structure_correction"} or not snapshot["analysis"]:
            raise ValueError("预览只接收节拍校正层")
        original = {k: v for k, v in snapshot["analysis"].items() if k != "source"}
        corrected = validate_analysis({**original, **analysis})
        return corrected["structure_correction"]

    def export_bundle(self, identifier: str, revision: str) -> bytes:
        with self.studio.lock:
            asset, project, _, record, current = self.context(identifier)
            if revision != current or self.studio.asset_busy(identifier):
                raise Conflict("歌曲正在处理或版本已更新，请重新载入后导出")
            if not record:
                raise ValueError("请先完成歌曲和声分析")
            snapshot = self.snapshot(identifier)
            if snapshot["source_changed"]:
                raise Conflict("分析音轨已经改变，请重新分析后导出")
            if project and project.get("singer_identity"):
                identity_binding = project["singer_identity"].get("binding", {})
                vocals = self.auxiliary_path(asset, project, "vocals")
                if (
                    identity_binding.get("cues_sha256") != self.studio.identity_cue_digest(project)
                    or identity_binding.get("vocals_sha256") != self.studio.source_fingerprint(vocals)
                ):
                    raise Conflict("身份分析的音轨或歌词时段已经改变，请重新匹配后导出")
            report = build_report(asset["title"], revision, record["binding"], snapshot, project)
        return analysis_bundle(report)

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
# endregion
