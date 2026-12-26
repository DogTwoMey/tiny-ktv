"""Exercise startup, hidden workers, authenticated reuse and shutdown."""
import json
import hmac
import http.client
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import time
import tomllib
from importlib.metadata import EntryPoint
from types import SimpleNamespace

import pytest

from biliktv import server
from biliktv.core.studio import Studio, StudioBusy


def arguments(monkeypatch, directory, *extra):
    monkeypatch.setattr(sys, 'argv', ['tiny-ktv', '--data-dir', str(directory), *extra])


def test_saved_lan_start_rechecks_wireless_and_falls_back_offline(tmp_path, monkeypatch):
    root = tmp_path / ".local" / "studio"
    root.mkdir(parents=True)
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["tiny-ktv"])
    monkeypatch.setattr(server, "detect_lan_ipv4", lambda: "192.168.16.158")
    launches = []

    def capture(directory, **kwargs):
        launches.append(kwargs["public_url"])
        raise StopIteration

    monkeypatch.setattr(server, "create_app", capture)
    with pytest.raises(StopIteration):
        server.main()
    (root / "lan.enabled").touch()
    with pytest.raises(StopIteration):
        server.main()
    monkeypatch.setattr(server, "detect_lan_ipv4", lambda: None)
    with pytest.raises(StopIteration):
        server.main()
    assert launches == [None, "http://192.168.16.158:8930", None]


def test_project_cli_loads_server_entrypoint():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "tiny-ktv"
    entry = EntryPoint("tiny-ktv", project["scripts"]["tiny-ktv"], "console_scripts")
    assert entry.load() is server.main


def test_installed_cli_uses_project_assets_and_data(tmp_path, monkeypatch):
    prefix = tmp_path / ".venv"
    config = prefix / "Lib/site-packages/biliktv/core/config.py"
    config.parent.mkdir(parents=True)
    config.write_bytes((Path(__file__).resolve().parents[1] / "biliktv/core/config.py").read_bytes())
    (tmp_path / "biliktv").mkdir()
    (tmp_path / "biliktv/server.py").touch()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.delenv("BILIKTV_DATA_DIR", raising=False)
    monkeypatch.delenv("BILIKTV_BUNDLE_ROOT", raising=False)
    paths = runpy.run_path(str(config))
    assert paths["ROOT"] == paths["DATA_ROOT"] == tmp_path
    monkeypatch.setenv("BILIKTV_BUNDLE_ROOT", str(tmp_path / "portable"))
    assert runpy.run_path(str(config))["ROOT"] == tmp_path / "portable"


@pytest.mark.parametrize('missing', [('stdout',), ('stderr',), ('stdout', 'stderr')])
def test_headless_launch_serves_requests_and_records_errors(tmp_path, missing):
    directory = tmp_path / 'headless studio'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    program = f'''import sys
for stream in {missing!r}:
    setattr(sys, stream, None)
from biliktv.server import main
main()
print('headless stdout', file=sys.stdout)
print('headless stderr', file=sys.stderr)
raise RuntimeError('headless exception')
'''
    process = subprocess.Popen([sys.executable, '-c', program, '--data-dir', str(directory),
                                '--port', str(port), '--no-browser'],
                               cwd=Path(__file__).resolve().parents[1],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                               env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    try:
        deadline = time.monotonic() + 10
        ready = False
        while time.monotonic() < deadline and process.poll() is None:
            token_path = directory / 'access.token'
            if token_path.exists() and server._running_worker(port, token_path.read_text().strip()):
                ready = True
                break
            time.sleep(.05)
        assert ready, 'Headless worker exited before serving requests'
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
        try:
            connection.request('POST', '/api/shutdown', body='{}', headers={
                'Content-Type': 'application/json',
                'Authorization': 'Bearer ' + token_path.read_text().strip()})
            assert connection.getresponse().status == 202
        finally:
            connection.close()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 1
        log = (directory / 'server.log').read_text(encoding='utf-8')
        for stream, output in (('stdout', stdout), ('stderr', stderr)):
            marker = 'headless ' + stream
            assert (marker in log) == (stream in missing)
            assert (marker.encode() in output) == (stream not in missing)
        errors = log if 'stderr' in missing else stderr.decode()
        assert 'RuntimeError: headless exception' in errors
        assert not (directory / 'launch.json').exists()
    finally:
        if process.poll() is None:
            process.terminate()
        process.communicate(timeout=10)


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


@pytest.mark.parametrize("lan_port,explicit", [(8930, False), (18930, False), (None, False), (8930, True)])
def test_default_port_conflict_keeps_browser_on_loopback(tmp_path, monkeypatch, lan_port, explicit):
    import errno
    import uvicorn

    arguments(monkeypatch, tmp_path, *(["--lan"] if lan_port else []), *(["--port", "8930"] if explicit else []))
    monkeypatch.setattr(server, "detect_lan_ipv4", lambda: "192.168.1.23")
    opened = []
    bound = []
    monkeypatch.setattr(server, "_open_when_ready", lambda port, *_: opened.append(port))

    class Listener:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def setsockopt(self, *_): pass
        def bind(self, address):
            bound.append(address)
            if lan_port == 18930 and address[1] == 8930:
                raise PermissionError(errno.EACCES, "reserved port")
            if len(bound) == 1:
                raise OSError(errno.EADDRINUSE, "port in use")
            self.address = address
        def getsockname(self): return (self.address[0], self.address[1] or 51234)
        def listen(self, backlog): pass

    def run(_server, sockets):
        launch = json.loads((tmp_path / "launch.json").read_text())
        assert launch["port"] == 51234
        origin = f"http://192.168.1.23:{lan_port}" if lan_port else None
        ctx = _server.config.app.state.ctx
        assert launch["public_url"] == ctx.public_url == ctx.cast_url == origin
        expected = [("127.0.0.1", 51234)]
        if lan_port:
            expected.append(("192.168.1.23", lan_port))
        assert [s.getsockname() for s in sockets] == expected

    monkeypatch.setattr(server.socket, "socket", lambda *_: Listener())
    monkeypatch.setattr(server.threading, "Timer", lambda _, callback: SimpleNamespace(start=callback, cancel=lambda: None))
    monkeypatch.setattr(uvicorn.Server, "run", run)
    if explicit:
        with pytest.raises(OSError, match="port in use"):
            server.main()
        assert len(bound) == 1 and not opened
    else:
        server.main()
        assert opened == [51234]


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
@pytest.mark.parametrize('origin', [None, 'http://192.168.1.23:18930'])
def test_verified_running_worker_reuses_saved_port(tmp_path, monkeypatch, no_browser, origin):
    extra = ['--no-browser'] if no_browser else []
    if origin:
        extra.append('--lan')
        monkeypatch.setattr(server, 'detect_lan_ipv4', lambda: '192.168.1.23')
    arguments(monkeypatch, tmp_path, *extra)
    token = 'synthetic-private-token-' + 'x' * 24
    (tmp_path / 'access.token').write_text(token, encoding='ascii')
    (tmp_path / 'launch.json').write_text(json.dumps({'port': 9134, 'public_url': origin, 'cast_url': None}))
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
        expected = hmac.digest(token.encode(), ('BiliKTV-worker:' + challenge).encode(), 'sha256').hex()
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
            proof = hmac.digest(key.encode(), ('BiliKTV-worker:' + challenge).encode(), 'sha256').hex()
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
    monkeypatch.setattr(http.client, 'HTTPConnection', Connection)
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


def test_browser_waits_for_authenticated_readiness_and_honors_shutdown(monkeypatch):
    import threading

    probes = iter([False, False, True])
    opened = []
    monkeypatch.setattr(server, "_running_worker", lambda *_: next(probes))
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    server._open_when_ready(8930, "synthetic", threading.Event())
    assert opened == ["http://127.0.0.1:8930/#token=synthetic"]
    cancelled = threading.Event()
    cancelled.set()
    server._open_when_ready(8930, "synthetic", cancelled)
    assert len(opened) == 1
