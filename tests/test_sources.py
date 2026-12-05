from biliktv.media.sources import BilibiliSource, lyric_query


def test_lyric_query_prefers_description_and_falls_back_to_video_title():
    title = "【Vsinger六人原创】布虎记（童年记忆的它，你还记得吗？）【2022贺岁纪】"
    assert lyric_query(title, "歌名：布虎记\n演唱：洛天依、乐正绫") == {
        "song": "布虎记", "artist": "洛天依、乐正绫"}
    assert lyric_query(title) == {"song": "布虎记", "artist": "Vsinger六人"}


def test_bilibili_resolve_exposes_editable_lyric_query():
    class Bridge:
        def call(self, *_args, **_kwargs):
            return {"title": "【活动】春风（MV）", "description": "歌曲：春风\n歌手：花子",
                    "pages": [{"page": 1, "title": "正片"}]}

    resolved = BilibiliSource(Bridge()).resolve("BV1Yq4y1h77V")
    assert (resolved["song"], resolved["artist"]) == ("春风", "花子")
    assert "description" not in resolved
