import json
import pytest
from biliktv.lyric_sources import LyricPage, moegirl_reference
from biliktv.lyrics_api import default_config, search_reference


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
    monkeypatch.setattr("biliktv.lyrics_api.moegirl_reference", lambda *a, **kw: None)
    def post(endpoint, token, payload):
        assert payload["parameters"]["search_options"]["forced_search"] is True
        messages = payload["input"]["messages"]
        assert messages[0]["role"] == "system"
        assert messages[1] == {"role": "user", "content": "《测试歌》歌词"}
        return {"output": {"choices": [{"message": {"content": json.dumps({"status": "not_found", "text": "未检索到歌词"})}}]}}
    monkeypatch.setattr("biliktv.lyrics_api.post", post)
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "fake"
    result = search_reference(config, "测试歌", "")
    assert result["status"] == "not_found"
    assert result["sources"] == []


def test_plain_refusal_is_not_a_lyric_candidate(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics_api.post", lambda *a, **kw: {"output": {
        "choices": [{"message": {"content": "未找到该曲歌词"}}],
        "search_info": {"search_results": [{"title": "歌词工具", "url": "https://example.org/tool"}]}}})
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "fake"
    assert search_reference(config, "song", "")["status"] == "unverified"
