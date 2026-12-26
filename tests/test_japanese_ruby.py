import copy
import sys
from types import SimpleNamespace

import numpy as np

from biliktv.lyrics import alignment, ruby
from biliktv.lyrics.subtitles import cue_text, imported_cues, parse_notation


def test_alignment_uses_each_vocal_clip_before_splitting_okurigana(tmp_path, monkeypatch):
    source = tmp_path / "vocals.wav"
    source.touch()
    samples = np.repeat(np.array([.1, -.1], dtype=np.float32), 32000)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: samples))
    cues = imported_cues("行く\n行く", 4, "ja")
    cues[1]["tokens"] = [{"text": "行く", "ruby": ""}]
    project = {"version": 1, "title": "Reading", "language": "ja", "duration": 4,
               "key": 0, "video": "video.mp4", "audio": "audio.wav", "cues": cues}

    def align(source, text, **options):
        segments = []
        for start in (.4, 2.4):
            words = [{"word": char, "start": start + i * .5, "end": start + (i + 1) * .5, "probability": .95}
                     for i, char in enumerate("行く")]
            segments.append({"start": start, "end": start + 1, "text": "行く", "words": words})
        return SimpleNamespace(to_dict=lambda: {"segments": segments})

    def score(clip, phrases):
        assert set(phrases) == {"いく", "ゆく"}
        heard = "ゆく" if clip.mean() > 0 else "いく"
        return [(-1, -20, -.2) if phrase == heard else (-12, -20, -2) for phrase in phrases]

    monkeypatch.setattr(ruby, "_score_phrases", lambda _: score)
    result, _ = alignment.align_project_cues(SimpleNamespace(align=align), source, project)
    first, second = result["cues"]
    assert first["tokens"] == parse_notation("{行|ゆ}く")
    assert second["tokens"] == parse_notation("{行|い}く")
    assert first["words"][0]["start"] == .4 and second["words"][0]["start"] == 2.4
    assert [cue_text(c) for c in result["cues"]] == ["行く", "行く"]


def test_acoustic_choice_requires_voice_evidence_beyond_spelling_bias():
    choices = {1: "あす"}
    assert ruby._select_reading(choices, [(-13, -20, -1), (-2, -19, -.2)]) == "あす"
    for candidate in [(-10, -20, -1), (-2, -8, -.2), (-8, -19, -3), (-1, -.5, -.1)]:
        assert ruby._select_reading(choices, [(-13, -20, -1), candidate]) is None


def test_legacy_ruby_keeps_edited_readings_and_timing_on_the_same_line():
    cue = {"start": 0, "end": 1, "reviewed": True, "tokens": parse_notation("{君|あなた}に{閉じ込め|とじこめ}て"),
           "words": [{"text": "君に閉じ込めて", "start": .3, "end": .8}]}
    before = copy.deepcopy(cue)
    for _ in range(2):
        ruby.refine_readings(None, [cue], "zh", np.ones(16000))
        assert cue == {**before, "tokens": parse_notation("{君|あなた}に{閉|と}じ{込|こ}めて")}


def test_lrc_and_unreliable_audio_keep_explicit_or_dictionary_readings():
    cues = imported_cues("[00:00]送って\n[00:01]{明日|あす}へ\n[00:02]明日へ", 3, "ja", "lrc")
    assert cues[0]["tokens"] == parse_notation("{送|おく}って")
    assert cues[1]["tokens"] == parse_notation("{明日|あす}へ")
    assert cues[2]["tokens"] == parse_notation("{明日|あした}へ")
    cues[2]["alignment"] = {"uncertain": True, "probability": .1}
    before = copy.deepcopy(cues)
    ruby.refine_readings(None, cues, "ja", np.ones(48000))
    cues[2].pop("alignment")
    before[2].pop("alignment")
    ruby.refine_readings(None, cues, "ja", np.zeros(48000))
    assert cues == before


def test_pronoun_and_counter_readings_use_local_context():
    for text, word, reading in [
        ("あの時の君が", "君", "きみ"), ("君たち", "君", "きみ"), ("田中君は", "君", "くん"),
        ("その日まで", "日", "ひ"), ("大切な人", "人", "ひと"),
    ]:
        assert {"text": word, "ruby": reading} in ruby.annotate(text, "ja")
    assert imported_cues("{明日|あす}も歌う", 4, "ja")[0]["tokens"] == parse_notation("{明日|あす}も{歌|うた}う")


def test_korean_readings_preserve_spaces_and_other_scripts():
    [cue] = imported_cues("[00:01]한국어 같이, Hello!", 4, "ko", "lrc")
    assert cue["tokens"] == parse_notation("{한국어|hangugeo} {같이|gati}, Hello!")
    assert cue["start"] == 1 and cue["end"] == 4
