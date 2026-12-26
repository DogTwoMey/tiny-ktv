import json
from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from biliktv.core import config
from biliktv.core.config import Cancelled, Runner
from biliktv.media import youtube
from biliktv.media.sources import SourceProviderError, SourceRegistry
from biliktv.server import create_app

VIDEO_ID = "a_B-12345cD"
WATCH = f"https://www.youtube.com/watch?v={VIDEO_ID}"
SHORT = f"https://youtu.be/{VIDEO_ID}?si=private&list=playlist&t=10"
TOKEN = "youtube-test-token-" + "z" * 24


@pytest.mark.parametrize("link", [
    WATCH + "&list=playlist&t=20",
    f"分享视频：《新歌》 {SHORT}。",
    f"https://m.youtube.com/watch?feature=share&v={VIDEO_ID}",
    f"https://music.youtube.com/watch?v={VIDEO_ID}",
    f"https://youtube.com/shorts/{VIDEO_ID}/?feature=share",
    f"https://www.youtube.com/embed/{VIDEO_ID}",
    f"http://youtube.com/live/{VIDEO_ID}#t=10",
])
def test_youtube_single_video_links(link):
    provider = youtube.YouTubeProvider()
    assert provider.matches(link)
    assert provider.open_session(link).link == WATCH


@pytest.mark.parametrize("link", [
    f"https://youtube.com.example.org/watch?v={VIDEO_ID}",
    f"https://user@youtube.com/watch?v={VIDEO_ID}",
    f"https://www.youtube.com:8080/watch?v={VIDEO_ID}",
    f"https://example.org/?redirect={WATCH}",
    f"https://youtu.be/{VIDEO_ID}/more",
    f"https://youtube.com/playlist?list={VIDEO_ID}",
    f"https://youtube.com/@{VIDEO_ID}",
    WATCH + "&v=anotherId_0",
    WATCH + "more",
    WATCH[:-1],
    "BV1Yq4y1h77V",
    VIDEO_ID,
])
def test_reject_non_video_input(link):
    with pytest.raises(ValueError):
        youtube.YouTubeProvider().open_session(link)


def test_missing_components_do_not_disable_other_providers(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube, "find_spec", lambda name: None)
    monkeypatch.setattr("biliktv.media.downkyi.bridge_available", lambda: True)
    app = create_app(tmp_path, token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        providers = {item["id"]: item for item in client.get("/api/providers").json()["providers"]}
        assert providers["downkyi"]["available"]
        assert not providers["youtube"]["available"]
        assert providers["youtube"]["auth"]["kind"] == "none"
        assert client.post("/api/resolve", json={"text": "https://youtube.com/playlist?list=abc"}).status_code == 400
        response = client.post("/api/resolve", json={"text": WATCH})
        assert response.status_code == 503
        assert "yt-dlp" in response.json()["detail"]
        assert client.post("/api/jobs", json={"link": WATCH, "mode": "none", "lyrics_source": "none"}).status_code == 503


def test_resolve_returns_only_single_video_metadata(monkeypatch):
    def simulate(self, args, **kwargs):
        assert args[-2:] == ["--", WATCH]
        assert "--simulate" in args and "--no-playlist" in args and "--ignore-config" in args
        assert args[args.index("--use-extractors") + 1] == "^youtube$"
        assert "private" not in str(args)
        return json.dumps({
            "id": VIDEO_ID, "title": "春风（MV）", "artist": "春夏", "track": "春风曲",
            "description": "歌曲：另一首歌\n演唱：花子",
        }).encode()

    monkeypatch.setattr(Runner, "run", simulate)
    registry = SourceRegistry()
    assert registry.auth_provider().id == "downkyi"
    assert registry.resolve(SHORT) == {
        "link": WATCH, "provider": "youtube", "provider_name": "YouTube",
        "title": "春风（MV）", "selected_page": 1, "pages": [{"page": 1, "part": "春风（MV）"}],
        "song": "春风曲", "artist": "春夏",
    }


@pytest.mark.parametrize("response", [
    b"", b"invalid", b'{"id":"wrong","title":"other"}', TimeoutError("private"), RuntimeError("private"),
])
def test_download_errors_are_safe(monkeypatch, tmp_path, response):
    def fail(self, args, **kwargs):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(Runner, "run", fail)
    session = youtube.YouTubeProvider().open_session(WATCH)
    with pytest.raises(SourceProviderError, match="YouTube") as error:
        session.acquire(tmp_path)
    assert "private" not in str(error.value)


def test_download_retains_track_and_multiple_artists_without_description(tmp_path, monkeypatch):
    session = youtube.YouTubeProvider().open_session(WATCH)

    def download(args, **kwargs):
        assert "track,artist,artists,description" in args[args.index("--print") + 1]
        return json.dumps({"id": VIDEO_ID, "title": "Show", "track": "曲名", "artists": ["甲", "乙"],
                           "description": "歌手：其他"}).encode()

    monkeypatch.setattr(session.runner, "run", download)
    (tmp_path / "youtube.mp4").write_bytes(b"fixture")
    media = session.acquire(tmp_path)
    assert (media["song"], media["artist"]) == ("曲名", "甲 / 乙")
    assert "description" not in media


def test_download_requires_complete_media(monkeypatch, tmp_path):
    session = youtube.YouTubeProvider().open_session(WATCH)
    monkeypatch.setattr(session.runner, "run", lambda *a, **kw: json.dumps({"id": VIDEO_ID, "title": "歌"}).encode())
    (tmp_path / "youtube.mp4.part").touch()
    with pytest.raises(SourceProviderError, match="完整"):
        session.acquire(tmp_path)
    with pytest.raises(ValueError, match="单集"):
        session.acquire(tmp_path, 2)


def test_cancel_youtube_job_interrupts_child(tmp_path, monkeypatch):
    session = youtube.YouTubeProvider().open_session(WATCH)
    run = session.runner.run

    def download(args, **kwargs):
        return run([sys.executable, "-c", "from pathlib import Path; import time; Path('started').touch(); time.sleep(10)"], **kwargs)

    monkeypatch.setattr(session.runner, "run", download)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(session.acquire, tmp_path)
        deadline = time.monotonic() + 5
        while not (tmp_path / "started").exists() and not task.done() and time.monotonic() < deadline:
            time.sleep(0.02)
        session.close()
        with pytest.raises(Cancelled):
            task.result(timeout=3)
        assert (tmp_path / "started").exists()


def test_runner_timeout_and_output():
    assert Runner().run([sys.executable, "-c", "print(42)"]).strip() == b"42"
    with pytest.raises(TimeoutError):
        Runner().run([sys.executable, "-c", "import time; time.sleep(5)"], timeout_sec=0.1)


def test_bundled_youtube_uses_imageio_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PACKAGED", True)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    assert Path(config.ffmpeg_path()).is_file()


def test_youtube_to_editable_project(tmp_path, monkeypatch):
    run = Runner.run

    def download(self, args, **kwargs):
        if "yt_dlp" not in args:
            return run(self, args, **kwargs)
        assert args[-1] == WATCH
        assert "--no-playlist" in args
        if "--simulate" in args:
            return json.dumps({"id": VIDEO_ID, "title": "小曲（现场）", "description": "演唱：花子"}).encode()
        assert "--no-simulate" in args
        assert args[args.index("--merge-output-format") + 1] == "mp4"
        filename = args[args.index("--output") + 1] % {"ext": "mp4"}
        self.ffmpeg(
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "libx264", "-c:a", "aac", kwargs["cwd"] / filename,
        )
        return json.dumps({"id": VIDEO_ID, "title": "小曲（现场）", "width": 160, "height": 90}).encode()

    monkeypatch.setattr(Runner, "run", download)
    monkeypatch.setattr("biliktv.media.pipeline.DATA_ROOT", tmp_path)
    monkeypatch.setattr("biliktv.media.downkyi.bridge_available", lambda: False)
    app = create_app(tmp_path / "studio", token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        sources = client.get("/api/capabilities").json()["sources"]
        assert [source["id"] for source in sources if source["available"]] == ["youtube"]
        resolved = client.post("/api/resolve", json={"text": SHORT}).json()
        assert (resolved["song"], resolved["artist"]) == ("小曲", "花子")
        result = client.post("/api/jobs", json={"link": resolved["link"], "mode": "none", "lyrics_source": "none"})
        assert result.status_code == 202
        deadline = time.monotonic() + 30
        while True:
            job = next(j for j in client.get("/api/state").json()["jobs"] if j["id"] == result.json()["id"])
            if job["status"] not in ("queued", "running"):
                break
            assert time.monotonic() < deadline
            time.sleep(0.03)
        assert job["status"] == "completed", job
        project = client.get(f"/api/assets/{job['asset_id']}/project").json()
        assert project["title"] == resolved["title"]
        assert project["video"] == "video.mp4" and project["audio"] == "audio.wav"
        assert project["duration"] == pytest.approx(1)
        assert not list((tmp_path / ".work").glob("job-*"))
