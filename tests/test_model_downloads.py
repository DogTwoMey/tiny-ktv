import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from biliktv.core import models
from biliktv.core.config import Cancelled
from biliktv.core.models import CATALOG, DownloadBusy, ModelDownloads, ensure_file, model_lock, pack_model, sha256, unpack_model
from biliktv.core.studio import Studio
from biliktv.server import create_app


@pytest.fixture
def model_host():
    payload = b"local-model-fixture" * 40000
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            value = self.headers.get("Range")
            seen.append(value)
            start = int(value.removeprefix("bytes=").removesuffix("-")) if value else 0
            self.send_response(206 if start else 200)
            if start:
                self.send_header("Content-Range", f"bytes {start}-{len(payload)-1}/{len(payload)}")
            self.send_header("Content-Length", str(len(payload) - start))
            self.end_headers()
            try:
                self.wfile.write(payload[start:])
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/model", payload, seen
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def catalog(tmp_path, monkeypatch, model_host):
    url, data, _ = model_host
    files = (("fixture/model.bin", url, len(data), hashlib.sha256(data).hexdigest()),)
    specs = {key: {"label": key, "source": "fixture", "description": "", "files": files} for key in ("tiny", "shared")}
    monkeypatch.setattr(models, "CATALOG", specs)
    monkeypatch.setattr(models, "MODEL_ROOT", tmp_path / "models")
    monkeypatch.setattr(models, "PACKAGED", False)
    return specs, models.model_path(files[0][0]), data


@pytest.mark.parametrize("bundled", [False, True], ids=["user-cache", "legacy-manifest"])
def test_packaged_separation_validates_models(tmp_path, bundled):
    bundle = tmp_path / "工作室 runtime"
    data = tmp_path / "用户 data"
    cache = data / ".models"
    cache.mkdir(parents=True)
    weights = bundle / "models"
    weights.mkdir(parents=True)
    payload = b"valid"
    manifest = {}
    for identifier in ("vocal", "karaoke", "gender"):
        for name, *_ in CATALOG[identifier]["files"]:
            (cache / name).write_bytes(payload)
            if bundled:
                (weights / name).write_bytes(payload)
                manifest[name] = {"size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    if bundled:
        (weights / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    program = """
import hashlib
from pathlib import Path
import sys
from unittest.mock import patch

import pytest
from biliktv.core import models
from biliktv.media.separate import prepare_models

expected = Path(sys.argv[1]).resolve()
for key in ("vocal", "karaoke", "gender"):
    spec = models.CATALOG[key]
    spec["files"] = tuple((name, url, 5, hashlib.sha256(b"valid").hexdigest()) for name, url, *_ in spec["files"])
with patch("requests.get", side_effect=AssertionError("Unexpected network access")):
    assert prepare_models() == expected
    assert prepare_models("roles", split_harmony=True) == expected
    if (expected / "manifest.json").exists():
        vocal = expected / models.VOCAL_MODEL
        vocal.write_bytes(b"wrong")
        assert prepare_models("singers") == prepare_models("backing") == expected
        with pytest.raises(RuntimeError, match="内置模型"):
            prepare_models()
        vocal.write_bytes(b"valid")
        (expected / "manifest.json").write_text("{}", encoding="utf-8")
        with pytest.raises(RuntimeError, match="内置模型"):
            prepare_models()
    else:
        files = [expected / name for name in (models.VOCAL_MODEL, models.GENDER_MODEL, models.KARAOKE_MODEL)]
        for path in files:
            path.write_bytes(b"wrong")
            path.with_suffix(path.suffix + ".part").write_bytes(b"valid")
        assert prepare_models("roles", split_harmony=True) == expected
        assert all(path.read_bytes() == b"valid" for path in files)
"""
    env = {**os.environ, "BILIKTV_BUNDLE_ROOT": str(bundle), "BILIKTV_DATA_DIR": str(data), "LOCALAPPDATA": str(data)}
    subprocess.run(
        [sys.executable, "-s", "-B", "-X", "utf8", "-c", program, str(weights if bundled else cache)],
        env=env, cwd=Path(__file__).resolve().parents[1], check=True, timeout=30,
    )


def test_cancel_resume_and_hash_repair(catalog, model_host):
    specs, path, data = catalog
    _, url, size, digest = specs["tiny"]["files"][0]
    cancelled = threading.Event()

    def check():
        if cancelled.is_set():
            raise Cancelled()

    def progress(count, _total, stage):
        if stage == "downloading" and count:
            cancelled.set()

    with pytest.raises(Cancelled):
        ensure_file(path, url, size, digest, check=check, progress=progress)
    partial = path.with_suffix(".bin.part")
    downloaded = partial.stat().st_size
    assert 0 < downloaded < size and not path.exists()
    ensure_file(path, url, size, digest)
    assert model_host[2][-1] == f"bytes={downloaded}-"
    assert path.read_bytes() == data and not partial.exists()
    before = len(model_host[2])
    ensure_file(path, url, size, digest)
    assert len(model_host[2]) == before
    path.write_bytes(b"x" * size)
    ensure_file(path, url, size, digest)
    assert path.read_bytes() == data


def test_file_lock_cancellation_and_manager_conflict(catalog):
    _, path, _ = catalog
    manager = ModelDownloads()
    with model_lock(path):
        assert manager.start("tiny")["active"] == "tiny"
        assert manager.start("tiny")["active"] == "tiny"
        with pytest.raises(DownloadBusy):
            manager.start("shared")
        manager.cancel("tiny")
        manager.thread.join(3)
        assert not manager.thread.is_alive()
    assert manager.snapshot()["models"][0]["status"] == "cancelled"
    manager.start("tiny")
    manager.thread.join(5)
    assert not manager.thread.is_alive()
    result = manager.snapshot()
    assert result["models"][0]["verified"]
    assert result["model_bytes"] == path.stat().st_size
    path.write_bytes(b"x" * path.stat().st_size)
    assert not manager.snapshot()["models"][0]["verified"]
    manager.close()
    with pytest.raises(DownloadBusy):
        manager.start("tiny")


def test_download_failure_retry_and_restart_cache(catalog, monkeypatch):
    original = models.ensure_file
    monkeypatch.setattr(models, "ensure_file", lambda *a, **kw: (_ for _ in ()).throw(OSError("secret-path")))
    manager = ModelDownloads()
    manager.start("tiny")
    manager.thread.join(3)
    state = manager.snapshot()
    assert state["models"][0]["status"] == "failed" and state["active"] is None
    assert "secret-path" not in json.dumps(state)
    monkeypatch.setattr(models, "ensure_file", original)
    manager.start("tiny")
    manager.thread.join(5)
    assert manager.snapshot()["models"][0]["status"] == "ready"
    manager.close()
    restarted = ModelDownloads()
    assert restarted.snapshot()["models"][0]["status"] == "cached"
    restarted.close()


def test_offline_pack_roundtrip_and_existing_export_preserved(catalog, tmp_path, monkeypatch):
    _, path, data = catalog
    models.prepare("tiny")
    output = pack_model("tiny", tmp_path / "model.zip")
    assert output.with_suffix(".zip.sha256").read_text(encoding="ascii").startswith(sha256(output))
    with zipfile.ZipFile(output) as archive:
        assert set(archive.namelist()) == {"MODEL_PACK.json", ".models/fixture/model.bin"}
    original = output.read_bytes()
    with pytest.raises(FileExistsError):
        pack_model("tiny", output)
    assert output.read_bytes() == original
    path.unlink()
    monkeypatch.setattr("biliktv.core.models.requests.get", lambda *a, **kw: pytest.fail("Offline import used network"))
    assert unpack_model(output) == "tiny"
    assert path.read_bytes() == data


@pytest.mark.parametrize("variant", ["traversal", "duplicate", "corrupt", "symlink", "huge", "unknown"])
def test_bad_pack_does_not_mutate_cache(catalog, variant):
    _, path, data = catalog
    path.parent.mkdir(parents=True)
    path.write_bytes(b"keep-existing-file")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("MODEL_PACK.json", json.dumps({"format": 1, "model": "unknown" if variant == "unknown" else "tiny"}))
        name = ".models/fixture/model.bin"
        if variant == "symlink":
            name = zipfile.ZipInfo(name)
            name.external_attr = 0o120777 << 16
        archive.writestr(name, b"x" * len(data) if variant == "corrupt" else data + b"x" if variant == "huge" else data)
        if variant == "traversal":
            archive.writestr("../outside", b"no")
        if variant == "duplicate":
            with pytest.warns(UserWarning):
                archive.writestr(".models/fixture/model.bin", data)
    buffer.seek(0)
    with pytest.raises(ValueError):
        unpack_model(buffer)
    assert path.read_bytes() == b"keep-existing-file"


def test_authenticated_api_prepares_without_ai_and_shutdown_cancels(catalog, tmp_path, monkeypatch):
    monkeypatch.setattr(Studio, "ai_dependencies", staticmethod(lambda: {"separation": False}))
    app = create_app(tmp_path / "studio", token="model-download-unit-test-token")
    _, path, _ = catalog
    with TestClient(app, base_url="http://127.0.0.1") as client:
        endpoint = "/api/models/tiny/download"
        assert client.post(endpoint).status_code == 401
        client.headers["Authorization"] = "Bearer model-download-unit-test-token"
        assert client.post("/api/models/unknown/download").status_code == 404
        with model_lock(path):
            assert client.post(endpoint).status_code == 202
            assert client.post("/api/models/shared/download").status_code == 409
            assert client.get("/api/capabilities").json()["active"] == "tiny"
            assert client.delete(endpoint).status_code == 200
            app.state.ctx.model_downloads.thread.join(3)
        assert client.post(endpoint).status_code == 202
        app.state.ctx.model_downloads.thread.join(5)
        state = client.get("/api/capabilities").json()
        assert state["models"][0]["verified"] and not state["dependencies"]["separation"]
        assert str(tmp_path) not in json.dumps(state)
    assert app.state.ctx.model_downloads.closed


@pytest.fixture
def singing_cache(tmp_path, monkeypatch, model_host):
    url, payload, _ = model_host
    name = f"{models.HYPERSYNC_DIRECTORY}/model.safetensors"
    monkeypatch.setattr(models, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(models, "MODEL_ROOT", tmp_path / ".models")
    monkeypatch.setattr(models, "_hypersync_runtime", lambda: True)
    monkeypatch.setitem(CATALOG["hypersync"], "files", ((name, url, len(payload), hashlib.sha256(payload).hexdigest()),))
    return models.model_path(name)


def test_hypersync_opt_in_download_restart_revoke(singing_cache, tmp_path, model_host, monkeypatch):
    app = create_app(tmp_path / "studio", token="test-hypersync-consent-local")
    download = "/api/models/hypersync/download"
    consent = "/api/models/hypersync/consent"
    with TestClient(app, base_url="http://127.0.0.1") as client:
        def status():
            caps = client.get("/api/capabilities").json()
            card = next(m for m in caps["models"] if m["id"] == "hypersync")
            assert card["alignment_default"] == any(op.get("model_id") == "hypersync" for op in caps["operations"])
            return card

        assert client.post(consent, json={}).status_code == 401
        client.headers["Authorization"] = "Bearer test-hypersync-consent-local"
        initial = status()
        assert not initial["noncommercial_accepted"] and not initial["download_available"]
        payload = {"noncommercial": True, "revision": initial["license_revision"]}
        for invalid in ({"noncommercial": "true"}, {"noncommercial": 1}, {"revision": "old"}):
            assert client.post(consent, json={**payload, **invalid}).status_code in (400, 422)
        assert client.post(download).status_code == 400
        with pytest.raises(ValueError, match="非商业"):
            models.prepare("hypersync")
        assert not model_host[2] and not singing_cache.exists()
        assert client.post(consent, json=payload).is_success
        assert status()["download_available"] and not status()["alignment_default"]
        assert client.post(download).status_code == 202
        app.state.ctx.model_downloads.thread.join(5)
        assert status()["alignment_default"] and status()["verified"]
        assert models.hypersync_directory() == singing_cache.parent
        assert next(m for m in ModelDownloads().snapshot()["models"] if m["id"] == "hypersync")["alignment_default"]
        with monkeypatch.context() as ctx:
            ctx.setattr(models, "_hypersync_runtime", lambda: False)
            assert not status()["alignment_default"]
        assert client.post(consent, json={**payload, "noncommercial": False}).is_success
        assert not status()["alignment_default"] and singing_cache.exists()
        assert client.post(download).status_code == 400
        assert models.hypersync_directory() is None
        assert len(model_host[2]) == 1


def test_hypersync_cache_requires_current_consent_and_valid_files(singing_cache, model_host, monkeypatch):
    from biliktv.lyrics.alignment import alignment_model_cached, whisper_model_cached

    singing_cache.parent.mkdir(parents=True)
    singing_cache.write_bytes(model_host[1])
    monkeypatch.setenv("BILIKTV_HYPERSYNC_DIR", str(singing_cache.parent))
    project = {"duration": 180, "cues": [{"tokens": [{"text": "春风"}]}]}
    dl = ModelDownloads()
    assert not alignment_model_cached(project)
    dl.set_hypersync_consent(True, models.HYPERSYNC_LICENSE)
    assert alignment_model_cached(project) and not whisper_model_cached(project)
    assert not alignment_model_cached({**project, "duration": 8})
    with monkeypatch.context() as ctx:
        ctx.setattr(models, "HYPERSYNC_LICENSE", "changed")
        assert not alignment_model_cached(project)
    singing_cache.write_bytes(b"x" * len(model_host[1]))
    assert not alignment_model_cached(project)
    models._consent_file().write_text("{", encoding="utf8")
    assert not models.hypersync_accepted()


def test_revoke_hypersync_stops_pending_download(singing_cache, model_host):
    dl = ModelDownloads()
    dl.set_hypersync_consent(True, models.HYPERSYNC_LICENSE)
    with model_lock(singing_cache):
        dl.start("hypersync")
        dl.set_hypersync_consent(False, models.HYPERSYNC_LICENSE)
        dl.thread.join(3)
    assert not model_host[2] and not singing_cache.exists()
    assert dl.states["hypersync"]["status"] == "cancelled"


def test_catalog_hashes_and_paths_are_fixed():
    assert set(CATALOG.keys()) == {
        "vocal",
        "karaoke",
        "gender",
        "small",
        "turbo",
        "large-v3",
        "3dspeaker-timbre",
        "hypersync",
    }
    for spec in CATALOG.values():
        assert spec.get("runtime_status", "integrated") == "integrated"
        for name, url, size, digest in spec["files"]:
            assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
            assert url.startswith("https://") and size > 0
            assert not Path(name).is_absolute() and ".." not in Path(name).parts
