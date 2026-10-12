"""Exercise the Windows launcher with isolated, disposable worker processes."""
import json
import os
from pathlib import Path
import subprocess
import time
import venv

import pytest


pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows source launcher')
ROOT = Path(__file__).resolve().parents[1]
WORKER = '''import json, os, subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, '-c',
    "import os, time; from pathlib import Path; Path('child.pid').write_text(str(os.getpid())); time.sleep(120)"])
while not Path('child.pid').exists():
    time.sleep(0.01)
Path('arguments.json').write_text(json.dumps(sys.argv[1:]))
Path('worker.json').write_text(json.dumps({
    'launcher': os.getppid(), 'server': os.getpid(), 'child': child.pid,
    'descendant': int(Path('child.pid').read_text())}))
Path('child.pid').unlink()
time.sleep(120)
'''
NETWORK = '''function Get-NetIPConfiguration {
    foreach ($adapter in @(@($false, 1, '172.20.0.1'), @($true, 30, '192.168.2.50'),
                          @($true, 5, '203.0.113.5'), @($true, 10, '192.168.1.50'))) {
        [pscustomobject]@{
            NetAdapter = [pscustomobject]@{ HardwareInterface = $adapter[0] };
            IPv4DefaultGateway = $true;
            NetIPv4Interface = [pscustomobject]@{ InterfaceMetric = $adapter[1] };
            IPv4Address = [pscustomobject]@{ IPAddress = $adapter[2] }
        }
    }
};'''


def test_start_cmd_restarts_only_its_own_worker_tree(tmp_path):
    roots = [tmp_path / "studio's source", tmp_path / 'other studio']
    workers, processes = [], []

    def launch(root):
        with (root / 'start.log').open('wb') as log:
            result = subprocess.run(['cmd.exe', '/d', '/c', 'start.cmd'],
                                    cwd=root, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=log, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        assert result.returncode == 0, (root / 'start.log').read_text(errors='replace')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                worker = json.loads((root / 'worker.json').read_text())
                if worker not in workers:
                    assert json.loads((root / 'arguments.json').read_text()) == [
                        '--lan', '--public-url', 'http://192.168.1.50:8930']
                    workers.append(worker)
                    return worker
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        pytest.fail('Worker did not start')

    try:
        for root in roots:
            venv.EnvBuilder(with_pip=False).create(root / '.venv')
            launcher = (ROOT / 'start.cmd').read_text().replace(
                '"$ErrorActionPreference = \'Stop\';"',
                '"$ErrorActionPreference = \'Stop\'; ' + ' '.join(NETWORK.splitlines()) + '"')
            (root / 'start.cmd').write_text(launcher)
            package = root / 'biliktv'
            package.mkdir()
            (package / '__init__.py').touch()
            (package / 'server.py').write_text(WORKER)
        old = launch(roots[0])
        other = launch(roots[1])
        unrelated = subprocess.Popen([str(roots[0] / '.venv/Scripts/pythonw.exe'),
                                      '-c', 'import time; time.sleep(120)'],
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        processes.append(unrelated)
        new = launch(roots[0])
        (roots[0] / 'start.cmd').write_text(launcher.replace(
            ' '.join(NETWORK.splitlines()), 'function Get-NetIPConfiguration {};'))
        failed = subprocess.run(['cmd.exe', '/d', '/c', 'start.cmd'],
                                cwd=roots[0], stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        assert failed.returncode != 0
        assert b'No LAN IPv4 address' in failed.stderr
        snapshot = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                                   'ConvertTo-Json -InputObject @((Get-Process).Id)'],
                                  capture_output=True, text=True, check=True, timeout=15,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        live = set(json.loads(snapshot.stdout))
        assert not live.intersection(old.values()), 'Old worker or a child survived restart'
        assert set(new.values()) <= live
        assert set(other.values()) <= live, 'Restart stopped another checkout'
        assert unrelated.poll() is None, 'Restart stopped an unrelated Python process'
    finally:
        for root in roots:
            try:
                workers.append(json.loads((root / 'worker.json').read_text()))
            except (OSError, ValueError):
                pass
        pids = {worker['launcher'] for worker in workers} | {process.pid for process in processes}
        for process_id in pids:
            subprocess.run(['taskkill.exe', '/PID', str(process_id), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=15)
        for process in processes:
            process.wait(timeout=10)
