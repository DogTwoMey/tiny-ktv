"""Bounded local chord estimation from spectral peaks and pitch-class templates."""
import importlib.util
import math
import tempfile
from pathlib import Path
from typing import Literal

import numpy as np
import soundfile as sf
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .runtime import Runner

SAMPLE_RATE, FRAME_SIZE = 22050, 8192
MAX_DURATION, MAX_SEGMENTS, MAX_CHROMA = 7200, 10000, 10000
MAX_PITCH_FRAMES = 5000
QUALITY_INTERVALS = {"maj": (0, 4, 7), "min": (0, 3, 7), "7": (0, 4, 7, 10),
                     "maj7": (0, 4, 7, 11), "min7": (0, 3, 7, 10),
                     "dim": (0, 3, 6), "sus2": (0, 2, 7), "sus4": (0, 5, 7)}
ChordQuality = Literal["maj", "min", "7", "maj7", "min7", "dim", "sus2", "sus4", "other", "N"]

# region Analysis schema
class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class ChordCandidate(_StrictModel):
    root: int | None = Field(ge=0, le=11)
    quality: ChordQuality
    confidence: float = Field(ge=0, le=1)
    symbol: str | None = Field(default=None, max_length=80)
    pitches: list[int] = Field(default_factory=list, max_length=12)
    bass: int | None = Field(default=None, ge=0, le=11)

    @model_validator(mode="after")
    def root_matches_quality(self):
        """Keep unknown chords distinct from a named pitch-class root."""
        if (self.root is None) != (self.quality == "N"):
            raise ValueError("未知和弦需要 root=null、quality=N")
        if self.quality == "other" and not self.symbol:
            raise ValueError("扩展和弦需要原始标记")
        if any(not 0 <= pitch <= 11 for pitch in self.pitches):
            raise ValueError("和弦音级无效")
        if self.symbol and any(ord(char) < 32 for char in self.symbol):
            raise ValueError("和弦标记无效")
        return self


class ChordSegment(ChordCandidate):
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    alternatives: list[ChordCandidate] = Field(default_factory=list, max_length=5)
    reviewed: bool = False


class TonalKey(_StrictModel):
    root: int = Field(ge=0, le=11)
    mode: Literal["major", "minor"]
    confidence: float = Field(ge=0, le=1)
    reviewed: bool = False


class ChromaFrame(_StrictModel):
    time: float = Field(ge=0, le=MAX_DURATION)
    values: list[float] = Field(min_length=12, max_length=12)

    @model_validator(mode="after")
    def bounded_values(self):
        """Constrain normalized display bins to finite unit intensities."""
        if any(not 0 <= value <= 1 for value in self.values):
            raise ValueError("音级能量需要在 0–1 之间")
        return self


class MetricBar(_StrictModel):
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    beats: int = Field(ge=1, le=MAX_SEGMENTS)
    bpm: float = Field(gt=0, le=1500)
    complete: bool
    quarter_beats_per_bar: int | None = Field(default=None, ge=2, le=12)
    key: TonalKey | None
    pattern: list[float] = Field(max_length=MAX_SEGMENTS * 2)


class MeterSection(_StrictModel):
    start: float = Field(ge=0, le=MAX_DURATION)
    numerator: int = Field(ge=2, le=12)
    denominator: Literal[4] = 4


def validate_meter_sections(value, duration=MAX_DURATION):
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError('分段拍号最多支持 64 段')
    sections = [MeterSection.model_validate(section).model_dump() for section in value]
    if (any(section['start'] >= duration for section in sections)
            or any(a['start'] >= b['start'] for a, b in zip(sections, sections[1:]))):
        raise ValueError('拍号变化点须按时间递增且位于歌曲内')
    return sections


class PitchFrame(_StrictModel):
    time: float = Field(ge=0, le=MAX_DURATION)
    hz: float | None = Field(default=None, gt=0, le=20000)
    periodicity: float = Field(ge=0, le=1)
    reliable: bool

    @model_validator(mode="after")
    def reliable_pitch_exists(self):
        if self.reliable and (self.hz is None or self.periodicity < .35):
            raise ValueError('可靠音高须有有效频率和周期性支持')
        return self


class WeightEvidence(_StrictModel):
    name: str = Field(min_length=1, max_length=160, pattern=r'^[^/\\\x00-\x1f]+$')
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class ModelEvidence(_StrictModel):
    name: str = Field(min_length=1, max_length=80)
    version: str | None = Field(default=None, max_length=80)
    device: Literal['cuda', 'cpu']
    method: str = Field(min_length=1, max_length=200)
    weights: list[WeightEvidence] = Field(default_factory=list, max_length=8)


class ScoreEvidence(_StrictModel):
    target: Literal['raw_chords', 'decoded_chords', 'local_keys', 'pitch_trace', 'bar_patterns']
    score_type: str = Field(min_length=1, max_length=100)
    direction: Literal['higher_is_stronger'] = 'higher_is_stronger'
    calibrated: Literal[False] = False
    is_probability: Literal[False] = False


class StructureEvidence(_StrictModel):
    device: Literal['cuda', 'cpu']
    models: list[ModelEvidence] = Field(min_length=2, max_length=8)
    scores: list[ScoreEvidence] = Field(min_length=1, max_length=8)
    raw_chord_hop_seconds: float = Field(gt=0, le=60)
    raw_chord_sample_stride: int = Field(ge=1, le=1000000)
    pitch_hop_seconds: float = Field(gt=0, le=60)
    pitch_sample_stride: int = Field(ge=1, le=1000000)


class HarmonicStructure(_StrictModel):
    version: Literal[1]
    beats: list[float] = Field(min_length=2, max_length=MAX_SEGMENTS + 1)
    raw_beats: list[float] = Field(default_factory=list, max_length=MAX_SEGMENTS)
    bars: list[MetricBar] = Field(min_length=1, max_length=MAX_SEGMENTS)
    melody_source: Literal['vocals', 'unavailable']
    melody_coverage: float = Field(ge=0, le=1)
    method: str = Field(min_length=1, max_length=200)
    meter_sections: list[MeterSection] = Field(default_factory=list, max_length=64)
    raw_chords: list[ChordSegment] = Field(default_factory=list, max_length=MAX_SEGMENTS)
    decoded_chords: list[ChordSegment] = Field(default_factory=list, max_length=MAX_SEGMENTS)
    pitch_trace: list[PitchFrame] = Field(default_factory=list, max_length=MAX_PITCH_FRAMES)
    evidence: StructureEvidence | None = None


class LocalKeyCorrection(_StrictModel):
    start: float = Field(ge=0, le=MAX_DURATION)
    end: float = Field(gt=0, le=MAX_DURATION)
    key: TonalKey


class StructureCorrection(_StrictModel):
    version: Literal[1] = 1
    revision: int = Field(default=1, ge=1)
    beats: list[float] = Field(min_length=2, max_length=MAX_SEGMENTS + 1)
    meter_sections: list[MeterSection] = Field(default_factory=list, max_length=64)
    local_keys: list[LocalKeyCorrection] = Field(default_factory=list, max_length=1000)
    confirmed: bool = False
    bars: list[MetricBar] = Field(default_factory=list, max_length=MAX_SEGMENTS)


class HarmonyAnalysis(_StrictModel):
    version: int = Field(ge=1, le=1)
    duration: float = Field(gt=0, le=MAX_DURATION)
    hop_seconds: float = Field(ge=.05, le=60)
    key: TonalKey | None
    segments: list[ChordSegment] = Field(min_length=1, max_length=MAX_SEGMENTS)
    chroma: list[ChromaFrame] = Field(max_length=MAX_CHROMA)
    method: str = Field(min_length=1, max_length=200)
    warnings: list[str] = Field(max_length=20)
    backend: str | None = Field(default=None, max_length=80)
    structure: HarmonicStructure | None = None
    structure_correction: StructureCorrection | None = None

    @model_validator(mode="after")
    def ordered_timeline(self):
        """Reject overlapping, reversed or out-of-media analysis timestamps."""
        previous = 0
        for segment in self.segments:
            if not previous <= segment.start < segment.end <= self.duration + 1e-6:
                raise ValueError("和弦片段须有序、无重叠且位于媒体时长内")
            previous = segment.end
        previous = -1
        for frame in self.chroma:
            if not previous < frame.time <= self.duration:
                raise ValueError("音级时间须递增且位于媒体时长内")
            previous = frame.time
        if self.structure:
            for timeline in (self.structure.raw_chords, self.structure.decoded_chords):
                previous = 0.
                for segment in timeline:
                    if not previous <= segment.start < segment.end <= self.duration + 1e-6 or segment.reviewed:
                        raise ValueError('模型和弦证据须有序、无重叠且未经人工修改')
                    previous = segment.end
            previous = -1.
            for frame in self.structure.pitch_trace:
                if not previous < frame.time < self.duration:
                    raise ValueError('音高时间须递增且位于媒体时长内')
                previous = frame.time
            if self.structure.melody_source == 'unavailable' and self.structure.pitch_trace:
                raise ValueError('没有独立人声音轨时不能提供音高证据')
            validate_meter_sections([s.model_dump() for s in self.structure.meter_sections], self.duration)
            raw = self.structure.raw_beats
            if (any(not 0 <= beat <= self.duration for beat in raw)
                    or any(a >= b for a, b in zip(raw, raw[1:]))):
                raise ValueError('原始拍点须递增且位于媒体时长内')
            edges = self.structure.beats
            if (abs(edges[0]) > 1e-6 or abs(edges[-1] - self.duration) > .001
                    or any(not 0 <= a < b <= self.duration + .001 for a, b in zip(edges, edges[1:]))):
                raise ValueError('歌曲拍点须递增且覆盖音频时长')
            edge_set = {round(value, 5) for value in edges}
            bar_starts = {round(bar.start, 5) for bar in self.structure.bars}
            if any(round(s.start, 5) not in edge_set or round(s.start, 5) not in bar_starts
                   for s in self.structure.meter_sections):
                raise ValueError('拍号变化点须位于小节首拍')
            previous = 0.
            for bar in self.structure.bars:
                if (abs(bar.start - previous) > .001 or not bar.start < bar.end <= self.duration + .001
                        or round(bar.start, 5) not in edge_set or round(bar.end, 5) not in edge_set
                        or len(bar.pattern) != bar.beats * 2 or any(not 0 <= value <= 1 for value in bar.pattern)):
                    raise ValueError('歌曲小节边界或节奏型无效')
                count = sum(bar.start - 1e-6 <= edge < bar.end - 1e-6 for edge in edges)
                if count != bar.beats:
                    raise ValueError('小节拍数与拍点不一致')
                section = next((s for s in reversed(self.structure.meter_sections) if s.start <= bar.start + 1e-6), None)
                if section and (bar.quarter_beats_per_bar != section.numerator or bar.beats > section.numerator
                                or bar.complete != (bar.beats == section.numerator)):
                    raise ValueError('小节与分段拍号不一致')
                previous = bar.end
            if abs(previous - self.duration) > .001:
                raise ValueError('小节须覆盖音频时长')
            if any(round(s.start, 5) not in edge_set or round(s.end, 5) not in edge_set for s in self.segments if not s.reviewed):
                raise ValueError('结构化和弦边界须位于拍点')
            if any(round(s.start, 5) not in edge_set or round(s.end, 5) not in edge_set for s in self.structure.decoded_chords):
                raise ValueError('解码和弦证据边界须位于拍点')
        if any(len(message) > 400 or any(ord(char) < 32 for char in message) for message in self.warnings):
            raise ValueError("分析提示格式无效")
        return self


def validate_analysis(value, duration=None):
    """Return a validated copy for stored analyses and explicit user corrections."""
    result = HarmonyAnalysis.model_validate(value).model_dump()
    if result['structure_correction']:
        from .harmony_corrections import derive_correction
        result['structure_correction'] = StructureCorrection.model_validate(derive_correction(result, result['structure_correction'])).model_dump()
    if duration is not None:
        if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("媒体时长无效")
        if abs(result["duration"] - duration) > .1:
            raise ValueError("和声分析时长与当前媒体不一致")
    return result
# endregion


# region Spectral features
def _fft_backend():
    """Use installed CUDA for FFTs, with NumPy available to core-only installs."""
    if importlib.util.find_spec("torch") is not None:
        import torch
        if torch.cuda.is_available():
            def transform(frames):
                with torch.no_grad():
                    return torch.fft.rfft(torch.from_numpy(frames).to("cuda"), dim=-1).abs().cpu().numpy()
            return transform, "torch-cuda"
    return lambda frames: np.abs(np.fft.rfft(frames, axis=-1)), "numpy-cpu"


def _pitch_classes(spectrum):
    """Reduce interpolated spectral peaks after suppressing explained harmonics."""
    bins = np.flatnonzero((spectrum[1:-1] > spectrum[:-2]) & (spectrum[1:-1] >= spectrum[2:])) + 1
    bins = bins[(bins * SAMPLE_RATE / FRAME_SIZE >= 55) & (bins * SAMPLE_RATE / FRAME_SIZE <= 4000)]
    if not len(bins):
        return np.zeros(12), 0., -1
    bins = bins[spectrum[bins] >= spectrum[bins].max() * .018]
    if len(bins) > 90:
        bins = np.sort(bins[np.argsort(spectrum[bins])[-90:]])
    logs = np.log(np.maximum(spectrum, 1e-12))
    denominator = logs[bins - 1] - 2 * logs[bins] + logs[bins + 1]
    delta = .5 * (logs[bins - 1] - logs[bins + 1]) / np.minimum(denominator, -1e-12)
    frequencies = (bins + np.clip(delta, -.5, .5)) * SAMPLE_RATE / FRAME_SIZE
    magnitudes = spectrum[bins].astype(float)
    total = magnitudes.sum()
    monophony = 0.
    for index in np.flatnonzero((frequencies < 1100) & (magnitudes > magnitudes.max() * .15))[:24]:
        ratios = frequencies / frequencies[index]
        harmonic = np.rint(ratios)
        compatible = (harmonic >= 1) & (harmonic <= 12)
        cents = 1200 * np.abs(np.log2(np.maximum(ratios, 1e-9) / np.maximum(harmonic, 1)))
        monophony = max(monophony, float(magnitudes[compatible & (cents < 35)].sum() / total))
    residual = magnitudes.copy()
    for index, frequency in enumerate(frequencies):
        if residual[index] < magnitudes.max() * .035:
            continue
        ratios = frequencies / frequency
        harmonic = np.rint(ratios)
        compatible = (harmonic >= 2) & (harmonic <= 10)
        cents = 1200 * np.abs(np.log2(np.maximum(ratios, 1e-9) / np.maximum(harmonic, 1)))
        targets = compatible & (cents < 35)
        residual[targets] = np.maximum(magnitudes[targets] * .025,
                                      residual[targets] - residual[index] / harmonic[targets] ** .8)
    midi = 69 + 12 * np.log2(frequencies / 440)
    nearest = np.rint(midi).astype(int)
    tuning = midi - nearest
    weight = np.maximum(residual, 0) ** .8 * np.cos(np.pi * tuning) ** 2
    chroma = np.bincount(nearest % 12, weights=weight, minlength=12)
    strong = np.flatnonzero(residual >= residual.max() * .2)
    bass = int(nearest[strong[0]] % 12) if len(strong) else -1
    return chroma / max(chroma.sum(), 1e-12), monophony, bass


def _features(source, runner, progress):
    """Read bounded audio blocks and retain only a compact pitch-class timeline."""
    transform, backend = _fft_backend()
    with sf.SoundFile(source) as audio:
        duration = len(audio) / SAMPLE_RATE
        hop = max(.2, math.ceil(duration / (MAX_SEGMENTS - 1) / .05) * .05)
        count = math.ceil(duration / hop)
        features, energy, monophony, bass = np.zeros((count, 12)), np.zeros(count), np.zeros(count), np.zeros(count, dtype=int)
        window = np.hanning(FRAME_SIZE).astype("float32")
        for first in range(0, count, 64):
            runner.check()
            last = min(first + 64, count)
            centers = np.minimum((np.arange(first, last) + .5) * hop, duration) * SAMPLE_RATE
            starts = np.rint(centers).astype(int) - FRAME_SIZE // 2
            read_start, read_end = max(0, starts[0]), min(len(audio), starts[-1] + FRAME_SIZE)
            audio.seek(read_start)
            samples = audio.read(read_end - read_start, dtype="float32")
            frames = np.zeros((last - first, FRAME_SIZE), dtype="float32")
            for index, start in enumerate(starts):
                a, b = max(0, start), min(len(audio), start + FRAME_SIZE)
                frames[index, a-start:b-start] = samples[a-read_start:b-read_start]
            energy[first:last] = np.sqrt(np.mean(frames ** 2, axis=1))
            spectra = transform(frames * window)
            runner.check()
            for index, spectrum in enumerate(spectra):
                features[first+index], monophony[first+index], bass[first+index] = _pitch_classes(spectrum)
            progress(f"分析歌曲和声 · {min(last * hop, duration):.1f} / {duration:.1f} 秒 · {backend}")
    return duration, hop, features, energy, monophony, bass, backend
# endregion


# region Chord timeline
def _templates():
    """Create pitch-class templates whose roots remain independent of voicing."""
    names, profiles = [], []
    for root in range(12):
        for quality, intervals in QUALITY_INTERVALS.items():
            profile = np.zeros(12)
            profile[(root + np.asarray(intervals)) % 12] = 1
            names.append((root, quality))
            profiles.append(profile)
    return names, np.asarray(profiles)


def _chords(features, energy, monophony, bass, runner):
    """Match local templates while leaving unpitched or ambiguous frames unknown."""
    names, profiles = _templates()
    norms = np.sqrt(profiles.sum(axis=1))
    smoothed = features.copy()
    if len(features) > 2:
        smoothed[1:-1] = np.median(np.stack((features[:-2], features[1:-1], features[2:])), axis=0)
    smoothed /= np.maximum(smoothed.sum(axis=1, keepdims=True), 1e-12)
    scores = .65 * (smoothed @ profiles.T) / np.maximum(np.linalg.norm(smoothed, axis=1, keepdims=True) * norms, 1e-12)
    scores += .35 * (smoothed @ profiles.T)
    silence = max(.001, float(np.quantile(energy, .9)) * .025)
    choices, strengths, alternatives = [], [], []
    for index, row in enumerate(scores):
        if index % 128 == 0:
            runner.check()
        if energy[index] < silence or monophony[index] >= .9:
            choices.append(-1); strengths.append(0.); alternatives.append([])
            continue
        ranked = row + np.asarray([.025 if root == bass[index] else 0 for root, _ in names])
        order = np.argsort(-ranked, kind="stable")
        best = int(order[0])
        members = smoothed[index][profiles[best] > 0]
        supported = np.count_nonzero(members > max(.055, smoothed[index].max() * .12))
        valid = row[best] >= .77 and supported == len(members) and ranked[best] - ranked[order[1]] >= .02
        choices.append(best if valid else -1)
        strengths.append(float(np.clip(row[best], 0, 1)) if valid else 0.)
        alternatives.append([{"root": names[int(item)][0], "quality": names[int(item)][1],
                              "confidence": round(float(np.clip(row[item], 0, 1)), 4)}
                             for item in order[:3] if row[item] >= .55 and (not valid or item != best)])
    return names, np.asarray(choices), np.asarray(strengths), alternatives, smoothed


def _segments(names, choices, strengths, alternatives, duration, hop):
    """Merge equal adjacent decisions without extending them beyond the source."""
    segments, first = [], 0
    for end in range(1, len(choices) + 1):
        if end < len(choices) and choices[end] == choices[first]:
            continue
        chosen = int(choices[first])
        root, quality = names[chosen] if chosen >= 0 else (None, "N")
        center = first + int(np.argmax(strengths[first:end])) if chosen >= 0 else (first + end - 1) // 2
        segments.append({"start": round(first * hop, 6), "end": round(min(end * hop, duration), 6),
                         "root": root, "quality": quality,
                         "confidence": round(float(np.mean(strengths[first:end])), 4),
                         "alternatives": alternatives[center], "reviewed": False})
        first = end
    return segments


def _key(features, choices, names):
    """Offer a global tonal center only when several chords support a clear lead."""
    valid = choices >= 0
    if np.count_nonzero(valid) < 15 or len({names[int(choice)][0] for choice in choices[valid]}) < 3:
        return None
    profile = features[valid].mean(axis=0)
    # Krumhansl pitch-class profiles describe relative tonal salience, not probability.
    templates = {"major": [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
                 "minor": [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]}
    matches = []
    for root in range(12):
        for mode, weights in templates.items():
            correlation = float(np.corrcoef(profile, np.roll(weights, root))[0, 1])
            matches.append((correlation, root, mode))
    matches.sort(reverse=True)
    best, second = matches[:2]
    if not math.isfinite(best[0]) or best[0] < .7 or best[0] - second[0] < .08:
        return None
    return {"root": best[1], "mode": best[2], "confidence": round(best[0], 4), "reviewed": False}


def analyze_harmony(audio_path, runner=None, progress=lambda text: None, model="spectral", rhythm_path=None, melody_path=None, meter_sections=None):
    """Analyze local audio or video into reviewable chords on its original timeline."""
    runner = runner or Runner()
    runner.check()
    structure = None
    path = Path(audio_path)
    if not path.is_file():
        raise ValueError("找不到可分析的歌曲音频")
    with tempfile.TemporaryDirectory(prefix="biliktv-harmony-") as temporary:
        source = Path(temporary) / "analysis.wav"
        progress("准备歌曲和声分析音频…")
        runner.ffmpeg("-i", path, "-map", "0:a:0", "-vn", "-t", str(MAX_DURATION + 1), "-ac", "1", "-ar", str(SAMPLE_RATE),
                      "-c:a", "pcm_s16le", source)
        info = sf.info(source)
        if not 0 < info.duration <= MAX_DURATION:
            raise ValueError("和声分析支持最长两小时的非空音频")
        duration, hop, features, energy, monophony, bass, backend = _features(source, runner, progress)
        if model == "spectral":
            names, choices, strengths, alternatives, smoothed = _chords(features, energy, monophony, bass, runner)
            segments = _segments(names, choices, strengths, alternatives, duration, hop)
            key = _key(smoothed, choices, names)
            method = "spectral-peaks-harmonic-suppression-chroma-template-v1"
        elif model == 'structured':
            from .harmony_models import recognize_structure
            progress('分析旋律、节拍、局部调性与和声进行…')
            prepared = []
            for name, original in (('rhythm', rhythm_path or audio_path), ('melody', melody_path)):
                target = Path(temporary) / (name + '.wav')
                if original is not None:
                    runner.ffmpeg('-i', original, '-map', '0:a:0', '-vn', '-t', str(MAX_DURATION + 1),
                                  '-ac', '1', '-ar', str(SAMPLE_RATE), '-c:a', 'pcm_s16le', target)
                prepared.append(target if original is not None else None)
            sections = validate_meter_sections(meter_sections or [], duration)
            decoded = recognize_structure(source, *prepared, runner, sections)
            segments, structure = decoded['segments'], decoded['structure']
            key = None
            backend = method = model
        else:
            from .harmony_models import recognize
            segments = recognize(source, duration, model, runner, progress)
            key = None
            backend = model
            method = model
    chroma = []
    for group in np.array_split(np.arange(len(features)), min(MAX_CHROMA, len(features))):
        runner.check()
        values = features[group].mean(axis=0)
        chroma.append({"time": round(min((float(group.mean()) + .5) * hop, duration), 6),
                       "values": [round(float(value), 6) for value in values]})
    warnings = ["模型未提供经过校准的逐段正确率；请结合原曲试听确认。" if model != "spectral" else
                "匹配度表示音级模板符合程度，不是识别正确的概率；请结合原曲试听确认。",
                "转位、密集编配、旋律、打击乐与泛音可能影响和弦；未知片段 N 保留供人工判断。",
                "模型和弦标记按十二音级转换；拼写和转位仍需结合原曲确认。" if model != "spectral" else
                "使用 A4=440 Hz 十二平均律与有限和弦类型；挂留和弦等相同音级集合可能存在多种解释。",
                "分析时间以原始音频为准；分段不代表节拍，整体调性不能表示歌曲中的所有转调。"]
    if structure:
        warnings = ['结构化和声按拍点解码；小节、局部调性与功能倾向均为估计，请试听核对。',
                    '旋律基于独立人声的单音音高；合唱、器乐主旋律及短暂离调可能仍有歧义。',
                    '小节内允许换和弦；调外和弦不会因调性约束被禁止。',
                    '片段与调性的匹配值未校准为正确率；重拍误检会影响小节划分。']
        if structure['melody_source'] == 'unavailable':
            warnings.append('没有独立人声音轨，局部调性仅参考伴奏；分离人声后可重新分析。')
        elif structure['melody_coverage'] < .05:
            warnings.append('可靠人声音高覆盖较少，局部调性主要参考伴奏。')
    if all(segment["quality"] == "N" for segment in segments):
        warnings.append("未找到足够明确的多音和弦，可能是静音、弱音、单音或复杂音色。")
    runner.check()
    return validate_analysis({"version": 1, "duration": round(duration, 6), "hop_seconds": round(hop, 6),
                              "key": key, "segments": segments, "chroma": chroma,
                              "method": method,
                              "warnings": warnings, "backend": backend, "structure": structure})
# endregion
