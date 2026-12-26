import io
import json
from pathlib import Path

import pytest
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from scripts.build_studio import (
    DOCS, LOCKS, add_core_runtime, add_mac_samplerate, assemble, build, compile_windows_setup, native_rid,
)


def write(root: Path, name: str, text: str = "fixture") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def source_tree(root: Path) -> None:
    for name in (*DOCS, *LOCKS.values(), "requirements-core.lock", "scripts/build_studio.py", "docs/ARCHITECTURE.md"):
        write(root, name)
    write(root, "pyproject.toml", '[project]\nversion = "0.9.1"\n')
    write(root, "start.cmd", '@echo off\n".venv\\Scripts\\pythonw.exe" -s -B -X utf8 -m biliktv.server %*\n')
    write(root, "start.sh", '#!/usr/bin/env sh\nexec .venv/bin/python -s -B -X utf8 -m biliktv.server "$@"\n')
    write(root, "biliktv/__init__.py", '__version__ = "0.9.1"\n')
    write(root, "biliktv/server.py", "CURRENT_WORKING_SOURCE = True\n")
    write(root, "biliktv/core/config.py", "SUBPACKAGE_INCLUDED = True\n")
    write(root, "biliktv/_vendor/hypersync/LICENSE", "HyperSync license")
    write(root, "scripts/archive_utils.py", "ARCHIVE_HELPER = True\n")
    write(root, "scripts/audit_native.py", "AUDIT_HELPER = True\n")
    write(root, "packaging/extract_release.ps1", "# extractor\n")
    for name in ("index.html", "assets/app.js", "assets/app.css", "manifest.webmanifest"):
        write(root, "web/dist/" + name)
    for name in ("package.json", "index.html", "vite.config.ts", "tsconfig.json", "src/main.tsx", "public/icon.svg"):
        write(root, "web/" + name)
    write(root, "web/package-lock.json", json.dumps({"packages": {"": {}, "node_modules/react": {}}}))
    write(root, "web/node_modules/react/LICENSE", "React license")
    write(root, "bridge/Program.cs")
    write(root, "bridge/BiliKtv.Bridge.csproj")
    for name in (
        "LICENSE",
        "README.md",
        ".editorconfig",
        "Directory.Build.props",
        "Directory.Build.targets",
        "Directory.Packages.props",
        "global.json",
        "version.txt",
    ):
        write(root, "vendor/downkyicore/" + name)
    for folder in ("DownKyi.Core", "src/DownKyi.Application", "src/DownKyi.Domain", "src/DownKyi.Infrastructure"):
        write(root, "vendor/downkyicore/" + folder + "/Source.cs")
    cache = root / "package-cache"
    write(cache, "component/1.0/LICENSE.txt", "NuGet license")
    write(cache, "component/1.0/secret.token", "SECRET_SENTINEL")
    write(
        root,
        "bridge/obj/project.assets.json",
        json.dumps(
            {
                "packageFolders": {str(cache): {}},
                "libraries": {"component/1.0": {"type": "package", "path": "component/1.0"}},
            }
        ),
    )


@pytest.mark.parametrize("rid", LOCKS)
def test_bundle_allowlist_includes_subpackages_and_excludes_private_state(tmp_path, rid):
    source, published, destination = (tmp_path / name for name in ("source", "publish", "bundle"))
    source_tree(source)
    for name in (
        ".local/access.token",
        ".models/voice.pt",
        ".models/hypersync-420m-v4/model.safetensors",
        ".local/hypersync-consent.json",
        "output/private.mp4",
        ".env",
        "biliktv/session.dat",
        "web/dist/private.json",
        "web/dist/.env",
        "web/src/private.token",
        "bridge/obj/generated.cs",
        "vendor/downkyicore/DownKyi.Core/bin/private.cs",
    ):
        write(source, name, "SECRET_SENTINEL")
    apphost = "BiliKtv.Bridge.exe" if rid == "win-x64" else "BiliKtv.Bridge"
    for name in (apphost, "BiliKtv.Bridge.dll", "BiliKtv.Bridge.deps.json", "BiliKtv.Bridge.runtimeconfig.json", "libcoreclr.so"):
        write(published, name)
    for name in ("session.dat", "access.token", "private.json", "debug.pdb"):
        write(published, name, "SECRET_SENTINEL")

    assemble(source, published, destination, rid)
    files = [path for path in destination.rglob("*") if path.is_file()]
    assert all(b"SECRET_SENTINEL" not in path.read_bytes() for path in files)
    assert (destination / "biliktv/server.py").read_text(encoding="utf-8") == "CURRENT_WORKING_SOURCE = True\n"
    assert (destination / "biliktv/core/config.py").read_text(encoding="utf-8") == "SUBPACKAGE_INCLUDED = True\n"
    assert (destination / "biliktv/_vendor/hypersync/LICENSE").read_text(encoding="utf-8") == "HyperSync license"
    assert (destination / ".build" / apphost).is_file()
    assert (destination / "licenses/web/react/LICENSE").read_text(encoding="utf-8") == "React license"
    assert (destination / "licenses/nuget/component/1.0/LICENSE.txt").read_text(encoding="utf-8") == "NuGet license"
    assert (destination / "vendor/downkyicore/DownKyi.Core/Source.cs").is_file()
    assert json.loads((destination / "bundle.json").read_text(encoding="utf-8"))["kind"] == "source-worker"

    extension = "cmd" if rid == "win-x64" else "sh"
    installer = (destination / f"install.{extension}").read_text(encoding="utf-8")
    assert LOCKS[rid] in installer
    assert "requirements-web.lock" not in installer
    assert "uv pip sync" in installer
    assert "requirements-core.lock" in (destination / f"install-core.{extension}").read_text(encoding="utf-8")
    assert "biliktv.server" in (destination / f"start.{extension}").read_text(encoding="utf-8")
    assert "taskkill" not in (destination / f"start.{extension}").read_text(encoding="utf-8")


def test_bundle_builds_cleanly_without_downkyi(tmp_path):
    source, destination = tmp_path / "source", tmp_path / "bundle-no-downkyi"
    source_tree(source)
    assemble(source, None, destination, "win-x64")
    manifest = json.loads((destination / "bundle.json").read_text(encoding="utf-8"))
    assert manifest["downkyi_included"] is False
    assert not (destination / ".build").exists()
    assert not (destination / "bridge").exists()
    assert not (destination / "vendor/downkyicore").exists()
    assert not (destination / "licenses/nuget").exists()
    assert (destination / "biliktv/server.py").is_file()
    assert (destination / "web/dist/index.html").is_file()


@pytest.mark.parametrize("profile,extension", [("source", "zip"), ("core", "zip"), ("runtime", "exe")])
def test_existing_archive_is_rejected_before_build_tools_run(tmp_path, monkeypatch, profile, extension):
    monkeypatch.setattr("scripts.build_studio.native_rid", lambda: "win-x64")
    source = tmp_path / "source"
    write(source, "pyproject.toml", '[project]\nversion = "0.9.1"\n')
    suffix = "setup" if profile == "runtime" else f"{profile}-worker"
    archive = write(tmp_path, f"tiny-ktv-Studio-0.9.1-win-x64-{suffix}.{extension}", "existing")
    monkeypatch.setattr(
        "scripts.build_studio.subprocess.run",
        lambda *_a, **_k: pytest.fail("Must refuse existing outputs before building"),
    )
    with pytest.raises(FileExistsError):
        build("win-x64", tmp_path, source, profile=profile)
    assert archive.read_text(encoding="utf-8") == "existing"


@pytest.mark.parametrize("signed", [False, True])
def test_windows_installer_signing_is_explicit_even_on_tags(tmp_path, monkeypatch, signed):
    monkeypatch.setenv("GITHUB_REF", "refs/tags/v1.2.3")
    monkeypatch.setenv("ISCC", "ISCC.exe")
    bundle = tmp_path / "bundle"
    write(bundle, "runtime/python/python.exe", "runtime")
    archive = write(tmp_path, "runtime.7z", "compressed payload")
    installer = tmp_path / "tiny-ktv-Studio-1.2.3-win-x64-setup.exe"

    def compile_setup(args, *, check):
        assert check and ("/DSigned" in args) is signed
        assert any(arg.startswith("/Sstudio=") for arg in args) is signed
        assert any(arg.startswith("/DRuntimeHash=") for arg in args)
        installer.write_bytes(b"setup")

    monkeypatch.setattr("scripts.build_studio.subprocess.run", compile_setup)
    runtime = compile_windows_setup(bundle, archive, installer, "1.2.3", signed=signed)
    checksum = runtime.with_suffix(".7z.sha256").read_text(encoding="ascii")
    assert checksum.endswith(f"  {runtime.name}\n")
    assert runtime.stem.split("-")[-1] in (tmp_path / "start.cmd").read_text(encoding="ascii")


@pytest.mark.parametrize("version", ["1.1", "01.1.0", "1.1.0.0", "1.1.0-rc.01"])
def test_build_rejects_invalid_release_versions(tmp_path, version):
    write(tmp_path, "pyproject.toml", f'[project]\nversion = "{version}"\n')
    with pytest.raises(ValueError, match="MAJOR.MINOR.PATCH"):
        build("win-x64", tmp_path, tmp_path)


def test_mac_samplerate_rejects_unverified_library(tmp_path, monkeypatch):
    responses = iter([b'{"token":"fixture"}', b"invalid archive"])
    monkeypatch.setattr("scripts.build_studio.urlopen", lambda *_a, **_k: io.BytesIO(next(responses)))
    with pytest.raises(ValueError, match="checksum mismatch"):
        add_mac_samplerate(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("rid", ("win-x64", "osx-arm64"))
@pytest.mark.parametrize("full_runtime", (False, True))
def test_core_runtime_starts_from_bundled_dependencies(tmp_path, rid, full_runtime):
    source, bridge, bundle = (tmp_path / name for name in ("source", "bridge", "bundle"))
    source_tree(source)
    write(bridge, "BiliKtv.Bridge.exe" if rid == "win-x64" else "BiliKtv.Bridge")
    assemble(source, bridge if full_runtime else None, bundle, rid)
    python, site = tmp_path / "python", tmp_path / "site"
    if rid == "win-x64":
        write(python, "python.exe", "WINDOWS_RUNTIME")
        write(python, "LICENSE.txt", "Python license")
        write(python, "Lib/site-packages/README.txt")
        write(python, "Scripts/pip.exe", "EXCLUDED_WRAPPER")
        site_path = "runtime/python/Lib/site-packages"
        ffmpeg = "ffmpeg-win-x86_64-v7.1.exe"
    else:
        write(python, "bin/python3.12", "ARM64_RUNTIME")
        write(python, "lib/python3.12/LICENSE.txt", "Python license")
        write(python, "include/python3.12/Python.h")
        write(python, "share/doc/readme")
        site_path = "runtime/python/lib/python3.12/site-packages"
        ffmpeg = "ffmpeg-macos-aarch64-v7.1"
    write(site, "fastapi/__init__.py")
    write(site, f"imageio_ffmpeg/binaries/{ffmpeg}", "FFMPEG")
    write(site, "bin/uvicorn.exe", "WINDOWS_WRAPPER")
    if full_runtime:
        for name in ("torch", "torchaudio", "audio_separator", "whisper", "stable_whisper",
                     "transformers", "tokenizers", "safetensors", "huggingface_hub", "numba"):
            write(site, name + "/__init__.py")

    for name in ("yt_dlp", "yt_dlp_ejs", "deno"):
        write(site, f"{name}/__init__.py")
    with pytest.raises(ValueError, match="YouTube runtime"):
        add_core_runtime(bundle, python, site, rid, full_runtime=full_runtime)
    write(site, "bin/deno.exe" if rid == "win-x64" else "bin/deno", "DENO")
    add_core_runtime(bundle, python, site, rid, full_runtime=full_runtime)

    manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == ("runtime-worker" if full_runtime else "core-worker")
    assert manifest["ai_dependencies_included"] is full_runtime
    assert manifest["dependency_lock"] == (LOCKS[rid] if full_runtime else "requirements-core.lock")
    assert manifest["core_dependencies_included"] is True
    assert manifest["models_included"] is False
    for name in ("fastapi", "yt_dlp", "yt_dlp_ejs", "deno"):
        assert (bundle / site_path / name / "__init__.py").is_file()
    guide = (bundle / "BUNDLE.md").read_text(encoding="utf-8")
    assert "Deno" in guide
    assert ("Bilibili bridge" in guide) is manifest["downkyi_included"]
    assert not (bundle / site_path / "bin").exists()
    extension = "cmd" if rid == "win-x64" else "sh"
    assert not (bundle / f"install-core.{extension}").exists()
    if rid == "win-x64":
        assert (bundle / "runtime/python/python.exe").read_text(encoding="utf-8") == "WINDOWS_RUNTIME"
        scripts = bundle / "runtime/python/Scripts"
        assert [path.name for path in scripts.iterdir()] == ["deno.exe"]
        assert (scripts / "deno.exe").read_text(encoding="utf-8") == "DENO"
        start_text = (bundle / "start.cmd").read_text(encoding="utf-8")
        assert "runtime\\python\\python.exe" in start_text
        assert "-m biliktv.launcher %*" in start_text
        assert "PYTHONNOUSERSITE=1" in start_text
        assert ".venv" not in start_text
    else:
        assert (bundle / "runtime/python/bin/python3.12").read_text(encoding="utf-8") == "ARM64_RUNTIME"
        assert (bundle / "runtime/python/bin/deno").read_text(encoding="utf-8") == "DENO"
        start_text = (bundle / "start.sh").read_text(encoding="utf-8")
        assert "runtime/python/bin/deno" in start_text
        assert "runtime/python/bin/python3.12 -s -B -X utf8 -m biliktv.server" in start_text


def test_unknown_host_needs_explicit_target(monkeypatch):
    monkeypatch.setattr("scripts.build_studio.platform.system", lambda: "Linux")
    monkeypatch.setattr("scripts.build_studio.platform.machine", lambda: "aarch64")
    assert native_rid() is None


@pytest.mark.parametrize(
    "rid,system,platform_name,machine",
    [
        ("win-x64", "Windows", "win32", "AMD64"),
        ("linux-x64", "Linux", "linux", "x86_64"),
        ("osx-arm64", "Darwin", "darwin", "arm64"),
    ],
)
def test_worker_and_core_locks_are_clean_and_consistent(rid, system, platform_name, machine):
    root = Path(__file__).resolve().parents[1]
    environment = default_environment() | {
        "sys_platform": platform_name,
        "platform_system": system,
        "platform_machine": machine,
        "python_version": "3.12",
        "python_full_version": "3.12.0",
        "os_name": "nt" if system == "Windows" else "posix",
        "implementation_version": "3.12.0",
        "implementation_name": "cpython",
        "platform_python_implementation": "CPython",
        "extra": "",
    }

    def pins(name: str) -> dict[str, str]:
        result: dict[str, str] = {}
        for line in (root / name).read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            requirement = Requirement(line)
            if requirement.marker and not requirement.marker.evaluate(environment):
                continue
            package = canonicalize_name(requirement.name)
            pin = requirement.url or str(requirement.specifier)
            assert requirement.url or (pin.startswith("==") and "," not in pin), (name, line)
            assert result.get(package, pin) == pin, (name, package)
            result[package] = pin
        return result

    worker = pins(LOCKS[rid])
    core = pins("requirements-core.lock")
    shared = core.keys() & worker.keys()
    assert {"fastapi", "uvicorn", "pydantic", "av", "numpy", "soundfile"} <= shared
    assert {"yt-dlp", "yt-dlp-ejs", "deno", "pykakasi", "korean-romanizer"} <= shared
    assert {name: core[name] for name in shared} == {name: worker[name] for name in shared}
    assert not {"pytest", "httpx", "pefile"} & worker.keys()
    assert not {"pytest", "httpx", "pefile", "torch", "onnxruntime", "onnxruntime-gpu", "openai-whisper"} & core.keys()
