import copy
import time
import wave
import pytest
from biliktv.subtitles import (cue_warning, export_text, preview_scene, shift_cues, subtitle_style,
                              validate, write_ass)
from biliktv.subtitle_timeline import WaveAudio, waveform


def sample():
    return {"version": 1, "title": "字幕体验", "language": "zh", "duration": 8, "key": 0,
            "video": "video.mp4", "audio": "audio.wav", "reference": None,
            "subtitle_style": {"mode": "sweep", "next_line": True, "countdown": True},
            "cues": [{"start": 2, "end": 4, "tokens": [{"text": "听见风声与回响", "ruby": ""}], "reviewed": True},
                     {"start": 5, "end": 7, "tokens": [{"text": "下一句在这里", "ruby": ""}], "reviewed": True}]}


def test_timing_edits_are_atomic():
    project = sample()
    before = copy.deepcopy(project)
    shifted = shift_cues(project, [0, 1], .1)
    assert [(c["start"], c["end"]) for c in shifted["cues"]] == [(2.1, 4.1), (5.1, 7.1)]
    assert not any(c["reviewed"] for c in shifted["cues"])
    for indices, offset in (([0], 2), ([0, 1], -3), ([1], 2)):
        with pytest.raises(ValueError):
            shift_cues(project, indices, offset)
    assert project == before


def test_style_validation_and_subtitle_formats(tmp_path):
    project = sample()
    for name, value in (("color", "bad\\override"), ("font_size", 500), ("next_line", "yes")):
        bad = copy.deepcopy(project)
        bad["subtitle_style"][name] = value
        with pytest.raises(ValueError): validate(bad)
    for extension in ("ass", "srt", "lrc"):
        path = tmp_path / ("字幕." + extension)
        export_text(project, path)
        content = path.read_text(encoding="utf-8-sig")
        assert "听见风声与回响" in content
        if extension == "ass":
            assert "\\t(0,2000,\\clip(" in content
            assert "&H4FD5FF&" in content
        elif extension == "srt":
            assert "00:00:02,000 --> 00:00:04,000" in content
        else:
            assert "[00:02.00]" in content
    project["cues"][0]["reviewed"] = False
    export_text(project, tmp_path / "draft.srt")
    assert "听见风声与回响" in (tmp_path / "draft.srt").read_text(encoding="utf-8-sig")


def test_ktv_layout_and_chord_caption_use_saved_harmony(tmp_path):
    from biliktv.subtitles import layout, subtitle_style, write_ass
    data = sample()
    data["subtitle_style"].update(layout="ktv", show_chords=True)
    data["harmony"] = {"analysis": {"segments": [{"start": 2, "end": 4, "root": 0, "quality": "maj"}]}}
    cue = data["cues"][0]
    style = subtitle_style(data)
    left = layout(cue, language=data["language"], style={**style, "_side": "left"})[2][0][1]
    right = layout(cue, language=data["language"], style={**style, "_side": "right"})[2][0][1]
    assert left < right
    path = tmp_path / "ktv.ass"
    write_ass(data, path)
    assert "\\1c&H9BE2FF&}C" in path.read_text(encoding="utf-8-sig")


def test_ktv_upcoming_and_current_lines_alternate_sides(tmp_path):
    import re
    data = sample()
    data["subtitle_style"].update(mode="static", layout="ktv", countdown=False)
    data["cues"][0]["role"] = "male"
    data["cues"][1]["role"] = "male"
    target = tmp_path / "alternate.ass"
    write_ass(data, target)
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    first = next(line for line in lines if line.endswith("听见风声与回响") and ",0:00:02.00,0:00:04.00," in line)
    upcoming = next(line for line in lines if line.endswith("下一句在这里") and ",0:00:02.00,0:00:05.00," in line)
    second = next(line for line in lines if line.endswith("下一句在这里") and ",0:00:05.00,0:00:07.00," in line)
    x = lambda line: float(re.search(r"\\pos\(([^,]+),", line).group(1))
    assert x(first) < 640 < x(upcoming)
    assert x(second) > 640
    import numpy as np
    frame = np.asarray(preview_scene(data, 3, full_frame=True))
    background = np.asarray([23, 32, 45])
    assert np.any(np.any(frame[:, :640] != background, axis=2))
    assert np.any(np.any(frame[:, 640:] != background, axis=2))


def test_ktv_preview_spans_current_line_but_not_long_gap(tmp_path):
    import numpy as np
    data = sample()
    data["duration"] = 12
    data["subtitle_style"].update(mode="static", layout="ktv", countdown=False)
    data["cues"][1].update(start=9, end=11)
    target = tmp_path / "preview.ass"
    write_ass(data, target)
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    early = [line for line in lines if line.endswith("下一句在这里") and ",0:00:02.00,0:00:04.00," in line]
    late = [line for line in lines if line.endswith("下一句在这里") and ",0:00:06.00,0:00:09.00," in line]
    assert early and late
    background = np.asarray([23, 32, 45])
    current = np.asarray(preview_scene(data, 2.5, full_frame=True))
    assert np.any(np.any(current[:, 640:] != background, axis=2))
    gap = np.asarray(preview_scene(data, 5, full_frame=True))
    assert np.all(gap == background)


def test_sweep_preview_progress_without_intro_countdown():
    import numpy as np
    project = sample()
    def gold(seconds):
        pixels = np.asarray(preview_scene(project, seconds))
        return int(((pixels[:, :, 0] > 200) & (pixels[:, :, 1] > 150) & (pixels[:, :, 2] < 140)).sum())
    assert gold(2.1) < gold(3) < gold(3.9)
    assert gold(1) == 0


def test_full_frame_preview_applies_bottom_position_and_large_ruby():
    import numpy as np
    project = sample()
    project["language"] = "ja"
    project["cues"][0]["tokens"] = [{"text": "未来", "ruby": "あした"}]
    project["subtitle_style"].update(font_size=80, bottom=60)
    def lit_rows():
        pixels = np.asarray(preview_scene(project, 3, full_frame=True))
        return np.where((pixels.max(axis=2) > 160).any(axis=1))[0]
    low = lit_rows()
    project["subtitle_style"]["bottom"] = 160
    high = lit_rows()
    assert low[0] > high[0] and low[-1] < 720
    assert low[-1] - low[0] > 100


def test_native_wave_transport_and_peaks(tmp_path):
    path = tmp_path / "原声 测试.wav"
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        output.writeframes(bytes(22050 * 2))
    peaks = waveform(path, bins=100)
    assert 0 < len(peaks) <= 100 and all(pair == (0.0, 0.0) for pair in peaks)
    audio = WaveAudio(path)
    try:
        audio.play(.2, .7)
        time.sleep(.12)
        assert .2 <= audio.position() <= .7
        audio.pause()
        position = audio.position()
        time.sleep(.06)
        assert abs(audio.position() - position) < .02
    finally:
        audio.close()
    assert not audio.opened


@pytest.mark.parametrize("full_frame", [False, True])
def test_upcoming_line_preview_keeps_custom_ruby(full_frame):
    import numpy as np
    project = sample()
    project["language"] = "ja"
    project["subtitle_style"]["countdown"] = False
    project["cues"][1]["tokens"] = [{"text": "未来", "ruby": "あした"}, {"text": "へ", "ruby": ""}]
    with_ruby = np.asarray(preview_scene(project, 4.5, full_frame=full_frame))
    project["cues"][1]["tokens"][0]["ruby"] = ""
    without_ruby = np.asarray(preview_scene(project, 4.5, full_frame=full_frame))
    top = 610 if full_frame else 195
    assert (with_ruby[top - 26:top - 6] != without_ruby[top - 26:top - 6]).any()


def test_upcoming_line_ass_and_burn_in_keep_ruby(tmp_path, monkeypatch):
    import av
    import numpy as np
    from biliktv.runtime import Runner
    project = sample()
    project["language"] = "ja"
    project["subtitle_style"]["countdown"] = False
    project["cues"][1]["tokens"] = [{"text": "未来", "ruby": "あした"}, {"text": "へ", "ruby": ""}]
    path = tmp_path / "ruby.ass"
    write_ass(project, path)
    events = [line.split(",", 9) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.startswith("Dialogue:")]
    upcoming = [e[9] for e in events if e[1] == "0:00:02.00" and e[2] == "0:00:05.00"]
    assert any(text.endswith("あした") for text in upcoming)
    assert not any("\\t(" in text for text in upcoming)
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "ruby.mp4"
    Runner().ffmpeg("-f", "lavfi", "-i", "color=c=black:size=640x360:rate=2:duration=6",
                    "-vf", "subtitles=ruby.ass", "-c:v", "libx264", output)
    with av.open(str(output)) as video:
        frames = [frame.to_ndarray(format="rgb24") for frame in video.decode(video=0)]
    assert np.count_nonzero(frames[9][291:303].max(axis=2) > 100) > 20
    assert np.count_nonzero(frames[10][291:303].max(axis=2) > 100) == 0


def test_ass_sweep_really_changes_exported_pixels(tmp_path, monkeypatch):
    import av
    import numpy as np
    from biliktv.runtime import Runner
    project = sample()
    ass = tmp_path / "song.ass"
    write_ass(project, ass)
    output = tmp_path / "sweep.mp4"
    monkeypatch.chdir(tmp_path)
    Runner().ffmpeg("-f", "lavfi", "-i", "color=c=black:size=640x360:rate=10:duration=8",
                    "-vf", "subtitles=song.ass", "-c:v", "libx264", output)
    with av.open(str(output)) as video:
        frames = [frame.to_ndarray(format="rgb24") for frame in video.decode(video=0)]
    def gold(index):
        image = frames[index]
        return int(((image[:, :, 0] > 180) & (image[:, :, 1] > 130) & (image[:, :, 2] < 130)).sum())
    assert gold(21) < gold(30) < gold(39)
