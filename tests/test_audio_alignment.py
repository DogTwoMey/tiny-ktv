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


def test_alignment_serializes_native_model_scalars(tmp_path):
    import numpy as np
    from biliktv.lyrics.subtitles import save_project, load_project
    data = reference_project(project(), "晨光")
    result = apply_alignment(data, [{"text": " 晨光", "start": np.float64(3), "end": np.float64(4),
        "words": [{"word": "晨光", "start": np.float64(3), "end": np.float64(4), "probability": np.float64(.1)}]}])
    save_project(tmp_path / "aligned.json", result)
    assert load_project(tmp_path / "aligned.json")["cues"][0]["alignment"]["uncertain"] is True


def test_local_alignment_uses_singer_stem_and_leaves_other_lyrics_unchanged(tmp_path, monkeypatch):
    from biliktv.lyrics import alignment
    data = reference_project(project(), "晨光\n春风\n归来")
    for cue, bounds in zip(data["cues"], [(1, 3), (5, 7), (10, 12)]):
        cue.update(start=bounds[0], end=bounds[1], role="male", reviewed=True)
    data["stems"] = {"male": "male.wav"}
    (tmp_path / "male.wav").touch()
    before = copy.deepcopy(data)
    calls = []
    class Runner:
        def check(self): pass
        def ffmpeg(self, *args):
            calls.append(args)
            args[-1].touch()
    def align_region(draft, folder, runner, progress, *, source, separated):
        assert separated and source.name == "clip-0.wav"
        assert draft["duration"] == 5
        assert len(draft["cues"]) == 1
        cue = draft["cues"][0]
        assert cue["start"] == 1.5
        cue.update(start=1.6, end=3.2, words=[{"text": "春风", "start": 1.6, "end": 3.2}], word_timing_source="aligned")
        return draft
    monkeypatch.setattr(alignment, "_align_region", align_region)
    result = alignment.align_project(data, tmp_path, Runner(), indices=[1])
    assert calls[0][1] == tmp_path / "male.wav"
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


def test_harmony_cues_do_not_truncate_or_overlap_regular_lyrics():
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

    # Selected harmony cue searches within its own phrase window without crossing into the next regular lyric.
    aligned["cues"][0].update(role="female", role_source="manual")
    aligned["cues"][1].update(role="male", role_source="manual")
    aligned["cues"][2].update(role="female", role_source="manual")
    reg = alignment_regions(aligned, indices=[1])
    assert len(reg) == 1
    assert reg[0]["start"] >= 20.6 and reg[0]["end"] <= 25.42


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
