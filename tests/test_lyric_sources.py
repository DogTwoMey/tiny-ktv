import json
import pytest
from biliktv.lyrics.lyrics_api import (
    LyricPage, default_config, lrclib_reference, moegirl_reference, search_candidates, search_reference, select_lyrics,
)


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
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lambda *a, **kw: None)
    def post(endpoint, token, payload, qwen_stream=False):
        assert qwen_stream and payload["parameters"]["search_options"]["forced_search"] is True
        messages = payload["input"]["messages"]
        assert messages[0]["role"] == "system"
        assert messages[1] == {"role": "user", "content": [{"text": "《测试歌》歌词"}]}
        return {"output": {"choices": [{"message": {"content": json.dumps({"status": "not_found", "text": "未检索到歌词"})}}]}}
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.post", post)
    config = default_config()
    config["providers"]["Qwen"]["api-token"] = "fake"
    result = search_reference(config, "测试歌", "")
    assert result["status"] == "not_found"
    assert result["sources"] == []


def test_plain_refusal_is_not_a_lyric_candidate(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lambda *a, **kw: None)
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
    sources = [{"title": "Release", "url": "https://example.org/release"}]
    candidate = {"song": "Song", "artist": "Singer", "version": "Live", "text": "First line\nSecond line", "source_urls": [sources[0]["url"]]}
    result = search_candidates({"candidates": [candidate, {**candidate, "source_urls": ["https://invented.invalid"]}]}, sources, "Song", "Singer", "Studio")
    assert len(result) == 1 and result[0]["sources"] == sources
    assert result[0]["matches"] == {"artist": "match", "version": "different"}


def test_version_query_uses_grounded_search_instead_of_title_only_wiki(monkeypatch):
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.moegirl_reference", lambda *a, **kw: pytest.fail("Edition requires version-aware search"))
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lambda *a, **kw: None)
    def post(endpoint, token, payload):
        assert "版本：Live" in payload["input"]["messages"][1]["content"]
        return {"output": {"choices": [{"message": {"content": '{"status":"not_found","text":"No matching edition"}'}}]}}
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.post", post)
    config = default_config()
    config["providers"]["Qwen"].update({
        "model": "qwen-plus", "endpoint": "https://example.org/text-generation/generation", "api-token": "synthetic",
    })
    assert search_reference(config, "测试歌", "Singer", version="Live")["status"] == "not_found"


def test_malformed_source_entries_are_ignored_and_plain_stream_text_is_supported():
    from biliktv.lyrics.lyrics_api import qwen_stream_result, source_list
    assert source_list(None) == []
    assert source_list([None, "bad", {"url": "https://["}, {"url": "https://user:pass@example.org"}]) == []
    event = {"output": {"choices": [{"message": {"content": "Plain text"}, "finish_reason": "stop"}]}}
    result = qwen_stream_result(("data:" + json.dumps(event) + "\n\n").encode())
    assert result["output"]["choices"][0]["message"]["content"] == "Plain text"


def test_lrclib_source_matches_multi_artist_and_precedes_model(monkeypatch):
    payload = [
        {
            "id": 12248120,
            "trackName": "Circle of Karma",
            "artistName": "Ancestry",
            "albumName": "Other",
            "instrumental": False,
            "plainLyrics": "Wrong artist lyrics",
            "syncedLyrics": "",
        },
        {
            "id": 4446563,
            "trackName": "Circle of Karma",
            "artistName": "FUZI feat. MAAS",
            "albumName": "Circle of Karma",
            "instrumental": False,
            "plainLyrics": "I see a whiskey bottle\nFalling down into the circle of Karma",
            "syncedLyrics": "[00:14.00] I see a whiskey bottle\n[01:15.00] Falling down into the circle of Karma",
        },
        {
            "id": 9999999,
            "trackName": "Circle of Karma",
            "artistName": "Fuzi & MAAS",
            "albumName": "Single",
            "instrumental": False,
            "plainLyrics": "",
            "syncedLyrics": "[00:14.00] Synced only line one\n[00:20.00] Synced only line two",
        },
    ]

    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def iter_content(self, size): yield json.dumps(payload).encode("utf-8")

    def fake_get(url, **kwargs):
        assert url == "https://lrclib.net/api/search"
        assert kwargs["allow_redirects"] is False
        return Response()

    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr("requests.post", lambda *a, **kw: pytest.fail("No model needed when LRCLIB matches"))
    result = search_reference(default_config(), "Circle of Karma", "FUZI × MAAS")
    assert result["status"] == "lyrics_found"
    assert result["provider"] == "LRCLIB"
    assert result["artist"] == "FUZI feat. MAAS"
    assert result["artist_match"] == "match"
    assert "Falling down into the circle of Karma" in result["text"]
    assert all(c["artist"] != "Ancestry" for c in result["candidates"])
    assert any("Synced only line one\nSynced only line two" == c["text"] for c in result["candidates"])
    # Version mismatch must return None so caller falls back to version-aware search
    assert lrclib_reference("Circle of Karma", "FUZI × MAAS", version="Live") is None


@pytest.mark.parametrize("raw, expected", [
    ("作詞：A\n光をさがす\n寻找光芒\n空を見て\n看着天空\n光をさがす\n寻找光芒", "光をさがす\n空を見て\n光をさがす"),
    ("Солнце // 太阳\nสวัสดี | 你好", "Солнце\nสวัสดี"),
    ("A little sun // 小太阳\nLook around | 看四周", "A little sun\nLook around"),
    ("안녕\n翻译：你好\n안녕\n[中文]你好", "안녕\n안녕"),
    ("空を見て\n光をさがす\n【中文翻译】\n看着天空\n寻找光芒", "空を見て\n光をさがす"),
    ("空を見て\n物語\n光をさがす\n明日", "空を見て\n物語\n光をさがす\n明日"),
    ("空を見て\n未来\n光をさがす\n目的", "空を見て\n未来\n光をさがす\n目的"),
    ("空を見て / 明日\nLook ahead\n未来\nLook ahead\n星空", "空を見て / 明日\nLook ahead\n未来\nLook ahead\n星空"),
    ("[中文翻译]\n看着天空\n[日文]\n空を見て", "空を見て"),
    ("星光\nShine on\n晚安\n（和声）", "星光\nShine on\n晚安\n（和声）"),
    ("[00:01.00]A little sun\n[00:02.00]小太阳\n[00:03.00]Look around\n[00:04.00]看四周",
     "A little sun\n小太阳\nLook around\n看四周"),
])
def test_online_lyrics_preserve_sung_languages_and_remove_paired_translations(raw, expected):
    result = search_candidates({"status": "lyrics_found", "text": raw}, [{"url": "https://example.org"}], "Song", "", "")
    assert result[0]["text"] == expected


def test_catalog_retries_until_artist_verified_and_keeps_consistent_timing(monkeypatch):
    original = "風が鳴る\n星を追う"
    synced = "[offset:+50]\n[00:01.00]風が鳴る\n[00:01.00]风在呼啸\n[00:02.00]星を追う\n[00:02.00]追逐星星"
    entry = {"trackName": "Light", "artistName": "A feat. B", "plainLyrics": original, "duration": 120}
    queries = []

    def search(params, check):
        queries.append(params)
        if "artist_name" in params:
            return [{**entry, "artistName": "A"}]
        return [{**entry, "id": 1}, {**entry, "id": 2, "syncedLyrics": synced}]

    monkeypatch.setattr("biliktv.lyrics.lyrics_api._lrclib_search", search)
    found = lrclib_reference("Light", "A × B")
    assert queries == [{"track_name": "Light", "artist_name": "A × B"}, {"track_name": "Light"}]
    assert len(found["candidates"]) == 1
    selected = select_lyrics(found, 121)
    assert selected["text"] == original
    assert selected["sources"][0]["url"].endswith("/2")
    assert selected["synced_lrc"] == "[offset:+50]\n[00:01.00]風が鳴る\n[00:02.00]星を追う"
    assert "synced_lrc" not in select_lyrics(found, 125)


def test_same_title_requires_unambiguous_recording_before_auto_import(monkeypatch):
    entries = [
        {"trackName": "Day", "artistName": "A", "duration": 60, "plainLyrics": "Longer unrelated text"},
        {"trackName": "Day", "artistName": "B", "duration": 100, "plainLyrics": "Studio text",
         "syncedLyrics": "[00:01.00]Different version"},
    ]
    monkeypatch.setattr("biliktv.lyrics.lyrics_api._lrclib_search", lambda *_: entries)
    found = lrclib_reference("Day")
    assert select_lyrics(found, 80) is None
    chosen = select_lyrics(found, 100)
    assert chosen["artist"] == "B" and "synced_lrc" not in chosen
    entries[:] = [{"trackName": "Holiday (Live)", "plainLyrics": "Other song"},
                  {"trackName": "Day", "albumName": "Alive", "plainLyrics": "Wrong edition"}]
    assert lrclib_reference("Day", version="Live") is None


def test_model_rejects_other_titles_and_requires_requested_metadata_for_auto_import():
    sources = [{"title": "Example", "url": "https://example.org"}]
    row = {"song": "Day", "artist": "A", "version": "Live", "text": "Fixture", "source_urls": [sources[0]["url"]]}
    result = {"candidates": [{**row, "song": "Holiday"}, {**row, "version": "Studio"}, {**row, "artist": "B"}]}
    rows = search_candidates(result, sources, "Day", "A", "Live")
    assert len(rows) == 2
    assert select_lyrics({"status": "lyrics_found", "text": "Wrong", "sources": sources, "candidates": rows}, 80) is None
    assert select_lyrics({"candidates": []}, 80) is None


@pytest.mark.parametrize("synced", [
    "[00:01]Alpha\n[00:01]Beta",
    "[00:03]Alpha\n[00:02]Beta",
    "[00:01]Alpha\n[00:30]Beta",
    "[00:01]Alpha\n[00:60]Beta",
    "[offset:-2000]\n[00:01]Alpha\n[00:04]Beta",
])
def test_unusable_catalog_timing_never_becomes_an_lrc_draft(monkeypatch, synced):
    entries = [{"trackName": "Light", "duration": 30, "syncedLyrics": synced}]
    monkeypatch.setattr("biliktv.lyrics.lyrics_api._lrclib_search", lambda *_: entries)
    item = select_lyrics(lrclib_reference("Light"), 30)
    assert item["text"] == "Alpha\nBeta"
    assert "synced_lrc" not in item


def test_auto_selection_checks_all_recordings_before_limiting_workbench_results(monkeypatch):
    from biliktv.api.routes_system import search_lyrics
    from biliktv.api.schemas import SearchInput

    records = [
        {"trackName": "Day", "artistName": "A", "duration": 180 + i, "syncedLyrics": f"[00:01]Long recording {i}"}
        for i in range(5)
    ]
    records.append({"trackName": "Day", "artistName": "A", "duration": 90, "syncedLyrics": "[00:03]Short"})
    monkeypatch.setattr("biliktv.lyrics.lyrics_api._lrclib_search", lambda *_: records)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", default_config)
    found = search_reference(default_config(), "Day", "A")
    assert select_lyrics(found, 90)["synced_lrc"] == "[00:03]Short"
    assert len(search_lyrics(SearchInput(song="Day", artist="A"))["candidates"]) == 5


def test_search_ranks_exact_studio_recording_before_ui_truncation_and_declines_ties(monkeypatch):
    from biliktv.api.routes_system import search_lyrics
    from biliktv.api.schemas import SearchInput

    base = {"trackName": "Day", "artistName": "A", "plainLyrics": "Open sky", "duration": 90}
    pool = [{**base, "duration": i, "syncedLyrics": "[00:01]Open sky"} for i in range(160, 166)]
    pool += [{**base, "albumName": "Live in Tokyo", "syncedLyrics": "[00:03]Open sky"},
             {**base, "duration": 91}]
    monkeypatch.setattr("biliktv.lyrics.lyrics_api._lrclib_search", lambda *_: pool)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", default_config)
    results = search_lyrics(SearchInput(song="Day", artist="A", duration=90))
    assert len(results["candidates"]) == 5
    assert results["candidates"][0]["duration"] == 91
    assert select_lyrics(results, 90)["duration"] == 91
    pool[:] = [base, {**base, "plainLyrics": "Unrelated words"}]
    assert select_lyrics(lrclib_reference("Day", "A", duration=90), 90) is None
    pool[:] = [{**base, "trackName": "Day (feat. B)"}]
    assert lrclib_reference("Day", "A × B")["artist"] == "A / B"
    pool[:] = [{**base, "trackName": "Day (Live in Tokyo)"}]
    assert lrclib_reference("Day", "A", version="Live")
    assert lrclib_reference("Day", "A", version="Studio") is None


def test_lyric_search_keeps_word_stamps_repeats_and_drops_shifted_translation_layout(monkeypatch):
    from biliktv.lyrics.subtitles import imported_cues

    synced = ("[offset:+50]\n[00:01][00:05]<00:01>朝<00:01.4>だ<00:02>\n[00:02]\n[00:03]行くよ\n"
              "[00:01.000][00:05.0]清晨来了\n[00:03.00]我们走吧")
    entry = {"trackName": "風", "artistName": "A", "duration": 9, "syncedLyrics": synced}
    monkeypatch.setattr("biliktv.lyrics.lyrics_api._lrclib_search", lambda *_: [entry])
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.moegirl_reference", lambda *a, **kw: pytest.fail("Timed catalog match"))
    found = search_reference(default_config(), "風", "A", duration=9)
    chosen = select_lyrics(found, 9)
    assert chosen["text"] == "朝だ\n行くよ\n朝だ"
    cues = imported_cues(chosen["synced_lrc"], 9, "ja", "lrc")
    assert cues[2]["words"][1] == {"text": "だ", "start": 5.45, "end": 6.05}
    entry["syncedLyrics"] = "[00:01]朝<00:07>だ\n[00:03]行くよ"
    chosen = select_lyrics(lrclib_reference("風"), 9)
    assert chosen["synced_lrc"] == "[00:01]朝だ\n[00:03]行くよ"


def test_lyricsfile_word_timing_survives_catalog_to_cues_and_falls_back_to_line_sync(monkeypatch):
    pytest.importorskip("yaml")
    from biliktv.lyrics.subtitles import cue_text, imported_cues

    source = """version: '1.0'
metadata: {title: Sky, artist: A, duration_ms: 9000}
lines:
  - text: yes on
    start_ms: 1000
    end_ms: 2200
    words:
      - {text: 'yes ', start_ms: 1123, end_ms: 1500}
      - {text: on, start_ms: 1723}
  - text: 青空
    start_ms: 3100
    words:
      - {text: 青空, start_ms: 3100}
"""
    base = "[00:01]yes on\n[00:03.10]青空"
    entry = {"trackName": "Sky", "artistName": "A", "duration": 9, "syncedLyrics": base,
             "hasWordSync": True, "lyricsfile": source}
    monkeypatch.setattr("biliktv.lyrics.lyrics_api._lrclib_search", lambda *_: [entry])
    found = lrclib_reference("Sky", "A", duration=9)
    item = select_lyrics(found, 9)
    first, second = imported_cues(item["synced_lrc"], 9, "en", "lrc")
    assert cue_text(first) == "yes on" and cue_text(second) == "青空"
    assert first["words"] == [{"text": "yes ", "start": 1.123, "end": 1.5},
                              {"text": "on", "start": 1.723, "end": 2.2}]
    assert "words" not in second and "synced_lrc" not in select_lyrics(found, 50)
    for bad in (source.replace("1723", "1200"), source.replace("青空", "白云"), source.replace("9000", "20000"),
                source.replace("yes on", "&x yes on"), source + "x: *x", source + "x: !other hi",
                source + "x: " + "[" * 20 + "]" * 20, source + "version: '1.0'", source + " " * 180001):
        entry["lyricsfile"] = bad
        assert select_lyrics(lrclib_reference("Sky", "A"), 9)["synced_lrc"] == base


def test_catalog_reuses_only_successful_responses_and_honors_provider_cooldown(monkeypatch):
    from collections import deque
    from biliktv.lyrics import lyrics_api as api
    from biliktv.core.config import Cancelled

    monkeypatch.setattr(api, "_RECENT_LYRICS", deque(maxlen=4))
    monkeypatch.setattr(api, "_LRCLIB_RETRY_AT", 0.)
    calls = []

    class Response:
        status_code = 200
        headers = {"Retry-After": "15"}

        def __enter__(self): return self
        def __exit__(self, *args): pass

        def iter_content(self, size):
            yield b'[{"trackName":"Sun","artistName":"A","plainLyrics":"Sunny"}]'

    def get(url, **kwargs):
        calls.append(kwargs["params"])
        return Response()

    monkeypatch.setattr("requests.get", get)
    assert lrclib_reference("Sun", "A") and lrclib_reference("Sun", "A")
    assert len(calls) == 1

    def cancel():
        raise Cancelled

    with pytest.raises(Cancelled):
        lrclib_reference("Sun", "A", check=cancel)
    Response.status_code = 429
    assert lrclib_reference("Sun", "B") is None and lrclib_reference("Moon", "B") is None
    assert len(calls) == 2 and calls[1]["artist_name"] == "B"


def test_lrc_request_allows_long_time_tags_without_raising_plain_text_limit():
    from biliktv.api.schemas import LyricsInput

    content = "[00:01]" + "<00:01.123>春" * 1800
    assert LyricsInput(text=content, format="lrc").text == content
    with pytest.raises(ValueError):
        LyricsInput(text="春" * 10001, format="txt")
    with pytest.raises(ValueError):
        LyricsInput(text=content * 6, format="lrc")
