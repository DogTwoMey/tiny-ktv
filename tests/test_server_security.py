"""Boundary checks use synthetic keys, fake renderer actions and local fixture media."""
import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from biliktv.lyrics import lyrics_api
from biliktv.media import downkyi
from biliktv import server


TOKEN = 'security-test-token-' + 'x' * 32
RENDERER = '192.168.1.23'


@pytest.fixture
def client(tmp_path):
    app = server.create_app(tmp_path / 'state', token=TOKEN, public_url='http://192.168.1.10:8930')
    with TestClient(app, base_url='http://127.0.0.1', client=('192.168.1.44', 51000),
                    headers={'Authorization': 'Bearer ' + TOKEN}) as value:
        yield value


def test_saved_key_is_redacted_and_cleared_when_endpoint_origin_changes(client, monkeypatch):
    saved = lyrics_api.default_config()
    saved['providers']['Qwen']['api-token'] = 'synthetic-private-token'
    monkeypatch.setattr(lyrics_api, 'load_config', lambda: copy.deepcopy(saved))
    monkeypatch.setattr(lyrics_api, 'save_config', lambda value: saved.update(copy.deepcopy(value)))
    response = client.get('/api/lyrics/config')
    assert response.status_code == 200
    assert 'synthetic-private-token' not in response.text
    assert response.json()['providers']['Qwen']['configured'] is True
    response = client.put('/api/lyrics/config', json={
        'provider': 'Qwen', 'search_provider': 'Qwen',
        'providers': {'Qwen': {'endpoint': 'https://replacement.example/api'}},
    })
    assert response.status_code == 200
    assert saved['providers']['Qwen']['api-token'] == ''
    assert 'synthetic-private-token' not in response.text


def test_lyrics_presets_and_workspace_endpoint(client, monkeypatch):
    saved = lyrics_api.default_config()
    monkeypatch.setattr(lyrics_api, 'load_config', lambda: copy.deepcopy(saved))
    monkeypatch.setattr(lyrics_api, 'save_config', lambda value: saved.update(copy.deepcopy(value)))
    config = client.get('/api/lyrics/config?include_presets=true').json()
    presets = config.pop('presets')
    assert set(presets) == set(config["providers"])
    for name, settings in config["providers"].items():
        assert settings["model"] == presets[name]["models"][0]
        assert settings["endpoint"] == presets[name]["endpoint"]
    host = "https://llm-example.cn-beijing.maas.aliyuncs.com"
    config["providers"]["Qwen"]["endpoint"] = host + "/api/v1/"
    config.update(provider="DeepSeek", search_provider="DeepSeek")
    config["providers"]["DeepSeek"]["api-token"] = "synthetic"
    response = client.put('/api/lyrics/config', json=config)
    assert response.status_code == 200 and 'synthetic' not in response.text
    assert response.json()["providers"]["Qwen"]["endpoint"] == host + lyrics_api.QWEN_PATH
    assert lyrics_api.is_configured(saved)
    config["providers"]["DeepSeek"]["model"] = "deepseek-v4-pro"
    assert client.put('/api/lyrics/config', json=config).status_code == 200
    config["providers"]["DeepSeek"]["endpoint"] = "https://example.org/chat/completions"
    assert client.put('/api/lyrics/config', json=config).status_code == 400
    assert saved["providers"]["DeepSeek"]["endpoint"] == "https://api.deepseek.com/responses"


def test_upload_registration_failure_removes_complete_and_partial_files(client, monkeypatch):
    studio = client.app.state.studio

    def unavailable(*args): raise RuntimeError('synthetic database failure')

    monkeypatch.setattr(studio, 'put', unavailable)
    response = client.post('/api/uploads', content=b'fixture media', headers={'X-Filename': 'song.mp4'})
    assert response.status_code == 503
    assert 'synthetic database failure' not in response.text
    assert not list(studio.uploads.iterdir())


def test_cast_ticket_is_asset_expiry_and_renderer_scoped(client, tmp_path, monkeypatch):
    app = client.app
    media = tmp_path / 'song.mp4'
    media.write_bytes(b'0123456789')
    asset = app.state.studio.register(media)
    calls = []
    monkeypatch.setattr(app.state.caster, 'device_address', lambda identifier: RENDERER)

    def cast(identifier, url, title):
        calls.append(url)
        return {'device_id': identifier, 'action': 'play'}

    monkeypatch.setattr(app.state.caster, 'cast', cast)
    assert client.put('/api/cast/trust', json={'device_id': 'fake-renderer', 'address': RENDERER}).status_code == 200
    response = client.post('/api/cast', json={'device_id': 'fake-renderer', 'asset_id': asset['id']})
    assert response.status_code == 200
    path = urlsplit(calls[0]).path
    assert client.get(path, headers={'Authorization': ''}).status_code in (403, 404)
    renderer = TestClient(app, base_url='http://127.0.0.1', client=(RENDERER, 52000))
    try:
        response = renderer.get(path, headers={'Range': 'bytes=2-5'})
        assert response.status_code == 206
        assert response.content == b'2345'
        assert 'no-store' in response.headers['cache-control']
        assert renderer.get('/api/state').status_code == 401
        app.state.tickets[path.rsplit('/', 1)[-1]]['expires'] = time.time() - 1
        assert renderer.get(path).status_code == 404
    finally:
        renderer.close()


def test_replaced_and_logged_out_qr_sessions_cannot_poll_old_login(client, monkeypatch):
    calls = []

    def call(self, operation, **kwargs):
        calls.append(operation)
        if operation == 'login': return {'qr': 'https://example.invalid/synthetic-qr'}
        if operation == 'poll': return {'authenticated': False, 'code': 86101}
        return {'authenticated': False}

    monkeypatch.setattr(downkyi, 'bridge_available', lambda: True)
    monkeypatch.setattr(downkyi.Bridge, 'call', call)
    first = client.post('/api/account/qr').json()['id']
    second = client.post('/api/account/qr').json()['id']
    assert first != second
    assert client.get('/api/account/qr/' + first).json()['code'] == 86038
    assert 'poll' not in calls
    assert client.get('/api/account/qr/' + second).json()['code'] == 86101
    assert client.delete('/api/account').status_code == 200
    assert client.get('/api/account/qr/' + second).json()['code'] == 86038
    assert calls == ['login', 'login', 'poll', 'logout']


def test_qr_login_and_logout_serialize_bridge_mutations(client, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def call(self, operation, **kwargs):
        calls.append(operation)
        if operation == 'login':
            entered.set()
            assert release.wait(2)
            return {'qr': 'https://example.invalid/synthetic-qr'}
        return {'authenticated': False}

    monkeypatch.setattr(downkyi, 'bridge_available', lambda: True)
    monkeypatch.setattr(downkyi.Bridge, 'call', call)
    with ThreadPoolExecutor(max_workers=2) as pool:
        login = pool.submit(client.post, '/api/account/qr')
        assert entered.wait(2)
        logout = pool.submit(client.delete, '/api/account')
        release.set()
        assert login.result().status_code == 200
        assert logout.result().status_code == 200
    assert calls == ['login', 'logout']
