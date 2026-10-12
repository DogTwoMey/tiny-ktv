import hashlib
from pathlib import Path
import shutil
import zipfile

import pytest

from scripts import build_android


@pytest.mark.parametrize("missing_entry", [False, True])
def test_apk_build_uses_fresh_guest_frontend(tmp_path, monkeypatch, missing_entry):
    root = tmp_path / "source"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nversion = "0.9.0"\n')
    for package in ("react", "react-dom", "scheduler"):
        license_file = root / "web/node_modules" / package / "LICENSE"
        license_file.parent.mkdir(parents=True)
        license_file.write_text("MIT")
    monkeypatch.setattr(build_android, "ROOT", root)
    monkeypatch.setattr(build_android.shutil, "which", lambda _: "npm")
    monkeypatch.setenv("BILIKTV_ANDROID_KEYSTORE", "release.jks")
    monkeypatch.setenv("BILIKTV_ANDROID_KEYSTORE_PASSWORD", "test-password")
    commands = []

    def run(command, **options):
        commands.append(command)
        assert options["check"]
        if "build:android" in command:
            guest = Path(command[-1])
            (guest / "assets").mkdir(parents=True)
            (guest / "assets/guest.js").write_text("fresh guest frontend")
            if not missing_entry:
                (guest / "guest.html").write_text('<script src="/assets/guest.js"></script>')
        elif "com.android.tools.r8.D8" in command:
            (Path(command[command.index("--output") + 1]) / "classes.dex").write_bytes(b"dex")
        elif command[1] == "link":
            with zipfile.ZipFile(command[command.index("-o") + 1], "w"):
                pass
        elif Path(command[0]).stem == "zipalign":
            shutil.copyfile(command[-2], command[-1])
        elif "sign" in command:
            shutil.copyfile(command[-1], command[command.index("--out") + 1])

    monkeypatch.setattr(build_android.subprocess, "run", run)
    output = tmp_path / "release with spaces"
    if missing_entry:
        with pytest.raises(ValueError, match="entry is missing"):
            build_android.build(tmp_path / "sdk", tmp_path / "jdk", output)
        assert not list(output.glob("*.apk"))
        return
    archive = build_android.build(tmp_path / "sdk", tmp_path / "jdk", output)
    assert commands[0][-1] == "ci"
    assert "build:android" in commands[1]
    assert "sign" in commands[-3] and "verify" in commands[-2]
    with zipfile.ZipFile(archive) as handle:
        assert handle.read("assets/guest/assets/guest.js") == b"fresh guest frontend"
        assert handle.read("assets/guest/guest.html") == b'<script src="/assets/guest.js"></script>'
        assert handle.read("assets/guest/licenses/react.txt") == b"MIT"
        assert handle.read("classes.dex") == b"dex"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert archive.with_suffix(".apk.sha256").read_text() == f"{digest}  {archive.name}\n"
