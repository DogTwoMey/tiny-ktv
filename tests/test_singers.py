"""Singer labels from retained gender stems, neural timbre clustering, and editable project metadata."""
import numpy as np
import soundfile as sf

from biliktv.lyrics.subtitles import validate, write_ass
from biliktv.media.singers import identify_singers
from biliktv.media.timbre import cluster_embeddings, unit_vector


def _project(count):
    return {
        "version": 1,
        "title": "角色识别",
        "language": "zh",
        "duration": count * 2.5,
        "key": 0,
        "video": "video.mp4",
        "audio": "audio.wav",
        "cues": [
            {
                "start": i * 2.5,
                "end": (i + 1) * 2.5,
                "tokens": [{"text": f"歌词{i}", "ruby": ""}],
                "reviewed": False,
            }
            for i in range(count)
        ],
    }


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
    assert {key: singer["display_name"] for key, singer in result["singers"].items()} == {"male-1": "男声", "female-1": "女声"}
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
    assert sum(line.endswith("}女声") for line in content.splitlines()) >= 2


def test_default_labels_follow_distinct_singers_per_gender(tmp_path):
    from biliktv.media.singers import _display_names

    project = _project(4)
    for cue, singer_id in zip(project["cues"], ["male-1", "female-3", "male-2", "female-3"]):
        cue.update(role=singer_id.split("-")[0], singer_id=singer_id)
    project["singers"] = {
        "male-1": {"display_name": "男声"},
        "male-2": {"display_name": "男声 2"},
        "female-3": {"display_name": "女声 3", "color": "#123456"},
    }
    names = _display_names(project, project["cues"], "voices")
    assert names["male-1"]["display_name"] == "男声 1"
    assert names["male-2"]["display_name"] == "男声 2"
    assert names["female-3"] == {"display_name": "女声", "color": "#123456"}
    target = tmp_path / "voices.ass"
    write_ass(project, target)
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    labels = [line.rsplit("}", 1)[1] for line in lines if line.startswith("Dialogue: 2,")]
    assert labels == ["男声 1", "女声", "男声 2", "女声"]
    project["singers"]["female-3"]["display_name"] = "女声 5"
    assert _display_names(project, project["cues"], "voices")["female-3"]["display_name"] == "女声 5"


def test_solo_captions_use_only_custom_names_and_keep_harmony(tmp_path):
    project = _project(3)
    project["subtitle_style"] = {"next_line": True}
    project["singers"] = {"male-1": {"display_name": "男声 1"}, "male-2": {"display_name": "男声 2"}}
    for cue in project["cues"][:2]:
        cue.update(role="male", singer_id="male-1")
    project["cues"][2]["tokens"][0]["text"] = "(啊)"
    target = tmp_path / "solo.ass"
    write_ass(project, target)
    text = target.read_text(encoding="utf-8-sig")
    assert "男声" not in text and "和声" in text
    project["singers"]["male-1"]["display_name"] = "男声"
    write_ass(project, target)
    assert "男声" not in target.read_text(encoding="utf-8-sig")
    project["singers"]["male-1"]["display_name"] = "阿明"
    write_ass(project, target)
    assert target.read_text(encoding="utf-8-sig").count("阿明") >= 3


def test_experimental_voices_and_uncertain_lines(tmp_path):
    rate = 16000
    a = _tone(rate, (220, 440, 880))
    b = _tone(rate, (650, 1300, 2600))
    male = np.concatenate([a, b, a, b, np.zeros(int(rate * 2.5))])
    female = np.zeros_like(male)
    male_path, female_path = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male_path, male, rate)
    sf.write(female_path, female, rate)
    for encoder in ("spectral", "auto"):
        result = identify_singers(_project(5), male_path, female_path, "voices", encoder=encoder)
        assert result["cues"][0]["singer_id"] == result["cues"][2]["singer_id"]
        assert result["cues"][1]["singer_id"] == result["cues"][3]["singer_id"]
        assert result["cues"][0]["singer_id"] != result["cues"][1]["singer_id"]
        assert result["cues"][4]["role"] == "lead"
        assert "singer_id" not in result["cues"][4]
        validate(result)


def test_upgma_clustering_supports_up_to_eight_singers_and_guards_solo_excursions():
    rng = np.random.default_rng(42)
    bases = [unit_vector(rng.normal(size=64)) for _ in range(6)]
    items = []
    idx = 0
    for singer, base in enumerate(bases):
        # 3 lines in verse 1 + 1 isolated return line in verse 2
        for _ in range(3):
            items.append((idx, unit_vector(base + 0.25 * unit_vector(rng.normal(size=64)))))
            idx += 1
    for singer, base in reversed(list(enumerate(bases))):
        items.append((idx, unit_vector(base + 0.75 * unit_vector(rng.normal(size=64)))))
        idx += 1

    groups = cluster_embeddings(items, distance_threshold=0.47, max_singers=8)
    assert len(groups) == 6
    assigned = {line_idx: cluster_no for cluster_no, members in enumerate(groups) for line_idx, _ in members}
    for singer in range(6):
        v1 = {assigned[singer * 3 + k] for k in range(3)}
        v2 = assigned[18 + (5 - singer)]
        assert len(v1) == 1 and v2 in v1

    # Single-singer guard: 20 main-style lines + 2 moderately shifted high-register lines stay 1 singer
    solo_base = unit_vector(np.eye(1, 32, 0).ravel())
    shifted = unit_vector(0.45 * solo_base + np.sqrt(1 - 0.45 ** 2) * np.eye(1, 32, 1).ravel())
    solo_items = [(i, solo_base) for i in range(20)] + [(20, shifted), (21, shifted)]
    solo_groups = cluster_embeddings(solo_items, distance_threshold=0.47, max_singers=8)
    assert len(solo_groups) == 1
    assert len(solo_groups[0]) == 22


def test_vocals_stem_preferred_when_opposite_gender_bleed_is_low(tmp_path, monkeypatch):
    from biliktv.media import singers

    rate = 16000
    a = _tone(rate, (220, 440))
    male_path, female_path, vocals_path = tmp_path / "male.wav", tmp_path / "female.wav", tmp_path / "vocals.wav"
    sf.write(male_path, np.zeros_like(a).repeat(2), rate)
    sf.write(female_path, np.concatenate([a, a]), rate)
    sf.write(vocals_path, np.concatenate([a * 1.5, a * 1.5]), rate)

    seen_peaks = []

    def fake_extract(samples, sample_rate, encoder, **_kwargs):
        seen_peaks.append(round(float(np.max(np.abs(samples))), 3))
        return np.array([1.0, 0.0, 0.0])

    monkeypatch.setattr(singers, "available_encoder", lambda _enc: "3dspeaker-fusion")
    monkeypatch.setattr(singers, "extract_timbre_embedding", fake_extract)
    result = identify_singers(_project(2), male_path, female_path, "voices", vocals_path=vocals_path)
    assert result["singer_analysis"]["identity_method"] == "3dspeaker-fusion-upgma"
    assert [cue["singer_id"] for cue in result["cues"]] == ["female-1", "female-1"]
    assert all(peak > 0.16 for peak in seen_peaks)
    validate(result)


def test_estimated_lyrics_do_not_create_voice_identities(tmp_path):
    rate = 16000
    male_path, female_path = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male_path, np.concatenate([_tone(rate, (220, 440)), _tone(rate, (650, 1300))]), rate)
    sf.write(female_path, np.zeros(rate * 5), rate)
    project = _project(2)
    project["cues"][1].update(
        role="male",
        role_source="auto",
        singer_id="male-2",
        alignment={"estimated": True, "uncertain": True, "probability": 0},
    )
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
    project["singers"] = {
        "male-1": {"display_name": "阿明", "color": "#12AB34"},
        "female-1": {"display_name": "阿兰", "color": "#ABCDEF"},
    }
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


def test_auto_role_names_never_duplicate_on_cluster_reorder_while_preserving_custom_names():
    from biliktv.media.singers import _display_names

    previous = {
        "cues": [
            {"singer_id": "female-1"},
            {"singer_id": "female-2"},
            {"singer_id": "female-4"},
            {"singer_id": "female-4"},
            {"singer_id": "female-5"},
            {"singer_id": "female-6"},
        ],
        "singers": {
            "female-1": {"display_name": "女声 1", "color": "#FF91C3"},
            "female-2": {"display_name": "墨清弦", "color": "#123456"},
            "female-4": {"display_name": "女声 4", "color": "#F1BE77"},
            "female-5": {"display_name": "女声 5", "color": "#FB7185"},
            "female-6": {"display_name": "女声 6", "color": "#C084FC"},
        },
    }
    # Reordered clusters: new female-6 overlaps old female-4, while new female-4 is a fresh cluster
    new_cues = [
        {"singer_id": "female-1"},
        {"singer_id": "female-3"},
        {"singer_id": "female-6"},
        {"singer_id": "female-6"},
        {"singer_id": "female-4"},
        {"singer_id": "female-5"},
    ]
    names = _display_names(previous, new_cues, "voices")
    display_list = [v["display_name"] for v in names.values()]
    assert len(display_list) == len(set(display_list))
    assert names["female-3"] == {"display_name": "墨清弦", "color": "#123456"}
    assert names["female-4"]["display_name"] == "女声 4"
    assert names["female-6"]["display_name"] == "女声 6"
    assert names["female-4"]["color"] != names["female-6"]["color"]


def test_short_identical_refrain_pair_does_not_spawn_spurious_singer_cluster():
    a = unit_vector(np.array([1.0, 0.0, 0.0, 0.0]))
    b = unit_vector(np.array([0.0, 1.0, 0.0, 0.0]))
    hook = unit_vector(np.array([0.48, 0.0, 0.87, 0.0]))
    items = [(0, a), (1, a), (2, b), (3, b), (4, hook), (5, hook)]
    meta = [("第一句甲", 3.5), ("第二句甲", 3.8), ("第一句乙", 3.4), ("第二句乙", 3.6), ("你可还记得", 1.8), ("你可还记得", 1.9)]
    groups = cluster_embeddings(items, distance_threshold=0.47, max_singers=8, line_meta=meta)
    assert len(groups) == 2

