import copy
import re
import pytest
from biliktv.core.config import Runner
from biliktv.lyrics.subtitles import export_text, layout, subtitle_style, validate, write_ass


def sample():
    return {
        "version": 1,
        "title": "字幕体验",
        "language": "zh",
        "duration": 8,
        "key": 0,
        "video": "video.mp4",
        "audio": "audio.wav",
        "reference": None,
        "subtitle_style": {"mode": "sweep", "next_line": True, "countdown": True},
        "cues": [
            {"start": 2, "end": 4, "tokens": [{"text": "听见风声与回响", "ruby": ""}], "reviewed": True},
            {"start": 5, "end": 7, "tokens": [{"text": "下一句在这里", "ruby": ""}], "reviewed": True},
        ],
    }


def test_style_validation_and_subtitle_formats(tmp_path):
    project = sample()
    for name, value in (("color", "bad\\override"), ("font_size", 500), ("next_line", "yes")):
        bad = copy.deepcopy(project)
        bad["subtitle_style"][name] = value
        with pytest.raises(ValueError):
            validate(bad)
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


def test_ktv_upcoming_and_current_lines_alternate_sides_and_span_gap(tmp_path):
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
    x_pos = lambda line: float(re.search(r"\\pos\(([^,]+),", line).group(1))
    assert x_pos(first) < 640 < x_pos(upcoming)
    assert x_pos(second) > 640

    long_gap = sample()
    long_gap["duration"] = 12
    long_gap["subtitle_style"].update(mode="static", layout="ktv", countdown=False)
    long_gap["cues"][1].update(start=9, end=11)
    preview_ass = tmp_path / "preview.ass"
    write_ass(long_gap, preview_ass)
    gap_lines = preview_ass.read_text(encoding="utf-8-sig").splitlines()
    assert sorted(line.split(",")[1:3] for line in gap_lines if line.endswith("下一句在这里")) == [
        ["0:00:06.00", "0:00:09.00"], ["0:00:09.00", "0:00:11.00"],
    ]

    long_gap["cues"][0]["end"] = 6
    write_ass(long_gap, preview_ass)
    assert any(line.endswith("下一句在这里") and ",0:00:02.00,0:00:09.00," in line
               for line in preview_ass.read_text(encoding="utf-8-sig").splitlines())


def test_upcoming_line_ass_and_burn_in_keep_ruby(tmp_path, monkeypatch):
    import av
    import numpy as np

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

    def burn(ass):
        output = ass.with_suffix(".mp4")
        Runner().ffmpeg(
            "-f", "lavfi", "-i", "color=c=black:size=1280x720:rate=2:duration=6",
            "-vf", f"subtitles={ass.name}", "-c:v", "libx264", "-crf", "0", output,
        )
        with av.open(str(output)) as video:
            return [frame.to_ndarray(format="rgb24").max(axis=2) > 100 for frame in video.decode(video=0)]

    reference = tmp_path / "reference.ass"
    ruby = next(text for text in upcoming if text.endswith("あした"))
    lines = path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    reference.write_text("".join(line for line in lines if not line.rstrip().endswith(ruby)), encoding="utf-8-sig")
    frames, baseline = burn(path), burn(reference)
    assert np.count_nonzero(frames[9] & ~baseline[9]) > 20
    assert np.array_equal(frames[10], baseline[10])


def test_ass_sweep_really_changes_exported_pixels(tmp_path, monkeypatch):
    import av
    import numpy as np

    project = sample()
    ass = tmp_path / "song.ass"
    write_ass(project, ass)
    output = tmp_path / "sweep.mp4"
    monkeypatch.chdir(tmp_path)
    Runner().ffmpeg(
        "-f", "lavfi", "-i", "color=c=black:size=640x360:rate=10:duration=8", "-vf", "subtitles=song.ass", "-c:v", "libx264", output
    )
    with av.open(str(output)) as video:
        frames = [frame.to_ndarray(format="rgb24") for frame in video.decode(video=0)]

    def gold(index):
        image = frames[index]
        return int(((image[:, :, 0] > 180) & (image[:, :, 1] > 130) & (image[:, :, 2] < 130)).sum())

    assert gold(21) < gold(30) < gold(39)
