import threading
import time
from urllib.parse import quote

from fastapi.testclient import TestClient

from biliktv.core.config import Runner
from biliktv.media.downkyi import BilibiliSource, BridgeError, DownkyiProvider
from biliktv.media.sources import LocalSource, SourceRegistry, lyric_query
from biliktv.server import create_app


TOKEN = "source-provider-test-token-" + "s" * 24


def _wait_job(client: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(item for item in client.get("/api/state").json()["jobs"] if item["id"] == job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.03)
    raise AssertionError(f"Job {job_id} timed out")


def test_lyric_query_prefers_description_and_falls_back_to_video_title():
    title = "【Vsinger六人原创】布虎记（童年记忆的它，你还记得吗？）【2022贺岁纪】"
    assert lyric_query(title, "歌名：布虎记\n演唱：洛天依、乐正绫") == {
        "song": "布虎记",
        "artist": "洛天依、乐正绫",
    }
    assert lyric_query(title) == {"song": "布虎记", "artist": "Vsinger六人"}


def test_bilibili_resolve_exposes_editable_lyric_query():
    class FakeBridge:
        def call(self, *_args, **_kwargs):
            return {
                "title": "【活动】春风（MV）",
                "description": "歌曲：春风\n歌手：花子",
                "pages": [{"page": 1, "title": "正片"}],
            }

        def close(self):
            pass

    resolved = BilibiliSource(FakeBridge()).resolve("BV1Yq4y1h77V")
    assert (resolved["song"], resolved["artist"]) == ("春风", "花子")
    assert resolved["provider"] == "downkyi"
    assert "description" not in resolved


def test_downkyi_failure_keeps_local_upload_example_and_system_endpoints_working(tmp_path):
    class BrokenBridge:
        def call(self, *_args, **_kwargs):
            raise BridgeError("Downkyi 桥接程序已失效")

        def close(self):
            pass

    offline_downkyi = DownkyiProvider(bridge_factory=BrokenBridge, available_check=lambda: False)
    app = create_app(tmp_path / "studio", token=TOKEN, sources=SourceRegistry([offline_downkyi]))
    headers = {"Authorization": f"Bearer {TOKEN}"}

    source_video = tmp_path / "local.mp4"
    Runner().ffmpeg(
        "-f", "lavfi", "-i", "color=c=0x1d3557:s=160x90:r=10:d=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-c:v", "libx264", "-c:a", "aac", "-shortest", source_video,
    )

    with TestClient(app, base_url="http://127.0.0.1", headers=headers) as client:
        state = client.get("/api/state").json()
        assert state["capabilities"]["bilibili"] is False
        assert state["capabilities"]["sources"][0]["id"] == "downkyi"
        assert state["capabilities"]["sources"][0]["available"] is False

        caps = client.get("/api/capabilities").json()
        assert caps["sources"][0]["available"] is False

        diag = client.get("/api/diagnostics").json()
        assert diag["capabilities"]["sources"][0]["id"] == "downkyi" and diag["capabilities"]["sources"][0]["available"] is False

        # Legacy & provider-scoped account endpoints degrade gracefully without 500s.
        account = client.get("/api/account")
        assert account.status_code == 200
        assert account.json()["available"] is False and account.json()["authenticated"] is False
        assert client.delete("/api/account").status_code == 200
        assert client.post("/api/account/qr").status_code == 503

        # Remote Bilibili resolve/job requests report 503 unavailability cleanly.
        resolved = client.post("/api/resolve", json={"text": "BV1Yq4y1h77V"})
        assert resolved.status_code == 503
        assert "不可用" in resolved.json()["detail"]
        assert client.post("/api/jobs", json={"link": "BV1Yq4y1h77V", "mode": "none", "lyrics_source": "none"}).status_code == 503

        # Offline example and local upload generation continue working end-to-end.
        example_resp = client.post("/api/examples")
        assert example_resp.status_code == 202
        assert _wait_job(client, example_resp.json()["id"])["status"] == "completed"

        uploaded = client.post(
            "/api/uploads",
            content=source_video.read_bytes(),
            headers={"X-Filename": quote("本地素材.mp4")},
        )
        assert uploaded.status_code == 201
        local_job = client.post(
            "/api/jobs",
            json={"upload_id": uploaded.json()["id"], "mode": "none", "lyrics_source": "none"},
        )
        assert local_job.status_code == 202
        finished = _wait_job(client, local_job.json()["id"])
        assert finished["status"] == "completed"


def test_custom_provider_replaces_failed_downkyi_across_resolve_generate_cancel_and_auth(tmp_path):
    media_fixture = tmp_path / "provider_fixture.mp4"
    Runner().ffmpeg(
        "-f", "lavfi", "-i", "color=c=0x2a9d8f:s=160x90:r=10:d=1",
        "-f", "lavfi", "-i", "sine=frequency=523.25:duration=1",
        "-c:v", "libx264", "-c:a", "aac", "-shortest", media_fixture,
    )

    block_acquire = threading.Event()
    entered_acquire = threading.Event()
    closed_sessions: list[str] = []

    class CustomSession:
        def __init__(self, url: str, slow: bool = False):
            self.url = url
            self.label = "custom-song-42"
            self.slow = slow
            self._cancel = threading.Event()

        def acquire(self, directory, page: int = 1) -> dict:
            if self.slow:
                entered_acquire.set()
                self._cancel.wait(5)
                raise RuntimeError("cancelled")
            acquired = LocalSource(media_fixture).acquire(directory, page)
            return {**acquired, "title": f"替换源曲目 P{page}"}

        def close(self) -> None:
            closed_sessions.append(self.url)
            self._cancel.set()

    class CustomVideoProvider:
        id = "custom"
        platform = "custom"
        name = "自定义媒体源"
        supports_auth = True

        def __init__(self):
            self.logged_in = False

        def is_available(self) -> bool:
            return True

        def descriptor(self) -> dict:
            return {
                "id": self.id,
                "platform": self.platform,
                "name": self.name,
                "available": True,
                "placeholder": "粘贴 https://videos.example.org/... 链接",
                "auth": {"kind": "qr", "title": "自定义源扫码登录"},
            }

        def matches(self, text: str) -> bool:
            return text.strip().startswith("https://videos.example.org/")

        def resolve(self, text: str) -> dict:
            return {
                "id": "song-42",
                "page": 1,
                "title": "自定义源测试歌曲",
                "pages": [{"page": 1, "part": "第一乐章"}, {"page": 2, "part": "伴奏版"}],
                **lyric_query("自定义源测试歌曲", "歌名：星河\n歌手：测试歌手"),
            }

        def open_session(self, link: str):
            return CustomSession(link, slow=block_acquire.is_set() and "slow" in link)

        def account_status(self) -> dict:
            return {"authenticated": self.logged_in}

        def start_login(self) -> dict:
            return {"id": "qr-1", "image": "data:image/png;base64,AA=="}

        def poll_login(self, identifier: str) -> dict:
            assert identifier == "qr-1"
            self.logged_in = True
            return {"authenticated": True, "status": "authenticated"}

        def logout(self) -> dict:
            self.logged_in = False
            return {"authenticated": False}

        def close(self) -> None:
            pass

    dead_downkyi = DownkyiProvider(available_check=lambda: False)
    custom_provider = CustomVideoProvider()
    registry = SourceRegistry([dead_downkyi, custom_provider])
    app = create_app(tmp_path / "studio", token=TOKEN, sources=registry)
    headers = {"Authorization": f"Bearer {TOKEN}"}

    with TestClient(app, base_url="http://127.0.0.1", headers=headers) as client:
        state = client.get("/api/state").json()
        assert state["capabilities"]["bilibili"] is True
        by_id = {item["id"]: item for item in state["capabilities"]["sources"]}
        assert by_id["downkyi"]["available"] is False
        assert by_id["custom"]["available"] is True

        # Provider-scoped QR auth works cleanly while Downkyi remains disabled.
        assert client.get("/api/providers/downkyi/account").json()["available"] is False
        assert client.get("/api/providers/custom/account").json() == {
            "provider": "custom",
            "available": True,
            "authenticated": False,
        }
        qr = client.post("/api/providers/custom/account/qr").json()
        assert qr["id"] == "qr-1"
        assert client.get("/api/providers/custom/account/qr/qr-1").json()["status"] == "authenticated"
        assert client.get("/api/providers/custom/account").json()["authenticated"] is True
        assert client.delete("/api/providers/custom/account").json()["authenticated"] is False

        # Resolve & generate through the custom replacement provider.
        resolved = client.post("/api/resolve", json={"text": "https://videos.example.org/watch/42"})
        assert resolved.status_code == 200
        assert resolved.json()["provider"] == "custom"
        assert (resolved.json()["song"], resolved.json()["artist"]) == ("星河", "测试歌手")

        created = client.post(
            "/api/jobs",
            json={
                "link": "https://videos.example.org/watch/42",
                "page": 2,
                "mode": "none",
                "lyrics_source": "none",
            },
        )
        assert created.status_code == 202, created.text
        finished = _wait_job(client, created.json()["id"])
        assert finished["status"] == "completed", finished
        project = client.get(f"/api/assets/{finished['asset_id']}/project").json()
        assert project["title"] == "替换源曲目 P2"

        # Job cancellation closes the active provider session immediately.
        block_acquire.set()
        slow_job = client.post(
            "/api/jobs",
            json={"link": "https://videos.example.org/watch/slow", "mode": "none", "lyrics_source": "none"},
        )
        assert slow_job.status_code == 202
        assert entered_acquire.wait(3)
        cancelled = client.post(f"/api/jobs/{slow_job.json()['id']}/cancel")
        assert cancelled.status_code == 200
        assert _wait_job(client, slow_job.json()["id"])["status"] == "cancelled"
        assert "https://videos.example.org/watch/slow" in closed_sessions
