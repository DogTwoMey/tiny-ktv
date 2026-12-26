import pytest

from biliktv.lyrics.vision import TextBox, build_cues, cues_text, guess_language, similar


def frames_from(timeline, step=1 / 3, duration=30.0, extra=()):
    """timeline: list of (start, end, text, cy) lyric rows; extra: static boxes on every frame."""
    frames = []
    t = 0.0
    while t < duration:
        boxes = [TextBox(text, 0.95, 0.5, cy, 0.05) for start, end, text, cy in timeline if start <= t < end]
        boxes += list(extra)
        frames.append((round(t, 3), boxes))
        t += step
    return frames


LINES = [(1, 4, "第一句歌词", 0.85), (4.2, 7, "第二句歌词", 0.85), (7.5, 11, "第三句不一样", 0.85),
         (12, 15, "第四句结束", 0.85)]


def test_build_cues_tracks_line_changes_and_drops_static_watermark():
    watermark = TextBox("绝区零", 0.99, 0.9, 0.05, 0.04)
    cues = build_cues(frames_from(LINES, extra=[watermark]), 1 / 3, 30.0, "zh")
    assert cues_text(cues).splitlines() == ["第一句歌词", "第二句歌词", "第三句不一样", "第四句结束"]
    assert abs(cues[0]["start"] - 1) < 0.34 and abs(cues[2]["start"] - 7.5) < 0.34
    assert all(a["end"] <= b["start"] for a, b in zip(cues, cues[1:]))


def test_build_cues_tolerates_ocr_jitter_within_one_line():
    frames = frames_from(LINES)
    for index, (time, boxes) in enumerate(frames):
        if boxes and index % 2 and boxes[0].text == "第一句歌词":
            boxes[0] = TextBox("第一句歌问", 0.8, 0.5, 0.85, 0.05)
    cues = build_cues(frames, 1 / 3, 30.0, "zh")
    assert cues_text(cues).splitlines()[0] == "第一句歌词"
    assert len(cues) == 4


def test_build_cues_drops_translation_lane_and_credits():
    original = [(s, e, t, 0.80) for s, e, t, _ in LINES]
    translation = [(s, e, f"translation {i}", 0.88) for i, (s, e, _, _) in enumerate(LINES)]
    frames = frames_from(original + translation + [(0, 1.5, "作词：某人", 0.5)])
    for _, boxes in frames:
        for i, box in enumerate(boxes):
            if box.cy == 0.88:
                boxes[i] = TextBox(box.text, box.score, box.cx, box.cy, 0.03)
    cues = build_cues(frames, 1 / 3, 30.0, "zh")
    assert cues_text(cues).splitlines() == ["第一句歌词", "第二句歌词", "第三句不一样", "第四句结束"]


def test_build_cues_merges_alternating_two_line_karaoke():
    texts = ["上排第一句", "下排第二句", "上排第三句", "下排第四句", "上排第五句", "下排第六句", "上排第七句"]
    timeline = [(1 + 3 * i, 6 + 3 * i, text, 0.80 if i % 2 == 0 else 0.88) for i, text in enumerate(texts)]
    cues = build_cues(frames_from(timeline), 1 / 3, 30.0, "zh")
    assert cues_text(cues).splitlines() == texts
    assert all(a["end"] <= b["start"] for a, b in zip(cues, cues[1:]))


def test_build_cues_returns_empty_without_text():
    assert build_cues(frames_from([]), 1 / 3, 10.0, "zh") == []
    assert similar("", "abc") == 0


@pytest.mark.parametrize("text, expected", [
    ("[ar:かな]\n[ti:English title]\n[offset:+300]\n[00:02.40]风・月", "zh"),
    ("[00:00]作詞：あさ\n[00:02]Look ahead", "en"),
    ("[00:02]ｶﾀｶﾅと漢字", "ja"),
    ("[al:日本] [00:02]안녕", "ko"),
    ("[by:中文][00:02]Звезда", "ru"),
    ("[00:02]สวัสดี", "th"),
    ("[length:3:12]\n[ar:歌手]\n[00:12.34]・", None),
])
def test_guess_language_uses_lyric_letters(text, expected):
    assert guess_language(text) == expected


@pytest.mark.parametrize("language, phrase", [
    ("auto", "今は晴れ"), ("auto", "파란 하늘"), ("auto", "Синее небо"), ("auto", "ฟ้าสีคราม"),
    ("en", "Blue sky"), ("es", "Cielo azul"),
])
def test_prefer_matching_script_over_larger_translation_lane(language, phrase):
    original = [(start, end, f"{phrase} {index}", 0.76) for index, (start, end, *_) in enumerate(LINES)]
    frames = frames_from(original + LINES)
    for _, boxes in frames:
        for box in boxes:
            if box.cy == 0.76:
                box.height = 0.03
    cues = build_cues(frames, 1 / 3, 30, language)
    assert cues_text(cues).splitlines() == [row[2] for row in original]
    for _, boxes in frames:
        for box in boxes:
            if box.cy == 0.76:
                box.height = 0.07
    cues = build_cues(frames, 1 / 3, 30, "zh")
    assert cues_text(cues).splitlines() == [row[2] for row in LINES]
