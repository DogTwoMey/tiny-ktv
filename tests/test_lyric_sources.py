import json
import pytest
from biliktv.lyrics.lyric_sources import LyricPage, moegirl_reference
from biliktv.lyrics.lyrics_api import default_config, search_reference


HTML = '''<title>测试歌 - 萌娘百科 万物皆可萌</title><div class="poem">介绍文字</div>
<h2><span id="歌词">歌词</span></h2><div class="poem"><p>测试第一行<br />
测试<ruby>第二<rt>读音</rt></ruby>行</p><p>测试第一行</p></div>
<h2>注释</h2><div class="poem">其他内容</div>'''


def test_lyric_section_and_repeated_lines():
    page = LyricPage()
    page.feed(HTML)
    assert "".join(page.document_title).startswith("测试歌 - 萌娘百科")
    assert page.blocks == ["测试第一行\n测试第二行\n测试第一行"]


def test_direct_source_precedes_model_and_requires_exact_title(monkeypatch):
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def iter_content(self, size): yield HTML.encode()
    def get(url, **kwargs):
        assert url.startswith("https://mzh.moegirl.org.cn/")
        assert kwargs["allow_redirects"] is False
        assert "headers" not in kwargs
        return Response()
    monkeypatch.setattr("requests.get", get)
    monkeypatch.setattr("requests.post", lambda *a, **kw: pytest.fail("No model needed for an exact wiki match"))
    result = search_reference(default_config(), "测试歌", "")
    assert result["status"] == "lyrics_found"
    assert result["provider"] == "Moegirl"
    assert result["text"] == "测试第一行\n测试第二行\n测试第一行"
    assert result["reviewed"] is False
    assert moegirl_reference("另一首歌") is None


@pytest.mark.parametrize("url", ["http://mzh.moegirl.org.cn/x", "https://localhost/x", "https://mzh.moegirl.org.cn.evil.test/x", "https://user:pass@mzh.moegirl.org.cn/x"])
def test_wiki_url_validation(url):
    with pytest.raises(ValueError):
        moegirl_reference("song", url=url)


def test_unavailable_wiki_falls_back_to_model(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.moegirl_reference", lambda *a, **kw: None)
    def post(endpoint, token, payload):
        assert payload["parameters"]["search_options"]["forced_search"] is True
        messages = payload["input"]["messages"]
        assert messages[0]["role"] == "system"
        assert messages[1] == {"role": "user", "content": "《测试歌》歌词"}
        return {"output": {"choices": [{"message": {"content": json.dumps({"status": "not_found", "text": "未检索到歌词"})}}]}}
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.post", post)
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "fake"
    result = search_reference(config, "测试歌", "")
    assert result["status"] == "not_found"
    assert result["sources"] == []


def test_plain_refusal_is_not_a_lyric_candidate(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.post", lambda *a, **kw: {"output": {
        "choices": [{"message": {"content": "未找到该曲歌词"}}],
        "search_info": {"search_results": [{"title": "歌词工具", "url": "https://example.org/tool"}]}}})
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "fake"
    assert search_reference(config, "song", "")["status"] == "unverified"


def test_wiki_artist_must_match_singer_metadata_not_query_or_body(monkeypatch):
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def iter_content(self, size):
            yield ("<table><tr><th>演唱</th><td>真正歌手</td></tr></table><p>目标歌手曾评论这首歌。</p>" + HTML).encode()
    monkeypatch.setattr("requests.get", lambda *args, **kwargs: Response())
    assert moegirl_reference("测试歌", "目标歌手") is None
    result = moegirl_reference("测试歌", "真正歌手")
    assert result["artist_match"] == "match"
    assert result["artist"] == "真正歌手"
    explicit = moegirl_reference("测试歌", "目标歌手", url="https://mzh.moegirl.org.cn/Test")
    assert explicit["artist"] == "真正歌手" and explicit["artist_match"] == "unknown"


def test_candidates_keep_only_reported_sources_and_expose_recording_mismatch():
    from biliktv.lyrics.lyrics_api import search_candidates
    sources = [{"title": "Release", "url": "https://example.org/release"}]
    candidate = {"song": "Song", "artist": "Singer", "version": "Live", "text": "First line\nSecond line", "source_urls": [sources[0]["url"]]}
    result = search_candidates({"candidates": [candidate, {**candidate, "source_urls": ["https://invented.invalid"]}]}, sources, "Song", "Singer", "Studio")
    assert len(result) == 1 and result[0]["sources"] == sources
    assert result[0]["matches"] == {"artist": "match", "version": "different"}


def test_version_query_uses_grounded_search_instead_of_title_only_wiki(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.moegirl_reference", lambda *a, **kw: pytest.fail("Edition requires version-aware search"))
    def post(endpoint, token, payload):
        assert "版本：Live" in payload["input"]["messages"][1]["content"]
        return {"output": {"choices": [{"message": {"content": '{"status":"not_found","text":"No matching edition"}'}}]}}
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.post", post)
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "synthetic"
    assert search_reference(config, "测试歌", "Singer", version="Live")["status"] == "not_found"


def test_malformed_source_entries_are_ignored_and_plain_stream_text_is_supported():
    from biliktv.lyrics.lyrics_api import qwen_stream_result, source_list
    assert source_list(None) == []
    assert source_list([None, "bad", {"url": "https://["}, {"url": "https://user:pass@example.org"}]) == []
    event = {"output": {"choices": [{"message": {"content": "Plain text"}, "finish_reason": "stop"}]}}
    result = qwen_stream_result(("data:" + json.dumps(event) + "\n\n").encode())
    assert result["output"]["choices"][0]["message"]["content"] == "Plain text"
