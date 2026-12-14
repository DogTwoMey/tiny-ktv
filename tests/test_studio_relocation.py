import hashlib
import json
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3

from fastapi.testclient import TestClient

from biliktv.core.studio import Studio
from biliktv.lyrics.subtitles import save_project
from biliktv.server import create_app

TOKEN = "studio-relocation-test-token"


def write_project(root):
    folder = root / "library" / "歌曲 × 乐队_project_a76e1241"
    folder.mkdir(parents=True)
    for name in ("video.m4s", "audio.wav", "preview.mp4"):
        (folder / name).write_bytes(b"sample")
    path = folder / "subtitles.json"
    save_project(path, {
        "version": 1, "title": "歌曲", "language": "zh", "duration": 4,
        "key": 0, "video": "video.m4s", "audio": "audio.wav", "cues": [],
    })
    return path


def test_legacy_database_after_application_folder_rename(tmp_path):
    old = tmp_path / "old" / ".local" / "studio"
    new = tmp_path / "new" / ".local" / "studio"
    path = write_project(old)
    revision = hashlib.sha256(path.read_bytes()).hexdigest()
    with closing(sqlite3.connect(old / "studio.sqlite3")) as db, db:
        db.execute("CREATE TABLE records(kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id))")
        asset = {"id": "song", "kind": "project", "path": str(path), "title": "歌曲"}
        db.execute("INSERT INTO records VALUES ('asset', 'song', ?)", (json.dumps(asset),))
    (tmp_path / "old").rename(tmp_path / "new")

    app = create_app(new, token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        result = client.get("/api/assets/song/project")
        assert result.status_code == 200
        assert result.json()["revision"] == revision
        assert "可播放" in client.get("/api/state").json()["library"][0]["readiness"]
        assert client.get("/api/assets/song/media").content == b"sample"
        assert app.state.studio.register(new / path.relative_to(old))["id"] == "song"
    with closing(Studio(new)) as reopened:
        assert reopened.project("song")["revision"] == revision
        assert len(reopened.records("asset")) == 1


def test_copied_studio_uses_its_own_files_and_preserves_external_sources(tmp_path):
    old = tmp_path / "first"
    new = tmp_path / "second"
    external = tmp_path / "elsewhere" / "library" / "movie.mp4"
    external.parent.mkdir(parents=True)
    external.write_bytes(b"external")
    with closing(Studio(old)) as studio:
        path = write_project(old)
        song = studio.register(path)
        output = studio.output / "movie.mp4"
        output.write_bytes(b"output")
        movie = studio.register(output, source_asset_id=song["id"])
        outside = studio.register(external)
        archive = studio.uploads / "song.zip"
        archive.write_bytes(b"archive")
        recording = old / "recordings" / "practice.wav"
        recording.parent.mkdir()
        recording.write_bytes(b"practice")
        studio.put("upload", {"id": "upload", "path": str(archive)})
        studio.put("recipe", {"id": "retry", "operation": "import", "path": str(archive)})
        studio.put("practice_recording", {"id": "practice", "path": str(recording)})
        audio = studio.register(recording)
    shutil.copytree(old, new)
    with closing(Studio(new)) as studio:
        assert studio.get("asset", song["id"])["path"] == str(new / path.relative_to(old))
        assert studio.media(movie["id"]) == new / "library/movie.mp4"
        assert studio.media(outside["id"]) == external
        assert studio.project_id(movie["id"]) == song["id"]
        assert studio.media(audio["id"]) == new / "recordings/practice.wav"
        assert Path(studio.get("upload", "upload")["path"]) == new / "uploads/song.zip"
        assert Path(studio.get("recipe", "retry")["path"]) == new / "uploads/song.zip"
        assert Path(studio.get("practice_recording", "practice")["path"]) == new / "recordings/practice.wav"


def test_missing_project_reports_recoverable_error(tmp_path):
    app = create_app(tmp_path, token=TOKEN)
    path = write_project(tmp_path)
    song = app.state.studio.register(path)
    path.rename(path.with_suffix(".saved"))
    with TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        for route in ("project", "media", "production"):
            response = client.get(f"/api/assets/{song['id']}/{route}")
            assert response.status_code == 400
            assert "工程文件" in response.json()["detail"]
            assert str(tmp_path) not in response.json()["detail"]
        assert client.get("/api/state").json()["library"][0]["readiness"] == ["工程不可用"]
