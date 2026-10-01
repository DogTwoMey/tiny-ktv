import hashlib
import io
import json
from pathlib import Path
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from biliktv import model_catalog, model_downloads
from biliktv.models import ensure_file, model_lock, sha256
from biliktv.runtime import Cancelled


@pytest.fixture
def model_host():
    payload = b'local-model-fixture' * 40000
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            value = self.headers.get('Range')
            seen.append(value)
            start = int(value.removeprefix('bytes=').removesuffix('-')) if value else 0
            self.send_response(206 if start else 200)
            if start:
                self.send_header('Content-Range', f'bytes {start}-{len(payload)-1}/{len(payload)}')
            self.send_header('Content-Length', str(len(payload) - start))
            self.end_headers()
            try:
                self.wfile.write(payload[start:])
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{server.server_port}/model', payload, seen
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def catalog(tmp_path, monkeypatch, model_host):
    url, data, _ = model_host
    files = (('fixture/model.bin', url, len(data), hashlib.sha256(data).hexdigest()),)
    specs = {key: {'label': key, 'source': 'fixture', 'description': '', 'files': files} for key in ('tiny', 'shared')}
    monkeypatch.setattr(model_catalog, 'CATALOG', specs)
    monkeypatch.setattr(model_downloads, 'CATALOG', specs)
    monkeypatch.setattr(model_catalog, 'MODEL_ROOT', tmp_path / 'models')
    monkeypatch.setattr(model_catalog, 'PACKAGED', False)
    return specs, model_catalog.model_path(files[0][0]), data


def test_cancel_resume_and_hash_repair(catalog, model_host):
    specs, path, data = catalog
    _, url, size, digest = specs['tiny']['files'][0]
    cancelled = threading.Event()

    def check():
        if cancelled.is_set():
            raise Cancelled()

    def progress(count, total, stage):
        if stage == 'downloading' and count:
            cancelled.set()

    with pytest.raises(Cancelled):
        ensure_file(path, url, size, digest, check=check, progress=progress)
    partial = path.with_suffix('.bin.part')
    downloaded = partial.stat().st_size
    assert 0 < downloaded < size and not path.exists()
    ensure_file(path, url, size, digest)
    assert model_host[2][-1] == f'bytes={downloaded}-'
    assert path.read_bytes() == data and not partial.exists()
    before = len(model_host[2])
    ensure_file(path, url, size, digest)
    assert len(model_host[2]) == before
    path.write_bytes(b'x' * size)
    ensure_file(path, url, size, digest)
    assert path.read_bytes() == data


def test_file_lock_cancellation_and_manager_conflict(catalog):
    _, path, _ = catalog
    manager = model_downloads.ModelDownloads()
    with model_lock(path):
        assert manager.start('tiny')['active'] == 'tiny'
        assert manager.start('tiny')['active'] == 'tiny'
        with pytest.raises(model_downloads.DownloadBusy):
            manager.start('shared')
        manager.cancel('tiny')
        manager.thread.join(3)
        assert not manager.thread.is_alive()
    assert manager.snapshot()['models'][0]['status'] == 'cancelled'
    manager.start('tiny')
    manager.thread.join(5)
    assert not manager.thread.is_alive()
    result = manager.snapshot()
    assert result['models'][0]['verified']
    assert result['model_bytes'] == path.stat().st_size
    path.write_bytes(b'x' * path.stat().st_size)
    assert not manager.snapshot()['models'][0]['verified']
    manager.close()
    with pytest.raises(model_downloads.DownloadBusy):
        manager.start('tiny')


def test_download_failure_retry_and_restart_cache(catalog, monkeypatch):
    original = model_downloads.ensure_file
    monkeypatch.setattr(model_downloads, 'ensure_file', lambda *a, **kw: (_ for _ in ()).throw(OSError('secret-path')))
    manager = model_downloads.ModelDownloads()
    manager.start('tiny')
    manager.thread.join(3)
    state = manager.snapshot()
    assert state['models'][0]['status'] == 'failed' and state['active'] is None
    assert 'secret-path' not in json.dumps(state)
    monkeypatch.setattr(model_downloads, 'ensure_file', original)
    manager.start('tiny')
    manager.thread.join(5)
    assert manager.snapshot()['models'][0]['status'] == 'ready'
    manager.close()
    restarted = model_downloads.ModelDownloads()
    assert restarted.snapshot()['models'][0]['status'] == 'cached'
    restarted.close()


def test_offline_pack_roundtrip_and_existing_export_preserved(catalog, tmp_path, monkeypatch):
    _, path, data = catalog
    model_catalog.prepare('tiny')
    output = model_downloads.pack_model('tiny', tmp_path / 'model.zip')
    assert output.with_suffix('.zip.sha256').read_text().startswith(sha256(output))
    with zipfile.ZipFile(output) as archive:
        assert set(archive.namelist()) == {'MODEL_PACK.json', '.models/fixture/model.bin'}
    original = output.read_bytes()
    with pytest.raises(FileExistsError):
        model_downloads.pack_model('tiny', output)
    assert output.read_bytes() == original
    path.unlink()
    monkeypatch.setattr('biliktv.models.requests.get', lambda *a, **kw: pytest.fail('Offline import used network'))
    assert model_downloads.unpack_model(output) == 'tiny'
    assert path.read_bytes() == data


@pytest.mark.parametrize('variant', ['traversal', 'duplicate', 'corrupt', 'symlink', 'huge', 'unknown'])
def test_bad_pack_does_not_mutate_cache(catalog, variant):
    _, path, data = catalog
    path.parent.mkdir(parents=True)
    path.write_bytes(b'keep-existing-file')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('MODEL_PACK.json', json.dumps({'format': 1, 'model': 'unknown' if variant == 'unknown' else 'tiny'}))
        name = '.models/fixture/model.bin'
        if variant == 'symlink':
            name = zipfile.ZipInfo(name)
            name.external_attr = 0o120777 << 16
        archive.writestr(name, b'x' * len(data) if variant == 'corrupt' else data + b'x' if variant == 'huge' else data)
        if variant == 'traversal':
            archive.writestr('../outside', b'no')
        if variant == 'duplicate':
            with pytest.warns(UserWarning):
                archive.writestr('.models/fixture/model.bin', data)
    buffer.seek(0)
    with pytest.raises(ValueError):
        model_downloads.unpack_model(buffer)
    assert path.read_bytes() == b'keep-existing-file'


def test_authenticated_api_prepares_without_ai_and_shutdown_cancels(catalog, tmp_path, monkeypatch):
    from biliktv.server import create_app
    from biliktv.studio import Studio
    monkeypatch.setattr(Studio, 'ai_dependencies', staticmethod(lambda: {'separation': False}))
    app = create_app(tmp_path / 'studio', token='model-download-unit-test-token')
    _, path, _ = catalog
    with TestClient(app, base_url='http://127.0.0.1') as client:
        endpoint = '/api/models/tiny/download'
        assert client.post(endpoint).status_code == 401
        client.headers['Authorization'] = 'Bearer model-download-unit-test-token'
        assert client.post('/api/models/unknown/download').status_code == 404
        with model_lock(path):
            assert client.post(endpoint).status_code == 202
            assert client.post('/api/models/shared/download').status_code == 409
            assert client.get('/api/capabilities').json()['active'] == 'tiny'
            assert client.delete(endpoint).status_code == 200
            app.state.model_downloads.thread.join(3)
        assert client.post(endpoint).status_code == 202
        app.state.model_downloads.thread.join(5)
        state = client.get('/api/capabilities').json()
        assert state['models'][0]['verified'] and not state['dependencies']['separation']
        assert str(tmp_path) not in json.dumps(state)
    assert app.state.model_downloads.closed


def test_catalog_hashes_and_paths_are_fixed():
    from biliktv.model_catalog import CATALOG
    for spec in CATALOG.values():
        for name, url, size, digest in spec['files']:
            assert len(digest) == 64 and all(c in '0123456789abcdef' for c in digest)
            assert url.startswith('https://') and size > 0
            assert not Path(name).is_absolute() and '..' not in Path(name).parts


def test_research_download_keeps_inference_status_separate(catalog, tmp_path):
    from biliktv.server import create_app
    specs, _, _ = catalog
    specs['tiny'].update(group='voice-extraction', runtime_status='not_integrated',
                         validation_status='pending', license='fixture-license', limitations='待整模型验证')
    app = create_app(tmp_path / 'studio', token='research-model-test-token')
    with TestClient(app, base_url='http://127.0.0.1',
                    headers={'Authorization': 'Bearer research-model-test-token'}) as client:
        assert client.post('/api/models/tiny/download').status_code == 202
        app.state.model_downloads.thread.join(5)
        model = client.get('/api/capabilities').json()['models'][0]
        assert model['status'] == 'ready' and model['verified']
        assert model['runtime_status'] == 'not_integrated'
        assert model['validation_status'] == 'pending'
        assert model['group'] == 'voice-extraction' and model['license'] == 'fixture-license'
        assert model['download_available'] and model['limitations'] == '待整模型验证'


def test_unavailable_assets_are_not_marked_installed_or_downloaded(catalog):
    specs, _, _ = catalog
    specs['tiny'].update(files=(), download_unavailable='下载来源待准备')
    manager = model_downloads.ModelDownloads()
    model = manager.snapshot()['models'][0]
    assert not model['installed'] and not model['verified'] and not model['download_available']
    assert model['status'] == 'unavailable'
    with pytest.raises(ValueError, match='下载来源待准备'):
        manager.start('tiny')
    assert manager.thread is None
    manager.close()


def test_research_assets_use_writable_packaged_cache(tmp_path, monkeypatch):
    name, expected = next(iter(model_catalog.RESEARCH_FILES.items()))
    bundle, data = tmp_path / 'bundle', tmp_path / 'data'
    monkeypatch.setattr(model_catalog, 'PACKAGED', True)
    monkeypatch.setattr(model_catalog, 'MODEL_ROOT', bundle)
    monkeypatch.setattr(model_catalog, 'DATA_ROOT', data)
    assert model_catalog.model_path(name) == data / '.models' / name
    path = bundle / name
    path.parent.mkdir(parents=True)
    path.write_bytes(b'broken')
    assert model_catalog.model_path(name) == data / '.models' / name
    monkeypatch.setitem(model_catalog.RESEARCH_FILES, name, path.stat().st_size)
    assert model_catalog.model_path(name) == path


def test_research_registry_is_portable_and_shared_files_agree():
    from biliktv.research_models import RESEARCH_MODELS
    seen = {}
    for identifier, spec in RESEARCH_MODELS.items():
        assert model_catalog.CATALOG[identifier] is spec
        assert spec['runtime_status'] == ('integrated' if identifier == 'sony-singer-identity' else 'not_integrated')
        assert spec['group'] in {'voice-extraction', 'voice-separation', 'voice-matching'}
        assert spec['license'] and spec['limitations']
        assert spec['files'] or spec.get('download_unavailable')
        for name, _, size, digest in spec['files']:
            assert '.work' not in Path(name).parts
            assert seen.setdefault(name, (size, digest)) == (size, digest)
        manifest = {'format': 1, 'model': identifier, 'files': [
            {'path': name, 'url': url, 'size': size, 'sha256': digest}
            for name, url, size, digest in spec['files']]}
        assert len(json.dumps(manifest, indent=2).encode()) < 32768


def test_download_restricted_model_can_migrate_offline(catalog, tmp_path):
    specs, path, data = catalog
    model_catalog.prepare('tiny')
    specs['tiny']['download_unavailable'] = '上游下载确认待接入'
    manager = model_downloads.ModelDownloads()
    with pytest.raises(ValueError, match='上游下载确认待接入'):
        manager.start('tiny')
    assert not manager.snapshot()['models'][0]['download_available']
    output = model_downloads.pack_model('tiny', tmp_path / 'cached.zip')
    path.unlink()
    assert model_downloads.unpack_model(output) == 'tiny'
    assert path.read_bytes() == data
    manager.close()
