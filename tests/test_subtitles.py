import copy
import json
import os
import pytest
from biliktv.core.config import Runner
from biliktv.lyrics.lyrics_api import (
    default_config,
    load_config,
    post,
    qwen_stream_result,
    save_config,
    search_reference,
)
from biliktv.lyrics.subtitles import (
    annotate,
    cue_text,
    font_path,
    layout,
    load_project,
    parse_notation,
    replace_lyrics,
    save_project,
    validate,
    write_ass,
)
from biliktv.media.pipeline import export_project


def project():
    return {
        "version": 1,
        "title": "字幕测试",
        "language": "ja",
        "duration": 3.0,
        "key": 0,
        "video": "source.mp4",
        "audio": "audio.wav",
        "reference": None,
        "cues": [
            {
                "start": 0.5,
                "end": 2.5,
                "tokens": [{"text": "未来", "ruby": "あした"}, {"text": "へ", "ruby": ""}],
                "reviewed": False,
            }
        ],
    }


def replacement_project():
    data = project()
    data["language"] = "zh"
    data["cues"] = [
        {"start": i, "end": i + 0.8, "tokens": [{"text": line, "ruby": ""}], "reviewed": True}
        for i, line in enumerate(("春田来了", "燕子飞过远山", "春田来了"))
    ]
    data["reference"] = {
        "text": "春天来了\n燕子飞过远山\n春天来了",
        "sources": [],
        "status": "lyrics_found",
        "reviewed": False,
    }
    return data


def test_editable_ruby_exports_current_timeline(tmp_path):
    data = project()
    assert cue_text(data["cues"][0]) == "未来へ"
    assert parse_notation("{未来|あした}へ") == data["cues"][0]["tokens"]
    with pytest.raises(ValueError):
        parse_notation("{未来|}")
    assert any(token["ruby"] for token in annotate("日本語の歌", "ja"))
    path = tmp_path / "subtitles.json"
    save_project(path, data)
    assert load_project(path) == data
    write_ass(data, tmp_path / "test.ass")
    text = (tmp_path / "test.ass").read_text(encoding="utf-8-sig")
    assert "あした" in text and "未来" in text
    events = [line for line in text.splitlines() if line.startswith("Dialogue:") and "●" not in line]
    assert len(events) == 3
    assert all(",0:00:00.50,0:00:02.50," in line for line in events)


def test_japanese_readings_follow_lyric_text_in_mixed_language_project():
    for language in ("ja", "zh"):
        tokens = annotate("いまは密やかに", language)
        assert "".join(token["text"] for token in tokens) == "いまは密やかに"
        assert next(token["ruby"] for token in tokens if "密" in token["text"]) == "ひそ"
    assert annotate("你好世界", "zh") == [{"text": "你好世界", "ruby": ""}]


@pytest.mark.parametrize("notation", [
    "{家|いえ}まで{送|おく}ってもらいたいの",
    "{今夜|こんや}{乱|みだ}されたいの",
    "{言|い}い{回|まわ}し",
    "{思|おも}い{出|だ}して",
    "{一緒|いっしょ}に{歩|ある}こう",
    "{消|け}しゴム",
    "{愛|あい}いっぱい",
    "🌸{笑|わら}って  {歌|うた}って🌸",
    "{火照|ほて}って",
    "{日|ひ}が{昇|のぼ}るまで",
    "できれば{君|きみ}に",
    "{田中|たなか}{君|くん}に",
    "{可愛|かわい}い",
])
def test_auto_ruby_aligns_only_kanji_within_dictionary_words(notation):
    expected = parse_notation(notation)
    text = "".join(t["text"] for t in expected)
    for language in ("ja", "zh"):
        assert annotate(text, language) == expected


@pytest.mark.parametrize("start,end", [(float("nan"), 1), (0, float("inf")), (2, 1), (-1, 1), (0, 4), (True, 2)])
def test_invalid_timing_cannot_overwrite_saved_project(tmp_path, start, end):
    data = project()
    path = tmp_path / "subtitles.json"
    save_project(path, data)
    before = path.read_bytes()
    data["cues"][0].update(start=start, end=end)
    with pytest.raises(ValueError):
        save_project(path, data)
    assert path.read_bytes() == before


def test_overlap_and_control_characters_rejected():
    data = project()
    data["cues"].append(copy.deepcopy(data["cues"][0]))
    with pytest.raises(ValueError, match="重叠"):
        validate(data)
    data = project()
    data["cues"][0]["tokens"][0]["text"] = "bad\nline"
    with pytest.raises(ValueError):
        validate(data)


def test_real_ruby_video_export(tmp_path):
    import av
    import numpy as np

    folder = tmp_path / "日语 空格's [draft],x;"
    folder.mkdir()
    runner = Runner()
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=black:size=640x360:rate=25:duration=3", "-c:v", "libx264", folder / "source.mp4")
    runner.ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=3", folder / "audio.wav")
    data = project()
    data["cues"][0]["reviewed"] = True
    path = folder / "subtitles.json"
    save_project(path, data)
    target = export_project(path, runner)
    with av.open(str(target)) as media:
        frames = [frame.to_ndarray(format="rgb24") for frame in media.decode(video=0)]
    assert len(frames) == 75
    assert frames[25].shape == (360, 640, 3)
    assert np.count_nonzero(frames[0][275:310] > 100) > 50
    assert np.max(frames[0][305:340]) < 10
    assert np.count_nonzero(frames[25][275:310] > 100) > 50
    assert np.count_nonzero(frames[25][305:340] > 100) > 50
    assert np.max(frames[70]) < 10
    assert not list(folder.glob("*.ass"))


def test_chinese_font_glyphs_and_export_agree(tmp_path):
    from PIL import ImageFont

    data = project()
    data["language"] = "zh"
    data["cues"][0].update(tokens=[{"text": "望向边春草叠 百无聊来最清闲", "ruby": ""}], reviewed=True)
    font, _, _ = layout(data["cues"][0], language="zh")
    missing = bytes(font.getmask("\u0378"))
    for char in "边闲叠":
        assert bytes(font.getmask(char)) != missing
    family = ImageFont.truetype(str(font_path("zh")), 48).getname()[0]
    write_ass(data, tmp_path / "zh.ass")
    assert f"Style: Default,{family}," in (tmp_path / "zh.ass").read_text(encoding="utf-8-sig")
    assert font.getname()[0] == family


def test_encrypted_config_roundtrip(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows DPAPI")
    path = tmp_path / "lyrics-api.dat"
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "test-secret-not-a-real-key"
    save_config(config, path)
    assert b"test-secret" not in path.read_bytes()
    assert load_config(path) == config


def test_project_config_migration(tmp_path, monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows DPAPI")
    import biliktv.lyrics.lyrics_api as api

    local = tmp_path / ".local/lyrics-api.dat"
    previous = tmp_path / "user/lyrics-api.dat"
    monkeypatch.setattr(api, "PACKAGED", False)
    monkeypatch.setattr(api, "CONFIG_PATH", local)
    monkeypatch.setattr(api, "USER_CONFIG_PATH", previous)
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "test-secret"
    save_config(config, previous)
    previous_bytes = previous.read_bytes()
    assert load_config() == config
    assert load_config(tmp_path / "missing.dat") == default_config()
    config["providers"]["Qwen"]["model"] = "custom-qwen"
    save_config(config)
    assert load_config() == config
    assert b"test-secret" not in local.read_bytes()
    assert previous.read_bytes() == previous_bytes
    monkeypatch.setattr(api, "PACKAGED", True)
    monkeypatch.setattr(api, "CONFIG_PATH", previous)
    assert load_config()["providers"]["Qwen"]["model"] == "qwen3.8-flash"


@pytest.mark.parametrize("provider,search", [
    ("Qwen", "Qwen"), ("OpenAI", "OpenAI"), ("Grok", "Grok"), ("Gemini", "Gemini"),
    ("DeepSeek", "DeepSeek"), ("DeepSeek", "Qwen"),
])
def test_grounded_provider_contracts(monkeypatch, provider, search):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lambda *a, **kw: None)
    config = default_config()
    config.update(provider=provider, search_provider=search)
    for settings in config["providers"].values():
        settings["api-token"] = "fake-key"
    calls = []
    source = {"title": "Publisher", "url": "https://example.org/song"}

    def fake_post(endpoint, token, payload, gemini=False, qwen_stream=False):
        calls.append(payload)
        assert token == "fake-key"
        if endpoint == "https://api.deepseek.com/responses":
            assert payload["model"] == "deepseek-flash"
            if search == "DeepSeek":
                assert payload["tools"] == [{"type": "deepseek_web_search"}]
                assert payload["reasoning"] == {"effort": "none"}
                return {"output": [
                    {"type": "web_search_call", "action": {"sources": [source]}},
                    {"type": "message", "content": [{"type": "output_text", "text": "测试歌词"}]},
                ]}
            assert "tools" not in payload and payload["input"][1]["content"] == "测试歌词"
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "整理后的测试歌词"}]}]}
        if provider in ("OpenAI", "Grok"):
            assert payload["tools"] == [{"type": "web_search"}] and payload["store"] is False
            if provider == "Grok":
                assert endpoint == "https://api.grok.com/v1/responses" and payload["model"] == "grok-4.7"
                assert payload["include"] == ["no_inline_citations"]
                return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "测试歌词",
                        "annotations": [{"type": "url_citation", **source}]}]}]}
            assert endpoint == "https://api.openai.com/v1/responses" and payload["model"] == "gpt-6-luna"
            assert payload["include"] == ["web_search_call.action.sources"]
            return {
                "output": [
                    {"type": "web_search_call", "action": {"sources": [source]}},
                    {"type": "message", "content": [{"type": "output_text", "text": "测试歌词", "annotations": []}]},
                ]
            }
        if provider == "Gemini":
            assert endpoint == "https://generativelanguage.googleapis.com/v1beta/models/gemini-helium:generateContent"
            assert gemini and payload["tools"] == [{"google_search": {}}]
            return {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "测试歌词"}]},
                        "groundingMetadata": {"groundingChunks": [{"web": {"uri": source["url"], "title": source["title"]}}]},
                    }
                ]
            }
        assert endpoint == "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
        assert qwen_stream and payload["model"] == "qwen3.8-flash"
        assert payload["parameters"]["enable_search"] is True
        return {"output": {"choices": [{"message": {"content": "测试歌词"}}], "search_info": {"search_results": [source]}}}

    monkeypatch.setattr("biliktv.lyrics.lyrics_api.post", fake_post)
    result = search_reference(config, "test song", "artist")
    assert result["sources"] == [source]
    assert result["reviewed"] is False
    assert "fake-key" not in json.dumps(result)
    assert result["provider"] == search
    assert len(calls) == (2 if search != provider else 1)


@pytest.mark.parametrize("model", ["deepseek-v4-pro", "deepseek-flash"])
def test_deepseek_pro_and_custom_chat_search(monkeypatch, model):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lambda *a, **kw: None)
    config = default_config()
    config.update(provider="DeepSeek", search_provider="DeepSeek")
    ds = config["providers"]["DeepSeek"]
    ds.update({"api-token": "synthetic", "model": model})
    if model == "deepseek-flash":
        ds["endpoint"] = "https://example.org/chat/completions"
    source = {"title": "Publisher", "url": "https://example.org/song"}

    def fake_post(endpoint, token, payload):
        assert endpoint == ds["endpoint"] and payload["model"] == model
        if model == "deepseek-v4-pro":
            assert payload["tools"] == [{"type": "web_search"}] and "include" not in payload
            return {"output": [
                {"type": "web_search_call", "action": {"sources": [source]}},
                {"type": "message", "content": [{"type": "output_text", "text": "测试歌词"}]},
            ]}
        assert payload["tools"] == [{"type": "deepseek_web_search"}]
        assert payload["thinking"] == {"type": "disabled"}
        return {"choices": [{"message": {
            "content": "测试歌词",
            "server_tool_calls": [{"calls": [{"type": "deepseek_web_search", "status": "completed", "sources": [source]}]}],
            "annotations": [{"type": "url_citation", "url_citation": source}],
        }}]}

    monkeypatch.setattr("biliktv.lyrics.lyrics_api.post", fake_post)
    assert search_reference(config, "demo", "")["sources"] == [source]


def test_unsourced_results_are_rejected(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lambda *a, **kw: None)
    monkeypatch.setattr(
        "biliktv.lyrics.lyrics_api.post",
        lambda *a, **kw: {"output": {"choices": [{"message": {"content": "memorized"}}]}},
    )
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "fake-key"
    with pytest.raises(RuntimeError, match="来源"):
        search_reference(config, "song", "")


def test_qwen_multimodal_search(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lambda *a, **kw: None)
    source = {"url": "https://example.org/song", "title": "Publisher"}

    def event(text, finish="null", with_source=False):
        output = {"choices": [{"message": {"content": [{"text": text}]}, "finish_reason": finish}]}
        if with_source:
            output["search_info"] = {"search_results": [source]}
        return "data:" + json.dumps({"output": output}) + "\n\n"

    wire = (event("测试", with_source=True) + event("歌词", with_source=True) + event("", "stop")).encode()

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, size):
            yield wire[:17]
            yield wire[17:]

    def request(endpoint, **kwargs):
        assert endpoint.endswith("/multimodal-generation/generation")
        assert kwargs["headers"]["X-DashScope-SSE"] == "enable"
        assert kwargs["allow_redirects"] is False
        return Response()

    monkeypatch.setattr("requests.post", request)
    config = default_config()
    config["providers"]["Qwen"].update(
        {
            "model": "qwen3.8-flash",
            "api-token": "fake-key",
            "endpoint": "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
        }
    )
    reference = search_reference(config, "song", "artist")
    assert reference["text"] == "测试歌词"
    assert reference["sources"] == [source]


@pytest.mark.parametrize(
    "wire",
    [
        b'data:{"code":"InvalidParameter","message":"secret"}\n\n',
        b'data:{"output":{"choices":[]}}\n\n',
        b'data:{"output":{"choices":[{"finish_reason":"length"}]}}\n\n',
    ],
)
def test_qwen_stream_failure(wire):
    with pytest.raises(RuntimeError) as error:
        qwen_stream_result(wire)
    assert "secret" not in str(error.value)


def test_no_key_leak_or_redirect(monkeypatch):
    class Response:
        status_code = 302

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def fake_request(*args, **kwargs):
        assert kwargs["allow_redirects"] is False
        return Response()

    monkeypatch.setattr("requests.post", fake_request)
    with pytest.raises(RuntimeError) as error:
        post("https://example.org/api", "secret", {})
    assert "secret" not in str(error.value)
    with pytest.raises(ValueError):
        post("http://example.org/api", "secret", {})


def test_whole_lyrics_match_preserves_times_repeats_and_source():
    data = replacement_project()
    original = copy.deepcopy(data)
    updated, ratio = replace_lyrics(data, data["reference"]["text"])
    assert [cue_text(cue) for cue in updated["cues"]] == ["春天来了", "燕子飞过远山", "春天来了"]
    assert [(c["start"], c["end"]) for c in updated["cues"]] == [(c["start"], c["end"]) for c in data["cues"]]
    assert all(not c["reviewed"] for c in updated["cues"])
    assert data == original
    assert 0 < ratio < 1
    data["reference"]["status"] = "not_found"
    with pytest.raises(ValueError, match="尚未取得歌词"):
        replace_lyrics(data, "未找到歌词")


def test_whole_lyrics_retains_insertions_and_handles_removed_cues():
    data = replacement_project()
    for text in ("开头\n春天来了\n燕子飞过远山\n春天来了\n结尾", "燕子飞过远山", "完全不同的歌词"):
        updated, _ = replace_lyrics(data, text)
        assert "".join(cue_text(c) for c in updated["cues"]).replace(" ", "") == text.replace("\n", "")
        validate(updated)


def test_replace_lyrics_keeps_regular_cue_span_intact_around_harmony_insertions():
    data = project()
    data["language"] = "zh"
    data["duration"] = 40.0
    data["cues"] = [
        {"start": 20.35, "end": 24.72, "tokens": [{"text": "进土壤 长成了愿望和新故乡", "ruby": ""}], "reviewed": False, "role": "female"},
        {"start": 25.42, "end": 26.93, "tokens": [{"text": "我的朋友", "ruby": ""}], "reviewed": False, "role": "female"},
    ]
    data["reference"] = {"text": "进土壤 长成了愿望和新故乡\n(Bora sana, Bora sana)\n我的朋友", "sources": [], "status": "lyrics_found"}
    updated, _ = replace_lyrics(data, data["reference"]["text"])
    validate(updated)
    assert (updated["cues"][0]["start"], updated["cues"][0]["end"]) == (20.35, 24.72)
    assert (updated["cues"][1]["start"], updated["cues"][1]["end"]) == (24.72, 25.42)
    assert updated["cues"][1]["alignment"]["estimated"] is True
    assert (updated["cues"][2]["start"], updated["cues"][2]["end"]) == (25.42, 26.93)


def test_independent_harmony_lane_validation_and_centered_ass_export(tmp_path):
    from biliktv.lyrics.subtitles import layout, write_ass

    data = project()
    data["language"] = "zh"
    data["duration"] = 40.0
    data["subtitle_style"] = {
        "mode": "static",
        "layout": "ktv",
        "font_size": 48,
        "color": "#FFD54F",
        "bottom": 110,
        "next_line": True,
        "countdown": False,
        "show_chords": False,
        "font_family": "",
    }
    data["cues"] = [
        {"start": 20.46, "end": 24.72, "tokens": [{"text": "进土壤 长成了愿望和新故乡", "ruby": ""}], "reviewed": True, "role": "female"},
        {"start": 22.72, "end": 24.92, "tokens": [{"text": "(Bora sana, Bora sana)", "ruby": ""}], "reviewed": True},
        {"start": 24.96, "end": 26.56, "tokens": [{"text": "我的朋友", "ruby": ""}], "reviewed": True, "role": "female"},
    ]
    validate(data)

    # Overlapping two harmony cues on the centered harmony lane must fail validation.
    colliding = copy.deepcopy(data)
    colliding["cues"].insert(2, {"start": 24.0, "end": 24.9, "tokens": [{"text": "(Echo)", "ruby": ""}], "reviewed": False})
    with pytest.raises(ValueError, match="重叠"):
        validate(colliding)

    # Harmony layout stays centered even in KTV split mode.
    _, _, harm_groups = layout(data["cues"][1], width=1280, height=720, language="zh", style={**data["subtitle_style"], "_side": "right"})
    center_x = (harm_groups[0][1] + harm_groups[-1][1]) / 2
    assert 620 <= center_x <= 660

    ass_file = tmp_path / "harmony_centered.ass"
    write_ass(data, ass_file)
    ass_content = ass_file.read_text(encoding="utf-8-sig")
    assert "\\an8\\pos(640," in ass_content
    assert "和声" in ass_content
    assert "&HFFD2DF&" in ass_content
    # Harmony line also pre-appears 2 seconds in advance (20.72 -> 22.72) with fade-in preview styling.
    assert "0:00:20.72,0:00:22.72" in ass_content
    assert "\\fad(220,0)" in ass_content

