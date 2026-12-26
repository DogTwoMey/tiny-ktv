"""Shared timing of KTV lyric cues in ASS export."""
from biliktv.lyrics.subtitles import gap_countdown_start, subtitle_style, write_ass


def project(gap=21):
    return {
        "version": 1,
        "title": "Interlude",
        "language": "zh",
        "duration": 50,
        "key": 0,
        "video": "video.mp4",
        "audio": "audio.wav",
        "subtitle_style": {
            "mode": "static",
            "font_size": 48,
            "color": "#FFD54F",
            "bottom": 110,
            "next_line": True,
            "countdown": True,
        },
        "cues": [
            {"start": 1, "end": 3, "tokens": [{"text": "第一句", "ruby": ""}], "reviewed": True},
            {"start": 3 + gap, "end": 5 + gap, "tokens": [{"text": "第二句", "ruby": ""}], "reviewed": True},
        ],
    }


def test_ktv_is_default_for_unspecified_layout():
    data = project()
    assert subtitle_style(data)["layout"] == "ktv"
    data["subtitle_style"]["layout"] = "center"
    assert subtitle_style(data)["layout"] == "center"


def test_opening_lyric_starts_on_cue_after_countdown(tmp_path):
    data = project()
    data["cues"][0].update(start=19, end=21, role="female", singer_id="female-1")
    data["cues"][0]["tokens"][0]["ruby"] = "读音"
    data["singers"] = {"female-1": {"display_name": "小雨"}}
    data["subtitle_style"]["mode"] = "sweep"
    target = tmp_path / "intro.ass"
    write_ass(data, target)
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    active, sweep = [line.split(",", 9) for line in lines if line.endswith("第一句")]
    assert active[1:3] == sweep[1:3] == ["0:00:19.00", "0:00:21.00"]
    assert "\\clip" in sweep[9]
    for label in ("小雨", "读音"):
        assert {line.split(",")[1] for line in lines if line.endswith(label)} == {"0:00:19.00"}
    assert [(line.split(",")[1], line.split("}")[-1]) for line in lines if "●" in line] == [
        ("0:00:16.00", "● ● ●"), ("0:00:17.00", "● ●"), ("0:00:18.00", "●"),
    ]
    data["subtitle_style"]["countdown"] = False
    write_ass(data, target)
    content = target.read_text(encoding="utf-8-sig")
    assert "●" not in content
    assert all(line.split(",")[1] >= "0:00:19.00" for line in content.splitlines() if line.startswith("Dialogue:"))


def test_three_dot_cue_compresses_short_intro_and_returns_after_long_interlude(tmp_path):
    data = project()
    assert gap_countdown_start(data["cues"], 0) == 0
    assert gap_countdown_start(data["cues"], 1) == 21
    target = tmp_path / "long.ass"
    write_ass(data, target)
    content = target.read_text(encoding="utf-8-sig")
    dots = [line.rsplit("}", 1)[-1] for line in content.splitlines() if line.startswith("Dialogue:") and "●" in line]
    assert dots == ["● ● ●", "● ●", "●"] * 2
    assert "0:00:00.33" in content and "0:00:00.67" in content
    assert "0:00:21.00" in content and "0:00:24.00" in content

    short = project(gap=20)
    short["cues"][0]["start"] = 0
    assert gap_countdown_start(short["cues"], 1) is None
    write_ass(short, tmp_path / "short.ass")
    assert "●" not in (tmp_path / "short.ass").read_text(encoding="utf-8-sig")
