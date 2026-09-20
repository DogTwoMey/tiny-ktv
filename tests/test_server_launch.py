"""Exercise startup and reuse without opening browsers or launching background servers."""
import json
import sys
from types import SimpleNamespace

import pytest

from biliktv import server
from biliktv.studio import Studio, StudioBusy


def arguments(monkeypatch, directory, *extra):
    monkeypatch.setattr(sys, 'argv', ['bili-ktv', '--data-dir', str(directory), *extra])


@pytest.mark.parametrize('port', ['0', '-1', '65536'])
def test_invalid_port_rejects_before_opening_studio(tmp_path, monkeypatch, port):
    arguments(monkeypatch, tmp_path, '--port', port)
    monkeypatch.setattr(server, 'create_app', lambda *_args, **_kwargs: pytest.fail('Invalid port opened studio'))
    with pytest.raises(SystemExit) as result:
        server.main()
    assert result.value.code == 2


def test_stale_launch_file_never_opens_unverified_port(tmp_path, monkeypatch):
    arguments(monkeypatch, tmp_path)
    (tmp_path / 'access.token').write_text('synthetic-private-token-' + 'x' * 24, encoding='ascii')
    (tmp_path / 'launch.json').write_text(json.dumps({'port': 65530, 'public_url': None, 'cast_url': None}))
    opened = []

    def busy(*_args, **_kwargs): raise StudioBusy('Synthetic running worker')

    monkeypatch.setattr(server, 'create_app', busy)
    monkeypatch.setattr(server, '_running_worker', lambda *_: False)
    monkeypatch.setattr(server.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(server.webbrowser, 'open', opened.append)
    with pytest.raises(SystemExit):
        server.main()
    assert not opened


def test_startup_failure_releases_worker_and_cancels_browser(tmp_path, monkeypatch):
    import uvicorn
    arguments(monkeypatch, tmp_path)
    events = []

    class Listener:
        def __enter__(self): return self
        def __exit__(self, *_): events.append('listener-closed')
        def setsockopt(self, *_): pass
        def bind(self, address): events.append(('bind', address))
        def listen(self, backlog): events.append('listening')

    class Timer:
        def __init__(self, delay, callback): self.callback = callback
        def start(self): events.append('timer-started')
        def cancel(self): events.append('timer-cancelled')

    class Service:
        def __init__(self, config):
            self.config = config
            self.should_exit = False
        def run(self, sockets):
            assert 'listening' in events
            assert json.loads((tmp_path / 'launch.json').read_text())['port'] == 8930
            with pytest.raises(StudioBusy): Studio(tmp_path)
            self.config.app.state.shutdown_callback()
            assert self.should_exit
            raise RuntimeError('Synthetic startup failure')

    monkeypatch.setattr(server.socket, 'socket', lambda *_: Listener())
    monkeypatch.setattr(server.threading, 'Timer', Timer)
    monkeypatch.setattr(server.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(uvicorn, 'Config', lambda app, **kwargs: SimpleNamespace(app=app, **kwargs))
    monkeypatch.setattr(uvicorn, 'Server', Service)
    with pytest.raises(RuntimeError, match='Synthetic startup failure'):
        server.main()
    assert 'timer-cancelled' in events
    assert not (tmp_path / 'launch.json').exists()
    reopened = Studio(tmp_path)
    reopened.close()


@pytest.mark.parametrize('no_browser', [False, True])
def test_verified_running_worker_reuses_saved_port(tmp_path, monkeypatch, no_browser):
    extra = ['--no-browser'] if no_browser else []
    arguments(monkeypatch, tmp_path, *extra)
    token = 'synthetic-private-token-' + 'x' * 24
    (tmp_path / 'access.token').write_text(token, encoding='ascii')
    (tmp_path / 'launch.json').write_text(json.dumps({'port': 9134, 'public_url': None, 'cast_url': None}))
    opened, proofs = [], []

    def busy(*_args, **_kwargs): raise StudioBusy('Synthetic running worker')
    def verify(port, value):
        proofs.append((port, value))
        return True

    monkeypatch.setattr(server, 'create_app', busy)
    monkeypatch.setattr(server, '_running_worker', verify)
    monkeypatch.setattr(server.webbrowser, 'open', opened.append)
    server.main()
    assert proofs == [(9134, token)]
    assert opened == ([] if no_browser else ['http://127.0.0.1:9134/#token=' + token])


def test_proof_route_is_loopback_only_and_does_not_reveal_token(tmp_path):
    from fastapi.testclient import TestClient
    token = 'synthetic-private-token-' + 'x' * 24
    challenge = 'synthetic-challenge-' + 'y' * 24
    app = server.create_app(tmp_path, token=token)
    with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 51000)) as client:
        response = client.get('/worker-proof', params={'challenge': challenge})
        expected = server.hmac.digest(token.encode(), ('BiliKTV-worker:' + challenge).encode(), 'sha256').hex()
        assert response.status_code == 200
        assert response.json() == {'proof': expected}
        assert token not in response.text
        assert response.headers['cache-control'] == 'no-store'
        assert client.get('/worker-proof', params={'challenge': 'tiny'}).status_code == 404
        remote = TestClient(app, base_url='http://127.0.0.1', client=('192.168.1.24', 51000))
        try:
            assert remote.get('/worker-proof', params={'challenge': challenge}).status_code == 404
        finally:
            remote.close()


@pytest.mark.parametrize('matching', [False, True])
def test_loopback_probe_verifies_hmac_without_sending_token(monkeypatch, matching):
    token = 'synthetic-private-token-' + 'x' * 24
    requested = []
    class Response:
        status = 200
        def read(self, length):
            challenge = requested[0].partition('challenge=')[2]
            key = token if matching else 'wrong-token'
            proof = server.hmac.digest(key.encode(), ('BiliKTV-worker:' + challenge).encode(), 'sha256').hex()
            return json.dumps({'proof': proof}).encode()
        def close(self): pass
    class Connection:
        sock = None
        def __init__(self, host, port, timeout): assert host == '127.0.0.1'
        def connect(self): pass
        def request(self, method, path, headers):
            assert method == 'GET'
            assert token not in path and token not in repr(headers)
            requested.append(path)
        def getresponse(self): return Response()
        def close(self): pass
    monkeypatch.setattr(server.http.client, 'HTTPConnection', Connection)
    assert server._running_worker(9134, token) is matching


def test_shutdown_requires_token_and_explicit_server_callback(tmp_path):
    from fastapi.testclient import TestClient
    token = 'synthetic-private-token-' + 'x' * 24
    app = server.create_app(tmp_path, token=token)
    calls = []
    with TestClient(app, base_url='http://127.0.0.1', client=('192.168.1.24', 51000)) as client:
        assert client.post('/api/shutdown').status_code == 401
        headers = {'Authorization': 'Bearer ' + token}
        assert client.post('/api/shutdown', headers=headers).status_code == 503
        app.state.shutdown_callback = lambda: calls.append(True)
        assert client.post('/api/shutdown', headers={**headers, 'Origin': 'https://foreign.example'}).status_code == 403
        assert calls == []
        response = client.post('/api/shutdown', headers=headers)
        assert response.status_code == 202
        assert response.json() == {'status': 'shutting_down'}
        assert calls == [True]
