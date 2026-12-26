import copy
import pytest
from biliktv.lyrics.alignment import apply_alignment
from biliktv.lyrics.subtitles import annotate


def reference_project(data, text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    duration = float(data["duration"])
    step = duration / max(1, len(lines))
    updated = copy.deepcopy(data)
    updated["cues"] = [
        {
            "start": round(index * step, 3),
            "end": round((index + 1) * step, 3) if index + 1 < len(lines) else duration,
            "tokens": annotate(line, data["language"]),
            "reviewed": False,
        }
        for index, line in enumerate(lines)
    ]
    return updated


def test_timing_quality_catches_gaps_and_missing_boundaries_despite_good_average():
    from biliktv.lyrics.alignment import timing_quality
    words = [{"word": c, "start": i, "end": i + .4, "probability": .9} for i, c in enumerate("春风来")]
    assert not timing_quality(words)["uncertain"]
    words[-1].update(start=14, end=14.4, probability=.1)
    assert timing_quality(words)["probability"] > .35
    assert timing_quality(words)["uncertain"]
    words[-1].update(start=2, end=2, probability=.9)
    assert timing_quality(words)["uncertain"]
    assert timing_quality([])["uncertain"]


@pytest.mark.parametrize("retry_probability,repairs", [(.95, 1), (.2, 0)])
def test_tail_repair_requires_local_acoustic_support(monkeypatch, retry_probability, repairs):
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import repair_trailing_outliers
    whisper = pytest.importorskip("whisper")
    words = [{"word": c, "start": a, "end": b, "probability": p}
             for c, a, b, p in [("春", 1, 1.4, .9), ("风", 1.4, 1.8, .9), ("来", 14, 14.4, .1)]]
    segments = [{"text": "春风来", "start": 1, "end": 14.4, "words": words}]
    before = copy.deepcopy(segments)
    monkeypatch.setattr(whisper, "load_audio", lambda _: np.zeros(16000 * 20))
    def align(audio, text, **options):
        assert len(audio) == int((3.8 - .5) * 16000)
        assert text == "春风来" and options["language"] == "zh"
        retry = copy.deepcopy(segments)
        retry[0]["words"][-1].update(start=1.3, end=1.7, probability=retry_probability)
        return SimpleNamespace(to_dict=lambda: {"segments": retry})
    result, count = repair_trailing_outliers(SimpleNamespace(align=align), "fixture.wav", segments, "zh")
    assert count == repairs and segments == before
    assert result[0]["words"][:2] == words[:2]
    assert result[0]["end"] == (2.2 if repairs else 14.4)


def project():
    return {"version": 1, "title": "Alignment", "language": "zh", "duration": 15,
            "key": 0, "video": "video.mp4", "audio": "audio.wav", "reference": None,
            "cues": [{"start": 0, "end": 15, "tokens": [{"text": "旧识别", "ruby": ""}], "reviewed": True}]}


@pytest.mark.parametrize("bpm", [72, 96, 120, 137, 160, 180])
def test_tempo_from_onset_strength(bpm):
    import numpy as np
    from biliktv.lyrics.alignment import _onset_bpm

    features = np.zeros(2400)
    features[np.rint(np.arange(.3, 24, 60 / bpm) * 100).astype(int)] = 1
    assert _onset_bpm(features, 100) == pytest.approx(bpm, abs=.5)
    assert _onset_bpm(features[:200], 100) is None
    assert _onset_bpm(np.zeros_like(features), 100) is None


def test_alignment_detects_source_tempo_once_and_keeps_mix(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment
    from biliktv.lyrics.subtitles import load_project, save_project

    from biliktv.core.config import Runner
    from biliktv.media.production import MixSettings, _write_click

    data = project()
    data.update(stems={"instrumental": "backing.wav", "vocals": "voice.wav"},
                mix_settings={"bpm": 80, "tempo": .75, "quality": "standard"})
    (tmp_path / "voice.wav").touch()
    _write_click(tmp_path / "backing.wav", data["duration"], MixSettings(bpm=137, quality="standard"), Runner())
    monkeypatch.setattr(alignment, "_align_region", lambda draft, *args, **kwargs: draft)
    result = alignment.align_project(data, tmp_path)
    assert result["bpm"] == pytest.approx(137, abs=.5)
    assert result["mix_settings"] == data["mix_settings"] and "bpm" not in data
    path = tmp_path / "project.json"
    save_project(path, result)
    monkeypatch.setattr(alignment, "_audio_bpm", lambda *_: pytest.fail("cached tempo was recomputed"))
    assert alignment.align_project(load_project(path), tmp_path)["bpm"] == result["bpm"]


def test_alignment_prefers_confirmed_grid_and_tolerates_unreadable_audio(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment

    data = project()
    (tmp_path / "review.wav").touch()
    monkeypatch.setattr(alignment, "_align_region", lambda draft, *args, **kwargs: draft)
    assert "bpm" not in alignment.align_project(data, tmp_path)
    data["harmony"] = {"analysis": {
        "structure": {"beats": [0, .2, .7, 1.2, 1.7, 15]},
        "structure_correction": {"confirmed": True, "beats": [0, .2, .8, 1.4, 2, 15], "bars": [], "meter_sections": []},
    }}
    assert alignment.align_project(data, tmp_path)["bpm"] == 100


@pytest.mark.parametrize("bpm", [39.9, 240.1, True, "120", float("nan"), float("inf")])
def test_invalid_project_bpm_rejected(bpm):
    from biliktv.lyrics.subtitles import validate

    with pytest.raises(ValueError, match="BPM"):
        validate({**project(), "bpm": bpm})


def test_alignment_uses_audio_boundaries_and_preserves_reference_lines():
    data = reference_project(project(), "晨光\n照着远方\n晨光")
    before = copy.deepcopy(data)
    segments = [{"text": " " + line, "start": a, "end": b, "words": []}
                for line, a, b in [("晨光", 3, 4), ("照着远方", 5, 7), ("晨光", 10, 12)]]
    result = apply_alignment(data, segments)
    assert [(c["start"], c["end"]) for c in result["cues"]] == [(3, 4), (5, 7), (10, 12)]
    assert all(not c["reviewed"] for c in result["cues"])
    assert data == before
    with pytest.raises(ValueError):
        apply_alignment(data, segments[:-1])
    segments[0]["text"] = "不同版本"
    with pytest.raises(ValueError):
        apply_alignment(data, segments)


@pytest.mark.parametrize("trusted,probability,matched,collapsed", [
    (False, .293, False, False), (True, .293, True, False), (True, .05, False, False), (True, .293, False, True)])
def test_trusted_master_retains_lower_confidence_acoustic_boundaries(trusted, probability, matched, collapsed):
    text = "输赢都潋滟"
    data = reference_project(project(), text)
    data["reference"] = {"text": text, "sources": [], "reviewed": trusted}
    segment = {"text": text, "start": 5, "end": 7, "words": [
        {"word": char, "start": 5 + i * .4, "end": 5 + (i + 1) * .4, "probability": probability}
        for i, char in enumerate(text)]}
    if collapsed:
        for word in segment["words"][2:]:
            word["end"] = word["start"]
    cue = apply_alignment(data, [segment])["cues"][0]
    assert bool(cue["alignment"].get("estimated")) is not matched
    assert cue["alignment"]["uncertain"] and not cue["reviewed"]
    if matched:
        assert (cue["start"], cue["end"]) == (5, 7)
        assert len(cue["words"]) == 5


def test_partial_alignment_preserves_lyrics_and_valid_anchors():
    from biliktv.lyrics.subtitles import cue_text, validate
    data = reference_project(project(), "晨光\n照着远方\n春风\n归来\n晨光")
    segments = [{"text": cue_text(c), "start": a, "end": b, "words": []}
                for c, (a, b) in zip(data["cues"], [(0, 0), (3, 5), (5, 5), (8, 10), (15, 15)])]
    result = apply_alignment(data, segments)
    assert [cue_text(c) for c in result["cues"]] == [cue_text(c) for c in data["cues"]]
    assert [(c["start"], c["end"]) for c in result["cues"]] == [(0, 3), (3, 5), (5, 8), (8, 10), (10, 15)]
    assert [bool(c["alignment"].get("estimated")) for c in result["cues"]] == [True, False, True, False, True]
    validate(result, reviewed=True)


@pytest.mark.parametrize("timings", [[(0, 0), (0, 0)], [(2, 4), (3, 5)], [(14, 20), (20, 20)]])
def test_unusable_model_boundaries_produce_ordered_review_draft(timings):
    from biliktv.lyrics.subtitles import cue_text, validate
    data = reference_project(project(), "晨光\n春风")
    result = apply_alignment(data, [{"text": cue_text(c), "start": a, "end": b, "words": []}
                                    for c, (a, b) in zip(data["cues"], timings)])
    validate(result)
    assert any(c["alignment"].get("estimated") for c in result["cues"])
    assert all(not c["reviewed"] for c in result["cues"])


@pytest.mark.parametrize("retry_fails", [False, True])
def test_alignment_retries_collapsed_pass_without_losing_lyrics(retry_fails):
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import align_with_retry
    data = reference_project(project(), "晨光\n春风")
    calls = []
    def align(source, text, **options):
        calls.append(options["token_step"])
        assert text == "晨光\n春风"
        if len(calls) == 2 and retry_fails:
            return None
        end = 4 if len(calls) == 2 else 3
        segments = [{"text": "晨光", "start": 3, "end": end, "words": []},
                    {"text": "春风", "start": 8, "end": 10, "words": []}]
        return SimpleNamespace(to_dict=lambda: {"segments": segments})
    segments, step = align_with_retry(SimpleNamespace(align=align), "fixture.wav", data)
    assert calls == [400, 100]
    assert step == (400 if retry_fails else 100)
    assert bool(apply_alignment(data, segments)["cues"][0]["alignment"].get("estimated")) == retry_fails


@pytest.mark.parametrize("tail, end, accepted", [("ー", 2.0, True), ("ト", 2.0, False), ("ー", 2.2, False)])
def test_clipped_final_character_retries_with_silence_only_within_audio(tmp_path, monkeypatch, tail, end, accepted):
    import sys
    from types import SimpleNamespace
    import numpy as np
    from biliktv.lyrics.alignment import align_with_retry

    audio = np.ones(32000, dtype=np.float32)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: audio))
    source = tmp_path / "clip.wav"
    source.touch()
    data = reference_project({**project(), "duration": 2, "language": "ja"}, "コー")
    calls = []

    def align(clip, text, **options):
        assert isinstance(clip, np.ndarray)
        padded = len(clip) > len(audio)
        calls.append((options["token_step"], padded))
        if padded:
            assert np.array_equal(clip[:len(audio)], audio) and not clip[len(audio):].any()
        last = tail if padded else "コ"
        stop = end if padded else 2.0
        words = [{"word": "コ", "start": 1.4, "end": 1.9, "probability": .9},
                 {"word": last, "start": 1.9 if padded else 2.0, "end": stop, "probability": .8 if padded else 0}]
        segment = {"text": "コ" + last, "start": 1.4, "end": stop, "words": words}
        return SimpleNamespace(to_dict=lambda: {"segments": [segment]})

    model = SimpleNamespace(align=align)
    if accepted:
        segments, _ = align_with_retry(model, source, data)
        assert apply_alignment(data, segments)["cues"][0]["words"][-1]["text"] == tail
    else:
        with pytest.raises(ValueError, match="对齐失败"):
            align_with_retry(model, source, data)
    assert calls == [(400, False), (100, False), (100, True)]


def test_alignment_serializes_native_model_scalars(tmp_path):
    import numpy as np
    from biliktv.lyrics.subtitles import save_project, load_project
    data = reference_project(project(), "晨光")
    result = apply_alignment(data, [{"text": " 晨光", "start": np.float64(3), "end": np.float64(4),
        "words": [{"word": "晨光", "start": np.float64(3), "end": np.float64(4), "probability": np.float64(.1)}]}])
    save_project(tmp_path / "aligned.json", result)
    assert load_project(tmp_path / "aligned.json")["cues"][0]["alignment"]["uncertain"] is True


@pytest.mark.parametrize("stem", ["male", "female"])
def test_local_alignment_uses_singer_stem_and_leaves_other_lyrics_unchanged(tmp_path, monkeypatch, stem):
    from biliktv.lyrics import alignment
    data = reference_project(project(), "晨光\n春风\n归来")
    for cue, bounds in zip(data["cues"], [(1, 3), (5, 7), (10, 12)]):
        cue.update(start=bounds[0], end=bounds[1], role="male", reviewed=True)
    data["stems"] = {stem: f"{stem}.wav"}
    data["cues"][1]["singer_id"] = "male-1"
    if stem != "male":
        data["singer_analysis"] = {"stem_by_singer": {"male-1": stem}}
    data["practice_bookmarks"] = [{"id": "after", "name": "尾句", "start": 10, "end": 12,
                                   "rate": 1, "repeats": 2, "count_in": 0, "bpm": 120, "rest": 0}]
    (tmp_path / f"{stem}.wav").touch()
    before = copy.deepcopy(data)
    calls = []
    class Runner:
        def check(self): pass
        def ffmpeg(self, *args):
            calls.append(args)
            args[-1].touch()
    def align_region(draft, folder, runner, progress, *, source, separated):
        assert separated and source.name == "clip-0.wav"
        assert draft["duration"] == 5 and "practice_bookmarks" not in draft
        assert len(draft["cues"]) == 1
        cue = draft["cues"][0]
        assert cue["start"] == 1.5
        cue.update(start=1.6, end=3.2, words=[{"text": "春风", "start": 1.6, "end": 3.2}], word_timing_source="aligned")
        return draft
    monkeypatch.setattr(alignment, "_align_region", align_region)
    result = alignment.align_project(data, tmp_path, Runner(), indices=[1])
    assert calls[0][1] == tmp_path / f"{stem}.wav"
    assert result["practice_bookmarks"] == before["practice_bookmarks"]
    assert result["cues"][1]["start"] == 5.1
    assert result["cues"][1]["words"][0]["end"] == 6.7
    assert result["cues"][0] == before["cues"][0] and result["cues"][2] == before["cues"][2]
    assert data == before


def test_alignment_reclassifies_auto_singers_at_new_lyric_times(tmp_path, monkeypatch):
    import numpy as np
    import soundfile as sf
    from biliktv.lyrics import alignment
    data = reference_project(project(), "晨光\n春风")
    data["duration"] = 10
    for cue, start in zip(data["cues"], (0, 2)):
        cue.update(start=start, end=start + 2, role="lead", role_source="auto")
    data.update(singer_mode="gender", stems={"vocals": "vocals.wav", "male": "male.wav", "female": "female.wav"})
    (tmp_path / "vocals.wav").touch()
    rate = 16000
    male = np.zeros(rate * 10)
    female = np.zeros(rate * 10)
    for signal, start in ((male, 4), (female, 6)):
        time = np.arange(rate * 2) / rate
        signal[start * rate:(start + 2) * rate] = .1 * np.sin(2 * np.pi * 220 * time)
    sf.write(tmp_path / "male.wav", male, rate)
    sf.write(tmp_path / "female.wav", female, rate)
    class Runner:
        def check(self): pass
    def align_region(draft, folder, runner, progress, *, source, separated):
        assert source.name == "vocals.wav" and separated
        for cue, start in zip(draft["cues"], (4, 6)):
            cue.update(start=start, end=start + 2)
        return draft
    monkeypatch.setattr(alignment, "_align_region", align_region)
    result = alignment.align_project(data, tmp_path, Runner())
    assert [cue["role"] for cue in result["cues"]] == ["male", "female"]
    assert [cue["singer_id"] for cue in result["cues"]] == ["male-1", "female-1"]


def test_alignment_regions_split_around_untouched_lyrics_and_support_overlap():
    from biliktv.lyrics.alignment import alignment_regions
    data = reference_project(project(), "晨光\n春风\n归来")
    assert [region["indices"] for region in alignment_regions(data, [0, 2])] == [[0], [2]]
    data["cues"][0].update(role="male", start=1, end=4)
    data["cues"][1].update(role="female", start=2, end=5)
    regions = alignment_regions(data)
    assert {region["role"] for region in regions} == {"lead", "male", "female"}
    assert alignment_regions(data, role="female")[0]["indices"] == [1]
    for indices in ([], [-1], [True], [10]):
        with pytest.raises(ValueError): alignment_regions(data, indices)


def test_adjacent_auto_aligned_roles_share_one_gap_boundary():
    from biliktv.lyrics.alignment import alignment_regions

    data = reference_project(project(), "春风\n归来")
    data["cues"][0].update(start=2, end=4, role="duet")
    data["cues"][1].update(start=5, end=7, role="female")
    regions = {region["role"]: region for region in alignment_regions(data)}

    assert regions["duet"]["end"] == 4.5
    assert regions["female"]["start"] == 4.5


def test_adjacent_role_alignment_can_fill_both_regions_without_overlap(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment
    from biliktv.lyrics.subtitles import validate

    data = reference_project(project(), "春风\n归来")
    data["cues"][0].update(start=2, end=4, role="duet")
    data["cues"][1].update(start=5, end=7, role="female")
    data["stems"] = {"vocals": "vocals.wav"}
    (tmp_path / "vocals.wav").touch()

    class Runner:
        def check(self): pass
        def ffmpeg(self, *args): args[-1].touch()

    def fill_region(draft, *_args, **_kwargs):
        draft["cues"][0].update(start=0, end=draft["duration"])
        return draft

    monkeypatch.setattr(alignment, "_align_region", fill_region)
    result = alignment.align_project(data, tmp_path, Runner())
    validate(result)
    assert [(cue["start"], cue["end"]) for cue in result["cues"]] == [(0, 4.5), (4.5, 15)]


@pytest.mark.parametrize("retry_fails", [False, True])
def test_missing_lines_retry_between_reliable_anchors(monkeypatch, retry_fails):
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics import alignment
    from biliktv.lyrics.subtitles import cue_text

    data = reference_project(project(), "晨光\n只说给你呢\n你可还记得\n归来")
    segments = [{"text": cue_text(cue), "start": start, "end": end, "words": []}
                for cue, (start, end) in zip(data["cues"], [(1, 3), (3, 3), (3, 3), (11, 13)])]
    before = copy.deepcopy(segments)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.zeros(15 * 16000)))
    calls = []

    def align(clip, text, **options):
        calls.append(text)
        assert len(clip) == 8 * 16000
        assert options["token_step"] == 100
        if retry_fails:
            return None
        assert text == "只说给你呢\n你可还记得"
        return SimpleNamespace(to_dict=lambda: {"segments": [
            {"text": "只说给你呢", "start": 4, "end": 5, "words": [
                {"word": "只说给你呢", "start": 4, "end": 5, "probability": .8}]},
            {"text": "你可还记得", "start": 5.5, "end": 7, "words": [
                {"word": "你可还记得", "start": 5.5, "end": 7, "probability": .9}]}]})

    repaired, count = alignment.repair_missing_segments(SimpleNamespace(align=align), "source.wav", data, segments)
    result = apply_alignment(data, repaired)
    assert count == (0 if retry_fails else 2)
    assert bool(result["cues"][1]["alignment"].get("estimated")) == retry_fails
    if not retry_fails:
        assert [(cue["start"], cue["end"]) for cue in result["cues"][1:3]] == [(7, 8), (8.5, 10)]
    assert repaired[0] == before[0] and repaired[-1] == before[-1]
    assert segments == before


def test_missing_line_character_retry_keeps_collapsed_words_flagged(monkeypatch):
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics import alignment

    data = reference_project(project(), "晨光\n虎虎生威\n归来")
    segments = [{"text": text, "start": start, "end": end, "words": []}
                for text, start, end in [("晨光", 1, 3), ("虎虎生威", 3, 3), ("归来", 7, 9)]]
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.zeros(15 * 16000)))
    calls = []

    def align(clip, text, **options):
        calls.append(text)
        if len(calls) == 1:
            return None
        assert text == "虎\n虎\n生\n威"
        return SimpleNamespace(to_dict=lambda: {"segments": [
            {"start": start, "end": end, "words": [
                {"word": char, "start": start, "end": end, "probability": .8}]}
            for char, start, end in [("虎", .5, 1), ("虎", 1, 1), ("生", 1, 1), ("威", 1.5, 2)]]})

    repaired, count = alignment.repair_missing_segments(SimpleNamespace(align=align), "source.wav", data, segments)
    cue = apply_alignment(data, repaired)["cues"][1]
    assert count == 1 and len(calls) == 2
    assert (cue["start"], cue["end"]) == (3.5, 5)
    assert cue["alignment"]["uncertain"] and not cue["alignment"].get("estimated")
    assert "words" not in cue


def test_missing_line_retry_propagates_gpu_failure(monkeypatch):
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics import alignment

    data = reference_project(project(), "晨光")
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.zeros(15 * 16000)))

    def align(*args, **options):
        raise RuntimeError("CUDA out of memory")

    with pytest.raises(RuntimeError, match="CUDA"):
        alignment.repair_missing_segments(SimpleNamespace(align=align), "source.wav", data,
                                          [{"text": "晨光", "start": 0, "end": 0, "words": []}])


def test_trusted_retry_realigns_neighbor_that_clipped_the_missing_phrase(monkeypatch):
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics import alignment

    data = reference_project(project(), "晨光\n春风\n归来\n晚风")
    data["reference"] = {"text": "晨光\n春风\n归来\n晚风", "sources": [], "reviewed": True}
    segments = [{"text": text, "start": start, "end": end, "words": []}
                for text, start, end in [("晨光", 1, 3), ("春风", 3, 3), ("归来", 7, 9), ("晚风", 12, 14)]]
    before = copy.deepcopy(segments)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.zeros(15 * 16000)))
    calls = []

    def align(clip, text, **options):
        calls.append(text)
        if text in ("春风", "春\n风"):
            return None
        assert text == "晨光\n春风\n归来\n晚风" and len(clip) == 15 * 16000
        return SimpleNamespace(to_dict=lambda: {"segments": [
            {"text": text, "start": start, "end": end, "words": []}
            for text, start, end in [("晨光", 1, 3), ("春风", 8, 10), ("归来", 10.5, 12), ("晚风", 12.5, 14.5)]]})

    repaired, count = alignment.repair_missing_segments(SimpleNamespace(align=align), "source.wav", data, segments)
    assert count == 1 and len(calls) == 3
    assert (repaired[1]["start"], repaired[1]["end"]) == (8, 10)
    assert repaired[2]["start"] == 10.5
    assert repaired[3] == before[3]
    assert segments == before


@pytest.mark.parametrize("boundary", ["auto", "manual", "selected"])
def test_full_trusted_retry_uses_context_across_automatic_role_boundaries(tmp_path, monkeypatch, boundary):
    from types import SimpleNamespace
    from biliktv.lyrics import alignment

    data = reference_project(project(), "晨光\n春风\n归来")
    data["reference"] = {"text": "晨光\n春风\n归来", "sources": [], "reviewed": True}
    for cue, (start, end) in zip(data["cues"], [(1, 3), (3, 7), (7, 9)]):
        cue.update(start=start, end=end)
    for index in (0, 2):
        data["cues"][index].update(role="female", role_source="auto")
    if boundary == "manual":
        data["cues"][0]["role_source"] = "manual"
    data["cues"][1]["alignment"] = {"estimated": True, "uncertain": True, "probability": 0}
    data["stems"] = {"vocals": "vocals.wav"}
    (tmp_path / "vocals.wav").touch()
    calls = []

    def align_region(draft, folder, runner, progress, *, source, separated):
        calls.append([cue["tokens"][0]["text"] for cue in draft["cues"]])
        assert separated
        return draft

    monkeypatch.setattr(alignment, "_align_region", align_region)
    runner = SimpleNamespace(check=lambda: None, ffmpeg=lambda *args: args[-1].touch())
    alignment.align_project(data, tmp_path, runner, indices=[1] if boundary == "selected" else None)
    assert calls == ([["晨光", "春风", "归来"]] if boundary == "auto" else
                     [["春风"]] if boundary == "selected" else [["春风"], ["晨光"], ["归来"]])


def test_estimated_harmony_uses_gaps_and_selected_harmony_can_overlap_lead():
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import align_project_cues, alignment_regions
    from biliktv.lyrics.subtitles import cue_text, validate

    data = reference_project(
        project(),
        "进土壤 长成了愿望和新故乡\n(Bora sana, Bora sana)\n我的朋友\n有没有 成为期待的英雄模样\n(Nzuri Sana)",
    )
    data["duration"] = 50.0
    data["reference"] = {"text": "\n".join(cue_text(c) for c in data["cues"]), "sources": [], "reviewed": True}

    calls = []

    def fake_align(source_or_clip, text, **options):
        calls.append(text)
        assert "(Bora sana, Bora sana)" not in text
        assert "(Nzuri Sana)" not in text
        if "进土壤" in text:
            return SimpleNamespace(
                to_dict=lambda: {
                    "segments": [
                        {
                            "text": "进土壤 长成了愿望和新故乡",
                            "start": 20.6,
                            "end": 24.72,
                            "words": [{"word": ch, "start": round(20.6 + i * 0.3, 3), "end": round(20.9 + i * 0.3, 3), "probability": 0.95}
                                      for i, ch in enumerate("进土壤长成了愿望和新故乡")],
                        },
                        {
                            "text": "我的朋友",
                            "start": 25.42,
                            "end": 26.9,
                            "words": [{"word": ch, "start": round(25.42 + i * 0.3, 3), "end": round(25.72 + i * 0.3, 3), "probability": 0.92}
                                      for i, ch in enumerate("我的朋友")],
                        },
                        {
                            "text": "有没有 成为期待的英雄模样",
                            "start": 31.04,
                            "end": 35.06,
                            "words": [{"word": ch, "start": round(31.04 + i * 0.3, 3), "end": round(31.34 + i * 0.3, 3), "probability": 0.94}
                                      for i, ch in enumerate("有没有成为期待的英雄模样")],
                        },
                    ]
                }
            )
        return None

    import sys
    import numpy as np
    monkeypatch_whisper = SimpleNamespace(load_audio=lambda _: np.zeros(50 * 16000, dtype=np.float32))
    old_whisper = sys.modules.get("whisper")
    sys.modules["whisper"] = monkeypatch_whisper
    try:
        aligned, stats = align_project_cues(SimpleNamespace(align=fake_align), "vocals.wav", data)
    finally:
        if old_whisper is None:
            sys.modules.pop("whisper", None)
        else:
            sys.modules["whisper"] = old_whisper

    validate(aligned)
    assert stats["harmony_isolated"] == 2
    assert (aligned["cues"][0]["start"], aligned["cues"][0]["end"]) == (20.6, 24.72)
    assert (aligned["cues"][1]["start"], aligned["cues"][1]["end"]) == (24.72, 25.42)
    assert aligned["cues"][1]["alignment"]["estimated"] is True
    assert (aligned["cues"][2]["start"], aligned["cues"][2]["end"]) == (25.42, 26.9)
    assert aligned["cues"][4]["start"] == 35.06
    assert aligned["cues"][4]["end"] <= 37.5

    aligned["cues"][0].update(role="female", role_source="manual")
    aligned["cues"][1].update(role="male", role_source="manual")
    aligned["cues"][2].update(role="female", role_source="manual")
    reg = alignment_regions(aligned, indices=[1])
    assert len(reg) == 1
    assert reg[0]["start"] >= 20.6 and 25.42 < reg[0]["end"] <= 26.9


def test_harmony_acoustic_disappearance_for_simultaneous_and_interlude_vocals():
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import align_project_cues
    from biliktv.lyrics.subtitles import cue_text, validate

    data = reference_project(
        project(),
        "进土壤 长成了愿望和新故乡\n(Bora sana, Bora sana)\n我的朋友\n期待的模样\n(Nzuri Sana)\n风 绕啊绕",
    )
    data["duration"] = 50.0
    data["reference"] = {"text": "\n".join(cue_text(c) for c in data["cues"]), "sources": [], "reviewed": True}

    def fake_align(source_or_clip, text, **options):
        if "进土壤" in text:
            return SimpleNamespace(
                to_dict=lambda: {
                    "segments": [
                        {
                            "text": "进土壤 长成了愿望和新故乡",
                            "start": 20.46,
                            "end": 24.72,
                            "words": [{"word": ch, "start": round(20.46 + i * 0.3, 3), "end": round(20.76 + i * 0.3, 3), "probability": 0.95}
                                      for i, ch in enumerate("进土壤长成了愿望和新故乡")],
                        },
                        {
                            "text": "我的朋友",
                            "start": 25.2,
                            "end": 26.6,
                            "words": [{"word": ch, "start": round(25.2 + i * 0.3, 3), "end": round(25.5 + i * 0.3, 3), "probability": 0.92}
                                      for i, ch in enumerate("我的朋友")],
                        },
                        {
                            "text": "期待的模样",
                            "start": 35.24,
                            "end": 36.04,
                            "words": [{"word": ch, "start": round(35.24 + i * 0.15, 3), "end": round(35.39 + i * 0.15, 3), "probability": 0.93}
                                      for i, ch in enumerate("期待的模样")],
                        },
                        {
                            "text": "风 绕啊绕",
                            "start": 42.56,
                            "end": 46.2,
                            "words": [{"word": ch, "start": round(42.56 + i * 0.5, 3), "end": round(43.06 + i * 0.5, 3), "probability": 0.91}
                                      for i, ch in enumerate("风绕啊绕")],
                        },
                    ]
                }
            )
        return None

    sr = 16000
    wav = np.zeros(50 * sr, dtype=np.float32)
    t = np.arange(50 * sr, dtype=np.float32) / sr
    tone = 0.14 * np.sin(2 * np.pi * 260 * t)
    # Lead + simultaneous Bora sana tail continuing until 25.08s (before 25.20s)
    wav[int(20.46 * sr):int(25.08 * sr)] = tone[int(20.46 * sr):int(25.08 * sr)]
    wav[int(25.20 * sr):int(26.60 * sr)] = tone[int(25.20 * sr):int(26.60 * sr)]
    # Lead + Swahili chant Nzuri Sana continuing from 36.04s until 39.48s, followed by a clear silence valley [39.48, 40.30]
    wav[int(35.24 * sr):int(39.48 * sr)] = tone[int(35.24 * sr):int(39.48 * sr)]
    wav[int(40.30 * sr):int(46.20 * sr)] = tone[int(40.30 * sr):int(46.20 * sr)]

    monkeypatch_whisper = SimpleNamespace(load_audio=lambda _: wav)
    old_whisper = sys.modules.get("whisper")
    sys.modules["whisper"] = monkeypatch_whisper
    try:
        aligned, _ = align_project_cues(SimpleNamespace(align=fake_align), "vocals.wav", data)
    finally:
        if old_whisper is None:
            sys.modules.pop("whisper", None)
        else:
            sys.modules["whisper"] = old_whisper

    validate(aligned)
    # Regular Cue #0 stays untouched while simultaneous harmony overlaps its tail and disappears right around 25.08s
    assert (aligned["cues"][0]["start"], aligned["cues"][0]["end"]) == (20.46, 24.72)
    bora = aligned["cues"][1]
    assert 22.0 <= bora["start"] < 24.72
    assert 25.0 <= bora["end"] <= 25.16
    assert not bora["alignment"].get("estimated")
    # Post-line Swahili chant Nzuri Sana disappears at the 39.48s silence valley instead of cutting off at 37.6s
    nzuri = aligned["cues"][4]
    assert nzuri["start"] == 36.04
    assert 39.4 <= nzuri["end"] <= 39.56
    assert not nzuri["alignment"].get("estimated")


def test_backing_stem_times_sung_words_across_lead_onset(monkeypatch):
    import sys
    from types import SimpleNamespace
    import numpy as np
    from biliktv.lyrics.alignment import align_project_cues
    from biliktv.lyrics.subtitles import cue_text, validate

    data = reference_project(project(), "春风\n【和声】（回声）\n明天")
    vocals = np.full(15 * 16000, .2, dtype=np.float32)
    backing = np.zeros_like(vocals)
    backing[3 * 16000:5 * 16000] = .1
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(
        load_audio=lambda path: backing if path == "backing.wav" else vocals
    ))

    def segment(text, start):
        return {"text": text, "start": start, "end": start + 2, "words": [
            {"word": ch, "start": start + i, "end": start + i + 1, "probability": .9}
            for i, ch in enumerate(text)
        ]}

    def align(clip, text, **kwargs):
        if isinstance(clip, str):
            assert text == "春风\n明天"
            segments = [segment("春风", 1), segment("明天", 4)]
        else:
            assert text == "回\n声" and kwargs["original_split"] and np.max(clip) == pytest.approx(.1)
            segments = [segment("回声", 0)]
        return SimpleNamespace(to_dict=lambda: {"segments": segments})

    result, stats = align_project_cues(SimpleNamespace(align=align), "vocals.wav", data, harmony_source="backing.wav")
    validate(result)
    left, echo, right = result["cues"]
    assert stats["harmony_words_aligned"] == 1
    assert (echo["start"], echo["end"]) == (3, 5)
    assert [w["text"] for w in echo["words"]] == ["【和声】（回", "声）"]
    assert cue_text(echo) == cue_text(data["cues"][1])
    assert left["end"] == 3 and right["start"] == 4
    assert right["words"][0] == {"text": "明", "start": 4, "end": 5}


def test_joint_fallback_preserves_lead_boundaries_words_and_manual_blocks(monkeypatch):
    import sys
    from types import SimpleNamespace
    import numpy as np
    from biliktv.lyrics.alignment import _align_harmony_runs
    from biliktv.lyrics.subtitles import place_harmony_cues_in_gaps, validate

    data = reference_project({**project(), "language": "en"}, "one\n(echo)\ntwo")
    left, _, right = data["cues"]
    left.update(start=1, end=2)
    right.update(start=2.2, end=5, words=[{"text": "two", "start": 2.2, "end": 5}],
                 timing_blocks=[{"text": "t", "start": 2.2, "end": 3}, {"text": "wo", "start": 3, "end": 5}],
                 word_timing_source="manual", reviewed=True)
    primary = [left, right]
    before = copy.deepcopy(primary)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.ones(15 * 16000)))

    def align(clip, text, **kwargs):
        assert text == "echo\ntwo"
        segments = [{"start": a, "end": b, "words": [{"word": word, "start": a, "end": b, "probability": .9}]}
                    for word, a, b in [("echo", 0, 1), ("two", 1, 3)]]
        return SimpleNamespace(to_dict=lambda: {"segments": segments})

    flags = [False, True, False]
    overrides = _align_harmony_runs(SimpleNamespace(align=align), "vocals.wav", data, primary, flags, np.zeros(16000))
    assert primary == before
    merged = place_harmony_cues_in_gaps(primary, data["cues"], flags, 15, "en", overrides)
    validate({**data, "cues": merged})
    assert merged[1]["end"] == 3 > merged[2]["start"]
    assert merged[1]["words"] == [{"text": "(echo)", "start": 2, "end": 3}]
    assert merged[2] == before[1]


def test_lead_entry_refinement_needs_backing_only_prefix_and_complete_words():
    import numpy as np
    from biliktv.lyrics.alignment import _refine_lead_entries

    lead = {"text": "hi there", "start": 0, "end": 2, "words": [
        {"word": "hi", "start": 0, "end": 1, "probability": .9},
        {"word": "there", "start": 1, "end": 2, "probability": .9},
    ]}
    mix = np.full(32000, .2)
    backing = np.zeros_like(mix)
    backing[:9600] = .2
    for track in (backing * .1, np.zeros_like(backing), mix):
        segments = [copy.deepcopy(lead)]
        assert not _refine_lead_entries(segments, [True, False], mix, track, "en")
        assert segments == [lead]
    segments = [copy.deepcopy(lead)]
    assert _refine_lead_entries(segments, [True, False], mix, backing * .6, "en") == 1
    assert segments[0]["start"] == segments[0]["words"][0]["start"] == .6
    assert segments[0]["words"][1] == lead["words"][1]


@pytest.mark.parametrize("fail", [True, False])
def test_cached_backing_separation_is_temporary_and_optional(tmp_path, monkeypatch, fail):
    from pathlib import Path
    from biliktv.lyrics import alignment
    from biliktv.core.models import sha256

    data = reference_project(project(), "晨光\n（回声）\n春风")
    (tmp_path / "vocals.wav").touch()
    weight = tmp_path / "model"
    weight.write_bytes(b"test")
    monkeypatch.setattr(alignment, "model_path", lambda _: weight)
    monkeypatch.setitem(alignment.CATALOG, "karaoke", {"files": [("model", "", 4, sha256(weight))]})
    calls = []

    class Runner:
        def check(self): pass
        def run(self, command, **kwargs):
            calls.append(command)
            assert "backing" in command
            if fail:
                raise RuntimeError("unavailable")
            folder = Path(command[command.index("backing") - 1])
            (folder / "harmony.wav").touch()

    def align_region(draft, *args, source, harmony_source=None, **kwargs):
        assert source == tmp_path / "vocals.wav"
        assert harmony_source is None if fail else harmony_source.is_file()
        return draft

    monkeypatch.setattr(alignment, "_align_region", align_region)
    alignment.align_project(data, tmp_path, Runner())
    assert len(calls) == 1 and "stems" not in data
    assert set(tmp_path.iterdir()) == {weight, tmp_path / "vocals.wav"}


def test_selected_backing_words_keep_confirmed_overlap_and_untouched_lead(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment

    data = reference_project(project(), "晨光\n（回声）\n春风")
    data["stems"] = {"harmony": "backing.wav"}
    (tmp_path / "backing.wav").touch()
    data["cues"][1].update(start=9, end=11, reviewed=True)
    before = copy.deepcopy(data)

    class Runner:
        def check(self): pass
        def ffmpeg(self, *args):
            assert args[1] == tmp_path / "backing.wav" and args[3] == "9" and args[5] == "2"
            args[-1].touch()

    def align_region(draft, *args, words_only, **kwargs):
        assert words_only and draft["duration"] == 2
        draft["cues"][0].update(words=[{"text": "（回", "start": 0, "end": .6},
                                        {"text": "声）", "start": .6, "end": 2}],
                                  alignment={"uncertain": False, "probability": .9})
        return draft

    monkeypatch.setattr(alignment, "_align_region", align_region)
    result = alignment.align_project(data, tmp_path, Runner(), indices=[1], words_only=True)
    assert result["cues"][0::2] == before["cues"][0::2] and data == before
    echo = result["cues"][1]
    assert echo["reviewed"] and (echo["start"], echo["end"]) == (9, 11)
    assert echo["words"][-1] == {"text": "声）", "start": 9.6, "end": 11}


def test_alignment_matches_reordered_overlapping_lines_within_their_own_lanes(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment
    from biliktv.lyrics.subtitles import cue_text

    data = reference_project(project(), "晨光\n（回声）\n春风")
    data["stems"] = {"harmony": "backing.wav", "vocals": "vocals.wav"}
    for name in data["stems"].values():
        (tmp_path / name).touch()

    def align_region(draft, *args, source, harmony_source, **kwargs):
        assert source == tmp_path / "vocals.wav" and harmony_source == tmp_path / "backing.wav"
        left, echo, right = draft["cues"]
        right.update(start=5, end=10)
        echo.update(start=6, end=8)
        draft["cues"] = [left, right, echo]
        return draft

    monkeypatch.setattr(alignment, "_align_region", align_region)
    result = alignment.align_project(data, tmp_path)
    assert [cue_text(c) for c in result["cues"]] == ["晨光", "春风", "（回声）"]


def test_harmony_only_alignment_uses_sung_text_and_restores_markup(monkeypatch):
    from types import SimpleNamespace
    from biliktv.lyrics import alignment

    data = reference_project({**project(), "language": "en"}, "Backing vocals: (call out)")
    before = copy.deepcopy(data)

    def align(source, text, **kwargs):
        assert text == "call out"
        return SimpleNamespace(to_dict=lambda: {"segments": [
            {"text": text, "start": 0, "end": 1, "words": [
                {"word": "call", "start": 0, "end": .4, "probability": .9},
                {"word": "out", "start": .4, "end": 1, "probability": .9}
            ]}
        ]})

    result, stats = alignment.align_project_cues(SimpleNamespace(align=align), "backing.wav", data)
    assert data == before and stats["harmony_words_aligned"] == 1
    assert [w["text"] for w in result["cues"][0]["words"]] == ["Backing vocals: (call", " out)"]


def test_english_alignment_rejects_stretched_hallucinations_and_caps_estimated_tail():
    from biliktv.lyrics.subtitles import validate
    base = {
        "version": 1,
        "title": "Circle",
        "language": "en",
        "duration": 266.0,
        "key": 0,
        "video": "video.mp4",
        "audio": "audio.wav",
        "reference": {"text": "dummy", "sources": [], "reviewed": True},
        "cues": [{"start": 0, "end": 266.0, "tokens": [{"text": "init", "ruby": ""}], "reviewed": False}],
    }
    lines = [
        "Falling down into the circle of my life",
        "It's time of the storm and you were the wind",
        "You know that I can't sleep, but I'm closing my eyes",
        "I hear you saying you'll play with your last name",
    ]
    data = reference_project(base, "\n".join(lines))
    data["reference"] = {"text": "\n".join(lines), "sources": [], "reviewed": True}
    segments = [
        {
            "text": lines[0],
            "start": 75.74,
            "end": 81.98,
            "words": [{"word": w, "start": 75.74 + i * 0.7, "end": 75.74 + (i + 1) * 0.7, "probability": 0.64}
                      for i, w in enumerate(lines[0].split())],
        },
        {
            # Low confidence with a 4s internal word gap -> must be rejected even when trusted=True
            "text": lines[1],
            "start": 82.0,
            "end": 95.0,
            "words": [
                {"word": "It's", "start": 82.0, "end": 82.5, "probability": 0.21},
                {"word": "time", "start": 82.5, "end": 83.0, "probability": 0.21},
                {"word": "of", "start": 83.0, "end": 83.4, "probability": 0.21},
                {"word": "the", "start": 83.4, "end": 83.7, "probability": 0.21},
                {"word": "storm", "start": 83.7, "end": 84.2, "probability": 0.21},
                {"word": "and", "start": 84.2, "end": 84.6, "probability": 0.21},
                {"word": "you", "start": 84.6, "end": 85.0, "probability": 0.21},
                {"word": "were", "start": 85.0, "end": 85.4, "probability": 0.21},
                {"word": "the", "start": 85.4, "end": 85.8, "probability": 0.21},
                {"word": "wind", "start": 93.0, "end": 95.0, "probability": 0.21},
            ],
        },
        {
            # 48s stretched hallucination for an 11-word line -> must be rejected
            "text": lines[2],
            "start": 95.0,
            "end": 143.0,
            "words": [{"word": w, "start": 95.0 + i * 4.0, "end": 95.0 + (i + 1) * 4.0, "probability": 0.17}
                      for i, w in enumerate(lines[2].split())],
        },
        {
            "text": lines[3],
            "start": 143.0,
            "end": 143.0,
            "words": [{"word": w, "start": 143.0, "end": 143.0, "probability": 0.01} for w in lines[3].split()],
        },
    ]
    result = apply_alignment(data, segments)
    validate(result)
    assert not result["cues"][0]["alignment"].get("estimated")
    assert all(result["cues"][i]["alignment"].get("estimated") for i in (1, 2, 3))
    # Estimated trailing cues must not stretch across multi-minute gaps
    assert all(result["cues"][i]["end"] - result["cues"][i]["start"] <= 10.0 for i in (1, 2, 3))


def test_repair_instant_words_recovers_boundary_clamped_tokens():
    from biliktv.lyrics.alignment import repair_instant_words, timing_quality
    from biliktv.lyrics.subtitles import aligned_words

    segments = [
        {
            "text": "You know that I don't sleep",
            "start": 100.56,
            "end": 109.14,
            "words": [
                {"word": " You", "start": 100.56, "end": 102.0, "probability": 0.9},
                {"word": " know", "start": 102.0, "end": 103.5, "probability": 0.9},
                {"word": " that", "start": 103.5, "end": 105.0, "probability": 0.9},
                {"word": " I", "start": 105.0, "end": 106.0, "probability": 0.9},
                {"word": " don't", "start": 106.0, "end": 107.5, "probability": 0.9},
                {"word": " sleep", "start": 107.5, "end": 109.14, "probability": 0.9},
            ],
        },
        {
            "text": "I wanna hear your voice",
            "start": 109.48,
            "end": 112.0,
            "words": [
                {"word": " I", "start": 109.48, "end": 109.48, "probability": 0.6},
                {"word": " wanna", "start": 109.48, "end": 109.9, "probability": 0.8},
                {"word": " hear", "start": 109.9, "end": 110.6, "probability": 0.95},
                {"word": " your", "start": 110.6, "end": 111.1, "probability": 0.9},
                {"word": " voice", "start": 111.1, "end": 112.0, "probability": 0.98},
            ],
        },
    ]
    repaired, count = repair_instant_words(segments, 120.0)
    assert count == 1
    second = repaired[1]
    assert not timing_quality(second["words"])["uncertain"]
    cue = {"start": second["start"], "end": second["end"], "tokens": [{"text": "I wanna hear your voice", "ruby": ""}]}
    words = aligned_words(cue, second["words"])
    assert len(words) == 5
    assert words[0]["start"] < words[0]["end"] == 109.48


def test_repair_leading_outliers_rescues_interlude_stranded_prefix():
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import repair_leading_outliers

    sr = 16000
    wav = np.zeros(115 * sr, dtype=np.float32)
    t = np.arange(115 * sr, dtype=np.float32) / sr
    tone = 0.12 * np.sin(2 * np.pi * 240 * t)
    # Previous line ends around 97.44s; brief interlude bleed at 102.1..103.5s, silence valley 103.54..104.42s, true singing 104.46..109.14s
    wav[int(95.48 * sr):int(97.44 * sr)] = tone[int(95.48 * sr):int(97.44 * sr)]
    wav[int(102.10 * sr):int(103.50 * sr)] = 0.5 * tone[int(102.10 * sr):int(103.50 * sr)]
    wav[int(104.46 * sr):int(109.14 * sr)] = tone[int(104.46 * sr):int(109.14 * sr)]

    segments = [
        {
            "text": "That I miss you",
            "start": 95.48,
            "end": 97.44,
            "words": [
                {"word": "That", "start": 95.48, "end": 95.8, "probability": 0.92},
                {"word": " I", "start": 95.8, "end": 96.1, "probability": 0.95},
                {"word": " miss", "start": 96.1, "end": 96.7, "probability": 0.96},
                {"word": " you", "start": 96.7, "end": 97.44, "probability": 0.98},
            ],
        },
        {
            "text": "You know that I don't sleep but I'm closing my eyes",
            "start": 100.56,
            "end": 109.14,
            "words": [
                {"word": "You", "start": 100.56, "end": 102.16, "probability": 0.58},
                {"word": " know", "start": 102.16, "end": 102.54, "probability": 0.62},
                {"word": " that", "start": 105.16, "end": 105.7, "probability": 0.97},
                {"word": " I", "start": 105.7, "end": 106.08, "probability": 0.98},
                {"word": " don't", "start": 106.08, "end": 106.8, "probability": 0.99},
                {"word": " sleep", "start": 106.8, "end": 107.16, "probability": 0.99},
                {"word": " but", "start": 107.16, "end": 107.74, "probability": 0.41},
                {"word": " I'm", "start": 107.74, "end": 107.9, "probability": 0.97},
                {"word": " closing", "start": 107.9, "end": 108.26, "probability": 0.99},
                {"word": " my", "start": 108.26, "end": 108.68, "probability": 0.99},
                {"word": " eyes", "start": 108.68, "end": 109.14, "probability": 0.99},
            ],
        },
    ]

    def fake_align(clip, text, **kwargs):
        # Clip starts right after the 103.54..104.42s silence valley (~104.38s)
        tokens = [" You", " know", " that", " I", " don't", " sleep", " but", " I'm", " closing", " my", " eyes"]
        return SimpleNamespace(
            to_dict=lambda: {
                "segments": [
                    {
                        "text": text,
                        "start": 0.08,
                        "end": 4.76,
                        "words": [
                            {"word": tok, "start": round(0.08 + i * 0.42, 3), "end": round(0.08 + (i + 1) * 0.42, 3), "probability": 0.93}
                            for i, tok in enumerate(tokens)
                        ],
                    }
                ]
            }
        )

    old_whisper = sys.modules.get("whisper")
    sys.modules["whisper"] = SimpleNamespace(load_audio=lambda _: wav)
    try:
        repaired, count = repair_leading_outliers(SimpleNamespace(align=fake_align), "vocals.wav", segments, "en")
    finally:
        if old_whisper is None:
            sys.modules.pop("whisper", None)
        else:
            sys.modules["whisper"] = old_whisper

    assert count == 1
    assert repaired[1]["start"] >= 104.35
    assert repaired[1]["words"][0]["start"] >= 104.35
    assert repaired[1]["words"][2]["start"] - repaired[1]["words"][1]["end"] < 0.2


def test_trailing_outlier_with_spaces_and_vocal_tail_rescued_across_long_outro_silence():
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import repair_trailing_outliers

    sr = 16000
    wav = np.zeros(30 * sr, dtype=np.float32)
    t = np.arange(30 * sr, dtype=np.float32) / sr
    tone = 0.14 * np.sin(2 * np.pi * 260 * t)
    # Singing spans 10.0..15.8s, followed by 10s of outro silence until 26.0s
    wav[int(10.0 * sr):int(15.8 * sr)] = tone[int(10.0 * sr):int(15.8 * sr)]

    segments = [
        {
            "text": "而你突然捧起我 说我回来了",
            "start": 10.1,
            "end": 25.3,
            "words": [
                {"word": " 而", "start": 10.1, "end": 10.6, "probability": 0.94},
                {"word": "你", "start": 10.6, "end": 11.2, "probability": 0.99},
                {"word": "突", "start": 11.2, "end": 11.8, "probability": 0.93},
                {"word": "然", "start": 11.8, "end": 12.4, "probability": 1.0},
                {"word": "捧起我", "start": 12.4, "end": 13.5, "probability": 0.8},
                {"word": " 说", "start": 13.5, "end": 14.3, "probability": 0.6},
                {"word": "我", "start": 14.3, "end": 14.7, "probability": 0.86},
                {"word": "回", "start": 14.7, "end": 15.1, "probability": 0.99},
                {"word": "来了", "start": 25.3, "end": 25.3, "probability": 0.0},
            ],
        }
    ]

    def fake_align(_clip, _text, **_kwargs):
        return SimpleNamespace(
            to_dict=lambda: {
                "segments": [
                    {
                        "words": [
                            {"word": "而", "start": 0.5, "end": 1.0, "probability": 0.9},
                            {"word": "你", "start": 1.0, "end": 1.6, "probability": 0.9},
                            {"word": "突", "start": 1.6, "end": 2.2, "probability": 0.9},
                            {"word": "然", "start": 2.2, "end": 2.8, "probability": 0.9},
                            {"word": "捧起我", "start": 2.8, "end": 3.9, "probability": 0.8},
                            {"word": "说", "start": 3.9, "end": 4.7, "probability": 0.7},
                            {"word": "我", "start": 4.7, "end": 5.1, "probability": 0.8},
                            {"word": "回", "start": 5.1, "end": 5.5, "probability": 0.9},
                            {"word": "来了", "start": 5.5, "end": 6.1, "probability": 0.25},
                        ]
                    }
                ]
            }
        )

    old_whisper = sys.modules.get("whisper")
    sys.modules["whisper"] = SimpleNamespace(load_audio=lambda _: wav)
    try:
        repaired, count = repair_trailing_outliers(SimpleNamespace(align=fake_align), "vocals.wav", segments, "zh")
    finally:
        if old_whisper is None:
            sys.modules.pop("whisper", None)
        else:
            sys.modules["whisper"] = old_whisper

    assert count == 1
    assert 15.1 <= repaired[0]["end"] <= 15.9
    assert repaired[0]["words"][-1]["start"] < repaired[0]["words"][-1]["end"]


@pytest.mark.parametrize("trusted", [True, False])
def test_long_silent_intro_trims_to_vocal_onset_and_rejects_silent_hallucinations(tmp_path, monkeypatch, trusted):
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import align_project_cues
    from biliktv.lyrics.subtitles import cue_text, validate

    lines = [
        "清晨的站台",
        "窗边的纸船",
        "正穿过长街",
        "向东出发",
        "有人在桥边",
        "数远处灯光",
        "列车停靠海岸",
        "缓缓开门",
    ]
    true_spans = [
        (35.61, 38.29),
        (38.55, 41.09),
        (42.41, 45.35),
        (45.81, 47.89),
        (49.45, 52.45),
        (52.95, 55.05),
        (56.03, 59.61),
        (59.95, 63.71),
    ]
    base = project()
    base["duration"] = 65.0
    data = reference_project(base, "\n".join(lines))
    data["reference"] = {"text": "\n".join(lines), "sources": [], "reviewed": trusted}

    sr = 16000
    wav = np.full(65 * sr, 1e-4, dtype=np.float32)
    t = np.arange(65 * sr, dtype=np.float32) / sr
    tone = 0.16 * np.sin(2 * np.pi * 260 * t)
    wav[int(35.30 * sr):int(63.80 * sr)] = tone[int(35.30 * sr):int(63.80 * sr)]

    vocals_path = tmp_path / "vocals.wav"
    vocals_path.write_bytes(b"placeholder")
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: wav))

    def fake_align(source_or_clip, text, **_options):
        req_lines = [ln for ln in text.splitlines() if ln.strip()]
        # Untrimmed audio (>=35s intro included): simulate Whisper 30s-window collapse & silent hallucination
        if isinstance(source_or_clip, str) or len(source_or_clip) >= 45 * sr:
            if len(req_lines) != len(lines):
                return None
            collapsed = []
            for idx, ln in enumerate(lines):
                if idx == 0:
                    # Low-confidence hallucination inside dead silence [0.76, 1.12]
                    words = [
                        {"word": ch, "start": round(0.76 + k * 0.07, 3), "end": round(0.76 + (k + 1) * 0.07, 3), "probability": 0.187}
                        for k, ch in enumerate(ln)
                    ]
                    collapsed.append({"text": ln, "start": 0.76, "end": 1.11, "words": words})
                elif idx < 6:
                    words = [{"word": ch, "start": 10.0, "end": 10.0, "probability": 0.08} for ch in ln]
                    collapsed.append({"text": ln, "start": 10.0, "end": 10.0, "words": words})
                else:
                    s, e = true_spans[idx]
                    step = (e - s) / len(ln)
                    words = [
                        {"word": ch, "start": round(s + k * step, 3), "end": round(s + (k + 1) * step, 3), "probability": 0.92}
                        for k, ch in enumerate(ln)
                    ]
                    collapsed.append({"text": ln, "start": s, "end": e, "words": words})
            return SimpleNamespace(to_dict=lambda: {"segments": collapsed})

        # Trimmed clip starting near the 35.3s vocal onset: shift true_spans relative to clip start
        clip_offset = 65.0 - len(source_or_clip) / sr
        if req_lines == lines:
            segs = []
            for ln, (s, e) in zip(lines, true_spans):
                rs, re = round(s - clip_offset, 3), round(e - clip_offset, 3)
                step = (re - rs) / len(ln)
                words = [
                    {"word": ch, "start": round(rs + k * step, 3), "end": round(rs + (k + 1) * step, 3), "probability": 0.88}
                    for k, ch in enumerate(ln)
                ]
                segs.append({"text": ln, "start": rs, "end": re, "words": words})
            return SimpleNamespace(to_dict=lambda: {"segments": segs})
        return None

    aligned, _ = align_project_cues(SimpleNamespace(align=fake_align), vocals_path, data)
    validate(aligned)
    assert [cue_text(c) for c in aligned["cues"]] == lines
    assert not any((c.get("alignment") or {}).get("estimated") for c in aligned["cues"])
    for cue, (exp_s, exp_e) in zip(aligned["cues"], true_spans):
        assert abs(cue["start"] - exp_s) <= 0.15
        assert abs(cue["end"] - exp_e) <= 0.15


@pytest.mark.parametrize("trusted", [True, False])
def test_repair_missing_segments_trims_long_silence_and_rejects_silent_anchor(monkeypatch, trusted):
    import sys
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import apply_alignment, repair_missing_segments
    from biliktv.lyrics.subtitles import validate

    lines = [
        "清晨的站台",
        "窗边的纸船",
        "正穿过长街",
        "向东出发",
        "有人在桥边",
        "数远处灯光",
        "列车停靠海岸",
        "缓缓开门",
    ]
    true_spans = [
        (35.61, 38.29),
        (38.55, 41.09),
        (42.41, 45.35),
        (45.81, 47.89),
        (49.45, 52.45),
        (52.95, 55.05),
        (56.03, 59.61),
        (59.95, 63.71),
    ]
    base = project()
    base["duration"] = 65.0
    data = reference_project(base, "\n".join(lines))
    data["reference"] = {"text": "\n".join(lines), "sources": [], "reviewed": trusted}

    sr = 16000
    wav = np.full(65 * sr, 1e-4, dtype=np.float32)
    t = np.arange(65 * sr, dtype=np.float32) / sr
    tone = 0.16 * np.sin(2 * np.pi * 260 * t)
    wav[int(35.30 * sr):int(63.80 * sr)] = tone[int(35.30 * sr):int(63.80 * sr)]
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: wav))

    # Initial segments: line 0 hallucinated in dead silence [0.76, 1.11] with prob=0.187, lines 1..5 collapsed, lines 6..7 anchored
    initial = []
    for idx, ln in enumerate(lines):
        if idx == 0:
            words = [
                {"word": ch, "start": round(0.76 + k * 0.07, 3), "end": round(0.76 + (k + 1) * 0.07, 3), "probability": 0.187}
                for k, ch in enumerate(ln)
            ]
            initial.append({"text": ln, "start": 0.76, "end": 1.11, "words": words})
        elif idx < 6:
            initial.append({"text": ln, "start": 10.0, "end": 10.0, "words": [{"word": ch, "start": 10.0, "end": 10.0, "probability": 0.05} for ch in ln]})
        else:
            s, e = true_spans[idx]
            step = (e - s) / len(ln)
            words = [
                {"word": ch, "start": round(s + k * step, 3), "end": round(s + (k + 1) * step, 3), "probability": 0.92}
                for k, ch in enumerate(ln)
            ]
            initial.append({"text": ln, "start": s, "end": e, "words": words})

    def fake_align(clip, text, **_options):
        req_lines = [ln for ln in text.splitlines() if ln.strip()]
        # Trimmed active vocal clip for lines 0..6 spans ~34.95..56.03 (~21.1s)
        if req_lines == lines[:6] and len(clip) <= 25 * sr:
            clip_start = 56.03 - len(clip) / sr
            segs = []
            for ln, (s, e) in zip(lines[:6], true_spans[:6]):
                rs, re = round(s - clip_start, 3), round(e - clip_start, 3)
                step = (re - rs) / len(ln)
                words = [
                    {"word": ch, "start": round(rs + k * step, 3), "end": round(rs + (k + 1) * step, 3), "probability": 0.85}
                    for k, ch in enumerate(ln)
                ]
                segs.append({"text": ln, "start": rs, "end": re, "words": words})
            return SimpleNamespace(to_dict=lambda: {"segments": segs})
        return None

    repaired, recovered = repair_missing_segments(SimpleNamespace(align=fake_align), "vocals.wav", data, initial)
    final = apply_alignment(data, repaired, audio=wav, active_thr=0.038)
    validate(final)
    assert recovered == 6
    assert not any((c.get("alignment") or {}).get("estimated") for c in final["cues"])
    for cue, (exp_s, exp_e) in zip(final["cues"][:6], true_spans[:6]):
        assert abs(cue["start"] - exp_s) <= 0.15
        assert abs(cue["end"] - exp_e) <= 0.15


def test_high_probability_line_in_silence_cannot_anchor_quiet_singing():
    import numpy as np

    data = reference_project(project(), "清晨\n微光")
    segments = [{"text": line, "start": t, "end": t + 1, "words": [
        {"word": char, "start": t + .5 * i, "end": t + .5 * (i + 1), "probability": .95}
        for i, char in enumerate(line)]} for line, t in [("清晨", 1), ("微光", 7)]]
    audio = np.zeros(15 * 16000)
    audio[7 * 16000:8 * 16000] = .006
    missing, quiet = apply_alignment(data, segments, audio=audio, active_thr=.03)["cues"]
    assert missing["alignment"]["estimated"] and "words" not in missing
    assert quiet["start"] == 7 and len(quiet["words"]) == 2


def test_synced_lyrics_fill_only_missing_lines_before_singer_analysis(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment
    from biliktv.lyrics.subtitles import imported_cues

    lrc = "[00:01]春\n[00:04]夏\n[00:06]秋\n[00:08]冬"
    data = dict(project(), singer_mode="gender", stems={"male": "m.wav", "female": "f.wav"},
                reference={"text": lrc, "sources": [], "timing": "synced_lrc"}, cues=imported_cues(lrc, 15, "zh", "lrc"))
    for name in data["stems"].values():
        (tmp_path / name).touch()
    for cue in data["cues"]:
        cue.update(role="male", role_source="manual", singer_id="male-1")
    before = copy.deepcopy(data)

    def acoustic(draft, *args, **kwargs):
        for i, (a, b) in enumerate([(1.1, 3.5), (3.5, 5.5), (5.5, 7.9), (7.9, 12)]):
            cue = draft["cues"][i]
            cue.update(start=a, end=b, words=[{"text": cue["tokens"][0]["text"], "start": a, "end": b}],
                       word_timing_source="aligned",
                       alignment={"uncertain": i in (1, 2), "estimated": i in (1, 2), "probability": .9})
        return draft

    def singers(draft, *args):
        first, *middle, last = draft["cues"]
        assert first["words"][0]["start"] == 1.1 and last["words"][0]["start"] == 7.9
        assert [(c["start"], c["end"]) for c in middle] == [(4, 6), (6, 7.9)]
        for cue in middle:
            assert cue["singer_id"] == "male-1"
            assert not cue["alignment"].get("estimated") and cue["alignment"]["uncertain"]
            assert "words" not in cue and "word_timing_source" not in cue
        return {**draft, "classified": True}

    monkeypatch.setattr(alignment, "_align_region", acoustic)
    monkeypatch.setattr("biliktv.media.singers.identify_singers", singers)
    result = alignment.align_project(data, tmp_path)
    assert result["classified"] and data == before


@pytest.mark.parametrize("mode", ["shifted", "conflict", "different"])
def test_synced_lyrics_keep_separate_performance_timelines(mode):
    from biliktv.lyrics.alignment import restore_synced_lines

    data = reference_project(project(), "春\n夏\n秋")
    aligned = copy.deepcopy(data)
    for i, cue in enumerate(aligned["cues"]):
        start = 5 * i + (2 if mode == "shifted" else 0)
        cue.update(start=start, end=start + 3, alignment={"uncertain": i == 1, "estimated": i == 1, "probability": .9})
    if mode == "conflict":
        aligned["cues"][0]["end"] = aligned["cues"][1]["start"] = 5.3
    elif mode == "different":
        aligned["cues"][1]["tokens"] = [{"text": "雨"}]
    assert restore_synced_lines(data, aligned) == (aligned if mode == "shifted" else data)


def test_synced_words_fill_coarse_spans_only_when_consistent():
    from biliktv.lyrics.alignment import restore_synced_lines
    from biliktv.lyrics.subtitles import imported_cues, validate

    lrc = "[00:01]春<00:01.3>风<00:02>\n[00:03]秋雨<00:04>\n[00:05]清晨<00:06>"
    source = dict(project(), cues=imported_cues(lrc, 15, "zh", "lrc"))
    predicted = copy.deepcopy(source)
    for c, text, start in zip(predicted["cues"], ("春风", "秋雨", "清晨"), (1.1, 3.1, 8.0)):
        c.update(start=start, end=start + .8, word_timing_source="aligned",
                 words=[dict(text=text[0], start=start, end=start + .4),
                        dict(text=text[1], start=start + .4, end=start + .8)],
                 alignment={"uncertain": False, "probability": .95})
    result = restore_synced_lines(source, predicted)
    validate(result)
    first, fine, mismatched = result["cues"]
    assert first == source["cues"][0] and mismatched == source["cues"][2]
    assert fine["words"] == [dict(text="秋", start=3, end=3.5), dict(text="雨", start=3.5, end=4)]
    assert len(source["cues"][1]["words"]) == 1


def test_singing_alignment_restores_text_and_only_rounding_overlaps():
    from biliktv.lyrics.singing import apply_singing_times

    data = reference_project(project(), "朝、空！\nＮo way")
    def unit(text, start, end):
        return dict(text=text, skipped=False, start=start, end=end, confidence=12.)
    lines = [{"skipped": False, "words": [unit("朝", 1, 1.202), unit("空", 1.2, 1.902)]},
             {"skipped": False, "words": [unit("No", 1.9, 2.2), unit("way", 2.42, 3)]}]
    result = apply_singing_times(data, lines)
    assert result["cues"][0]["words"] == [dict(text="朝", start=1, end=1.2),
                                          dict(text="、空！", start=1.2, end=1.9)]
    assert result["cues"][1]["words"][0]["text"] == "Ｎo"
    clipped = apply_singing_times(reference_project(project(), "光"), [
        {"skipped": False, "words": [unit("光", .1, .119)]}
    ])
    assert clipped["cues"][0]["alignment"]["uncertain"]
    repeated = reference_project(project(), "時々")
    pair = [unit("時", 1, 1.2), unit("時", 1.2, 1.4)]
    restored = apply_singing_times(repeated, [{"skipped": False, "words": pair}])
    assert restored["cues"][0]["words"][1]["text"] == "々"
    for change in ({"start": 1.1}, {"text": "夜"}, {"skipped": True}, {"end": float("nan")}):
        trial = copy.deepcopy(lines)
        trial[0]["words"][1].update(change)
        with pytest.raises(ValueError):
            apply_singing_times(data, trial)


def test_singing_backend_only_uses_synced_hints_and_falls_back_on_skips(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from biliktv.lyrics.singing import align_singing

    data = reference_project(project(), "時々")
    calls = []
    def align(source, lines, **options):
        calls.append((lines, options["decoder_kwargs"]))
        return SimpleNamespace(lines=[{"skipped": True}])

    cls = SimpleNamespace(from_pretrained=lambda *args, **kwargs: SimpleNamespace(align=align))
    monkeypatch.setitem(sys.modules, "biliktv._vendor.hypersync.api", SimpleNamespace(HyperSync=cls))
    monkeypatch.setattr("biliktv.lyrics.singing.hypersync_directory", lambda: None)
    assert align_singing(data, "audio", "cpu") is None and not calls
    monkeypatch.setattr("biliktv.lyrics.singing.hypersync_directory", lambda: tmp_path)
    assert align_singing(data, "audio", "cpu") is None
    data["reference"] = {"timing": "synced_lrc"}
    assert align_singing(data, "audio", "cpu") is None
    assert calls == [(["時時"], {}), (["時時"], {"line_onset_hints": [0.0], "lrc_mode": "asymmetric"})]


def test_singing_density_counts_latin_words_not_letters_and_excludes_timed_references():
    from biliktv.lyrics.singing import dense_lyrics

    sparse = reference_project(project(), "don't re-enter 100" * 4)
    assert not dense_lyrics(sparse)
    fast = reference_project(project(), "风来雨去" * 8)
    assert dense_lyrics(fast)
    assert not dense_lyrics({**fast, "reference": {"timing": "synced_lrc"}})


def test_singing_long_vowel_keeps_its_own_boundary_and_original_text(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    from biliktv.lyrics.singing import align_singing

    data = reference_project({**project(), "duration": 1.5}, "キュー！")

    def align(source, lines, **options):
        assert lines == ["キュ ー！"]
        assert options["decoder_kwargs"] == {"band_radius_frames": 40, "allow_fast_20ms": False}
        words = [dict(text=text, start=a, end=b, confidence=9., skipped=False)
                 for text, a, b in [("キュ", .2, .4), ("ー", .4, .87)]]
        return SimpleNamespace(lines=[dict(skipped=False, words=words)])

    cls = SimpleNamespace(from_pretrained=lambda *args, **kwargs: SimpleNamespace(align=align))
    monkeypatch.setitem(sys.modules, "biliktv._vendor.hypersync.api", SimpleNamespace(HyperSync=cls))
    monkeypatch.setattr("biliktv.lyrics.singing.hypersync_directory", lambda: tmp_path)
    result = align_singing(data, "audio", "cpu")
    assert result["cues"][0]["words"] == [dict(text="キュ", start=.2, end=.4), dict(text="ー！", start=.4, end=.87)]
    assert "words" not in data["cues"][0]


@pytest.mark.parametrize("voiced,reliable", [(False, True), (True, False), (True, True)])
def test_singing_rechecks_only_displaced_outro_with_voiced_gap(tmp_path, voiced, reliable):
    from types import SimpleNamespace
    import numpy as np
    import soundfile as sf
    from biliktv.lyrics.singing import apply_singing_times, _retry_outro

    source = tmp_path / "vocals.wav"
    wave = np.zeros(16000 * 16, dtype="float32")
    if voiced:
        wave[16000*6:16000*9] = .1
    sf.write(source, wave, 16000)
    lines = ["甲乙", "丙丁", "戊己", "庚辛"]
    data = reference_project({**project(), "duration": 16.}, "\n".join(lines))

    def prediction(text, start, gap=0., score=10.):
        return dict(skipped=False, words=[
            dict(text=text[0], start=start, end=start + .5, confidence=score, skipped=False),
            dict(text=text[1], start=start + .5 + gap, end=start + 1 + gap, confidence=score, skipped=False),
        ])

    original = apply_singing_times(data, [prediction(s, i) for s, i in zip(lines, [1, 3, 5])] +
                                    [prediction(lines[-1], 10, 4)])
    result = copy.deepcopy(original)

    def align(path, text, **kwargs):
        assert voiced and text == lines and sf.info(path).duration == 9.25
        return SimpleNamespace(lines=[prediction(s, i, score=10 if reliable else 0)
                                      for s, i in zip(lines, [.25, 2.25, 4.25, 6.25])])

    _retry_outro(SimpleNamespace(align=align), source, lines, {}, result)
    assert result["cues"][:-1] == original["cues"][:-1]
    if voiced and reliable:
        assert result["cues"][-1]["start"] == 7 and result["cues"][-1]["words"][-1]["end"] == 8
    else:
        assert result == original


@pytest.mark.parametrize("voice_in_gap,better", [(True, True), (True, False), (False, True)])
def test_dense_tail_rechecks_a_voiced_gap_but_preserves_a_real_break(voice_in_gap, better):
    import numpy as np
    from types import SimpleNamespace
    from biliktv.lyrics.alignment import repair_missing_segments

    lines = list("甲乙丙丁戊己")
    data = reference_project(project(), "\n".join(lines))
    def phrase(i, t, score):
        return {"text": lines[i], "start": t, "end": t + .7,
                "words": [{"word": lines[i], "start": t, "end": t + .7, "probability": score}]}
    initial = [phrase(i, t, .9 if i < 4 else .05) for i, t in enumerate((0, 1, 2, 9, 10, 11))]
    audio = np.ones(15 * 16000, dtype="float32")
    if not voice_in_gap:
        audio[3 * 16000:9 * 16000] = 0

    def align(_, text, **options):
        if text != "丁\n戊\n己":
            return None
        assert voice_in_gap
        return SimpleNamespace(to_dict=lambda: {"segments": [
            phrase(i + 3, i + .3, .9 if better else .01) for i in range(3)
        ]})
    result, count = repair_missing_segments(SimpleNamespace(align=align), "", data, initial, audio, .03)
    if voice_in_gap and better:
        assert count == 2 and result[3]["start"] == 3
        assert result[:3] == initial[:3]
    else:
        assert count == 0 and result == initial
