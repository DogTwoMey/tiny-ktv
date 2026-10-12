"""Duet layout and portable lyric editing regressions."""
import copy
import re
import pytest
from biliktv.subtitles import cue_color, export_project, font_path, layout, preview_scene, replace_lyrics, save_project, shift_cues, subtitle_style, validate, write_ass


def duet_project():
    """Two singers share acoustic time and keep their own lyric line."""
    return {"version": 1, "title": "Duet", "language": "zh", "video": "video.mp4", "audio": "audio.wav", "duration": 8, "key": 0,
            "subtitle_style": {"mode": "karaoke", "font_size": 48},
            "cues": [{"start": 1, "end": 4, "role": "male", "tokens": [{"text": "你好", "ruby": "nǐ hǎo"}], "reviewed": True,
                      "words": [{"text": "你", "start": 1, "end": 2}, {"text": "好", "start": 2.5, "end": 3.5}]},
                     {"start": 2, "end": 5, "role": "female", "tokens": [{"text": "世界", "ruby": "せかい"}], "reviewed": True}]}


def test_singer_overlap_validation_and_atomic_word_offset():
    project = duet_project()
    validate(project)
    shifted = shift_cues(project, [0, 1], .2)
    assert shifted["cues"][0]["words"][1] == {"text": "好", "start": 2.7, "end": 3.7}
    assert project["cues"][0]["start"] == 1
    for role in ("male", "lead", "duet", "unknown"):
        invalid = copy.deepcopy(project)
        invalid["cues"][1]["role"] = role
        with pytest.raises(ValueError):
            validate(invalid)
    with pytest.raises(ValueError):
        shift_cues(project, [0, 1], -2)


def test_export_places_duet_lines_apart_with_role_colors_and_ruby(tmp_path):
    project = duet_project()
    style = subtitle_style(project)
    male, female = [layout(cue, language="zh", style=style)[2][0][2] for cue in project["cues"]]
    assert female - male >= 100
    target = tmp_path / "duet.ass"
    write_ass(project, target)
    content = target.read_text(encoding="utf-8-sig")
    assert "nǐ hǎo" in content and "せかい" in content
    assert "&HFFC878&" in content
    assert "&HC391FF&" in content
    assert len(set(re.findall(r"\\pos\([^,]+,([^)]+)\)", content))) >= 4
    frame = preview_scene(project, 3, full_frame=True)
    assert frame.size == (1280, 720)
    from PIL import ImageChops, Image
    background = Image.new("RGB", frame.size, "#17202d")
    assert ImageChops.difference(frame.crop((0, male - 40, 1280, male + 70)), background.crop((0, male - 40, 1280, male + 70))).getbbox()
    assert ImageChops.difference(frame.crop((0, female - 40, 1280, female + 70)), background.crop((0, female - 40, 1280, female + 70))).getbbox()


def test_singer_and_duet_colors_validate_and_export(tmp_path):
    project = duet_project()
    project["cues"][0]["singer_id"] = "male-2"
    project["singers"] = {"male-2": {"display_name": "阿明", "color": "#12AB34"}}
    project["role_colors"] = {"female": "#F06298", "duet": "#A77BD1"}
    project["cues"].append({"start": 6, "end": 7, "role": "duet", "tokens": [{"text": "合唱", "ruby": ""}], "reviewed": True})
    validate(project)
    style = subtitle_style(project)
    assert [cue_color(project, cue, style) for cue in project["cues"]] == ["#12AB34", "#F06298", "#A77BD1"]
    target = tmp_path / "colors.ass"
    write_ass(project, target)
    content = target.read_text(encoding="utf-8-sig")
    assert all(color in content for color in ("&H34AB12&", "&H9862F0&", "&HD17BA7&"))
    invalid = copy.deepcopy(project)
    invalid["singers"]["male-2"]["color"] = "red"
    with pytest.raises(ValueError, match="颜色"):
        validate(invalid)
    invalid = copy.deepcopy(project)
    invalid["role_colors"]["duet"] = "{\\p1}"
    with pytest.raises(ValueError, match="颜色"):
        validate(invalid)


def test_font_family_is_selected_from_installed_catalog(monkeypatch):
    installed = font_path("zh")
    monkeypatch.setattr("biliktv.subtitles.font_catalog", lambda: {"Test Family": installed})
    assert font_path("zh", "Test Family") == installed
    with pytest.raises(ValueError, match="未安装"):
        font_path("zh", "Missing Family")
    project = duet_project()
    project["subtitle_style"]["font_family"] = "bad,ass"
    with pytest.raises(ValueError, match="字体"):
        validate(project)


def test_alignment_keeps_selected_small_model(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from biliktv import alignment
    from biliktv.subtitles import save_project, load_project
    project = duet_project()
    project["transcription_model"] = "small"
    request, target = tmp_path / "source.json", tmp_path / "aligned.json"
    save_project(request, project)
    requested = []
    monkeypatch.setitem(sys.modules, "stable_whisper", SimpleNamespace(__version__="test", load_model=lambda *args, **kwargs: object()))
    monkeypatch.setattr("biliktv.transcribe.prepare_model", lambda name: (requested.append(name) or tmp_path / name, "digest"))
    monkeypatch.setattr("biliktv.separate.select_device", lambda: (SimpleNamespace(type="cpu"), "test"))
    monkeypatch.setattr(alignment, "align_with_retry", lambda *args: ([], 100))
    monkeypatch.setattr(alignment, "repair_trailing_outliers", lambda *args: ([], 0))
    monkeypatch.setattr(alignment, "apply_alignment", lambda data, segments: data)
    alignment.align_audio(tmp_path / "audio.wav", request, target)
    assert requested == ["small"]
    assert load_project(target)["alignment"]["model"] == "small"


def test_replacing_duet_reference_preserves_overlapping_singer_lanes():
    project = duet_project()
    updated, _ = replace_lyrics(project, "您好\n世界")
    assert [(cue["start"], cue["end"], cue["role"]) for cue in updated["cues"]] == [(1, 4, "male"), (2, 5, "female")]
    assert all(not cue["reviewed"] for cue in updated["cues"])
    assert project["cues"][0]["tokens"][0]["text"] == "你好"


def test_real_backup_project_export_with_nested_audio_and_two_singer_colors(tmp_path):
    import av
    import numpy as np
    from biliktv.runtime import Runner
    folder = tmp_path / "duet"
    (folder / "stems-new").mkdir(parents=True)
    runner = Runner()
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=black:size=320x180:rate=5:duration=8", "-c:v", "libx264", folder / "video.mp4")
    runner.ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=8", folder / "stems-new" / "audio.wav")
    data = duet_project()
    data["audio"] = "stems-new/audio.wav"
    backup = folder / "subtitles.backup.json"
    save_project(backup, data)
    output = export_project(backup, runner)
    with av.open(str(output)) as media:
        frame = next(frame.to_ndarray(format="rgb24") for frame in media.decode(video=0) if 3 <= frame.time < 3.2)
    red, green, blue = frame.astype(np.int16).transpose(2, 0, 1)
    assert np.count_nonzero((blue > red + 25) & (blue > green + 10)) > 5
    assert np.count_nonzero((red > green + 25) & (blue > green + 10)) > 5
    assert backup.exists() and not list(folder.glob(".subtitle-*.ass"))
    from biliktv.studio import Studio
    studio = Studio(tmp_path / "studio")
    try:
        job = studio.import_asset(backup)
        studio.media_executor.shutdown(wait=True)
        completed = studio.get("job", job["id"])
        assert completed["status"] == "completed", completed
        assert studio.project(completed["asset_id"])["cues"] == data["cues"]
    finally:
        studio.close()
