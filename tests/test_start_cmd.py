"""Verify Windows start.cmd offline-safe launch, argument forwarding, and user-site isolation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import venv

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows launcher test")
ROOT = Path(__file__).resolve().parents[1]

STUB_SERVER = """import json, os, sys
from pathlib import Path
Path("launch.json").write_text(
    json.dumps({
        "argv": sys.argv[1:],
        "worker": Path(sys.executable).name,
        "no_user_site": sys.flags.no_user_site,
        "env_no_user_site": os.environ.get("PYTHONNOUSERSITE"),
    }),
    encoding="utf-8",
)
"""


def test_start_cmd_runs_offline_forwards_args_and_isolates_usersite(tmp_path):
    work = tmp_path / "tiny-ktv 工作室"
    venv.EnvBuilder(with_pip=False).create(work / ".venv")
    (work / "start.cmd").write_text((ROOT / "start.cmd").read_text(encoding="utf-8"), encoding="utf-8", newline="\r\n")
    pkg = work / "biliktv"
    pkg.mkdir()
    (pkg / "__init__.py").touch()
    shutil.copy2(ROOT / "biliktv/launcher.py", pkg)
    (pkg / "core").mkdir()
    shutil.copy2(ROOT / "biliktv/core/config.py", pkg / "core")
    (pkg / "server.py").write_text(STUB_SERVER, encoding="utf-8")

    result = subprocess.run(
        ["cmd.exe", "/d", "/c", "start.cmd", "--lan", "--port", "18930"],
        cwd=work,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")

    deadline = time.monotonic() + 8
    payload = None
    while time.monotonic() < deadline:
        if (work / "launch.json").is_file():
            payload = json.loads((work / "launch.json").read_text(encoding="utf-8"))
            break
        time.sleep(0.05)

    assert payload is not None, "Stub server was not invoked by start.cmd"
    assert payload["argv"] == ["--lan", "--port", "18930"]
    assert (work / ".local/studio/server.log").exists()
    assert payload["worker"].lower() == "python.exe"
    assert payload["no_user_site"] == 1
    assert payload["env_no_user_site"] == "1"


@pytest.mark.parametrize("error,port", [(10048, "18931"), (10013, "8931")])
def test_packaged_start_waits_for_the_worker_and_reports_early_failure(tmp_path, error, port):
    from scripts.build_studio import write_windows_launcher

    folder = tmp_path / "工作室 Windows"
    venv.EnvBuilder(with_pip=False).create(folder / "runtime")
    (folder / "runtime/python").mkdir()
    for name in ("python.exe", "pythonw.exe"):
        shutil.copy2(folder / "runtime/Scripts" / name, folder / "runtime/python" / name)
    pkg = folder / "biliktv"
    pkg.mkdir()
    (pkg / "__init__.py").touch()
    shutil.copy2(ROOT / "biliktv/launcher.py", pkg)
    (pkg / "core").mkdir()
    shutil.copy2(ROOT / "biliktv/core/config.py", pkg / "core")
    (pkg / "server.py").write_text(
        STUB_SERVER + f'\nraise OSError("[WinError {error}] Bind failed")\n', encoding="utf-8"
    )
    write_windows_launcher(folder)
    data = tmp_path / "我的数据"
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", "start.cmd", "--port", port, "--no-browser"],
        cwd=folder, env={**os.environ, "BILIKTV_DATA_DIR": str(data), "PYTHONHOME": str(tmp_path / "invalid")},
        stdin=subprocess.DEVNULL, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode != 0
    assert b"server.log" in result.stdout + result.stderr
    assert port.encode() in result.stdout
    assert str(error).encode() in result.stdout
    assert b"--port 8931" not in result.stdout
    assert str(error) in (data / ".local/studio/server.log").read_text(encoding="utf-8")
    assert json.loads((folder / "launch.json").read_text(encoding="utf-8"))["argv"] == ["--port", port, "--no-browser"]
