"""Shared timing of KTV lyric cues in previews and ASS export."""
from PIL import ImageChops

from biliktv.subtitles import gap_countdown_start, preview_scene, subtitle_style, write_ass


def project(gap=21):
    return {"version": 1, "title": "Interlude", "language": "zh", "duration": 50, "key": 0,
            "video": "video.mp4", "audio": "audio.wav",
            "subtitle_style": {"mode": "static", "font_size": 48, "color": "#FFD54F", "bottom": 110,
                               "next_line": True, "countdown": True},
            "cues": [{"start": 1, "end": 3, "tokens": [{"text": "第一句", "ruby": ""}], "reviewed": True},
                     {"start": 3 + gap, "end": 5 + gap, "tokens": [{"text": "第二句", "ruby": ""}], "reviewed": True}]}


def test_ktv_is_default_for_unspecified_layout():
    data = project()
    assert subtitle_style(data)["layout"] == "ktv"
    data["subtitle_style"]["layout"] = "center"
    assert subtitle_style(data)["layout"] == "center"


def test_three_dot_cue_requires_interlude_longer_than_twenty_seconds(tmp_path):
    data = project()
    assert gap_countdown_start(data["cues"], 0) is None
    assert gap_countdown_start(data["cues"], 1) == 21
    target = tmp_path / "long.ass"
    write_ass(data, target)
    content = target.read_text(encoding="utf-8-sig")
    dots = [line.rsplit("}", 1)[-1] for line in content.splitlines()
            if line.startswith("Dialogue:") and "●" in line]
    assert dots == ["● ● ●", "● ●", "●"]
    assert "0:00:21.00" in content and "0:00:24.00" in content

    before = preview_scene(data, 22, full_frame=True)
    data["subtitle_style"]["countdown"] = False
    without = preview_scene(data, 22, full_frame=True)
    area = (520, 470, 760, 610)
    assert ImageChops.difference(before.crop(area), without.crop(area)).getbbox()

    short = project(gap=20)
    assert gap_countdown_start(short["cues"], 1) is None
    write_ass(short, tmp_path / "short.ass")
    assert "●" not in (tmp_path / "short.ass").read_text(encoding="utf-8-sig")
    frame = preview_scene(short, 20, full_frame=True)
    short["subtitle_style"]["countdown"] = False
    baseline = preview_scene(short, 20, full_frame=True)
    assert not ImageChops.difference(frame, baseline).getbbox()
