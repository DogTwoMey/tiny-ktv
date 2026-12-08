"""Regression checks for bounded lyric-search response handling."""

import json
import pytest

from biliktv.lyrics import lyrics_api


def test_qwen_search_accepts_long_stream_with_small_sourced_result(monkeypatch):
    """Repeated stream metadata must not hide a valid short lyric result."""
    source = {"url": "https://example.org/tivat-song", "title": "Song page"}
    progress = {"output": {"choices": [{"message": {"content": [{"text": ""}]}, "finish_reason": "null"}],
                           "search_info": {"search_results": [{**source, "snippet": "x" * 80_000}]}}}
    final = {"output": {"choices": [{"message": {"content": [{"text": json.dumps({
        "status": "lyrics_found", "text": "第一句歌词\n第二句歌词"}, ensure_ascii=False)}]},
        "finish_reason": "stop"}]}}
    def event(item):
        return ("data:" + json.dumps(item, ensure_ascii=False) + "\n\n").encode()
    wire = event(progress) * 30 + event(final)
    assert len(wire) > 2_000_000

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, size):
            for start in range(0, len(wire), size):
                yield wire[start:start + size]

    def fake_post(endpoint, **kwargs):
        assert endpoint.endswith("/multimodal-generation/generation")
        assert kwargs["headers"]["X-DashScope-SSE"] == "enable"
        return Response()

    monkeypatch.setattr(lyrics_api.requests, "post", fake_post)
    monkeypatch.setattr(lyrics_api, "moegirl_reference", lambda *args, **kwargs: None)
    monkeypatch.setattr(lyrics_api, "lrclib_reference", lambda *args, **kwargs: None)
    config = lyrics_api.default_config()
    config["providers"]["Qwen"].update({
        "model": "qwen3.8-flash", "api-token": "synthetic-token",
        "endpoint": "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
    })

    result = lyrics_api.search_reference(config, "提瓦特民谣", "")
    assert result["status"] == "lyrics_found"
    assert result["text"] == "第一句歌词\n第二句歌词"
    assert result["sources"] == [source]


def test_qwen_stream_has_total_wire_limit(monkeypatch):
    monkeypatch.setattr(lyrics_api, "MAX_QWEN_WIRE_BYTES", 512)
    with pytest.raises(RuntimeError, match="数据过大"):
        lyrics_api.qwen_stream_result([b'data:{"output":{"choices":[]}}\n\n'] * 30)


def test_qwen_stream_keeps_each_event_and_result_bounded():
    with pytest.raises(RuntimeError, match="单个事件过大"):
        lyrics_api.qwen_stream_result([b"data:" + b"x" * 1_000_001])

    event = {"output": {"choices": [{"message": {"content": [{"text": "x" * 200_001}]},
                                     "finish_reason": "stop"}]}}
    with pytest.raises(RuntimeError, match="正文过长"):
        lyrics_api.qwen_stream_result(("data:" + json.dumps(event) + "\n\n").encode())

    event["output"]["choices"][0]["message"]["content"] = [{"text": "歌词"}]
    event["output"]["search_info"] = {"search_results": [
        {"url": f"https://example.org/{index}", "title": str(index)} for index in range(100)]}
    result = lyrics_api.qwen_stream_result(("data:" + json.dumps(event) + "\n\n").encode())
    assert len(result["output"]["search_info"]["search_results"]) == 64


def test_nonstream_json_retains_total_response_limit(monkeypatch):
    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, size):
            yield b"x" * 2_000_001

    monkeypatch.setattr(lyrics_api.requests, "post", lambda *args, **kwargs: Response())
    with pytest.raises(RuntimeError, match="数据过大"):
        lyrics_api.post("https://example.org/api", "synthetic-token", {})
