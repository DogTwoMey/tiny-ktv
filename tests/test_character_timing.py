import copy
import hashlib
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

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


@pytest.mark.parametrize("language, text", [("zh", "待っ て"), ("ja", "まって"), ("ja", "マッテ")])
def test_kana_retry_uses_unmerged_tokens_and_audible_tail(monkeypatch, language, text):
    from biliktv.lyrics.alignment import _align_line_words, _supplement_timing

    data = reference_project({**project(), "language": language}, text)
    segment = {"text": text, "start": 1., "end": 1.5,
               "words": [{"word": text, "start": 1., "end": 1.5, "probability": .9}]}
    cue = apply_alignment(data, [segment])["cues"][0]
    assert cue["alignment"]["word_detail"] == "unavailable"
    units = "".join(text.split())
    next_cue = {"start": 1.82, "end": 2.4, "tokens": [{"text": "次"}]}
    before = copy.deepcopy(next_cue)
    audio = np.zeros(64000)
    audio[16000:20800] = audio[24000:28480] = .2
    tokenizer = SimpleNamespace(encode=lambda s: [ord(c) for c in s])
    monkeypatch.setitem(sys.modules, "whisper.tokenizer", SimpleNamespace(get_tokenizer=lambda **_: tokenizer))

    def align(clip, tokens, **options):
        assert options["language"] == "ja" and not options["original_split"]
        assert tokens == [ord(c) for c in " " + units]
        assert len(clip) <= round(.82 * 16000)
        words = [{"word": ch, "start": a, "end": b, "probability": .31}
                 for ch, a, b in zip(units, [0, .3, .5], [.3, .5, .78])]
        return SimpleNamespace(to_dict=lambda: {"segments": [{"words": words}]})

    model = SimpleNamespace(align=align, num_languages=100)
    assert not _align_line_words(model, audio, .03, cue, language, 1., 1.5, anchored=True)
    assert _supplement_timing(model, "", [cue, next_cue], language, 4, audio, .03) == 1
    assert [w["text"].strip() for w in cue["words"]] == list(units)
    assert "".join(w["text"] for w in cue["words"]) == text
    assert cue["start"] == 1 and cue["end"] == cue["words"][-1]["end"] == 1.78
    assert "word_detail" not in cue["alignment"] and next_cue == before


@pytest.mark.parametrize("text, probability", [("またね", .32), ("まって", .05), ("まって", .9)])
def test_kana_retry_rejects_silent_syllables_and_unsupported_extensions(monkeypatch, text, probability):
    from biliktv.lyrics import alignment

    cue = {"tokens": [{"text": text, "ruby": ""}], "start": 1., "end": 1.5,
           "alignment": {"uncertain": False, "probability": .9, "word_detail": "unavailable"}}
    before = copy.deepcopy(cue)
    audio = np.zeros(64000)
    audio[16000:20800] = .2
    if probability < .35:
        audio[24000:28480] = .2
    else:
        audio[20800:24000] = .2
    monkeypatch.setattr(alignment, "_japanese_tokens", lambda _, s: list(map(ord, s)))
    words = [{"word": ch, "start": a, "end": b, "probability": probability}
             for ch, a, b in zip(text, [0, .3, .5], [.3, .5, .78])]
    model = SimpleNamespace(align=lambda *_a, **_kw: SimpleNamespace(to_dict=lambda: {"segments": [{"words": words}]}))
    assert not alignment._supplement_timing(model, "", [cue], "zh", 4, audio, .03)
    assert cue == before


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
    first, middle, last = apply_alignment(data, segments)["cues"]
    assert first["end"] == 3 and last["start"] == 33
    assert 3 <= middle["start"] < middle["end"] <= 33
    assert middle["end"] - middle["start"] <= 10
    assert middle["alignment"]["estimated"] is True


@pytest.mark.parametrize("trusted", [False, True])
@pytest.mark.parametrize("neighbor", ["clipped", "intact", "lost_words"])
def test_interlude_retry_preserves_neighbor_word_timing(monkeypatch, trusted, neighbor):
    from biliktv.lyrics.alignment import repair_missing_segments

    data = reference_project({**project(), "duration": 60}, "晨光\n春风\n归来\n落日")
    data["reference"] = {"text": "晨光\n春风\n归来\n落日", "sources": [], "reviewed": trusted}
    segments = [{"text": text, "start": a, "end": b, "words": []}
                for text, a, b in [("晨光", 1, 3), ("春风", 3, 3), ("归来", 45, 48), ("落日", 49, 51)]]
    segments[2]["words"] = [{"word": "归", "start": 45, "end": 47, "probability": .8},
                            {"word": "来", "start": 47, "end": 48, "probability": .8}]
    audio = np.zeros(60 * 16000, dtype=np.float32)
    audio[1 * 16000:4 * 16000] = .2
    audio[44 * 16000:51 * 16000] = .2
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: audio))

    def align(clip, text, **options):
        if text != "春风\n归来":
            return None
        assert len(clip) <= 12 * 16000
        onset = len(clip) / 16000 - 4
        step = .5 if neighbor == "intact" else 1
        words = [{"word": ch, "start": onset + 2 + i, "end": onset + 3 + i, "probability": .9}
                 for i, ch in enumerate("归来")]
        if neighbor == "lost_words":
            words = [{"word": "归来", "start": onset + 2, "end": onset + 4, "probability": .95}]
        return SimpleNamespace(to_dict=lambda: {"segments": [
            {"text": "春风", "start": onset, "end": onset + 2 * step, "words": [
                {"word": ch, "start": onset + i * step, "end": onset + (i + 1) * step, "probability": .9}
                for i, ch in enumerate("春风")]},
            {"text": "归来", "start": onset + 2, "end": onset + 4, "words": words}]})

    repaired, count = repair_missing_segments(SimpleNamespace(align=align), "vocals.wav", data, segments)
    if neighbor == "lost_words":
        assert count == 0 and repaired == segments
        return
    assert count == 1 and repaired[0] == segments[0] and repaired[3] == segments[3]
    first, second = apply_alignment(data, repaired)["cues"][1:3]
    assert first["start"] == 44 and first["end"] == second["start"]
    assert len(first["words"]) == len(second["words"]) == 2
    if neighbor == "intact":
        assert repaired[2] == segments[2]
    else:
        assert second["start"] == 46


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


def test_second_pass_uses_anchors_and_vocals_for_uncertain_line(monkeypatch):
    from biliktv.lyrics.alignment import align_project_cues

    data = reference_project(project(), "晨光\n春风\n归来")
    data["reference"] = {"text": "晨光\n春风\n归来", "sources": [], "reviewed": True}
    audio = np.full(64000, .2, dtype=np.float32)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: audio))
    segments = [
        {"text": text, "start": start, "end": start + 1, "words": [
            {"word": char, "start": start + i / 2, "end": start + (i + 1) / 2, "probability": probability}
            for i, char in enumerate(text)]}
        for text, start, probability in [("晨光", 0, .9), ("春风", 1.5, .24), ("归来", 3, .9)]
    ]
    first = apply_alignment(data, segments)["cues"]
    assert first[1]["alignment"]["uncertain"] and "estimated" not in first[1]["alignment"]
    calls = []

    def align(clip, text, **options):
        calls.append(text)
        if isinstance(clip, str):
            return SimpleNamespace(to_dict=lambda: {"segments": copy.deepcopy(segments)})
        assert len(clip) == 2 * 16000
        return SimpleNamespace(to_dict=lambda: {"segments": [{"words": [
            {"word": "春", "start": .3, "end": .8, "probability": .29},
            {"word": "风", "start": .9, "end": 1.7, "probability": .29}]}]})

    result, stats = align_project_cues(SimpleNamespace(align=align), "vocals.wav", data)
    assert calls == ["晨光\n春风\n归来", "春\n风"]
    assert stats["second_pass_repaired"] == 1
    left, middle, right = result["cues"]
    assert left == first[0] and right == first[2]
    assert (middle["start"], middle["end"]) == (1.3, 2.7)
    assert middle["alignment"] == {"probability": .29, "uncertain": False}
    assert not middle["reviewed"] and middle["words"][1] == {"text": "风", "start": 1.9, "end": 2.7}


@pytest.mark.parametrize("interlude", [0, 40])
def test_second_pass_partitions_consecutive_estimates_by_voice_and_keeps_failed_line_pending(interlude):
    from biliktv.lyrics.alignment import _supplement_timing
    from biliktv.lyrics.subtitles import validate

    data = reference_project({**project(), "duration": 12}, "晨光\n春风\n归来\n落日")
    cues = data["cues"]
    data["duration"] += interlude
    for cue in cues[2:]:
        cue["start"] += interlude
        cue["end"] += interlude
    for cue in cues:
        cue["alignment"] = {"uncertain": False, "probability": .9}
    for cue in cues[1:3]:
        cue["alignment"] = {"estimated": True, "uncertain": True, "probability": 0}
    audio = np.zeros(data["duration"] * 16000, dtype=np.float32)
    audio[3 * 16000:4 * 16000] = .2
    audio[(8 + interlude) * 16000:(9 + interlude) * 16000] = .2
    before = copy.deepcopy(cues)

    def align(clip, text, **options):
        assert len(clip) < 1.5 * 16000
        if "归" in text:
            return None
        return SimpleNamespace(to_dict=lambda: {"segments": [{"words": [
            {"word": "春", "start": 0, "end": .4, "probability": .8},
            {"word": "风", "start": .4, "end": .9, "probability": .8}]}]})

    assert _supplement_timing(SimpleNamespace(align=align), "", cues, "zh", data["duration"], audio, .03) == 1
    validate(data)
    assert cues[0] == before[0] and cues[3] == before[3]
    assert cues[1]["end"] == 3.9 and len(cues[1]["words"]) == 2
    assert cues[2]["alignment"]["estimated"] and "words" not in cues[2]
    assert cues[2]["end"] - cues[2]["start"] <= 10


def test_second_pass_preserves_line_bounds_and_requires_complete_audible_words():
    from biliktv.lyrics.alignment import _supplement_timing

    cue = project()["cues"][0]
    cue["alignment"] = {"uncertain": False, "probability": .9, "word_detail": "unavailable"}
    audio = np.zeros(64000)
    audio[:16000] = .2
    words = [{"word": "春", "start": .2, "end": .6, "probability": .88}]
    model = SimpleNamespace(align=lambda *_a, **_kw: SimpleNamespace(to_dict=lambda: {"segments": [{"words": words}]}))
    before = copy.deepcopy(cue)
    assert not _supplement_timing(model, "", [cue], "zh", 4, audio, .03)
    audio[16000:48000] = .2
    assert not _supplement_timing(model, "", [cue], "zh", 4, audio, .03)
    assert cue == before
    words.append({"word": "风", "start": .7, "end": 1.8, "probability": .84})
    assert _supplement_timing(model, "", [cue], "zh", 4, audio, .03) == 1
    assert (cue["start"], cue["end"]) == (1, 3)
    assert cue["words"][-1]["end"] == 2.8 and "word_detail" not in cue["alignment"]


def test_local_checkpoint_uses_model_specific_timing_heads(monkeypatch):
    from biliktv.lyrics.alignment import _load_timing_model

    selected = []
    model = SimpleNamespace(set_alignment_heads=selected.append)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(_ALIGNMENT_HEADS={"turbo": b"heads"}))
    monkeypatch.setitem(sys.modules, "stable_whisper", SimpleNamespace(load_model=lambda path, device: model))
    assert _load_timing_model("turbo", "local.pt", "cpu") is model
    assert selected == [b"heads"]


def test_first_pass_preserves_mixed_words_and_reuses_audio_on_fallback(tmp_path, monkeypatch):
    from biliktv.lyrics.alignment import align_project_cues

    source = tmp_path / "vocals.wav"
    source.touch()
    waves = np.full(64000, .2, dtype=np.float32)
    decodes, calls = [], []
    base = SimpleNamespace(encode=lambda s: [s])
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda path: decodes.append(path) or waves))
    monkeypatch.setitem(sys.modules, "whisper.tokenizer", SimpleNamespace(get_tokenizer=lambda **_: base))
    data = reference_project(project(), "春风 hello")

    def align(clip, text, **options):
        assert np.shares_memory(clip, waves)
        calls.append(options["token_step"])
        if len(calls) == 1:
            assert options["tokenizer"].encode(" " + text) == [" 春", "风", " hello"]
            return None
        assert "tokenizer" not in options and base.encode(text) == [text]
        words = [{"word": part, "start": i, "end": i + 1, "probability": .92}
                 for i, part in enumerate(["春", "风", " hello"])]
        return SimpleNamespace(to_dict=lambda: {"segments": [{"text": text, "start": 0, "end": 3, "words": words}]})

    result, _ = align_project_cues(SimpleNamespace(num_languages=100, align=align), source, data)
    assert calls == [400, 100] and decodes == [str(source)]
    assert [word["text"] for word in result["cues"][0]["words"]] == ["春", "风", " hello"]


@pytest.mark.parametrize("probability,shift,expected", [(.9, 0., 1), (.2, 0., 0), (.9, .4, 0)])
def test_compressed_context_repair_requires_reliable_matching_anchors(probability, shift, expected):
    from biliktv.lyrics.alignment import _recheck_compressed

    cues = reference_project(project(), "春风\n月光\n清晨")["cues"]
    for index, cue in enumerate(cues):
        start, end = index + .2, index + 1.
        cue.update(start=start, end=end, alignment={"source": "hypersync", "uncertain": False},
                   words=[dict(text=char, start=a, end=b) for char, (a, b) in zip(
                       cue["tokens"][0]["text"], [(start, start + .03), (end - .04, end)])])
    original = copy.deepcopy(cues)
    calls = []

    def align(audio, text, **options):
        calls.append(text)
        words = [dict(word=char, start=a + shift, end=b + shift, probability=probability)
                 for char, a, b in [("月", 1.2, 1.6), ("光", 1.6, 2.)]]
        return SimpleNamespace(to_dict=lambda: {"segments": [{}, {"words": words}, {}]})

    model = SimpleNamespace(align=align)
    assert _recheck_compressed(model, cues, "zh", np.ones(64000), .02) == expected
    assert calls == ["春风\n月光\n清晨"]
    assert cues[::2] == original[::2]
    if expected:
        assert cues[1]["words"][1]["start"] == 1.6
    else:
        assert cues == original


def test_singing_supplement_preserves_existing_boundaries_and_avoids_repetition_drift(monkeypatch):
    from biliktv.lyrics import alignment

    first, repeat = reference_project({**project(), "language": "ja"}, "あきゃい\nきゃきゃきゃきゃきゃい")["cues"]
    for cue in (first, repeat):
        cue["alignment"] = dict(source="hypersync", uncertain=False, word_detail="unavailable")
    first.update(start=.2, end=1.3, words=[dict(text="あ", start=.2, end=.5), dict(text="きゃ", start=.5, end=1.),
                                            dict(text="い", start=1., end=1.3)])
    repeat.update(start=2., end=3.9, words=[dict(text="きゃ", start=2. + i * .1, end=2.1 + i * .1)
                                           for i in range(5)] + [dict(text="い", start=3.8, end=3.9)])
    old = copy.deepcopy(repeat)

    def refine(model, audio, threshold, cue, *args, **kwargs):
        assert cue is first
        return ([dict(text=char, start=a, end=b) for char, a, b in
                 [("あ", .25, .54), ("き", .54, .73), ("ゃ", .73, .97), ("い", .97, 1.4)]],
                {"probability": .9, "uncertain": False})

    monkeypatch.setattr(alignment, "_align_line_words", refine)
    assert alignment._supplement_timing(SimpleNamespace(align=True), "", [first, repeat], "ja", 4.,
                                        np.ones(64000), .03) == 1
    assert [(word["start"], word["end"]) for word in first["words"]] == [(.2, .5), (.5, .73), (.73, 1.), (1., 1.3)]
    assert repeat == old
