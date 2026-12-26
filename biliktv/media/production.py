"""Reusable stem mixing and aligned audio exports for karaoke projects."""
import copy
import csv
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..core.config import CREATE_NO_WINDOW, Runner, ffmpeg_path, media_environment, separator_command

STEM_LABELS = {"source": "原声", "instrumental": "伴奏", "vocals": "完整人声",
               "male": "男声（实验性）", "female": "女声（实验性）", "processed": "当前混音",
               "drums": "鼓", "bass": "贝司", "other": "其他乐器", "guitar": "吉他",
               "keys": "键盘", "harmony": "和声"}


class Marker(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    time: float = Field(ge=0, allow_inf_nan=False)
    label: str = Field(min_length=1, max_length=100)

    @field_validator("label")
    @classmethod
    def plain_label(cls, value):
        """Keep exported marker rows readable in every DAW."""
        if any(ord(char) < 32 for char in value):
            raise ValueError("段落名称不能包含控制字符")
        return value


class BarCountIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["bars"]
    metronome: bool = True
    bpm: float = Field(ge=40, le=240, allow_inf_nan=False)
    bars: int = Field(ge=0, le=16)
    extra_beats: int = Field(default=0, ge=0, le=11)
    beats_per_bar: int = Field(ge=1, le=12)
    beat_unit: Literal[2, 4, 8, 16]


class TimedCountIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["seconds"]
    seconds: float = Field(ge=.1, le=60, allow_inf_nan=False)


class CountIn(NamedTuple):
    seconds: float = 0
    beats: tuple[tuple[float, int], ...] = ()
    metronome: bool = False


def count_in_timing(options, tempo):
    if options is None:
        return CountIn()
    if isinstance(options, dict) and options.get("mode") == "bars":
        bars = BarCountIn.model_validate(options)
        interval = 240 / (bars.bpm * tempo * bars.beat_unit)
        count = bars.bars * bars.beats_per_bar + bars.extra_beats
        if not count or bars.extra_beats >= bars.beats_per_bar:
            raise ValueError("请至少设置一拍，追加拍数须小于一小节")
        if count * interval > 60:
            raise ValueError("预备拍总时长不能超过 60 秒")
        beats = tuple((i * interval, i % bars.beats_per_bar + 1) for i in range(count))
        return CountIn(count * interval, beats, bars.metronome)
    return CountIn(TimedCountIn.model_validate(options).seconds)


class MixSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: int = Field(default=0, ge=-12, le=12)
    tempo: float = Field(default=1, ge=.5, le=1.5, allow_inf_nan=False)
    gains: dict[str, float] = Field(default_factory=lambda: {"processed": 0})
    singer_gains: dict[str, float] = Field(default_factory=dict, max_length=40)
    singer_solo: list[str] = Field(default_factory=list, max_length=40)
    sample_rate: Literal[44100, 48000] = 48000
    quality: Literal["standard", "rubberband"] = Field(
        default_factory=lambda: "rubberband" if rubberband_available() else "standard"
    )
    bpm: float | None = Field(default=None, ge=40, le=240, allow_inf_nan=False)
    beats_per_bar: int = Field(default=4, ge=2, le=12)
    beat_offset: float = Field(default=0, ge=0, allow_inf_nan=False)
    markers: list[Marker] = Field(default_factory=list, max_length=1000)
    click: bool = False
    click_source: Literal["fixed", "structure"] = "fixed"

    @field_validator("gains")
    @classmethod
    def known_gains(cls, value):
        """Validate stem identifiers and dB values before constructing filters."""
        if not value:
            raise ValueError("请至少选择一个音轨")
        if any(name not in STEM_LABELS or not math.isfinite(db) or not -60 <= db <= 12
               for name, db in value.items()):
            raise ValueError("音轨增益需要在 -60 至 +12 dB 之间")
        return value

    @field_validator("singer_gains", "singer_solo")
    @classmethod
    def known_singers(cls, value):
        """Validate role controls before applying them to saved lyric intervals."""
        if any(not re.fullmatch(r"(male|female)-[1-9]\d?", name) for name in value):
            raise ValueError("角色音轨标识无效")
        if isinstance(value, dict) and any(not math.isfinite(gain) or not 0 <= gain <= 1 for gain in value.values()):
            raise ValueError("角色音量需要在 0 至 1 之间")
        return value


@lru_cache(maxsize=4)
def _rubberband_available(executable):
    """Cache filter availability for the selected encoder executable."""
    result = subprocess.run([executable, "-hide_banner", "-filters"], capture_output=True,
                            text=True, timeout=15, creationflags=CREATE_NO_WINDOW)
    return result.returncode == 0 and any(" rubberband " in line for line in result.stdout.splitlines())


def rubberband_available():
    """Inspect the actual worker encoder for pitch-preserving stretching."""
    return _rubberband_available(ffmpeg_path())


def stem_paths(project, folder):
    """Resolve only in-project stem files, including legacy processed audio."""
    folder = Path(folder).resolve()
    entries = project.get("stems", {})
    if not isinstance(entries, dict) or any(key not in STEM_LABELS for key in entries):
        raise ValueError("工程音轨清单无效")
    result = {}
    for key, value in {**entries, "processed": project["audio"]}.items():
        if not isinstance(value, str):
            raise ValueError("工程音轨路径无效")
        path = (folder / value).resolve()
        if not path.is_relative_to(folder):
            raise ValueError("音轨必须位于工程目录中")
        if path.is_file():
            result[key] = path
    return result


def describe(project_path, project=None):
    """Describe available production assets without exposing worker paths."""
    from ..lyrics.subtitles import load_project
    project_path = Path(project_path)
    if project is None:
        project = load_project(project_path)
    paths = stem_paths(project, project_path.parent)
    defaults = MixSettings.model_validate(project.get("mix_settings", {"key": project["key"]})).model_dump()
    return {"stems": [{"id": name, "label": label, "available": name in paths}
                      for name, label in STEM_LABELS.items()],
            "bpm": project.get("bpm"), "mix_defaults": defaults, "quality": {"rubberband": rubberband_available()},
            "can_separate": "source" in paths, "inference": project.get("inference"),
            "separation_quality": project.get("separation_quality", "standard")}


def _settings(settings, duration, project=None):
    """Validate recipe timing and processing capabilities before rendering."""
    settings = settings if isinstance(settings, MixSettings) else MixSettings.model_validate(settings)
    if any(marker.time > duration for marker in settings.markers) or settings.beat_offset > duration:
        raise ValueError("段落或节拍起点超出歌曲时长")
    if settings.click and settings.click_source == "fixed" and settings.bpm is None:
        raise ValueError("导出节拍器需要先填写 BPM")
    if settings.click and settings.click_source == "structure" and not _project_structure(project):
        raise ValueError("结构化节拍器需要已保存的有效和声结构")
    if settings.quality == "rubberband" and not rubberband_available():
        raise ValueError("当前 FFmpeg 不支持 Rubber Band；请选择标准处理或安装支持该滤镜的版本")
    return settings


def audio_filter(settings):
    """Build independent pitch and tempo processing at the export sample rate."""
    rate, factor = settings.sample_rate, 2 ** (settings.key / 12)
    if settings.quality == "rubberband":
        return f"aresample={rate},rubberband=tempo={settings.tempo:.12f}:pitch={factor:.12f}:formant=preserved"
    filters = [f"aresample={rate}"]
    if settings.key:
        filters += [f"asetrate={rate}*{factor:.12f}", f"aresample={rate}"]
    tempo = settings.tempo / factor
    while tempo < .5:
        filters.append("atempo=0.5")
        tempo /= .5
    while tempo > 2:
        filters.append("atempo=2")
        tempo /= 2
    if abs(tempo - 1) > 1e-9:
        filters.append(f"atempo={tempo:.12f}")
    return ",".join(filters)


def singer_gain_windows(project, stem, settings):
    """Resolve shared gender audio to non-overlapping role gain intervals."""
    if stem not in ("male", "female") or not (settings.singer_gains or settings.singer_solo):
        return []
    analysis = project.get("singer_analysis")
    routes = analysis.get("stem_by_singer") if isinstance(analysis, dict) else None
    stems = project.get("stems")
    cues = []
    for cue in project["cues"]:
        role = cue.get("role")
        singer = cue.get("singer_id")
        if singer and isinstance(routes, dict):
            mapped = routes.get(singer)
            if mapped in ("male", "female") and (stems is None or mapped in stems):
                role = mapped
        if role in (stem, "duet"):
            cues.append(cue)

    gains = settings.singer_gains
    singers = {cue["singer_id"] for cue in cues if cue.get("singer_id")}
    solo = set(settings.singer_solo) & singers
    if not solo and not any(gains.get(name, 1) != 1 for name in singers):
        return []
    events = defaultdict(list, {0: [], project["duration"]: []})
    for cue in cues:
        singer = cue.get("singer_id")
        gain = gains.get(singer, 1) if not solo or singer in solo else 0
        events[cue["start"]].append((gain, 1))
        events[min(cue["end"], project["duration"])].append((gain, -1))
    boundaries = sorted(events)
    active = Counter()
    windows = []
    for start, end in zip(boundaries, boundaries[1:]):
        for gain, change in events[start]:
            active[gain] += change
            if not active[gain]:
                del active[gain]
        gain = max(active, default=0 if solo else 1)
        if gain == 1:
            continue
        if windows and windows[-1][1] == start and windows[-1][2] == gain:
            windows[-1] = (windows[-1][0], end, gain)
        else:
            windows.append((start, end, gain))
    return windows


def _singer_filter(project, stem, settings, start, duration):
    """Apply role gain before pitch and tempo changes on the original song clock."""
    branches = []
    for begin, end, gain in singer_gain_windows(project, stem, settings):
        begin, end = max(0, begin - start), min(duration, end - start)
        if end > begin:
            branches.append((begin, f"if(gte(t,{begin:.9f})*lt(t,{end:.9f}),{gain:.12f},1)"))
    # NOTE: Balanced conditions bound FFmpeg expression depth for long lyric projects.
    while len(branches) > 1:
        merged = []
        for index in range(0, len(branches), 2):
            left = branches[index]
            if index + 1 == len(branches):
                merged.append(left)
            else:
                right = branches[index + 1]
                merged.append((left[0], f"if(lt(t,{right[0]:.9f}),{left[1]},{right[1]})"))
        branches = merged
    return f"asetpts=PTS-STARTPTS,volume='{branches[0][1]}':eval=frame," if branches else ""


def _publish(part, target):
    """Publish complete media without replacing a concurrently created file."""
    if os.name == "nt":
        part.rename(target)
    else:
        os.link(part, target)
        part.unlink()


def _project_structure(project):
    from ..harmony.harmony_structure import effective_structure
    analysis = ((project or {}).get("harmony") or {}).get("analysis")
    return effective_structure(analysis, require_confirmed=True) if analysis else None


def click_events(project, settings, start, duration):
    if settings.click_source == "structure":
        structure = _project_structure(project)
        if not structure:
            raise ValueError("歌曲没有结构化拍点")
        accents = {b["start"] for b in structure["bars"] if b["complete"]} | {s["start"] for s in structure.get("meter_sections", [])}
        return [((beat - start) / settings.tempo, beat in accents) for beat in structure["beats"]
                if start <= beat < start + duration]
    spacing = 60 / settings.bpm
    first = max(0, math.ceil((start - settings.beat_offset) / spacing))
    last = math.ceil((start + duration - settings.beat_offset) / spacing)
    return [((settings.beat_offset + beat * spacing - start) / settings.tempo, beat % settings.beats_per_bar == 0)
            for beat in range(first, last)]


def _write_click(target, duration, settings, runner, start=0, project=None):
    """Generate a bar-accented click track on the transformed song timeline."""
    frames = round(duration / settings.tempo * settings.sample_rate)
    events = click_events(project, settings, start, duration)
    _write_click_events(target, frames, settings.sample_rate, events, runner)


def _write_click_events(target, frames, rate, events, runner):
    import numpy as np
    import soundfile as sf
    positions = np.asarray([round(time * rate) for time, _ in events])
    length = round(.025 * rate)
    wave_time = np.arange(length) / rate
    pulse = [(.25 * np.sin(2 * np.pi * hz * wave_time) * np.exp(-wave_time * 150)).astype("float32")
             for hz in (1400, 900)]
    with sf.SoundFile(target, "w", samplerate=rate, channels=2, subtype="PCM_24") as output:
        for start in range(0, frames, rate):
            runner.check()
            chunk = np.zeros(min(rate, frames - start), dtype="float32")
            first = int(np.searchsorted(positions, start - length, side="right"))
            last = int(np.searchsorted(positions, start + len(chunk)))
            for beat in range(first, last):
                position = positions[beat]
                a, b = max(start, position), min(start + len(chunk), position + length)
                if b > a:
                    sound = pulse[0 if events[beat][1] else 1]
                    chunk[a-start:b-start] += sound[a-position:b-position]
            output.write(np.column_stack((chunk, chunk)))


def render_mix(project, folder, target, settings, runner=None, start=0, length=None, *, count_in=CountIn()):
    """Render selected stems to a complete stereo 24-bit WAV with peak protection."""
    runner = runner or Runner()
    runner.check()
    settings = _settings(settings, project["duration"], project)
    if type(start) not in (int, float) or not math.isfinite(start) or not 0 <= start < project["duration"]:
        raise ValueError("试听起点超出歌曲时长")
    if length is not None and (type(length) not in (int, float) or not math.isfinite(length) or length <= 0):
        raise ValueError("试听时长必须为正数")
    duration = min(length, project["duration"] - start) if length is not None else project["duration"] - start
    paths = stem_paths(project, folder)
    gains = settings.gains
    if any(name not in paths for name in gains):
        raise ValueError("所选音轨尚未生成，请先重新分离")
    target = Path(target)
    if target.exists():
        raise FileExistsError("输出文件已存在")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{target.stem}-{uuid.uuid4().hex}.part.wav")
    frames = round(duration / settings.tempo * settings.sample_rate)
    try:
        with tempfile.TemporaryDirectory(prefix=".mix-", dir=target.parent) as temporary:
            args, filters, labels = [], [], []
            for index, (name, db) in enumerate(gains.items()):
                args.extend(["-ss", f"{start:.9f}", "-t", f"{duration:.9f}", "-i", paths[name]])
                filters.append(f"[{index}:a:0]{_singer_filter(project, name, settings, start, duration)}{audio_filter(settings)},volume={10 ** (db / 20):.12f},"
                               f"apad,atrim=end_sample={frames},asetpts=PTS-STARTPTS[a{index}]")
                labels.append(f"[a{index}]")
            if settings.click:
                click = Path(temporary) / "click.wav"
                _write_click(click, duration, settings, runner, start, project)
                index = len(gains)
                args.extend(["-i", click])
                filters.append(f"[{index}:a:0]anull[a{index}]")
                labels.append(f"[a{index}]")
            lead_frames = round(count_in.seconds * settings.sample_rate)
            mix = ("".join(labels) + f"amix=inputs={len(labels)}:normalize=0,"
                   f"alimiter=limit=0.98:level=false:latency=1,apad,atrim=end_sample={frames}")
            if count_in.metronome:
                intro = Path(temporary) / "count-in.wav"
                events = [(time, beat == 1) for time, beat in count_in.beats]
                _write_click_events(intro, lead_frames, settings.sample_rate, events, runner)
                args.extend(["-i", intro])
                filters.append(mix + ",asetpts=PTS-STARTPTS[song]")
                filters.append(f"[{len(labels)}:a:0][song]concat=n=2:v=0:a=1[mix]")
            else:
                delay = f",adelay={lead_frames}S:all=1" if lead_frames else ""
                filters.append(mix + delay + "[mix]")
            # NOTE: Long lyric projects can exceed Windows' command-line limit.
            graph = Path(temporary) / "mix.ffgraph"
            graph.write_text(";".join(filters), encoding="utf-8")
            runner.ffmpeg(*args, "-filter_complex_script", graph, "-map", "[mix]",
                          "-ac", "2", "-ar", str(settings.sample_rate), "-c:a", "pcm_s24le", part)
            runner.check()
            _publish(part, target)
        return target
    finally:
        part.unlink(missing_ok=True)


def export_daw_bundle(project, folder, target, settings, runner=None):
    """Export aligned WAV stems, mix, optional click and tempo-aware cue markers."""
    runner = runner or Runner()
    settings = _settings(settings, project["duration"], project)
    target = Path(target)
    if target.exists():
        raise FileExistsError("输出文件已存在")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{target.stem}-{uuid.uuid4().hex}.part.zip")
    try:
        with tempfile.TemporaryDirectory(prefix=".daw-", dir=target.parent) as temporary:
            work = Path(temporary)
            paths = stem_paths(project, folder)
            names = [name for name in paths if name != "processed"] or ["processed"]
            for name in names:
                runner.check()
                solo = settings.model_copy(update={"gains": {name: 0}, "click": False,
                                                   "singer_gains": {}, "singer_solo": []})
                render_mix(project, folder, work / f"{name}.wav", solo, runner)
            render_mix(project, folder, work / "mix.wav", settings.model_copy(update={"click": False}), runner)
            if settings.click:
                _write_click(work / "click.wav", project["duration"], settings, runner, project=project)
            structure = _project_structure(project)
            if structure:
                with (work / "beats.csv").open("w", encoding="utf-8-sig", newline="") as output:
                    writer = csv.writer(output)
                    writer.writerow(["original_seconds", "output_seconds"])
                    writer.writerows((beat, beat / settings.tempo) for beat in structure['beats'])
                with (work / "bars.csv").open("w", encoding="utf-8-sig", newline="") as output:
                    writer = csv.writer(output)
                    writer.writerow(["original_start", "original_end", "output_start", "output_end", "quarter_beats", "complete", "key_root", "key_mode", "reviewed"])
                    for bar in structure['bars']:
                        key = bar.get('key') or {}
                        writer.writerow([bar['start'], bar['end'], bar['start'] / settings.tempo, bar['end'] / settings.tempo,
                                         bar.get('quarter_beats_per_bar'), bar['complete'], key.get('root'), key.get('mode'), key.get('reviewed', False)])
            markers = [{"time": marker.time / settings.tempo, "label": marker.label} for marker in settings.markers]
            with (work / "markers.csv").open("w", encoding="utf-8-sig", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(["seconds", "label"])
                writer.writerows((f"{marker['time']:.6f}", marker["label"]) for marker in markers)
            manifest = {"version": 1, "title": project["title"], "sample_rate": settings.sample_rate,
                        "bit_depth": 24, "channels": 2, "start_seconds": 0,
                        "frames": round(project["duration"] / settings.tempo * settings.sample_rate),
                        "bpm": settings.bpm * settings.tempo if settings.bpm else None,
                        "settings": settings.model_dump(), "stems": names, "markers": markers,
                        "peak_limit": .98, "inference": project.get("inference"),
                        "timeline": {"time_basis": "original_seconds", "output_scale": 1 / settings.tempo,
                                     "source": "manual_correction" if ((project.get("harmony") or {}).get("analysis") or {}).get("structure_correction") else "model_structure" if structure else "fixed_bpm",
                                     "structure": structure}}
            (work / "session.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            (work / "IMPORT.md").write_text(
                "# DAW 素材导入\n\n将需要的 WAV 分别放到音轨，从 00:00:00 同时开始。所有 WAV 采样率、声道数、长度一致。\n\n"
                "mix.wav 是当前混音；source 是原始全混音；vocals 与 male/female 是替代人声版本。请选择需要的组合，避免把完整混音和组成音轨叠加。\n\n"
                "session.json 记录实际 BPM、升降调和速度；markers.csv 的时间已按速度换算。click.wav（如存在）可独立路由到耳返。"
                "beats.csv 与 bars.csv（如存在）分别保留原曲和输出秒数；节拍来源见 session.json。固定 BPM 与模型结构均请先试听核对。立体声 24-bit WAV，可导入支持 WAV 的 DAW。\n",
                encoding="utf-8")
            with zipfile.ZipFile(part, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                for path in sorted(work.iterdir()):
                    runner.check()
                    archive.write(path, path.name)
            runner.check()
            _publish(part, target)
        return target
    finally:
        part.unlink(missing_ok=True)


def separate_project(project, folder, mode, runner=None, progress=lambda text: None, quality="standard", model_id=None,
                     split_harmony=False):
    """Create replacement stems while retaining the previous project revision."""
    runner = runner or Runner()
    if mode not in ("all", "male", "female", "harmony") or quality not in ("standard", "quality"):
        raise ValueError("未知分离模式或质量设置")
    folder = Path(folder).resolve()
    paths = stem_paths(project, folder)
    if "source" not in paths:
        raise ValueError("当前工程缺少完整原声音轨，请重新导入媒体以生成可复用音轨")
    result = copy.deepcopy(project)
    with tempfile.TemporaryDirectory(prefix=".separation-", dir=folder) as temporary:
        work = Path(temporary)
        progress("正在从保留的原声生成伴奏与人声音轨…")
        if split_harmony:
            command = separator_command(paths["source"], work, mode, quality, model_id, split_harmony=True)
        elif model_id:
            command = separator_command(paths["source"], work, mode, quality, model_id)
        else:
            command = separator_command(paths["source"], work, mode, quality)
        runner.run(command, env=media_environment())
        runner.check()
        destination = folder / ("stems-" + uuid.uuid4().hex[:12])
        destination.mkdir()
        try:
            stems = {name: path.relative_to(folder).as_posix() for name, path in paths.items() if name != "processed"}
            for name in ("instrumental", "vocals", "male", "female", "harmony"):
                source = work / (name + ".wav")
                if source.is_file():
                    shutil.copy2(source, destination / source.name)
                    stems[name] = (destination.relative_to(folder) / source.name).as_posix()
                    if name in ("male", "female") and isinstance(result.get("singer_analysis"), dict):
                        result["singer_analysis"].pop("stem_by_singer", None)
            shutil.copy2(work / "processed.wav", destination / "processed.wav")
            shutil.copy2(work / "inference.json", destination / "inference.json")
            runner.check()
            result.update(stems=stems, audio=(destination.relative_to(folder) / "processed.wav").as_posix(),
                          separation_mode=mode, separation_quality=quality,
                          inference=json.loads((destination / "inference.json").read_text(encoding="utf-8")))
            return result
        except BaseException:
            shutil.rmtree(destination)
            raise
