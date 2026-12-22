"""Exercise authentication, media delivery and real pipeline work through HTTP."""
from io import BytesIO
import json
import time
from urllib.parse import quote

import pytest
import requests
from fastapi.testclient import TestClient

from biliktv.core.config import Runner
from biliktv.server import create_app, private_url

TOKEN = "studio-test-token-" + "a" * 32


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000),
                    headers={"Authorization": "Bearer " + TOKEN}) as client:
        yield client


def test_studio_static_types_ignore_system_file_associations(tmp_path, monkeypatch):
    import mimetypes

    mimetypes.init()
    web = tmp_path / "dist"
    (web / "assets").mkdir(parents=True)
    for name in ("index.html", "assets/entry.js", "assets/theme.css", "sw.js", "pitch-worklet.js", "manifest.webmanifest"):
        (web / name).write_text("fixture", encoding="utf-8")
        monkeypatch.setitem(mimetypes.types_map, "." + name.split(".")[-1], "text/plain")

    app = create_app(tmp_path / "studio", token=TOKEN, static_dir=web)
    with TestClient(app, base_url="http://127.0.0.1") as browser:
        for path, media in {
            "/": "text/html",
            "/assets/entry.js": "text/javascript",
            "/assets/theme.css": "text/css",
            "/sw.js": "text/javascript",
            "/pitch-worklet.js": "text/javascript",
            "/manifest.webmanifest": "application/manifest+json",
        }.items():
            response = browser.get(path)
            assert response.status_code == 200
            assert response.headers["content-type"].split(";")[0] == media
            assert response.headers["x-content-type-options"] == "nosniff"
            assert browser.get(path, headers={"If-None-Match": response.headers["etag"]}).status_code == 304
        missing = browser.get("/assets/missing.js")
        assert missing.status_code == 404 and missing.headers["content-type"].startswith("application/json")


def test_lan_start_is_opt_in_and_local(client):
    assert client.get("/api/network").json()["lan_on_start"] is False
    remote = TestClient(client.app, base_url="http://127.0.0.1", client=("192.168.1.12", 50001),
                        headers={"Authorization": "Bearer " + TOKEN})
    assert remote.put("/api/network/startup", json=True).status_code == 403
    remote.close()
    for enabled in (True, False):
        assert client.put("/api/network/startup", json=enabled).status_code == 200
        assert client.get("/api/network").json()["lan_on_start"] is enabled


def test_windows_update_is_local_and_uses_the_stable_release_installer(client, monkeypatch):
    path = "/api/maintenance/check-update"
    monkeypatch.setattr("biliktv.api.routes_system.WINDOWS_VERSION", "1.9.0")
    name = "tiny-ktv-Studio-1.10.0-win-x64-setup.exe"
    base = "https://github.com/DogTwoMey/tiny-ktv/releases"
    installer = f"{base}/download/v1.10.0/{name}"
    asset = {"name": name, "state": "uploaded", "browser_download_url": installer}
    release = {"draft": False, "prerelease": False, "tag_name": "v1.10.0", "assets": [asset]}
    calls = []

    def github(url, **kwargs):
        calls.append(url)
        assert kwargs["allow_redirects"] is False
        assert "Authorization" not in kwargs["headers"]
        response = requests.Response()
        response.status_code = 200
        response.raw = BytesIO(json.dumps(release).encode())
        return response

    monkeypatch.setattr(requests, "get", github)
    assert client.get("/api/network").json()["windows_version"] == "1.9.0"
    assert client.post(path, headers={"Authorization": ""}).status_code == 401
    remote = TestClient(client.app, base_url="http://127.0.0.1", client=("192.168.1.12", 50001),
                        headers={"Authorization": "Bearer " + TOKEN})
    assert remote.get("/api/network").json()["windows_version"] is None
    assert remote.post(path).status_code == 403
    remote.close()
    assert not calls
    assert client.post(path).json() == {
        "newer": True, "latest": "1.10.0", "release_url": f"{base}/tag/v1.10.0", "installer_url": installer,
    }
    assert calls == ["https://api.github.com/repos/DogTwoMey/tiny-ktv/releases/latest"]
    asset["browser_download_url"] = "https://example.org/unverified.exe"
    assert client.post(path).json()["installer_url"] is None
    asset["browser_download_url"] = installer
    monkeypatch.setattr("biliktv.api.routes_system.WINDOWS_VERSION", "1.10.0")
    status = client.post(path).json()
    assert status["newer"] is False and status["installer_url"] is None
    release["prerelease"] = True
    assert client.post(path).status_code == 502
    release.update(prerelease=False, tag_name="v1.11.0/other")
    assert client.post(path).status_code == 502
    release["tag_name"] = "v1.1"
    assert client.post(path).status_code == 502
    release["tag_name"] = "v1.1.0"
    asset["name"] = "tiny-ktv-Studio-1.1.0-win-x64-setup.exe"
    asset["browser_download_url"] = f"{base}/download/v1.1.0/{asset['name']}"
    monkeypatch.setattr("biliktv.api.routes_system.WINDOWS_VERSION", "1.1.1")
    status = client.post(path).json()
    assert status["latest"] == "1.1.0" and not status["newer"] and status["installer_url"] is None


def test_auth_origin_host_and_settings_roundtrip(client):
    assert client.get("/api/health", headers={"Authorization": ""}).json() == {"status": "ok"}
    assert client.get("/api/state", headers={"Authorization": ""}).status_code == 401
    assert client.get("/api/state", headers={"Host": "evil.example"}).status_code == 403
    assert client.post("/api/jobs", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    defaults = client.get("/api/state").json()["settings"]
    changed = {**defaults, "default_key": -2, "lyric_font_size": 64, "lyrics_source": "import"}
    assert client.put("/api/settings", json=changed).json() == changed
    assert client.get("/api/state").json()["settings"] == changed
    assert client.put("/api/settings", json={**changed, "default_key": True}).status_code == 422
    assert client.put("/api/settings", json={**changed, "lyric_color": "red;bad"}).status_code == 422
    assert client.post("/api/jobs", json={"link": "https://evil.example/movie"}).status_code == 400


def test_capabilities_describes_tasks_without_loading_or_downloading_models(client, monkeypatch):
    monkeypatch.setattr(client.app.state.studio, 'ai_dependencies', lambda: {'separation': False, 'transcription': False, 'alignment': False})
    response = client.get('/api/capabilities')
    assert response.status_code == 200
    value = response.json()
    assert value['active'] is None
    assert value['export'] == ['video', 'audio', 'stems', 'project']
    operations = {(item['id'], item.get('model_id')): item for item in value['operations']}
    assert operations['export', None]['available'] is True
    assert operations['harmony', 'spectral']['available'] is True
    assert operations['separate', 'vocal']['available'] is False
    monkeypatch.setattr('biliktv.core.config.ffmpeg_path', lambda: 'biliktv-missing-media-runtime-test.exe')
    unavailable = client.get('/api/capabilities').json()['operations']
    assert next(item for item in unavailable if item['id'] == 'produce')['blockers'] == [{'code': 'missing_media_runtime'}]
    assert next(item for item in unavailable if item['id'] == 'export')['available'] is True
    assert not client.app.state.studio.records('job')
    assert client.get('/api/capabilities', headers={'Authorization': ''}).status_code == 401


def wait_job(client, identifier):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/state").json()["jobs"] if j["id"] == identifier)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("Media job did not finish")


def test_real_local_video_to_playable_ktv_and_http_ranges(client, tmp_path):
    source = tmp_path / "fixture.mp4"
    Runner().ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264",
                    "-c:a", "aac", "-shortest", source)
    response = client.post("/api/uploads", content=source.read_bytes(), headers={"X-Filename": quote("练唱.mp4")})
    assert response.status_code == 201, response.text
    upload = response.json()
    assert upload["title"] == "练唱"
    settings = client.get("/api/state").json()["settings"]
    assert client.put("/api/settings", json={**settings, "default_key": -2}).status_code == 200
    response = client.post("/api/jobs", json={"upload_id": upload["id"], "mode": "none", "key": 1,
                                               "lyrics_source": "none"})
    assert response.status_code == 202, response.text
    job = wait_job(client, response.json()["id"])
    assert job["status"] == "completed", job
    project = client.get(f"/api/assets/{job['asset_id']}/project").json()
    assert project["key"] == 0
    assert client.get(f"/api/assets/{job['asset_id']}/production").json()["mix_defaults"]["key"] == 0
    assert client.app.state.studio.get("recipe", job["id"])["request"]["key"] == 0
    url = "/api/assets/" + job["asset_id"] + "/media"
    response = client.get(url, headers={"Range": "bytes=0-99"})
    assert response.status_code == 206
    assert len(response.content) == 100
    assert response.headers["content-range"].startswith("bytes 0-99/")
    assert response.headers["cache-control"] == "no-store"
    assert client.head(url).status_code == 200
    assert client.get(url + "?token=" + TOKEN, headers={"Authorization": ""}).status_code == 200
    assert client.get("/api/state?token=" + TOKEN, headers={"Authorization": ""}).status_code == 401
    assert client.get(url, headers={"Authorization": ""}).status_code == 401
    state = client.get("/api/state").json()
    assert "path" not in state["library"][0]
    assert client.post("/api/cast", json={"asset_id": job["asset_id"], "device_id": "x"}).status_code == 400


def test_generate_retry_uses_original_pitch(client, tmp_path, monkeypatch):
    studio = client.app.state.studio
    studio.put("upload", {"id": "retry-source", "title": "retry source", "path": str(tmp_path / "source.mp4")})
    studio.put("job", {"id": "old-generate", "status": "failed"})
    studio.put("recipe", {"id": "old-generate", "operation": "generate",
                          "request": {"upload_id": "retry-source", "mode": "none", "lyrics_source": "none", "key": -5}})
    captured = {}

    def make_ktv(_page, _mode, key, *_args, **_kwargs):
        captured["pipeline_key"] = key
        return tmp_path / "source.mp4"

    def submit(_title, action, *, recipe):
        captured["recipe"] = recipe
        action(Runner(), lambda _stage: None, "retried-generate")
        return {"id": "retried-generate"}

    monkeypatch.setattr("biliktv.core.studio.make_ktv", make_ktv)
    monkeypatch.setattr(studio, "register", lambda *_args, **_kwargs: {"id": "retry-asset", "kind": "video"})
    monkeypatch.setattr(studio, "submit", submit)
    response = client.post("/api/jobs/old-generate/retry")
    assert response.status_code == 202, response.text
    assert captured["pipeline_key"] == 0
    assert captured["recipe"]["request"]["key"] == 0


def test_project_import_path_escape_and_remote_import_rejected(client, tmp_path):
    from biliktv.lyrics.subtitles import save_project
    folder = tmp_path / "project"
    folder.mkdir()
    external = tmp_path / "secret.mp4"
    external.write_bytes(b"private")
    project = {"version": 1, "title": "fixture", "language": "zh", "key": 0, "duration": 2,
               "video": "../secret.mp4", "audio": "../secret.mp4", "cues": []}
    path = folder / "subtitles.json"
    save_project(path, project)
    assert client.post("/api/assets/import", json={"path": str(path)}).status_code == 400
    with TestClient(client.app, base_url="http://127.0.0.1", client=("192.168.1.2", 50000),
                    headers={"Authorization": "Bearer " + TOKEN}) as remote:
        assert remote.post("/api/assets/import", json={"path": str(external)}).status_code == 403


def test_expiring_dlna_media_ticket_has_no_api_authority(client, tmp_path):
    path = tmp_path / "video.mp4"
    path.write_bytes(b"0" * 200)
    asset = client.app.state.studio.register(path)
    client.app.state.tickets["scopedticket"] = {"asset_id": asset["id"], "expires": time.time() + 10, "address": "127.0.0.1"}
    client.app.state.tickets["expiredticket"] = {"asset_id": asset["id"], "expires": 1, "address": "127.0.0.1"}
    assert client.get("/api/cast/media/expiredticket", headers={"Authorization": ""}).status_code == 404
    response = client.get("/api/cast/media/scopedticket", headers={"Authorization": "", "Range": "bytes=10-19"})
    assert response.status_code == 206
    assert response.content == b"0" * 10
    assert client.get("/api/state", headers={"Authorization": "Bearer scopedticket"}).status_code == 401


def test_cast_state_requires_a_successful_video_get_even_if_renderer_reports_playing(client, tmp_path, monkeypatch):
    video = tmp_path / "cast.mp4"
    video.write_bytes(b"video" * 100)
    asset = client.app.state.studio.register(video)
    client.app.state.tickets["scopedticket"] = {"asset_id": asset["id"], "device_id": "room", "expires": time.time() + 60, "address": "127.0.0.1"}
    monkeypatch.setattr(client.app.state.caster, "control", lambda *args: {"CurrentTransportState": "PLAYING"})
    client.app.state.ctx.trusted_cast = {"device_id": "room", "address": "127.0.0.1"}
    query = lambda: client.post("/api/cast/control", json={"device_id": "room", "action": "state"}).json()
    assert query()["media_requested"] is False
    assert client.head("/api/cast/media/scopedticket", headers={"Authorization": ""}).status_code == 200
    assert query()["media_requested"] is False
    assert client.get("/api/cast/media/scopedticket", headers={"Authorization": "", "Range": "bytes=9999-"}).status_code == 416
    assert query()["media_http_status"] == 416
    assert query()["media_requested"] is False
    assert client.get("/api/cast/media/scopedticket", headers={"Authorization": "", "Range": "bytes=0-9"}).status_code == 206
    assert query()["media_requested"] is True
    assert query()["media_http_status"] == 206


@pytest.mark.parametrize("url", ["http://127.0.0.1:8930", "http://169.254.169.254", "https://192.168.1.2",
                                   "http://user@192.168.1.2", "http://example.com", "http://10.1.1.1/private"])
def test_public_origin_rejects_unsafe_configuration(url):
    with pytest.raises(ValueError):
        private_url(url)
