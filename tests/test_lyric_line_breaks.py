import copy
import random
import pytest
from biliktv.lyrics.subtitles import cue_text, replace_lyrics, validate


def project_for(lines, language="zh"):
    return {"version": 1, "title": "分句测试", "language": language, "duration": len(lines) * 10, "key": 0,
            "video": "video.mp4", "audio": "audio.wav", "reference": None,
            "cues": [{"start": i * 10, "end": i * 10 + 8, "tokens": [{"text": text, "ruby": ""}],
                      "reviewed": True} for i, text in enumerate(lines)]}


def test_reference_line_breaks_split_one_long_asr_segment():
    lines = ["朝の光を探して", "小さな道を歩いて", "遠くの声が聞こえる"]
    project = {"version": 1, "title": "分句测试", "language": "ja", "duration": 30, "key": 0,
               "video": "video.mp4", "audio": "audio.wav", "reference": None,
               "cues": [{"start": 0, "end": 30, "tokens": [{"text": " ".join(lines), "ruby": ""}],
                         "reviewed": True}]}
    updated, _ = replace_lyrics(project, "\n".join(lines))
    assert [cue_text(c) for c in updated["cues"]] == lines
    assert updated["cues"][0]["start"] == 0
    assert updated["cues"][-1]["end"] == 30
    assert not any(c["reviewed"] for c in updated["cues"])


def test_reference_line_can_span_asr_segments_without_losing_spaces():
    project = project_for(["hello", "world", "hello world"])
    original = copy.deepcopy(project)
    updated, _ = replace_lyrics(project, "hello world\r\n\r\nhello world")
    assert [cue_text(c) for c in updated["cues"]] == ["hello world", "hello world"]
    assert [(c["start"], c["end"]) for c in updated["cues"]] == [(0, 18), (20, 28)]
    assert project == original


def test_quoted_and_punctuation_only_lines_preserve_order():
    project = project_for(["春天", "你好", "再见"])
    updated, _ = replace_lyrics(project, '春天\n「你好」\n♪\n再见')
    assert [cue_text(c) for c in updated["cues"]] == ["春天", "「你好」", "♪", "再见"]
    assert updated["cues"][1]["start"] == 10
    validate(updated)


@pytest.mark.parametrize("text", ["前奏\n春天\n你好\n春天\n尾声", "你好", "不同\n版本\n歌词"])
def test_unmatched_and_repeated_lines_are_never_dropped(text):
    project = project_for(["春天", "你好", "春天"])
    updated, _ = replace_lyrics(project, text)
    assert [cue_text(c) for c in updated["cues"]] == text.splitlines()
    validate(updated)


def test_random_asr_boundaries_preserve_all_reference_lines():
    rng = random.Random(17)
    alphabet = "春夏秋冬风花雪月天地山水ABCD"
    for _ in range(100):
        text = "".join(rng.choice(alphabet) for _ in range(80))
        def chunks(cuts):
            positions = [0, *sorted(rng.sample(range(1, len(text)), cuts)), len(text)]
            return [text[a:b] for a, b in zip(positions, positions[1:])]
        project = project_for(chunks(rng.randint(1, 12)))
        lines = chunks(rng.randint(1, 15))
        updated, _ = replace_lyrics(project, "\n".join(lines))
        assert [cue_text(c) for c in updated["cues"]] == lines
        validate(updated)
