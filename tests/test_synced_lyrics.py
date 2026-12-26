import copy

import pytest

from biliktv.lyrics.subtitles import (
    cue_text, imported_cues, karaoke_text, load_project, replace_lyrics, save_project,
)


def draft(cues):
    return {"version": 1, "title": "Timing", "duration": 10, "language": "ja", "key": 0,
            "video": "video.mp4", "audio": "audio.wav", "cues": cues}


def test_word_lrc_offset_repeats_ruby_and_rests_survive_save_and_ass(tmp_path):
    cues = imported_cues(
        "[offset:+125]\n[00:01][00:05]<00:01.2>{明日|あす}<00:01.555><00:01.9>へ<00:02>\n[00:03]雲",
        10, "ja", "lrc",
    )
    path = tmp_path / "project.json"
    save_project(path, draft(cues))
    first, middle, last = load_project(path)["cues"]
    assert (first["start"], first["end"]) == (1.125, 2.125)
    assert (last["start"], last["end"]) == (5.125, 6.125)
    assert first["tokens"] == [{"text": "明日", "ruby": "あす"}, {"text": "へ", "ruby": ""}]
    assert first["word_timing_source"] == "synced_lrc"
    assert first["words"] == [{"text": "明日", "start": 1.325, "end": 1.68},
                              {"text": "へ", "start": 2.025, "end": 2.125}]
    assert last["words"] == [{**word, "start": word["start"] + 4, "end": word["end"] + 4}
                             for word in first["words"]]
    assert "words" not in middle
    assert r"{\k34}" in karaoke_text(first, 0, 3)


def test_word_lrc_preserves_spacing_and_inherits_bounds():
    first, second = imported_cues(
        "[00:01]one <00:01.45> two<00:02> <00:02.3>three\n[00:03]<00:03.1>风<00:03.9>来", 4, "zh", "lrc"
    )
    assert cue_text(first) == "one  two three"
    assert first["words"] == [{"text": "one ", "start": 1, "end": 1.45},
                              {"text": " two ", "start": 1.45, "end": 2},
                              {"text": "three", "start": 2.3, "end": 3}]
    assert second["words"] == [{"text": "风", "start": 3.1, "end": 3.9},
                               {"text": "来", "start": 3.9, "end": 4}]


@pytest.mark.parametrize("lyric", [
    "<00:00.9>春", "春<00:03.1>", "春<00:01.5>风<00:01.4>",
    "春<00:01>风", "<00:61>春", "<00:01.2345>春",
])
def test_invalid_word_stamp_rejected(lyric):
    with pytest.raises(ValueError, match="LRC|逐字"):
        imported_cues(f"[00:01]{lyric}\n[00:03]晴", 4, "zh", "lrc")


def test_empty_lrc_timestamp_ends_the_previous_word_without_creating_lyrics():
    first, last = imported_cues(
        "[offset:-50]\n[00:00]\n[00:01]青<00:01.4>草\n[00:02]\n[00:06]\n[00:06]袅袅\n[00:07]",
        10, "zh", "lrc",
    )
    assert first["end"] == first["words"][-1]["end"] == 1.95
    assert (last["start"], last["end"]) == (5.95, 6.95)
    with pytest.raises(ValueError):
        imported_cues("[00:01]\n[00:02]", 10, "zh", "lrc")


def test_lrc_limits_apply_to_expanded_visible_text():
    lines = [f"[{i:02}:00]" + "".join(f"<{i:02}:{j:02}.00>春" for j in range(50)) for i in range(21)]
    assert len(imported_cues("\n".join(lines), 1400, "zh", "lrc")) == 21
    with pytest.raises(ValueError):
        imported_cues("".join(f"[{i:02}:00]" for i in range(21)) + "春" * 500, 1400, "zh", "lrc")
    with pytest.raises(ValueError):
        imported_cues("春" * 10001, 10, "zh")
    with pytest.raises(ValueError):
        imported_cues("[00:00]春" + " " * 100001, 10, "zh", "lrc")


def test_replacing_a_different_line_preserves_identical_manual_and_external_timings():
    cues = imported_cues("[00:01]飞<00:02>鱼<00:03>\n[00:04]飞<00:05>鱼<00:06>\n[00:07]星", 10, "zh", "lrc")
    cues[0].update(word_timing_source="manual", timing_blocks=copy.deepcopy(cues[0]["words"]),
                   role="female", role_source="manual", singer_id="female-2")
    saved, _ = replace_lyrics(draft(cues), "飞鱼\n飞鱼\n云")
    assert saved["cues"][:2] == cues[:2]
    assert saved["cues"][0]["words"] is not cues[0]["words"]
    assert "words" not in saved["cues"][2]
