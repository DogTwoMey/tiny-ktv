import copy
import json
import os
from pathlib import Path
import pytest
from biliktv.subtitles import (annotate, cue_text, export_project, load_project, notation,
    parse_notation, save_project, validate, write_ass, replace_lyrics)
from biliktv.runtime import Runner
from biliktv.lyrics_api import default_config, load_config, save_config, search_reference, post, qwen_stream_result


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


def test_chinese_font_glyphs_and_export_agree(tmp_path):
    from PIL import ImageFont
    from biliktv.subtitles import font_path, layout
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
    import biliktv.lyrics_api as api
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
    config["providers"]["Qwen"]["model"] = "qwen3.8-flash"
    save_config(config)
    assert load_config() == config
    assert b"test-secret" not in local.read_bytes()
    assert previous.read_bytes() == previous_bytes
    monkeypatch.setattr(api, "PACKAGED", True)
    monkeypatch.setattr(api, "CONFIG_PATH", previous)
    assert load_config()["providers"]["Qwen"]["model"] == "qwen-plus"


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


def test_qwen_multimodal_search(monkeypatch):
    source = {"url": "https://example.org/song", "title": "Publisher"}
    def event(text, finish="null", with_source=False):
        output = {"choices": [{"message": {"content": [{"text": text}]}, "finish_reason": finish}]}
        if with_source:
            output["search_info"] = {"search_results": [source]}
        return "data:" + json.dumps({"output": output}) + "\n\n"
    wire = (event("测试", with_source=True) + event("歌词", with_source=True) + event("", "stop")).encode()
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def iter_content(self, size):
            yield wire[:17]
            yield wire[17:]
    def request(endpoint, **kwargs):
        assert endpoint.endswith("/multimodal-generation/generation")
        assert kwargs["headers"]["X-DashScope-SSE"] == "enable"
        assert kwargs["allow_redirects"] is False
        payload = kwargs["json"]
        assert payload["model"] == "qwen3.8-flash"
        assert isinstance(payload["input"]["messages"][0]["content"], list)
        assert payload["parameters"]["incremental_output"] is True
        assert payload["parameters"]["enable_search"] is True
        return Response()
    monkeypatch.setattr("requests.post", request)
    config = default_config()
    config["providers"]["Qwen"].update({"model": "qwen3.8-flash", "api-token": "fake-key",
        "endpoint": "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"})
    reference = search_reference(config, "song", "artist")
    assert reference["text"] == "测试歌词"
    assert reference["sources"] == [source]


@pytest.mark.parametrize("wire", [
    b'data:{"code":"InvalidParameter","message":"secret"}\n\n',
    b'data:{"output":{"choices":[]}}\n\n',
    b'data:{"output":{"choices":[{"finish_reason":"length"}]}}\n\n',
])
def test_qwen_stream_failure(wire):
    with pytest.raises(RuntimeError) as error:
        qwen_stream_result(wire)
    assert "secret" not in str(error.value)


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


@pytest.fixture(scope="module")
def editor_app():
    """Keep one Tk interpreter for the module's editor interaction tests."""
    from biliktv.app import App
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("BILIKTV_OFFLINE_TEST", "1")
        app = App()
        app.withdraw()
        yield app
        app.destroy()


def test_editor_edits_invalidate_review(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    app = editor_app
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


def test_batch_review_selection_cancel_and_edits(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    app = editor_app
    data = project()
    data["language"] = "zh"
    data["cues"] = [{"start": i, "end": i + 0.8, "tokens": [{"text": "测试歌词", "ruby": ""}], "reviewed": False} for i in range(3)]
    path = tmp_path / "subtitles.json"
    save_project(path, data)
    editor = SubtitleEditor(app, path)
    editor.withdraw()
    try:
        app.update()
        editor.tree.selection_set(("0", "1"))
        app.update()
        monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **kw: False)
        editor.approve_selected()
        assert not any(c["reviewed"] for c in editor.project["cues"])
        monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **kw: True)
        editor.approve_selected()
        assert [c["reviewed"] for c in load_project(path)["cues"]] == [True, True, False]
        editor.text.set("修改当前歌词")
        editor.save()
        assert [c["reviewed"] for c in load_project(path)["cues"]] == [False, True, False]
        editor.select_all()
        app.update()
        editor.approve_selected()
        assert all(c["reviewed"] for c in load_project(path)["cues"])
        editor.start.set("invalid")
        monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **kw: pytest.fail("Invalid edits must prevent approval"))
        editor.approve_selected()
        assert "invalid" in editor.status.get()
    finally:
        editor.destroy()


def test_kana_review_edits_and_confirms_without_approving_timing(tmp_path, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    from biliktv.kana_check import reading_report, check_status
    data = project()
    data["cues"][0]["tokens"][0]["ruby"] = "みらい"
    data["cues"][0]["kana_check"] = reading_report(data["cues"][0], "あしたへ")
    path = tmp_path / "subtitles.json"
    save_project(path, data)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    try:
        editor_app.update()
        panel = editor.kana_review
        panel.refresh()
        panel.heard.tag_add("sel", "1.0", "1.3")
        panel.adopt()
        assert panel.reading.get() == "あした"
        panel.apply()
        editor_app.update()
        cue = editor.project["cues"][0]
        assert cue["tokens"][0]["ruby"] == "あした"
        assert cue["reviewed"] is False
        assert check_status(cue) == "需重新检查"
        panel.confirm()
        assert check_status(load_project(path)["cues"][0]) == "读音已听审"
        assert editor.project["cues"][0]["reviewed"] is False
        editor.undo()
        editor_app.update()
        panel.refresh()
        assert check_status(editor.project["cues"][0]) == "需重新检查"
    finally:
        editor.destroy()


def test_kana_task_scopes_progress_saves_backup_and_restores_controls(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    from biliktv.kana_check import reading_report
    path = tmp_path / "subtitles.json"
    data = project()
    save_project(path, data)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    try:
        editor_app.update()
        def checked(candidate, *args):
            candidate["cues"][0]["kana_check"] = reading_report(candidate["cues"][0], "あしたへ")
            return candidate
        monkeypatch.setattr("biliktv.kana_check.check_project", checked)
        editor.check_kana()
        assert editor_app.task_owner is editor
        editor_app.worker.join(3)
        editor_app.drain()
        editor_app.update()
        assert not editor.aligning and not editor_app.busy
        assert "kana_check" in load_project(path)["cues"][0]
        assert len(list(tmp_path.glob("*.before-kana-check-*.json"))) == 1
        assert str(editor.notebook.select()) == str(editor.kana_tab)
        assert editor.kana_review.token.instate(["readonly"])
    finally:
        editor.destroy()


def replacement_project():
    data = project()
    data["language"] = "zh"
    data["cues"] = [{"start": i, "end": i + 0.8, "tokens": [{"text": line, "ruby": ""}], "reviewed": True}
                    for i, line in enumerate(("春田来了", "燕子飞过远山", "春田来了"))]
    data["reference"] = {"text": "春天来了\n燕子飞过远山\n春天来了", "sources": [], "status": "lyrics_found", "reviewed": False}
    return data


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


def test_editor_whole_replacement_cancel_backup_and_save(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    original = replacement_project()
    save_project(path, original)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    try:
        editor_app.update()
        aligned = []
        def fake_align(data, folder, runner, progress):
            aligned.append(data)
            return data
        monkeypatch.setattr("biliktv.subtitle_editor.align_project", fake_align)
        monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **kw: False)
        editor.adopt_all()
        assert load_project(path) == original
        assert not list(tmp_path.glob("*.before-reference-*.json"))
        monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **kw: True)
        editor.adopt_all()
        editor_app.worker.join(3)
        editor_app.drain()
        editor_app.update()
        saved = load_project(path)
        assert [cue_text(c) for c in saved["cues"]] == ["春天来了", "燕子飞过远山", "春天来了"]
        assert not any(c["reviewed"] for c in saved["cues"])
        assert len(aligned) == 1
        assert saved["reference"]["reviewed"] is True
        backups = list(tmp_path.glob("*.before-reference-*.json"))
        assert len(backups) == 1 and load_project(backups[0]) == original
        assert editor.text.get() == "春天来了"
        assert editor.save()
        assert load_project(path)["cues"] == saved["cues"]
    finally:
        editor.destroy()


def test_playback_follow_keeps_selection_and_marks_focused_row(tmp_path, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    save_project(path, replacement_project())
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    try:
        editor_app.update()
        editor.tree.selection_set("1")
        editor.tree.focus("1")
        editor_app.update()
        editor.text.set("编辑中的第二句")
        editor.playback_preview(2.3)
        assert editor.playing_row == 2
        assert editor.tree.selection() == ("1",)
        assert editor.text.get() == "编辑中的第二句"
        assert "playing" in editor.tree.item("2", "tags")
        editor.mark_time("start", 1.2)
        assert editor.project["cues"][1]["start"] == 1.2
        assert editor.project["cues"][2]["start"] == 2
        editor.tree.selection_set("0")
        editor.tree.focus("0")
        # A button can run before Tk delivers the queued selection event.
        editor.mark_time("end", .6)
        assert editor.project["cues"][0]["end"] == .6
        assert editor.project["cues"][1]["end"] == 1.8
    finally:
        editor.destroy()


def test_reference_import_updates_selection_disk_and_mp4_with_different_line_count(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    from biliktv.alignment import apply_alignment
    path = tmp_path / "subtitles.json"
    original = replacement_project()
    original["reference"]["text"] = "春天来了 燕子飞过远山\n春天来了"
    save_project(path, original)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    rendered = []
    try:
        editor_app.update()
        editor.tree.selection_set("2")
        editor.tree.focus("2")
        editor.selected()
        save_project(editor.draft_path, original)
        def align(data, *args):
            return apply_alignment(data, [{"text": cue_text(c), "start": a, "end": b, "words": []}
                for c, (a, b) in zip(data["cues"], [(0, 1.8), (2, 2)])])
        monkeypatch.setattr("biliktv.subtitle_editor.align_project", align)
        monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **kw: True)
        editor.adopt_all()
        editor_app.worker.join(3)
        kind, payload = editor_app.events.get_nowait()
        assert kind == "success"
        payload[0](payload[1])
        # Deliver the selection event before the worker's idle notification.
        editor.tree.event_generate("<<TreeviewSelect>>", when="now")
        assert editor.aligning and editor.current is None
        editor_app.drain()
        assert editor.current == 0 and editor.text.get() == "春天来了 燕子飞过远山"
        assert len(editor.tree.get_children()) == 2
        assert not editor.draft_path.exists()
        assert load_project(path) == editor.project
        assert load_project(next(tmp_path.glob("*.before-reference-*.json"))) == original
        assert "未能定位" in editor.status.get()
        editor.export()
        assert not editor_app.busy and "审核" in editor.status.get()
        for name in ("audio", "video"):
            (tmp_path / original[name]).touch()
        def render(video, audio, target, key, runner, *, subtitles):
            rendered.append(subtitles.read_text(encoding="utf-8-sig"))
            return target
        monkeypatch.setattr("biliktv.pipeline.render", render)
        editor.select_all()
        editor.approve_selected()
        editor.export()
        editor_app.worker.join(3)
        editor_app.drain()
        assert len(rendered) == 1
        assert "春天来了 燕子飞过远山" in rendered[0] and "春田" not in rendered[0]
    finally:
        editor.destroy()


def test_alignment_cancel_and_failure_leave_saved_project_intact(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    import threading
    path = tmp_path / "subtitles.json"
    original = replacement_project()
    save_project(path, original)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    gate = threading.Event()
    try:
        editor_app.update()
        def wait_align(data, folder, runner, progress):
            gate.wait(2)
            runner.check()
            return data
        monkeypatch.setattr("biliktv.subtitle_editor.align_project", wait_align)
        editor.realign()
        assert editor.aligning and editor.lyric_entry.instate(["disabled"])
        assert str(editor.search_cancel["state"]) == "normal"
        editor_app.cancel()
        gate.set()
        editor_app.worker.join(3)
        editor_app.drain()
        assert not editor.aligning and not editor.lyric_entry.instate(["disabled"])
        assert load_project(path) == original and not list(tmp_path.glob("*.before-*.json"))
        def fail(*args):
            raise ValueError("音频与歌词未完整对齐")
        monkeypatch.setattr("biliktv.subtitle_editor.align_project", fail)
        editor.realign()
        editor_app.worker.join(3)
        editor_app.drain()
        assert "未完整对齐" in editor.status.get()
        assert load_project(path) == original
        monkeypatch.setattr("biliktv.subtitle_editor.align_project", lambda data, *args: data)
        def disk_full(*args):
            raise OSError("disk full")
        monkeypatch.setattr(editor, "apply_timing", disk_full)
        editor.realign()
        editor_app.worker.join(3)
        editor_app.drain()
        assert not editor.aligning and not editor_app.busy
        assert "保存失败" in editor.status.get()
        assert load_project(path) == original
    finally:
        gate.set()
        editor.destroy()


def test_one_play_dialog_advances_independently_and_saves_atomically(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    from biliktv.one_play import OnePlay
    path = tmp_path / "subtitles.json"
    data = replacement_project()
    data["duration"] = 15
    save_project(path, data)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    dialog = None
    try:
        editor_app.update()
        timeline = editor.timeline
        monkeypatch.setattr(timeline, "toggle", lambda: setattr(timeline, "playing", not timeline.playing))
        dialog = OnePlay(editor, copy.deepcopy(data), editor.apply_timing)
        for time in (3, 5):
            monkeypatch.setattr(timeline, "playhead", lambda time=time: time)
            dialog.next()
        assert dialog.timing.index == 1
        assert load_project(path) == data
        monkeypatch.setattr(timeline, "playhead", lambda: 7)
        dialog.gap()
        for time in (10, 12):
            monkeypatch.setattr(timeline, "playhead", lambda time=time: time)
            dialog.next()
        assert dialog.timing.complete
        assert not timeline.playing and load_project(path) == data
        dialog.next()
        dialog = None
        saved = load_project(path)
        assert [(c["start"], c["end"]) for c in saved["cues"]] == [(3, 5), (5, 7), (10, 12)]
        assert len(list(tmp_path.glob("*.before-timing-*.json"))) == 1
    finally:
        if dialog is not None:
            dialog.destroy()
        editor.destroy()


def test_workbench_history_timing_and_recovery(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    data = replacement_project()
    save_project(path, data)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    try:
        editor_app.update()
        assert len(editor.notebook.tabs()) == 4
        editor.tree.selection_set(("0", "1"))
        editor.merge()
        editor_app.update()
        assert len(editor.project["cues"]) == 2
        editor.undo()
        editor_app.update()
        assert len(editor.project["cues"]) == 3
        editor.redo()
        editor_app.update()
        assert len(editor.project["cues"]) == 2
        editor.undo()
        editor_app.update()
        editor.tree.selection_set("1")
        editor.tree.focus("1")
        editor_app.update()
        editor.shift(.1)
        editor_app.update()
        assert editor.project["cues"][1]["start"] == 1.1
        before = copy.deepcopy(editor.project)
        editor.mark_time("start", 2.5)
        assert editor.project == before
        editor.effect.set("匀速扫色")
        editor.next_line.set(True)
        editor.apply_style()
        assert editor.project["subtitle_style"]["mode"] == "sweep"
        editor.undo()
        editor_app.update()
        assert "subtitle_style" not in editor.project
        editor.after_cancel(editor.autosave_timer)
        editor.autosave()
        assert editor.draft_path.exists()
        assert load_project(path) == data
        assert editor.save()
        assert not editor.draft_path.exists()
        editor.start.set("bad")
        editor.undo()
        editor_app.update()
        assert editor.start.get() != "bad"
    finally:
        editor.destroy()


def test_failed_preview_clears_previous_lyric_image(tmp_path, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    original = project()
    save_project(path, original)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    try:
        editor_app.update()
        editor.playback_preview(1)
        assert str(editor.preview_label.cget("image"))
        editor.project["cues"][0]["tokens"] = [{"text": "長" * 300, "ruby": ""}]
        editor.playback_preview(1)
        assert not str(editor.preview_label.cget("image"))
        assert "无法预览" in editor.preview_label.cget("text")
        editor.project = copy.deepcopy(original)
        editor.playback_preview(1)
        assert str(editor.preview_label.cget("image"))
        assert not editor.preview_label.cget("text")
    finally:
        editor.destroy()


def test_lyric_search_keeps_loading_and_error_in_editor(tmp_path, monkeypatch, editor_app):
    import threading
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    save_project(path, project())
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    app = editor_app
    release = threading.Event()
    progress_calls = []
    monkeypatch.setattr("biliktv.subtitle_editor.load_config", lambda: {})
    monkeypatch.setattr(app.progress, "start", lambda *args: progress_calls.append(True))
    def search(*args):
        release.wait(2)
        raise RuntimeError("检索测试失败")
    monkeypatch.setattr("biliktv.subtitle_editor.search_reference", search)
    app.status.set("视频区域原状态")
    try:
        app.update()
        editor.search()
        assert "正在联网检索" in editor.status.get()
        assert app.status.get() == "视频区域原状态"
        assert not progress_calls
        release.set()
        app.worker.join(2)
        app.drain()
        assert editor.status.get() == "检索测试失败"
        assert app.status.get() == "视频区域原状态" and not app.busy
    finally:
        release.set()
        if app.worker:
            app.worker.join(2)
        app.drain()
        editor.destroy()


@pytest.mark.parametrize("outcome", ["success", "cancel", "close"])
@pytest.mark.parametrize("source", ["search", "url"])
def test_reference_task_lifecycle_is_scoped(tmp_path, monkeypatch, editor_app, outcome, source):
    import threading
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    save_project(path, project())
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    app = editor_app
    release = threading.Event()
    progress = []
    monkeypatch.setattr(editor.search_progress, "start", lambda *args: progress.append("start"))
    monkeypatch.setattr(editor.search_progress, "stop", lambda: progress.append("stop"))
    monkeypatch.setattr(app.progress, "start", lambda *args: pytest.fail("Main progress must stay idle"))
    monkeypatch.setattr("biliktv.subtitle_editor.load_config", lambda: {})
    monkeypatch.setattr("tkinter.simpledialog.askstring", lambda *args, **kw: "https://mzh.moegirl.org.cn/Test")
    def retrieve(*args):
        release.wait(2)
        return {"text": "测试母本", "sources": [], "status": "lyrics_found"}
    monkeypatch.setattr("biliktv.subtitle_editor.search_reference", retrieve)
    monkeypatch.setattr("biliktv.subtitle_editor.moegirl_reference", retrieve)
    app.status.set("主窗口原状态")
    account = app.account.get()
    try:
        app.update()
        (editor.search if source == "search" else editor.import_url)()
        assert app.task_owner is editor and app.busy
        assert progress == ["start"]
        assert str(editor.search_cancel.cget("state")) == "normal"
        assert all(str(button.cget("state")) == "disabled" for button in editor.reference_actions)
        if outcome == "cancel":
            editor.search_cancel.invoke()
        elif outcome == "close":
            editor.destroy()
        release.set()
        app.worker.join(2)
        app.drain()
        assert not app.busy and app.task_owner is None
        assert app.status.get() == "主窗口原状态" and app.account.get() == account
        if outcome == "success":
            assert load_project(path)["reference"]["text"] == "测试母本"
            assert "已载入" in editor.status.get()
        else:
            assert load_project(path)["reference"] is None
        if outcome != "close":
            assert progress == ["start", "stop"]
            assert str(editor.search_cancel.cget("state")) == "disabled"
            assert all(str(button.cget("state")) == "normal" for button in editor.reference_actions)
    finally:
        release.set()
        if app.worker:
            app.worker.join(2)
        app.drain()
        if editor.winfo_exists():
            editor.destroy()


def test_caret_split_preserves_ruby_and_continuous_review(tmp_path, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    save_project(path, project())
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    try:
        editor_app.update()
        editor.lyric_entry.icursor(3)
        editor.split()
        assert len(editor.project["cues"]) == 1
        editor.lyric_entry.icursor(len("{未来|あした}"))
        editor.timeline.seek(1.2)
        editor.split()
        editor_app.update()
        first, second = editor.project["cues"]
        assert first["tokens"] == [{"text": "未来", "ruby": "あした"}]
        assert cue_text(second) == "へ" and first["end"] == second["start"] == 1.2
        editor.approve_next()
        editor_app.update()
        assert editor.current == 1 and editor.project["cues"][0]["reviewed"]
        editor.approve_next()
        assert all(c["reviewed"] for c in editor.project["cues"])
        assert "全部字幕已审核" in editor.status.get()
        editor.undo()
        editor_app.update()
        assert not editor.project["cues"][1]["reviewed"]
    finally:
        editor.destroy()


def test_autosave_restores_without_overwriting_formal_project(tmp_path, monkeypatch, editor_app):
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    original = project()
    save_project(path, original)
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    editor_app.update()
    editor.text.set("変更した歌詞")
    editor.after_cancel(editor.autosave_timer)
    editor.autosave()
    draft = editor.draft_path
    editor.destroy()
    assert load_project(path) == original
    newer = path.stat().st_mtime + 1
    os.utime(draft, (newer, newer))
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *args, **kw: True)
    restored = SubtitleEditor(editor_app, path)
    restored.withdraw()
    try:
        editor_app.update()
        assert restored.text.get() == "変更した歌詞"
        assert load_project(path) == original
        restored.project = copy.deepcopy(original)
        restored.refresh()
        editor_app.update()
        restored.after_cancel(restored.autosave_timer)
        restored.autosave()
        assert not draft.exists()
    finally:
        restored.destroy()


def test_waveform_drag_seek_loop_and_cleanup(tmp_path, monkeypatch, editor_app):
    from types import SimpleNamespace
    from biliktv.subtitle_editor import SubtitleEditor
    path = tmp_path / "subtitles.json"
    save_project(path, project())
    editor = SubtitleEditor(editor_app, path)
    editor.withdraw()
    class Audio:
        def __init__(self): self.cursor, self.plays, self.closed = 0, [], False
        def position(self): return self.cursor
        def duration(self): return 2.9
        def play(self, start, end): self.cursor = start; self.plays.append((start, end))
        def pause(self): pass
        def close(self): self.closed = True
    audio = Audio()
    try:
        editor_app.update()
        timeline = editor.timeline
        monkeypatch.setattr(timeline.canvas, "winfo_width", lambda: 300)
        timeline.press(SimpleNamespace(x=50))
        timeline.motion(SimpleNamespace(x=70))
        timeline.release(SimpleNamespace(x=70))
        editor_app.update()
        assert editor.project["cues"][0]["start"] == .7
        timeline.press(SimpleNamespace(x=70))
        timeline.motion(SimpleNamespace(x=270))
        timeline.release(SimpleNamespace(x=270))
        assert editor.project["cues"][0]["start"] == .7
        timeline.audio = audio
        timeline.seek(1)
        timeline.toggle()
        assert audio.plays[-1] == (1, 2.9)
        timeline.seek(1.5)
        assert audio.plays[-1] == (1.5, 2.9)
        timeline.loop.set(True)
        timeline.stop()
        timeline.toggle()
        assert audio.plays[-1] == (1.5, 2.5)
        timeline.after_cancel(timeline.timer)
        timeline.timer = None
        audio.cursor = 2.5
        timeline.tick()
        assert audio.plays[-1] == (.7, 2.5)
        assert timeline.playing and timeline.timer
        timeline.stop()
        timeline.loop.set(False)
        timeline.seek(2.95)
        count = len(audio.plays)
        timeline.toggle(end=3)
        assert not timeline.playing and len(audio.plays) == count
        assert "可播放范围" in editor.status.get()
    finally:
        editor.destroy()
    assert audio.closed and not timeline.playing and timeline.timer is None
