"""Verify Windows start.cmd offline-safe launch, argument forwarding, and user-site isolation."""
import json
import os
from pathlib import Path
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
    assert payload["no_user_site"] == 1
    assert payload["env_no_user_site"] == "1"
