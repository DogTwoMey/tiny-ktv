import copy
import hashlib
import json
import sys
from types import SimpleNamespace

import numpy as np

from biliktv.lyrics.alignment import (alignment_model_cached, apply_alignment,
                               refine_character_segments)
from biliktv.lyrics.subtitles import annotate


def reference_project(data, text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    duration = float(data["duration"])
    step = duration / max(1, len(lines))
    updated = copy.deepcopy(data)
    updated["cues"] = [
        {
            "start": round(index * step, 3),
            "end": round((index + 1) * step, 3) if index + 1 < len(lines) else duration,
            "tokens": annotate(line, data["language"]),
            "reviewed": False,
        }
        for index, line in enumerate(lines)
    ]
    return updated


def project():
    return {"version": 1, "title": "字界", "language": "zh", "duration": 4,
            "key": 0, "video": "video.mp4", "audio": "audio.wav", "reference": None,
            "cues": [{"start": 1, "end": 3, "tokens": [{"text": "春风", "ruby": ""}], "reviewed": False}]}


def test_short_chinese_phrase_gets_acoustic_character_intervals(monkeypatch):
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.zeros(64000)))
    segments = [{"text": "春风", "start": 1, "end": 3, "words": [
        {"word": "春风", "start": 1.2, "end": 2.1, "probability": .9}]}]

    def align(clip, text, **options):
        assert len(clip) == 32000 and text == "春\n风"
        assert options["original_split"] and options["token_step"] == 100
        return SimpleNamespace(to_dict=lambda: {"segments": [
            {"words": [{"word": "春", "start": .2, "end": .6, "probability": .9}]},
            {"words": [{"word": "风", "start": .7, "end": 1.1, "probability": .9}]}]})

    result, count = refine_character_segments(SimpleNamespace(align=align), "source.wav", copy.deepcopy(segments), "zh")
    cue = apply_alignment(project(), result)["cues"][0]
    assert count == 1
    assert cue["words"] == [{"text": "春", "start": 1.2, "end": 1.6},
                            {"text": "风", "start": 1.7, "end": 2.1}]
    assert "word_detail" not in cue["alignment"]
    assert segments[0]["words"][0]["word"] == "春风"


def test_unreliable_multi_character_span_is_not_mislabelled_as_character_timing():
    segments = [{"text": "春风", "start": 1, "end": 3, "words": [
        {"word": "春风", "start": 1.2, "end": 2.1, "probability": .9}]}]
    cue = apply_alignment(project(), segments)["cues"][0]
    assert "words" not in cue
    assert cue["alignment"]["word_detail"] == "unavailable"
    assert cue["start"] == 1 and cue["end"] == 3


def test_low_confidence_word_span_cannot_anchor_neighboring_lyrics():
    data = project()
    data["duration"] = 15
    data = reference_project(data, "晨光\n春风\n归来")
    segments = [{"text": "晨光", "start": 1, "end": 3, "words": []},
                {"text": "春风", "start": 6, "end": 6.18, "words": [
                    {"word": "春风", "start": 6, "end": 6.18, "probability": .05}]},
                {"text": "归来", "start": 11, "end": 13, "words": []}]
    result = apply_alignment(data, segments)
    middle = result["cues"][1]
    assert (middle["start"], middle["end"]) == (3, 11)
    assert middle["alignment"]["estimated"] is True
    assert middle["alignment"]["word_detail"] == "unavailable"


def test_empty_words_with_implausible_duration_do_not_anchor_neighbors():
    data = project()
    data["duration"] = 40
    data = reference_project(data, "晨光\n春风\n归来")
    segments = [{"text": "晨光", "start": 1, "end": 3, "words": []},
                {"text": "春风", "start": 5, "end": 30, "words": []},
                {"text": "归来", "start": 33, "end": 35, "words": []}]
    middle = apply_alignment(data, segments)["cues"][1]
    assert (middle["start"], middle["end"]) == (3, 33)
    assert middle["alignment"]["estimated"] is True


def test_failed_character_retry_keeps_line_timing_and_continues(monkeypatch):
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.zeros(96000)))
    segments = [{"text": "春风", "start": 1, "end": 2, "words": [
        {"word": "春风", "start": 1, "end": 2, "probability": .9}]},
        {"text": "归来", "start": 3, "end": 4, "words": [
            {"word": "归来", "start": 3, "end": 4, "probability": .9}]}]

    def align(_clip, text, **_options):
        if text == "春\n风":
            raise RuntimeError("single-line acoustic retry failed")
        return SimpleNamespace(to_dict=lambda: {"segments": [
            {"words": [{"word": "归", "start": .1, "end": .4, "probability": .9}]},
            {"words": [{"word": "来", "start": .5, "end": .9, "probability": .9}]}]})

    result, count = refine_character_segments(SimpleNamespace(align=align), "source.wav", segments, "zh")
    assert count == 1
    assert (result[0]["start"], result[0]["end"], result[0]["words"][0]["word"]) == (1, 2, "春风")
    assert [word["word"] for word in result[1]["words"]] == ["归", "来"]


def test_default_transcription_retries_chinese_characters(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment as transcribe

    segments = [{"text": "春风", "start": 1, "end": 3, "words": [
        {"word": "春风", "start": 1.2, "end": 2.1, "probability": .9}]}]
    model = SimpleNamespace(
        transcribe=lambda *_args, **_options: SimpleNamespace(to_dict=lambda: {
            "language": "zh", "segments": copy.deepcopy(segments)}),
        align=lambda *_args, **_options: SimpleNamespace(to_dict=lambda: {"segments": [
            {"words": [{"word": "春", "start": .2, "end": .6, "probability": .9}]},
            {"words": [{"word": "风", "start": .7, "end": 1.1, "probability": .9}]}]}))
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(__version__="test", load_audio=lambda _: np.zeros(64000)))
    monkeypatch.setitem(sys.modules, "stable_whisper", SimpleNamespace(__version__="test", load_model=lambda *_args, **_kwargs: model))
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(info=lambda _: SimpleNamespace(duration=4)))
    monkeypatch.setattr(transcribe, "prepare_model", lambda _name: (tmp_path / "model.pt", "digest"))
    monkeypatch.setattr("biliktv.media.separate.select_device", lambda: (SimpleNamespace(type="cpu"), "CUDA unavailable"))
    target = tmp_path / "transcribed.json"
    transcribe.transcribe("source.wav", target, language="zh")
    result = json.loads(target.read_text(encoding="utf-8"))
    assert result["cues"][0]["words"] == [{"text": "春", "start": 1.2, "end": 1.6},
                                          {"text": "风", "start": 1.7, "end": 2.1}]
    assert result["generator"]["character_refined"] == 1


def test_cached_alignment_model_requires_matching_hash(tmp_path, monkeypatch):
    from biliktv.core import models as model_catalog

    weight = tmp_path / "small.pt"
    weight.write_bytes(b"verified model")
    monkeypatch.setitem(model_catalog.CATALOG, "small", {"files": [
        ("small.pt", "https://example.invalid/model", weight.stat().st_size,
         hashlib.sha256(weight.read_bytes()).hexdigest())]})
    monkeypatch.setattr(model_catalog, "model_path", lambda _: weight)
    assert alignment_model_cached({"transcription_model": "small"})
    weight.write_bytes(b"different model")
    assert not alignment_model_cached({"transcription_model": "small"})


def test_auto_online_alignment_can_use_retained_source_directly(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment

    source = tmp_path / "review.wav"
    source.touch()
    seen = []

    def align_region(draft, folder, runner, progress, *, source, separated):
        seen.append((source.name, separated))
        return draft

    monkeypatch.setattr(alignment, "_align_region", align_region)
    runner = SimpleNamespace(check=lambda: None)
    alignment.align_project(project(), tmp_path, runner, separate_source=False)
    alignment.align_project(project(), tmp_path, runner)
    assert seen == [("review.wav", True), ("review.wav", False)]


def test_space_separated_character_refinement_recovers_long_chinese_lines_when_newline_collapses(monkeypatch):
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.zeros(80000)))
    segments = [
        {
            "text": "书里糖纸脆了",
            "start": 0.5,
            "end": 3.5,
            "words": [{"word": "书里糖纸", "start": 0.5, "end": 2.3, "probability": 0.8}, {"word": "脆了", "start": 2.3, "end": 3.5, "probability": 0.8}],
        }
    ]
    calls = []

    def align(_clip, text, **options):
        calls.append((text, options["original_split"]))
        if options["original_split"]:
            return SimpleNamespace(
                to_dict=lambda: {
                    "segments": [
                        {"words": [{"word": ch, "start": 0.0 if ch in ("糖", "了") else i * 0.4, "end": 0.0 if ch in ("糖", "了") else (i + 1) * 0.4, "probability": 0.6}]}
                        for i, ch in enumerate("书里糖纸脆了")
                    ]
                }
            )
        return SimpleNamespace(
            to_dict=lambda: {
                "segments": [
                    {
                        "words": [
                            {"word": f" {ch}", "start": round(i * 0.45, 3), "end": round((i + 1) * 0.45, 3), "probability": 0.75}
                            for i, ch in enumerate("书里糖纸脆了")
                        ]
                    }
                ]
            }
        )

    result, count = refine_character_segments(SimpleNamespace(align=align), "source.wav", copy.deepcopy(segments), "zh")
    assert count == 1
    assert calls == [("书\n里\n糖\n纸\n脆\n了", True), ("书 里 糖 纸 脆 了", False)]
    assert [w["word"] for w in result[0]["words"]] == list("书里糖纸脆了")

