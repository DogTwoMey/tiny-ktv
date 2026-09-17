import copy
import json
import os
from pathlib import Path
import pytest
from biliktv.subtitles import (annotate, cue_text, export_project, load_project, notation,
    parse_notation, save_project, validate, write_ass)
from biliktv.runtime import Runner
from biliktv.lyrics_api import default_config, load_config, save_config, search_reference, post


def project():
    return {"version": 1, "title": "字幕测试", "language": "ja", "duration": 3.0, "key": 0,
            "video": "source.mp4", "audio": "audio.wav", "reference": None,
            "cues": [{"start": 0.5, "end": 2.5, "tokens": [{"text": "未来", "ruby": "あした"},
                      {"text": "へ", "ruby": ""}], "reviewed": False}]}


def test_editable_ruby_and_review_gate(tmp_path):
    data = project()
    assert cue_text(data["cues"][0]) == "未来へ"
    assert parse_notation(notation(data["cues"][0]["tokens"])) == data["cues"][0]["tokens"]
    with pytest.raises(ValueError):
        parse_notation("{未来|}")
    assert any(token["ruby"] for token in annotate("日本語の歌", "ja"))
    path = tmp_path / "subtitles.json"
    save_project(path, data)
    assert load_project(path) == data
    with pytest.raises(ValueError, match="审核"):
        write_ass(data, tmp_path / "test.ass")
    data["cues"][0]["reviewed"] = True
    write_ass(data, tmp_path / "test.ass")
    text = (tmp_path / "test.ass").read_text(encoding="utf-8-sig")
    assert "あした" in text and "未来" in text
    assert text.count("Dialogue:") == 3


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


def test_reference_report_escapes_untrusted_text():
    from biliktv.lyrics_api import reference_html
    result = reference_html({"song": "<script>x</script>", "text": "<img src=x>",
        "sources": [{"title": "bad", "url": "javascript:alert(1)"}],
        "grounding": {"searchEntryPoint": {"renderedContent": "<script>bad()</script>"}}})
    assert "<script>" not in result
    assert "javascript:" not in result
    assert "sandbox=" in result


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
    assert np.max(frames[0]) < 10
    assert np.count_nonzero(frames[25][275:310] > 100) > 50
    assert np.count_nonzero(frames[25][305:340] > 100) > 50
    assert np.max(frames[70]) < 10
    assert not list(folder.glob("*.ass"))


def test_encrypted_config_roundtrip(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows DPAPI")
    path = tmp_path / "lyrics-api.dat"
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "test-secret-not-a-real-key"
    save_config(config, path)
    assert b"test-secret" not in path.read_bytes()
    assert load_config(path) == config


@pytest.mark.parametrize("provider", ["Qwen", "OpenAI", "Gemini", "DeepSeek"])
def test_grounded_provider_contracts(monkeypatch, provider):
    config = default_config()
    config["provider"] = provider
    for settings in config["providers"].values():
        settings["api-token"] = "fake-key"
    calls = []
    source = {"title": "Publisher", "url": "https://example.org/song"}
    def fake_post(endpoint, token, payload, gemini=False):
        calls.append(payload)
        assert token == "fake-key"
        if "api.deepseek.com" in endpoint:
            return {"choices": [{"message": {"content": "整理后的测试歌词"}}]}
        if provider == "OpenAI":
            assert payload["tools"] == [{"type": "web_search"}] and payload["store"] is False
            return {"output": [{"type": "web_search_call", "action": {"sources": [source]}},
                    {"type": "message", "content": [{"type": "output_text", "text": "测试歌词", "annotations": []}]}]}
        if provider == "Gemini":
            assert gemini and payload["tools"] == [{"google_search": {}}]
            return {"candidates": [{"content": {"parts": [{"text": "测试歌词"}]},
                    "groundingMetadata": {"groundingChunks": [{"web": {"uri": source["url"], "title": source["title"]}}]}}]}
        assert payload["parameters"]["enable_search"] is True
        return {"output": {"choices": [{"message": {"content": "测试歌词"}}], "search_info": {"search_results": [source]}}}
    monkeypatch.setattr("biliktv.lyrics_api.post", fake_post)
    result = search_reference(config, "test song", "artist")
    assert result["sources"] == [source]
    assert result["reviewed"] is False
    assert "fake-key" not in json.dumps(result)
    assert len(calls) == (2 if provider == "DeepSeek" else 1)


def test_unsourced_results_are_rejected(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics_api.post", lambda *a, **kw: {"output": {"choices": [{"message": {"content": "memorized"}}]}})
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "fake-key"
    with pytest.raises(RuntimeError, match="来源"):
        search_reference(config, "song", "")


def test_no_key_leak_or_redirect(monkeypatch):
    class Response:
        status_code = 302
        def __enter__(self): return self
        def __exit__(self, *args): pass
    def fake_request(*args, **kwargs):
        assert kwargs["allow_redirects"] is False
        return Response()
    monkeypatch.setattr("requests.post", fake_request)
    with pytest.raises(RuntimeError) as error:
        post("https://example.org/api", "secret", {})
    assert "secret" not in str(error.value)
    with pytest.raises(ValueError):
        post("http://example.org/api", "secret", {})


def test_editor_edits_invalidate_review(tmp_path, monkeypatch):
    monkeypatch.setenv("BILIKTV_OFFLINE_TEST", "1")
    from biliktv.app import App
    from biliktv.subtitle_editor import SubtitleEditor
    app = App()
    app.withdraw()
    data = project()
    data["cues"][0]["reviewed"] = True
    path = tmp_path / "subtitles.json"
    save_project(path, data)
    editor = SubtitleEditor(app, path)
    editor.withdraw()
    try:
        app.update()
        assert editor.reviewed.get()
        editor.text.set("{明日|あした}へ")
        assert not editor.reviewed.get()
        assert editor.save()
        assert not load_project(path)["cues"][0]["reviewed"]
        editor.reviewed.set(True)
        assert editor.save()
        assert load_project(path)["cues"][0]["reviewed"]
        editor.add()
        app.update()
        assert editor.project["cues"][0]["start"] == 0
        assert editor.project["cues"][0]["end"] == 0.5
        assert not editor.project["cues"][0]["reviewed"]
    finally:
        editor.destroy()
        app.destroy()
