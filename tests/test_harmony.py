"""Exercise actual local chord features, conservative unknowns and saved boundaries."""
import copy
import importlib.util
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from biliktv.harmony import analyzer as harmony
from biliktv.harmony.analyzer import analyze_harmony, validate_analysis
from biliktv.core.config import Cancelled, Runner


def chord_audio(notes, seconds=2, amplitude=.055, harmonics=True, rate=22050):
    """Synthesize voiced chords with independent harmonics and short attack/release."""
    time = np.arange(round(seconds * rate)) / rate
    samples = np.zeros(len(time))
    for note in notes:
        frequency = 440 * 2 ** ((note - 69) / 12)
        for partial, gain in enumerate([1, .45, .25, .14, .10, .06] if harmonics else [1], 1):
            samples += amplitude * gain * np.sin(2 * np.pi * frequency * partial * time)
    edge = np.minimum(np.arange(len(time)) / 220, np.arange(len(time))[::-1] / 220).clip(0, 1)
    return samples * edge


@pytest.fixture
def numpy_backend(monkeypatch):
    monkeypatch.setattr(harmony, "_fft_backend", lambda: (lambda frames: np.abs(np.fft.rfft(frames, axis=-1)), "numpy-cpu"))


def at(analysis, seconds):
    return next(segment for segment in analysis["segments"] if segment["start"] <= seconds < segment["end"])


def test_real_chords_with_harmonics_inversion_and_unknowns(tmp_path, numpy_backend):
    truth = [(0, "maj", [64, 67, 72]), (9, "min", [57, 60, 64]),
             (5, "maj", [53, 57, 60]), (7, "7", [55, 59, 62, 65]),
             (0, "maj7", [60, 64, 67, 71]), (2, "min7", [50, 53, 57, 60]),
             (11, "dim", [59, 62, 65]), (0, "sus2", [60, 62, 67]),
             (5, "sus4", [53, 58, 60]), (None, "N", [57]), (None, "N", [])]
    path = tmp_path / "chord-song.wav"
    sf.write(path, np.concatenate([chord_audio(notes) for _, _, notes in truth]), 22050, subtype="FLOAT")
    result = analyze_harmony(path)
    assert result["backend"] == "numpy-cpu"
    assert result["duration"] == 22 and result["hop_seconds"] == .2
    for index, (root, quality, _) in enumerate(truth):
        for offset in (.5, 1, 1.5):
            segment = at(result, index * 2 + offset)
            assert (segment["root"], segment["quality"]) == (root, quality), (index, segment)
            assert segment["reviewed"] is False
    for index in range(1, 10):
        assert any(abs(segment["start"] - index * 2) <= result["hop_seconds"] for segment in result["segments"])
    assert result["segments"][0]["start"] == 0
    assert result["segments"][-1]["end"] == result["duration"]
    assert all(a["end"] == b["start"] for a, b in zip(result["segments"], result["segments"][1:]))
    assert result["key"]["root"] == 0 and result["key"]["mode"] == "major"
    assert len(result["chroma"]) == 110 and all(len(row["values"]) == 12 for row in result["chroma"])
    assert result["segments"][7]["alternatives"][0]["quality"] == "sus4"


@pytest.mark.parametrize("notes,harmonics,amplitude", [([], False, .1), ([45], False, .1),
                                                       ([57], True, .1), ([81], True, .1),
                                                       ([60, 64, 67], True, .00001)])
def test_silence_monophonic_harmonics_and_weak_audio_remain_unknown(tmp_path, numpy_backend, notes, harmonics, amplitude):
    path = tmp_path / "no-chord.wav"
    sf.write(path, chord_audio(notes, amplitude=amplitude, harmonics=harmonics), 22050, subtype="FLOAT")
    result = analyze_harmony(path)
    assert result["key"] is None
    assert all(segment["quality"] == "N" and segment["root"] is None for segment in result["segments"])


def test_broadband_noise_is_not_a_chord(tmp_path, numpy_backend):
    path = tmp_path / "noise.wav"
    sf.write(path, np.random.default_rng(73).normal(0, .08, 44100), 22050, subtype="FLOAT")
    result = analyze_harmony(path)
    assert result["key"] is None
    assert all(segment["quality"] == "N" for segment in result["segments"])


def test_all_roots_with_inversions_unequal_notes_and_detuning(tmp_path, numpy_backend):
    rate, seconds = 22050, 1.3
    random = np.random.default_rng(541)
    parts, truth = [], []
    for root in range(12):
        for quality in ("maj", "min", "7", "maj7", "min7", "dim"):
            time = np.arange(round(rate * seconds)) / rate
            samples = np.zeros(len(time))
            for index, step in enumerate(harmony.QUALITY_INTERVALS[quality]):
                note = 48 + root + step + (12 if index == 0 else 0)
                frequency = 440 * 2 ** ((note - 69 + .18) / 12)
                gain = random.uniform(.035, .065)
                for partial in range(1, 7):
                    samples += gain / partial * np.sin(2 * np.pi * frequency * partial * time + random.uniform(-.2, .2))
            parts.append(samples + random.normal(0, .001, len(time)))
            truth.append((root, quality))
    path = tmp_path / "voicings.wav"
    sf.write(path, np.concatenate(parts), rate, subtype="FLOAT")
    result = analyze_harmony(path)
    for index, expected in enumerate(truth):
        segment = at(result, (index + .5) * seconds)
        assert (segment["root"], segment["quality"]) == expected, (index, segment)


def test_short_audio_and_compact_chroma_respect_duration(tmp_path, numpy_backend, monkeypatch):
    path = tmp_path / "short.wav"
    sf.write(path, chord_audio([60, 64, 67], seconds=.037), 22050, subtype="FLOAT")
    result = analyze_harmony(path)
    assert result["segments"][-1]["end"] == result["duration"]
    assert all(0 <= frame["time"] <= result["duration"] for frame in result["chroma"])
    monkeypatch.setattr(harmony, "MAX_CHROMA", 8)
    sf.write(path, chord_audio([60, 64, 67], seconds=4), 22050, subtype="FLOAT")
    result = analyze_harmony(path)
    assert len(result["chroma"]) == 8
    assert result["key"] is None


def test_analysis_preserves_long_chroma_timeline(tmp_path, monkeypatch):
    from biliktv.harmony import external as harmony_models

    path = tmp_path / "source.wav"
    sf.write(path, np.zeros(22050), 22050)
    count, duration = 2501, 500.2
    features = np.zeros((count, 12))
    features[:, 0] = 1
    monkeypatch.setattr(harmony, "_features", lambda source, runner, progress:
                        (duration, .2, features, np.zeros(count), np.zeros(count), np.zeros(count, dtype=int), "test"))
    monkeypatch.setattr(harmony_models, "recognize", lambda source, length, model, runner, progress:
                        [{"start": 0., "end": length, "root": None, "quality": "N", "confidence": 0.}])

    result = analyze_harmony(path, model="chordformer")
    assert len(result["chroma"]) == count
    assert result["chroma"][-1]["time"] == pytest.approx(500.1)


def test_actual_video_audio_is_accepted(tmp_path, numpy_backend):
    audio = tmp_path / "audio.wav"
    video = tmp_path / "video.mp4"
    sf.write(audio, chord_audio([60, 64, 67]), 22050, subtype="FLOAT")
    runner = Runner()
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=160x90:r=10:d=2", "-i", audio,
                  "-c:v", "libx264", "-c:a", "aac", "-shortest", video)
    result = analyze_harmony(video, runner)
    assert (at(result, 1)["root"], at(result, 1)["quality"]) == (0, "maj")


def test_multitrack_video_analyzes_first_audio_track(tmp_path, numpy_backend):
    first, second, video = (tmp_path / name for name in ("first.wav", "second.wav", "multitrack.mp4"))
    sf.write(first, chord_audio([60, 64, 67]), 22050, subtype="FLOAT")
    signal = chord_audio([62, 66, 69])
    sf.write(second, np.column_stack((signal, signal)), 22050, subtype="FLOAT")
    runner = Runner()
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=160x90:r=10:d=2", "-i", first, "-i", second,
                  "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0", "-c:v", "libx264", "-c:a", "aac", video)
    result = analyze_harmony(video, runner)
    assert (at(result, 1)["root"], at(result, 1)["quality"]) == (0, "maj")


def analysis_fixture():
    return {"version": 1, "duration": 2., "hop_seconds": .2, "key": None,
            "segments": [{"start": 0., "end": 2., "root": 0, "quality": "maj", "confidence": .9,
                          "alternatives": [], "reviewed": False}],
            "chroma": [{"time": .1, "values": [0.] * 12}], "method": "test", "warnings": []}


def test_validation_copies_and_preserves_explicit_human_corrections():
    value = analysis_fixture()
    value["key"] = {"root": 2, "mode": "minor", "confidence": 1., "reviewed": True}
    value["segments"][0].update(root=2, quality="min7", reviewed=True)
    result = validate_analysis(value, duration=2)
    result["segments"][0]["root"] = 5
    assert value["segments"][0]["root"] == 2
    assert result["key"]["reviewed"] is True


@pytest.mark.parametrize("mutate", [
    lambda value: value.update(version=True),
    lambda value: value.update(duration=float("nan")),
    lambda value: value.update(duration=7201),
    lambda value: value.update(private_path="C:/private.wav"),
    lambda value: value["segments"][0].update(root=True),
    lambda value: value["segments"][0].update(root=None),
    lambda value: value["segments"][0].update(quality="N"),
    lambda value: value["segments"][0].update(confidence=float("inf")),
    lambda value: value["segments"][0].update(end=3),
    lambda value: value["segments"][0].update(start=2),
    lambda value: value["segments"][0].update(reviewed="yes"),
    lambda value: value["segments"].append(copy.deepcopy(value["segments"][0])),
    lambda value: value["chroma"][0].update(time=3),
    lambda value: value["chroma"][0]["values"].append(0.),
    lambda value: value["chroma"][0]["values"].__setitem__(0, float("nan")),
    lambda value: value["chroma"][0]["values"].__setitem__(0, 1.5),
    lambda value: value["chroma"].append(copy.deepcopy(value["chroma"][0])),
    lambda value: value.update(chroma=[value["chroma"][0]] * 2401),
    lambda value: value.update(segments=[value["segments"][0]] * 10001),
])
def test_validation_rejects_malformed_or_unbounded_analysis(mutate):
    value = analysis_fixture()
    mutate(value)
    with pytest.raises(ValueError):
        validate_analysis(value)


def test_validation_rejects_different_media_duration():
    with pytest.raises(ValueError, match="时长与当前媒体"):
        validate_analysis(analysis_fixture(), duration=3)


def test_cancellation_before_and_during_analysis(tmp_path, numpy_backend):
    path = tmp_path / "song.wav"
    sf.write(path, chord_audio([60, 64, 67]), 22050)
    runner = Runner()
    runner.cancelled.set()
    with pytest.raises(Cancelled):
        analyze_harmony(path, runner)
    runner = Runner()
    def cancel_after_features(message):
        if message.startswith("分析歌曲和声"):
            runner.cancelled.set()
    with pytest.raises(Cancelled):
        analyze_harmony(path, runner, cancel_after_features)


def test_duration_limit_rejects_instead_of_silently_truncating(tmp_path, numpy_backend, monkeypatch):
    path = tmp_path / "long.wav"
    sf.write(path, chord_audio([60, 64, 67]), 22050)
    monkeypatch.setattr(harmony, "MAX_DURATION", 1)
    with pytest.raises(ValueError, match="最长两小时"):
        analyze_harmony(path)


def test_core_fft_needs_no_torch(monkeypatch):
    monkeypatch.setattr(importlib.util, "find_spec", lambda _: None)
    transform, backend = harmony._fft_backend()
    assert backend == "numpy-cpu"
    assert transform(np.ones((2, 16), dtype="float32")).shape == (2, 9)


def test_cuda_fft_error_does_not_retry_on_cpu(monkeypatch):
    def fail(*_, **__):
        raise RuntimeError("synthetic CUDA failure")
    torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True), no_grad=nullcontext,
                            from_numpy=lambda _: SimpleNamespace(to=lambda _: None), fft=SimpleNamespace(rfft=fail))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(importlib.util, "find_spec", lambda _: object())
    transform, backend = harmony._fft_backend()
    assert backend == "torch-cuda"
    with pytest.raises(RuntimeError, match="CUDA failure"):
        transform(np.ones((2, 16), dtype="float32"))
