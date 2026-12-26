import copy
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from biliktv.lyrics.alignment import apply_alignment
from biliktv.lyrics.subtitles import (aligned_words, annotate, cue_text, font_path,
    invalidate_word_timing, load_project, save_project,
    validate, write_ass)
from biliktv.media.pipeline import export_project


def project():
    return {"version": 1, "title": "Karaoke", "language": "ja", "duration": 4,
            "key": 0, "video": "source.mp4", "audio": "audio.wav",
            "subtitle_style": {"mode": "karaoke"},
            "cues": [{"start": .5, "end": 3.5, "reviewed": True,
                      "tokens": [{"text": "未来", "ruby": "あした"}, {"text": "へ", "ruby": ""}],
                      "words": [{"text": "未来", "start": .9, "end": 1.4},
                                {"text": "へ", "start": 2.4, "end": 2.9}]}]}


def test_optional_word_timing_roundtrip_keeps_version_one(tmp_path):
    data = project()
    path = tmp_path / "lyrics.json"
    save_project(path, data)
    assert load_project(path) == data
    data["cues"][0].pop("words")
    save_project(path, data)
    write_ass(data, tmp_path / "static.ass")
    assert "\\kf" not in (tmp_path / "static.ass").read_text(encoding="utf-8-sig")


def test_confirmed_line_uses_sweep_until_word_timing_is_available(tmp_path):
    data = project()
    cue = data["cues"][0]
    blocks = cue.pop("words")
    path = tmp_path / "line.ass"
    write_ass(data, path)
    assert r"\t(0,3000,\clip(" in path.read_text(encoding="utf-8-sig")
    assert "words" not in cue
    cue["timing_blocks"] = blocks
    write_ass(data, path)
    assert r"{\k190}{\kf50}へ" in path.read_text(encoding="utf-8-sig")
    data["subtitle_style"]["mode"] = "static"
    write_ass(data, path)
    assert r"\clip(" not in path.read_text(encoding="utf-8-sig")


def test_manual_timing_blocks_roundtrip_shift_and_invalidation(tmp_path):
    data = project()
    cue = data["cues"][0]
    cue["timing_blocks"] = [{"text": "未来へ", "start": .9, "end": 2.9}]
    cue["word_timing_source"] = "manual"
    save_project(tmp_path / "blocks.json", data)
    restored = load_project(tmp_path / "blocks.json")
    assert restored == data
    cue["tokens"][0]["text"] = "過去"
    invalidate_word_timing(cue, restored["cues"][0])
    assert "timing_blocks" not in cue and "words" not in cue
    restored["cues"][0]["timing_blocks"][0]["end"] = 5
    with pytest.raises(ValueError, match="逐字时间"):
        validate(restored)


@pytest.mark.parametrize("words", [[], None, [{"text": "", "start": 1, "end": 2}],
    [{"text": "別の歌詞", "start": 1, "end": 2}],
    [{"text": "未来へ", "start": float("nan"), "end": 2}],
    [{"text": "未来へ", "start": True, "end": 2}],
    [{"text": "未来へ", "start": .4, "end": 2}],
    [{"text": "未来へ", "start": 1, "end": 3.6}],
    [{"text": "未来へ", "start": 1, "end": 1}],
    [{"text": "未来", "start": 1, "end": 2}, {"text": "へ", "start": 1.9, "end": 3}]])
def test_invalid_words_cannot_replace_saved_project(tmp_path, words):
    data = project()
    path = tmp_path / "lyrics.json"
    save_project(path, data)
    original = path.read_bytes()
    data["cues"][0]["words"] = words
    with pytest.raises(ValueError, match="逐字"):
        save_project(path, data)
    assert path.read_bytes() == original


def test_edits_invalidate_acoustics_but_ruby_changes_keep_timing():
    original = project()["cues"][0]
    for update in ({"start": .6}, {"end": 3.4}, {"tokens": [{"text": "未来よ", "ruby": ""}]}):
        cue = copy.deepcopy(original)
        cue.update(update)
        invalidate_word_timing(cue, original)
        assert "words" not in cue and not cue["reviewed"]
    cue = copy.deepcopy(original)
    cue["tokens"][0]["ruby"] = "みらい"
    invalidate_word_timing(cue, original)
    assert cue["words"] == original["words"] and not cue["reviewed"]
    unchanged = copy.deepcopy(original)
    invalidate_word_timing(unchanged, original)
    assert unchanged == original
    assert original["words"]


def test_model_word_mapping_preserves_text_spacing_and_instant_punctuation():
    cue = {"start": 0, "end": 4, "tokens": [{"text": "Hello,  world!", "ruby": ""}]}
    source = [{"word": " Hello", "start": .4, "end": 1},
              {"word": ",", "start": 1, "end": 1},
              {"word": " world", "start": 2, "end": 3},
              {"word": "!", "start": 3, "end": 3}]
    words = aligned_words(cue, source)
    assert words == [{"text": "Hello,", "start": .4, "end": 1},
                     {"text": "  world!", "start": 2, "end": 3}]
    for update in ({"word": "wrong"}, {"end": .4}, {"start": float("inf")}):
        broken = copy.deepcopy(source)
        broken[0].update(update)
        assert aligned_words(cue, broken) == []


@pytest.mark.parametrize("probability,has_words", [(.9, True), (.1, False)])
def test_alignment_only_keeps_reliable_acoustic_words(probability, has_words):
    data = project()
    source = [{"text": "未来へ", "start": .9, "end": 2.9,
               "words": [{"word": " 未来", "start": .9, "end": 1.4, "probability": probability},
                         {"word": "へ", "start": 2.4, "end": 2.9, "probability": probability}]}]
    result = apply_alignment(data, source)
    assert bool(result["cues"][0].get("words")) is has_words
    if has_words:
        assert result["cues"][0]["words"] == data["cues"][0]["words"]
    source[0].update(start=0, end=0)
    provisional = apply_alignment(data, source)
    assert provisional["cues"][0]["alignment"]["estimated"]
    assert "words" not in provisional["cues"][0]
    fresh = {"start": 0, "end": 4, "tokens": annotate("未来へ", "ja"), "reviewed": False}
    assert "words" not in fresh


def test_transcription_retains_native_model_words_without_model_download(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment as worker
    observed = []
    segments = [{"text": " Hello world", "start": .5, "end": 3.5,
                 "words": [{"word": " Hello", "start": .8, "end": 1.2, "probability": .9},
                           {"word": " world", "start": 2.4, "end": 3, "probability": .9}]}]
    def transcribe(source, **options):
        observed.append(options)
        return SimpleNamespace(to_dict=lambda: {"language": "en", "segments": segments})
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(__version__="test"))
    monkeypatch.setitem(sys.modules, "stable_whisper", SimpleNamespace(__version__="test",
        load_model=lambda *args, **kwargs: SimpleNamespace(transcribe=transcribe)))
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(info=lambda _: SimpleNamespace(duration=4)))
    monkeypatch.setattr(worker, "prepare_model", lambda _: (Path("fixture.pt"), "hash"))
    monkeypatch.setattr("biliktv.media.separate.select_device", lambda: (SimpleNamespace(type="cuda"), None))
    target = tmp_path / "transcript.json"
    worker.transcribe("fixture.wav", target)
    cue = json.loads(target.read_text(encoding="utf-8"))["cues"][0]
    assert observed[0]["word_timestamps"] and observed[0]["fp16"]
    assert cue["words"] == [{"text": "Hello", "start": .8, "end": 1.2},
                            {"text": " world", "start": 2.4, "end": 3}]
    assert "".join(w["text"] for w in cue["words"]) == cue_text(cue)


def test_ass_karaoke_escapes_text_and_uses_actual_gaps(tmp_path):
    data = project()
    target = tmp_path / "karaoke.ass"
    write_ass(data, target)
    body = target.read_text(encoding="utf-8-sig")
    assert r"{\k40}{\kf50}未来" in body
    assert r"{\k190}{\kf50}へ" in body
    assert "\\kf" not in next(line for line in body.splitlines() if "あした" in line)
    data["cues"][0].update(tokens=[{"text": "{hi}\\bye", "ruby": ""}],
        words=[{"text": "{hi}", "start": .9, "end": 1.4}, {"text": "\\bye", "start": 2.4, "end": 2.9}])
    write_ass(data, target)
    assert r"{\k40}{\kf50}｛hi｝{\k100}{\kf50}＼bye" in target.read_text(encoding="utf-8-sig")


def test_real_karaoke_render_and_preview_pause_during_silent_gap(tmp_path, monkeypatch):
    import av
    import numpy as np
    from biliktv.core.config import Runner
    folder = tmp_path / "karaoke"
    folder.mkdir()
    runner = Runner()
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=black:size=640x360:rate=10:duration=4", "-c:v", "libx264", folder / "source.mp4")
    runner.ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=4", folder / "audio.wav")
    data = project()
    data["cues"][0]["tokens"] = [{"text": "未来へ", "ruby": "あしたへ"}]
    fonts = tmp_path / "font's [local],a;b"
    fonts.mkdir()
    custom = fonts / "lyrics.ttc"
    shutil.copyfile(font_path(), custom)
    monkeypatch.setenv("BILIKTV_FONT", str(custom))
    calls, run = [], runner.ffmpeg
    def ffmpeg(*args):
        calls.append(args)
        return run(*args)
    monkeypatch.setattr(runner, "ffmpeg", ffmpeg)
    path = folder / "subtitles.json"
    save_project(path, data)
    target = export_project(path, runner)
    assert any(":fontsdir=" in str(arg) for call in calls for arg in call)
    with av.open(str(target)) as media:
        frames = [frame.to_ndarray(format="rgb24") for frame in media.decode(video=0)]
    def colored(frame):
        return np.count_nonzero((frame[:, :, 0] > 150) & (frame[:, :, 1] > 100) & (frame[:, :, 2] < 150))
    assert colored(frames[6]) == 0
    assert colored(frames[17]) > 20
    assert abs(colored(frames[17]) - colored(frames[22])) < 12
    assert colored(frames[32]) > colored(frames[17])


def test_font_override_and_known_non_windows_locations(tmp_path, monkeypatch):
    custom = tmp_path / "NotoSansCJK-Regular.ttc"
    custom.touch()
    monkeypatch.setenv("BILIKTV_FONT", str(custom))
    assert font_path("zh") == custom
    monkeypatch.setenv("BILIKTV_FONT", str(tmp_path / "missing.ttf"))
    with pytest.raises(RuntimeError, match="BILIKTV_FONT"):
        font_path("ja")
    monkeypatch.delenv("BILIKTV_FONT")
    for candidate in (Path("/System/Library/Fonts/PingFang.ttc"),
                      Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")):
        monkeypatch.setattr(Path, "is_file", lambda path: path == candidate)
        assert font_path("zh") == candidate
