"""Singer labels from retained gender stems and editable project metadata."""
import numpy as np
import soundfile as sf

from biliktv.media.singers import identify_singers
from biliktv.lyrics.subtitles import validate, write_ass


def _project(count):
    return {"version": 1, "title": "角色识别", "language": "zh", "duration": count * 2.5,
            "key": 0, "video": "video.mp4", "audio": "audio.wav",
            "cues": [{"start": i * 2.5, "end": (i + 1) * 2.5,
                      "tokens": [{"text": f"歌词{i}", "ruby": ""}], "reviewed": False}
                     for i in range(count)]}


def _tone(rate, frequencies):
    time = np.arange(int(rate * 2.5)) / rate
    return sum(np.sin(2 * np.pi * frequency * time) for frequency in frequencies) * (0.14 / len(frequencies))


def test_gender_labels_and_edited_names_survive_recognition(tmp_path):
    rate = 16000
    male = np.concatenate([_tone(rate, (220, 440)), np.zeros(int(rate * 2.5)), _tone(rate, (220, 440))])
    female = np.concatenate([np.zeros(int(rate * 2.5)), _tone(rate, (550, 1100)), np.zeros(int(rate * 2.5))])
    male_path, female_path = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male_path, male, rate)
    sf.write(female_path, female, rate)
    result = identify_singers(_project(3), male_path, female_path)
    assert [cue["role"] for cue in result["cues"]] == ["male", "female", "male"]
    assert [cue["singer_id"] for cue in result["cues"]] == ["male-1", "female-1", "male-1"]
    result["singers"]["male-1"]["display_name"] = "阿明"
    result["singers"]["male-1"]["color"] = "#12AB34"
    result["cues"][1]["role_source"] = "manual"
    result["cues"][1]["singer_id"] = "female-1"
    again = identify_singers(result, male_path, female_path)
    assert again["singers"]["male-1"]["display_name"] == "阿明"
    assert again["singers"]["male-1"]["color"] == "#12AB34"
    assert again["cues"][1]["role_source"] == "manual"
    validate(again)
    target = tmp_path / "lyrics.ass"
    again["subtitle_style"] = {"next_line": True}
    write_ass(again, target)
    content = target.read_text(encoding="utf-8-sig")
    assert "阿明" in content
    assert content.count("女声 1") >= 2  # active line and approaching-line label


def test_experimental_voices_and_uncertain_lines(tmp_path):
    rate = 16000
    a = _tone(rate, (220, 440, 880))
    b = _tone(rate, (650, 1300, 2600))
    male = np.concatenate([a, b, a, b, np.zeros(int(rate * 2.5))])
    female = np.zeros_like(male)
    male_path, female_path = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male_path, male, rate)
    sf.write(female_path, female, rate)
    result = identify_singers(_project(5), male_path, female_path, "voices")
    assert result["cues"][0]["singer_id"] == result["cues"][2]["singer_id"]
    assert result["cues"][1]["singer_id"] == result["cues"][3]["singer_id"]
    assert result["cues"][0]["singer_id"] != result["cues"][1]["singer_id"]
    assert result["cues"][4]["role"] == "lead"
    assert "singer_id" not in result["cues"][4]
    validate(result)


def test_estimated_lyrics_do_not_create_voice_identities(tmp_path):
    rate = 16000
    male_path, female_path = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male_path, np.concatenate([_tone(rate, (220, 440)), _tone(rate, (650, 1300))]), rate)
    sf.write(female_path, np.zeros(rate * 5), rate)
    project = _project(2)
    project["cues"][1].update(role="male", role_source="auto", singer_id="male-2",
                              alignment={"estimated": True, "uncertain": True, "probability": 0})
    result = identify_singers(project, male_path, female_path, "voices")
    assert result["cues"][0]["role"] == "male"
    assert result["cues"][1]["role"] == "male"
    assert "singer_id" not in result["cues"][1]
    assert result["singer_analysis"]["assigned"] == 1


def test_reanalysis_updates_stale_auto_roles_and_marks_shared_vocals_as_duet(tmp_path):
    rate = 16000
    tone = _tone(rate, (220, 440))
    male = np.concatenate([tone, tone, np.zeros_like(tone)])
    female = np.concatenate([np.zeros_like(tone), tone, tone])
    male_path, female_path = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male_path, male, rate)
    sf.write(female_path, female, rate)
    project = _project(3)
    project["cues"][0].update(role="female", role_source="auto", singer_id="female-1")
    project["cues"][1].update(role="male", role_source="auto", singer_id="male-1")
    project["singers"] = {"male-1": {"display_name": "阿明", "color": "#12AB34"},
                          "female-1": {"display_name": "阿兰", "color": "#ABCDEF"}}
    result = identify_singers(project, male_path, female_path)
    assert [cue["role"] for cue in result["cues"]] == ["male", "duet", "female"]
    assert [cue.get("singer_id") for cue in result["cues"]] == ["male-1", None, "female-1"]
    assert result["singers"] == project["singers"]
    validate(result)


def test_reanalysis_preserves_valid_opposite_gender_overlap(tmp_path):
    rate = 16000
    project = _project(2)
    project["cues"][0].update(start=1, end=3, role="male", role_source="auto", singer_id="male-1")
    project["cues"][1].update(start=2, end=4, role="female", role_source="auto", singer_id="female-1")
    validate(project)
    male_path, female_path = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male_path, np.zeros(rate * 5), rate)
    sf.write(female_path, _tone(rate, (550, 1100)).repeat(2), rate)

    result = identify_singers(project, male_path, female_path)
    validate(result)
    assert [cue["role"] for cue in result["cues"]] == ["male", "female"]
    assert result["cues"][0]["role_score"] == 0
