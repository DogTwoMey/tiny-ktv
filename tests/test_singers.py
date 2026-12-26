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


def test_duets_require_simultaneous_voiced_frames_even_at_low_volume(tmp_path):
    rate = 16000
    tone = _tone(rate, (220,))
    first = tone.copy()
    first[len(first)//2:] = 0
    male, female = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male, np.concatenate([first, tone * .2, tone]), rate)
    sf.write(female, np.concatenate([tone - first, tone * .2, tone * .1]), rate)
    project = _project(3)
    project["cues"][0]["alignment"] = None
    result = identify_singers(project, male, female)
    assert [cue["role"] for cue in result["cues"]] == ["lead", "duet", "male"]
    assert result["singer_analysis"]["uncertain"] == 1
    validate(result)


def test_voice_clusters_use_manual_anchors_and_ignore_unusable_or_overlapping_clips(tmp_path, monkeypatch):
    from biliktv.media import singers

    rate = 16000
    tone = _tone(rate, (220, 440))
    male, female = tmp_path / "male.wav", tmp_path / "female.wav"
    sf.write(male, np.tile(tone, 7), rate)
    sf.write(female, np.zeros(7 * len(tone)), rate)
    project = _project(7)
    project["cues"][2].update(role="male", role_source="manual", singer_id="male-1")
    project["cues"][6].update(overlap_state="confirmed")
    project["singers"] = {"male-1": {"display_name": "阿明", "color": "#442211"}}
    a, b = np.eye(2)
    vectors = iter([a, a, b, b, None, None])
    monkeypatch.setattr(singers, "available_encoder", lambda _: "3dspeaker-fusion")
    monkeypatch.setattr(singers, "extract_timbre_embedding", lambda *_: next(vectors))
    result = identify_singers(project, male, female, "voices")
    assert [cue.get("singer_id") for cue in result["cues"]] == ["male-2", "male-2", "male-1", "male-1", None, None, None]
    assert result["cues"][2] == project["cues"][2]
    assert result["singers"]["male-1"] == project["singers"]["male-1"]
    assert result["singer_analysis"]["identities"] == {"male": 2, "female": 0}
    validate(result)


def test_manual_identity_calibrates_shared_stem_without_relabeling_a_conflict(tmp_path, monkeypatch):
    from biliktv.media import singers

    male, female = tmp_path / "male.wav", tmp_path / "female.wav"
    tone = _tone(16000, (250, 500))
    sf.write(male, np.zeros(4 * len(tone)), 16000)
    sf.write(female, np.tile(tone, 4), 16000)
    project = _project(4)
    project["cues"][0].update(role="male", role_source="manual", singer_id="male-1")
    monkeypatch.setattr(singers, "available_encoder", lambda _: "3dspeaker-fusion")
    monkeypatch.setattr(singers, "extract_timbre_embedding", lambda *_: np.array([0., 1.]))
    result = identify_singers(project, male, female, "voices")
    assert result["singer_analysis"]["stem_by_singer"] == {"male-1": "female"}
    assert result["singer_analysis"]["identities"] == {"male": 1, "female": 0}
    assert all(c.get("singer_id") == "male-1" and c["role"] == "male" for c in result["cues"])
    assert result["cues"][0] == project["cues"][0]
    validate(result)
    project["cues"][1].update(role="female", role_source="manual", singer_id="female-1")
    conflict = identify_singers(project, male, female, "voices")
    assert not conflict["singer_analysis"].get("stem_by_singer")
    assert conflict["singer_analysis"]["unmatched"] == 2
    assert conflict["cues"][:2] == project["cues"][:2]
    assert all(not c.get("singer_id") for c in conflict["cues"][2:])
    validate(conflict)


def test_shared_stem_duet_needs_a_better_match_than_both_manual_solos(tmp_path, monkeypatch):
    from biliktv.media import singers

    rate = 16000
    male, female = tmp_path / "male.wav", tmp_path / "female.wav"
    voice = np.tile(_tone(rate, (250, 500)), 7)
    sf.write(male, np.zeros_like(voice), rate)
    sf.write(female, voice, rate)
    project = _project(7)
    project["cues"][0].update(role="male", role_source="manual", singer_id="male-1")
    project["cues"][1].update(role="female", role_source="manual", singer_id="female-1")
    project["cues"][2].update(role="duet", role_source="manual")
    a, b, duet = np.eye(3)
    vectors = iter([a, b, duet, a, b, duet, unit_vector(a + duet)])
    monkeypatch.setattr(singers, "available_encoder", lambda _: "3dspeaker-fusion")
    monkeypatch.setattr(singers, "extract_timbre_embedding", lambda *_: next(vectors))
    result = identify_singers(project, male, female, "voices", vocals_path=female)
    assert result["cues"][:3] == project["cues"][:3]
    assert [c["role"] for c in result["cues"][3:]] == ["male", "female", "duet", "male"]
    assert not result["cues"][5].get("singer_id")
    assert result["singer_analysis"]["stem_by_singer"] == {"male-1": "female"}
    validate(result)


def test_timbre_fusion_batches_equal_windows_once_and_shares_features(tmp_path, monkeypatch):
    from biliktv.media import timbre

    chunks = timbre.voiced_windows(np.ones(3400, dtype="float32"), 1000)
    assert [len(chunk) for chunk in chunks] == [2600, 2600]
    weights = (tmp_path / "a.onnx", tmp_path / "b.onnx")
    for path in weights:
        path.touch()
    calls = []

    def features(windows, scale, window):
        calls.append(len(windows))
        return np.ones((len(windows), 258, 80))

    class Encoder:
        def run(self, outputs, inputs):
            assert inputs["audio"].shape == (2, 258, 80)
            return [np.array([[2, 0], [0, 5]])]

    monkeypatch.setattr(timbre, "_fbank", features)
    monkeypatch.setattr(timbre, "_load_onnx_session", lambda *_: (Encoder(), "audio", 1.0, "povey"))
    vec = timbre._encode_onnx_16k(chunks, weights)
    assert calls == [2]
    np.testing.assert_allclose(vec ** 2, np.repeat(timbre.FUSION_WEIGHTS, 2) / 2)


def test_returning_voice_needs_two_supporting_examples_and_a_clear_margin():
    a, b, c, d = np.eye(4)
    shifted = .6 * a + .8 * b
    returning = unit_vector(.5 * a + np.sqrt(.75) * c)
    weak = .3 * a + np.sqrt(.91) * d
    groups = cluster_embeddings(list(enumerate([a, a, shifted, returning, weak])))
    assert [[idx for idx, _ in group] for group in groups] == [[0, 1, 2, 3]]
    ambiguous = .5 * a + .5 * b + np.sqrt(.5) * c
    groups = cluster_embeddings(list(enumerate([a, a, b, b, ambiguous])))
    assert [[idx for idx, _ in group] for group in groups] == [[0, 1], [2, 3]]


def test_stem_handoff_with_crosstalk_is_not_unison():
    from biliktv.media.singers import _level, _stem_role

    a = np.repeat([.1, .04], 16000)
    b = a[::-1]
    assert _stem_role(a, b, 16000, _level(a), _level(b)) == "lead"


def test_vocal_profile_needs_sustained_periodic_audio():
    from biliktv.media.vocal_activity import vocal_profile

    assert vocal_profile(np.zeros((16000, 2)), 16000) is None
    mono = _tone(16000, (220,))[:, None]
    assert vocal_profile(mono[:4000], 16000) is None
    result = vocal_profile(mono, 16000)
    assert result.width == 0 and abs(result.pitch - 220) < 5


def test_ensemble_requires_an_adjacent_confirmation():
    from biliktv.media.vocal_activity import Profile, ensemble_lines

    solo = Profile(200., .9, 4., .11, .12)
    voices = Profile(190., .58, 5.3, .35, .15)
    profiles = dict.fromkeys(range(12), solo)
    profiles.update(dict.fromkeys([1, 8, 9, 11], voices))
    assert set(ensemble_lines(profiles, None)) == {8, 9}
    assert set(ensemble_lines(profiles, [.1] * 8 + [.91, .92, .1, .99])) == {8, 9}


def test_same_stem_registers_preserve_physical_audio_and_manual_roles(tmp_path, monkeypatch):
    from biliktv.media import singers
    from biliktv.media.vocal_activity import Profile

    rate = 16000
    male, female = tmp_path / "male.wav", tmp_path / "female.wav"
    audio = np.tile(_tone(rate, (250, 500)), 12)
    sf.write(male, np.zeros_like(audio), rate)
    sf.write(female, audio, rate)
    p = _project(12)
    a, b = np.eye(2)
    monkeypatch.setattr(singers, "available_encoder", lambda _: "3dspeaker-fusion")
    monkeypatch.setattr(singers, "overlap_scores", lambda *_: [0.] * 10 + [.92, .95])
    vectors = iter([a] * 5 + [b] * 5)
    profiles = [Profile(190., .79, 4., .1, .1)] * 5 + [Profile(420., .94, 4., .1, .1)] * 5
    profiles += [Profile(190., .62, 5., .2, .14)] * 2
    pending = iter(profiles)
    monkeypatch.setattr(singers, "extract_timbre_embedding", lambda *_: next(vectors))
    monkeypatch.setattr(singers, "vocal_profile", lambda *_: next(pending))
    result = identify_singers(p, male, female, "voices", vocals_path=female)
    assert [c["role"] for c in result["cues"]] == ["male"] * 5 + ["female"] * 5 + ["duet"] * 2
    assert result["singer_analysis"]["stem_by_singer"] == {"male-1": "female"}
    assert all("singer_id" not in c for c in result["cues"][-2:])
    validate(result)

    p["cues"][0].update(role="female", singer_id="female-1", role_source="manual")
    vectors = iter([a] * 5 + [b] * 5)
    pending = iter(profiles[1:])
    rerun = identify_singers(p, male, female, "voices", vocals_path=female)
    assert rerun["cues"][0] == p["cues"][0]
    assert not rerun["singer_analysis"].get("stem_by_singer")
    validate(rerun)


def test_overlap_model_uses_local_files_and_counts_simultaneous_frames(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import sys
    import pytest
    from biliktv.media.vocal_activity import overlap_scores

    torch = pytest.importorskip("torch")
    path = tmp_path / "sample.wav"
    sf.write(path, np.zeros(16 * 16000), 16000)
    monkeypatch.setenv("BILIKTV_M0TET_DIR", str(tmp_path))
    with sf.SoundFile(path) as stream:
        with pytest.raises(ValueError, match="M0TET"):
            overlap_scores(stream, [])
    for name in ("model.safetensors", "train_config.yaml"):
        (tmp_path / name).touch()

    class Detector:
        sr = 16000
        hop = 160

        @classmethod
        def from_pretrained(cls, folder, subfolder):
            assert folder == str(tmp_path) and subfolder is None
            return cls()

        def segment(self, x):
            scores = torch.ones(len(x) // self.hop + 1, 2)
            if len(x) > self.sr:
                scores[:, 1] = -1
            return {"voicing_logits": scores}

    monkeypatch.setitem(sys.modules, "m0tet", SimpleNamespace(M0TET=Detector))
    with sf.SoundFile(path) as stream:
        scores = overlap_scores(stream, [{"start": 0, "end": 2}, {"start": 15, "end": 16}])
    assert scores == [0., 1.]


def test_reanalyzing_audio_reuses_only_unchanged_timbre_embeddings(tmp_path, monkeypatch):
    from biliktv.media import timbre

    name = "3dspeaker-campplus"
    weight = tmp_path / "local.onnx"
    weight.write_bytes(b"a")
    monkeypatch.setattr(timbre, "model_path", lambda _: weight)
    calls = []

    def infer(chunks, weights):
        calls.append(len(chunks))
        return np.array([1., 0.])

    monkeypatch.setattr(timbre, "_encode_onnx_16k", infer)
    samples = _tone(16000, (220,)).astype(np.float32)
    first = timbre.extract_timbre_embedding(samples, 16000, name)
    first[0] = 0
    assert timbre.extract_timbre_embedding(samples.copy(), 16000, name)[0] == 1.
    assert len(calls) == 1
    samples[500] += .1
    timbre.extract_timbre_embedding(samples, 16000, name)
    weight.write_bytes(b"updated")
    timbre.extract_timbre_embedding(samples, 16000, name)
    assert len(calls) == 3


def test_uniform_vocal_texture_does_not_turn_doubling_into_new_singers():
    from biliktv.media.vocal_activity import Profile, ensemble_lines

    profiles = dict.fromkeys(range(35), Profile(300., .91, 4., .13, .1))
    assert not ensemble_lines(profiles, [.99] * len(profiles))
    profiles.update(dict.fromkeys(range(15), Profile(170., .5, 5., .31, .15)))
    profiles.update(dict.fromkeys(range(15, 35), Profile(150., .68, 4., .11, .12)))
    assert not ensemble_lines(profiles, None)


def test_equal_level_support_needs_adjacent_voices_not_an_instrumental_gap():
    from biliktv.media.vocal_activity import Profile, ensemble_lines

    steady = Profile(330., .94, 4., 0., .12)
    mixed = Profile(215., .72, 4.9, 0., .12)
    profiles = dict.fromkeys(range(12), steady)
    profiles.update(dict.fromkeys([0, 5, 6, 11], mixed))
    cues = [dict(start=i * 2, end=i * 2 + 1.5) for i in profiles]
    assert set(ensemble_lines(profiles, None, cues)) == {5, 6}
    for cue in cues[6:]:
        cue["start"] += 5
        cue["end"] += 5
    assert not ensemble_lines(profiles, None, cues)
