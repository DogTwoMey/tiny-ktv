"""Build reproducible tiny-ktv Studio bundles (source, core, or full AI runtime)."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.archive_utils import DEFAULT_PART_BYTES, file_sha256, split_archive, write_extractors  # noqa: E402

LOCKS = {
    "win-x64": "requirements-win.lock",
    "linux-x64": "requirements-linux.lock",
    "osx-arm64": "requirements-macos.lock",
}
DOCS = (
    "README.md",
    "STUDIO.md",
    "SUBTITLES.md",
    "BENCHMARK.md",
    "THIRD_PARTY_NOTICES.md",
    "LICENSE",
    "pyproject.toml",
)
WEB_TYPES = {
    ".html",
    ".js",
    ".css",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".webmanifest",
    ".txt",
}
CORE_PYTHONS = {
    "win-x64": "cpython-3.12.13-windows-x86_64-none",
    "osx-arm64": "cpython-3.12.13-macos-aarch64-none",
}


# #region Helpers
def project_version(root: Path = ROOT) -> str:
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    number = r"(?:0|[1-9][0-9]*)"
    identifier = rf"(?:{number}|[0-9]*[A-Za-z-][A-Za-z0-9-]*)"
    if not re.fullmatch(rf"{number}\.{number}\.{number}(?:-{identifier}(?:\.{identifier})*)?", version):
        raise ValueError(f"Expected MAJOR.MINOR.PATCH with an optional prerelease: {version}")
    return version


def native_rid() -> str | None:
    return {
        ("Windows", "amd64"): "win-x64",
        ("Windows", "x86_64"): "win-x64",
        ("Linux", "x86_64"): "linux-x64",
        ("Darwin", "arm64"): "osx-arm64",
    }.get((platform.system(), platform.machine().lower()))


def copy_file(source: Path, target: Path) -> None:
    source, target = Path(source), Path(target)
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Expected a regular bundle source: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def copy_types(source: Path, target: Path, suffixes: set[str], names: tuple[str, ...] = ()) -> None:
    source, target = Path(source), Path(target)
    if not source.is_dir():
        return
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if any(part.startswith(".") or part in ("node_modules", "bin", "obj", "__pycache__") for part in relative.parts):
            continue
        if path.is_file() and (path.suffix.lower() in suffixes or path.name in names):
            if any(parent.is_symlink() for parent in (path, *path.parents) if parent.is_relative_to(source)):
                raise ValueError("Bundle source contains a filesystem link")
            copy_file(path, target / relative)
# #endregion


# #region Bundle Assembly
def assemble(root: Path, bridge: Path | None, destination: Path, rid: str) -> None:
    root, destination = Path(root), Path(destination)
    bridge = Path(bridge) if bridge is not None else None
    lock = LOCKS[rid]
    destination.mkdir()

    for name in (*DOCS, lock, "requirements-core.lock"):
        copy_file(root / name, destination / name)
    copy_types(root / "docs", destination / "docs", {".md"})
    copy_types(root / "biliktv", destination / "biliktv", {".py"}, ("LICENSE",))
    copy_types(root / "web/dist", destination / "web/dist", WEB_TYPES)
    if not (destination / "web/dist/index.html").is_file():
        raise ValueError("Build the browser client before assembling the bundle")

    if bridge is not None:
        copy_types(
            bridge,
            destination / ".build",
            {".dll", ".exe", ".so", ".dylib"},
            ("BiliKtv.Bridge", "BiliKtv.Bridge.deps.json", "BiliKtv.Bridge.runtimeconfig.json", "LICENSE.txt", "ThirdPartyNotices.txt"),
        )
        apphost = "BiliKtv.Bridge.exe" if rid == "win-x64" else "BiliKtv.Bridge"
        if not (destination / ".build" / apphost).is_file():
            raise ValueError("The target bridge apphost is missing")

        # Include corresponding source for the GPLv3 .NET bridge & submodule.
        copy_types(root / "bridge", destination / "bridge", {".cs", ".csproj"})
        vendor = Path("vendor/downkyicore")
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
            copy_file(root / vendor / name, destination / vendor / name)
        for folder in ("DownKyi.Core", "src/DownKyi.Application", "src/DownKyi.Domain", "src/DownKyi.Infrastructure"):
            copy_types(root / vendor / folder, destination / vendor / folder, {".cs", ".csproj", ".proto", ".md"})

    for name in ("package.json", "package-lock.json", "index.html", "vite.config.ts", "tsconfig.json"):
        copy_file(root / "web" / name, destination / "web" / name)
    copy_types(root / "web/src", destination / "web/src", {".ts", ".tsx", ".css"})
    copy_types(root / "web/public", destination / "web/public", WEB_TYPES)
    copy_file(root / "scripts/build_studio.py", destination / "scripts/build_studio.py")
    copy_file(root / "scripts/archive_utils.py", destination / "scripts/archive_utils.py")
    copy_file(root / "scripts/audit_native.py", destination / "scripts/audit_native.py")
    copy_types(root / "packaging", destination / "packaging", {".ps1", ".iss"})

    # Collect third-party npm and NuGet license notices.
    packages = json.loads((root / "web/package-lock.json").read_text(encoding="utf-8")).get("packages", {})
    for package in packages:
        if not package.startswith("node_modules/") or ".." in Path(package).parts:
            continue
        pkg_dir = root / "web" / package
        if not pkg_dir.is_dir():
            continue
        for path in pkg_dir.glob("*"):
            if path.is_file() and path.name.lower().startswith(("license", "notice", "copying")):
                copy_file(path, destination / "licenses/web" / package.removeprefix("node_modules/") / path.name)

    assets = root / "bridge/obj/project.assets.json"
    if bridge is not None and assets.is_file():
        restored = json.loads(assets.read_text(encoding="utf-8"))
        for package in restored.get("libraries", {}).values():
            relative = package.get("path", "")
            if package.get("type") != "package" or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.+-]+", relative):
                continue
            for folder in restored.get("packageFolders", {}):
                for path in (Path(folder) / relative).glob("*"):
                    if path.is_file() and path.name.lower().startswith(("license", "notice", "copying", "copyright")):
                        copy_file(path, destination / "licenses/nuget" / relative / path.name)

    if rid == "win-x64":
        install = (
            "@echo off\n"
            'cd /d "%~dp0"\n'
            "where uv >nul 2>nul || (echo Please install uv first. & exit /b 1)\n"
            'if not exist ".venv\\Scripts\\python.exe" uv venv --python 3.12 .venv\n'
            "if errorlevel 1 exit /b 1\n"
            f"uv pip sync --python .venv\\Scripts\\python.exe {lock}\n"
        )
        start = (root / "start.cmd").read_text(encoding="utf-8")
        extension = "cmd"
    else:
        chmod_bridge = "if [ -f .build/BiliKtv.Bridge ]; then chmod +x .build/BiliKtv.Bridge; fi\n"
        install = (
            "#!/usr/bin/env sh\n"
            "set -eu\n"
            'cd "$(dirname "$0")"\n'
            "command -v uv >/dev/null\n"
            "if [ ! -x .venv/bin/python ]; then uv venv --python 3.12 .venv; fi\n"
            f"uv pip sync --python .venv/bin/python {lock}\n"
            + chmod_bridge
        )
        start = (root / "start.sh").read_text(encoding="utf-8")
        extension = "sh"

    core_install = install.replace(lock, "requirements-core.lock")
    for name, content in (("install", install), ("install-core", core_install), ("install-ai", install), ("start", start)):
        path = destination / f"{name}.{extension}"
        path.write_text(content, encoding="utf-8", newline="\r\n" if extension == "cmd" else "\n")
        path.chmod(0o755)

    (destination / "BUNDLE.md").write_text(
        f"# tiny-ktv Studio ({rid} · source profile)\n\n"
        f"1. Install `uv` and Python 3.12, then run `install.{extension}` (or `install-core.{extension}` without local AI).\n"
        f"2. Run `start.{extension}` for local mode, or `start.{extension} --lan` to enable mobile QR jukebox.\n",
        encoding="utf-8",
    )

    sizes: dict[str, int] = {}
    for path in destination.rglob("*"):
        if path.is_file():
            section = path.relative_to(destination).parts[0]
            sizes[section] = sizes.get(section, 0) + path.stat().st_size
    (destination / "bundle.json").write_text(
        json.dumps(
            {
                "kind": "source-worker",
                "rid": rid,
                "python": "3.12",
                "dependency_lock": lock,
                "core_lock": "requirements-core.lock",
                "models_included": False,
                "downkyi_included": bridge is not None,
                "component_bytes": sizes,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def write_windows_launcher(bundle: Path) -> None:
    (bundle / "start.cmd").write_text(
        '@echo off\n'
        'setlocal DisableDelayedExpansion\n'
        'title tiny-ktv Studio\n'
        'cd /d "%~dp0" || goto failed\n'
        'set "PYTHONNOUSERSITE=1"\n'
        'set "PYTHONHOME="\n'
        'set "PYTHONPATH="\n'
        'set "BILIKTV_BUNDLE_ROOT=%~dp0"\n'
        'if not exist "runtime\\python\\python.exe" goto missing\n'
        '"runtime\\python\\python.exe" -E -s -B -X utf8 -m biliktv.launcher %*\n'
        'if "%errorlevel%"=="0" exit /b 0\n'
        'goto failed\n'
        ':missing\n'
        'echo Missing runtime\\python\\python.exe. Reinstall or extract the complete package.\n'
        ':failed\n'
        'if "%~1"=="" pause\n'
        'exit /b 1\n',
        encoding="ascii", newline="\r\n",
    )


def add_core_runtime(bundle: Path, python: Path, site: Path, rid: str, *, full_runtime: bool = False) -> None:
    bundle, python, site = Path(bundle), Path(python), Path(site)
    windows = rid == "win-x64"
    executable = "python.exe" if windows else "bin/python3.12"
    license_file = "LICENSE.txt" if windows else "lib/python3.12/LICENSE.txt"
    site_path = "Lib/site-packages" if windows else "lib/python3.12/site-packages"
    ffmpeg_pattern = "ffmpeg-win-x86_64-*.exe" if windows else "ffmpeg-macos-aarch64-*"

    if rid not in CORE_PYTHONS or not (python / executable).is_file() or not (python / license_file).is_file():
        raise ValueError("The target Python runtime is incomplete")
    ffmpeg = list(site.glob(f"imageio_ffmpeg/binaries/{ffmpeg_pattern}"))
    if len(ffmpeg) != 1 or not ffmpeg[0].is_file() or not (site / "fastapi").is_dir():
        raise ValueError("The core dependencies are incomplete")
    deno = site / "bin" / ("deno.exe" if windows else "deno")
    if not deno.is_file() or not all((site / name / "__init__.py").is_file() for name in ("deno", "yt_dlp", "yt_dlp_ejs")):
        raise ValueError("The YouTube runtime dependencies are incomplete")
    for source in (python, site):
        if any(path.is_symlink() and not path.resolve().is_relative_to(source.resolve()) for path in source.rglob("*")):
            raise ValueError("A bundled runtime contains an external filesystem link")
    ai_modules = ("torch", "torchaudio", "audio_separator", "whisper", "stable_whisper",
                  "transformers", "tokenizers", "safetensors", "huggingface_hub", "numba")
    if full_runtime and not all((site / name).is_dir() for name in ai_modules):
        raise ValueError("The AI runtime dependencies are incomplete")

    runtime = bundle / "runtime/python"
    runtime.mkdir(parents=True)
    sources = (
        (path for path in python.iterdir() if path.name != "Scripts")
        if windows
        else (python / name for name in ("bin", "include", "lib", "share"))
    )
    for path in sources:
        if path.is_dir():
            ignore = shutil.ignore_patterns("pip", "pip-*.dist-info") if path.name.lower() == "lib" else None
            shutil.copytree(path, runtime / path.name, ignore=ignore)
        else:
            copy_file(path, runtime / path.name)

    copy_file(deno, runtime / ("Scripts" if windows else "bin") / deno.name)
    target = runtime / site_path
    for path in site.iterdir():
        if path.name == "bin" or (windows and path.name == "Library"):
            continue
        if path.is_dir():
            shutil.copytree(path, target / path.name, dirs_exist_ok=True)
        else:
            copy_file(path, target / path.name)

    extension = "cmd" if windows else "sh"
    for name in ("install", "install-core", "install-ai"):
        (bundle / f"{name}.{extension}").unlink(missing_ok=True)

    if windows:
        write_windows_launcher(bundle)
    else:
        (bundle / "start.sh").write_text(
            "#!/usr/bin/env sh\n"
            "set -eu\n"
            'cd "$(dirname "$0")"\n'
            'if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then\n'
            '  echo "This package requires an Apple Silicon Mac." >&2\n'
            "  exit 1\n"
            "fi\n"
            'export PYTHONNOUSERSITE=1\n'
            'export BILIKTV_BUNDLE_ROOT="$(pwd)"\n'
            "for executable in runtime/python/bin/python3.12 runtime/python/bin/deno .build/BiliKtv.Bridge "
            "runtime/python/lib/python3.12/site-packages/imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-*; do\n"
            '  if [ -f "$executable" ] && [ ! -x "$executable" ]; then chmod +x "$executable"; fi\n'
            "done\n"
            'exec runtime/python/bin/python3.12 -s -B -X utf8 -m biliktv.server "$@"\n',
            encoding="utf-8",
            newline="\n",
        )

    manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
    profile = "runtime" if full_runtime else "core"
    launch = (
        "Use the Start menu shortcut or start.cmd after installing the required CUDA runtime."
        if windows and full_runtime
        else f"Extract the archive and run `start.{extension}` (or `start.{extension} --lan` for mobile QR jukebox)."
    )
    (bundle / "BUNDLE.md").write_text(
        f"# tiny-ktv Studio ({rid} · {profile} profile)\n\n{launch}\n"
        "Python 3.12, FFmpeg, yt-dlp, yt-dlp-ejs, Deno, and the browser Studio UI are bundled.\n"
        + ("The .NET Bilibili bridge is included.\n" if manifest["downkyi_included"] else "")
        + (
            "AI inference engines are included; download model weights on demand from Settings -> Local AI Models.\n"
            if full_runtime
            else "Core profile omits PyTorch/Whisper runtime libraries.\n"
        ),
        encoding="utf-8",
    )

    manifest.update(
        kind=f"{profile}-worker",
        python="3.12.13",
        dependency_lock=LOCKS[rid] if full_runtime else "requirements-core.lock",
        core_dependencies_included=True,
        ai_dependencies_included=full_runtime,
    )
    manifest["dependencies"] = sorted(
        (
            {"name": distribution.metadata["Name"], "version": distribution.version}
            for distribution in importlib.metadata.distributions(path=[str(site)])
        ),
        key=lambda item: item["name"].lower(),
    )
    sizes: dict[str, int] = {}
    for path in bundle.rglob("*"):
        if path.is_file():
            section = path.relative_to(bundle).parts[0]
            sizes[section] = sizes.get(section, 0) + path.stat().st_size
    manifest["component_bytes"] = sizes
    (bundle / "bundle.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def add_mac_samplerate(bundle: Path) -> None:
    digest = "3c6892acfead8a6b32ede92a5f1eb1d4a4dc8a75e6c295b469875d50ec05e019"
    with urlopen("https://ghcr.io/token?service=ghcr.io&scope=repository:homebrew/core/libsamplerate:pull", timeout=60) as response:
        token = json.load(response)["token"]
    request = Request(
        f"https://ghcr.io/v2/homebrew/core/libsamplerate/blobs/sha256:{digest}",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urlopen(request, timeout=120) as response:
        bottle = response.read()
    if hashlib.sha256(bottle).hexdigest() != digest:
        raise ValueError("macOS libsamplerate checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(bottle), mode="r:gz") as archive:
        library = archive.extractfile("libsamplerate/0.2.2/lib/libsamplerate.0.2.2.dylib").read()
        license_text = archive.extractfile("libsamplerate/0.2.2/COPYING").read()
    if library[:8] != bytes.fromhex("cffaedfe0c000001"):
        raise ValueError("macOS libsamplerate must be ARM64")
    package = Path(bundle) / "runtime/python/lib/python3.12/site-packages/samplerate"
    (package / "_samplerate_data/libsamplerate.dylib").write_bytes(library)
    loader = package / "lowlevel.py"
    original = loader.read_text(encoding="utf-8")
    needle = "lib_filename = _find_library('samplerate')"
    if needle not in original:
        raise ValueError("Unexpected samplerate loader")
    loader.write_text(
        original.replace(needle, "lib_filename = _os.path.join(_os.path.dirname(__file__), '_samplerate_data', 'libsamplerate.dylib')"),
        encoding="utf-8",
    )
    license_path = Path(bundle) / "licenses/libsamplerate/COPYING"
    license_path.parent.mkdir(parents=True, exist_ok=True)
    license_path.write_bytes(license_text)
    manifest_path = Path(bundle) / "bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["native_dependencies"] = {
        "libsamplerate": {
            "version": "0.2.2",
            "bottle_sha256": digest,
            "library_sha256": hashlib.sha256(library).hexdigest(),
            "architecture": "arm64",
        }
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
# #endregion


# #region Build Pipeline
def compile_windows_setup(bundle: Path, archive: Path, target: Path, version: str, *, signed: bool) -> Path:
    compiler = os.environ.get("ISCC") or shutil.which("ISCC.exe")
    if not compiler:
        raise FileNotFoundError("Set ISCC to the Inno Setup 7 compiler (ISCC.exe)")
    manifest = target.parent / "runtime.sha256"
    paths = sorted(p for p in (bundle / "runtime").rglob("*") if p.is_file())
    if not paths or not 0 < archive.stat().st_size < 2**31:
        raise ValueError("Expected a complete Windows runtime archive under 2 GiB")
    with manifest.open("w", encoding="utf-8-sig", newline="\n") as stream:
        for path in paths:
            stream.write(f"{file_sha256(path)}  {path.relative_to(bundle)}\n")
    runtime_id = file_sha256(manifest)[:16]
    runtime = archive.with_name(f"tiny-ktv-runtime-cuda-win-x64-{runtime_id}.7z")
    archive.rename(runtime)
    digest = file_sha256(runtime)
    runtime.with_suffix(".7z.sha256").write_text(f"{digest}  {runtime.name}\n", encoding="ascii")
    (target.parent / "start.cmd").write_text(
        f'@echo off\n"%~dp0Studio-{runtime_id}\\start.cmd" %*\n', encoding="ascii", newline="\r\n"
    )
    sign = []
    if signed:
        signer = ROOT / "packaging/sign_studio.ps1"
        sign = ["/DSigned", f'/Sstudio=pwsh.exe -NoProfile -File $q{signer}$q $f']
    subprocess.run(
        [
            compiler, "/Q", f"/O{target.parent}", f"/DBuildDir={target.parent}", f"/DBundle={bundle}",
            f"/DStudioVersion={version}", f"/DVersionNumber={version.split('-')[0]}.0",
            f"/DRuntimeId={runtime_id}", f"/DRuntimeName={runtime.name}", f"/DRuntimeHash={digest}",
            f"/DRuntimeBytes={sum(p.stat().st_size for p in paths)}",
            f"/DDownloadMiB={round(runtime.stat().st_size / 2**20)}",
            *sign, str(ROOT / "packaging/studio.iss"),
        ],
        check=True,
    )
    if not 0 < target.stat().st_size < 2**31:
        raise ValueError("Expected a Windows installer under 2 GiB")
    return runtime


def pack_windows_runtime(bundle: Path, target: Path, version: str, *, signed: bool) -> Path:
    for notice in ("License.txt", "readme.txt"):
        copy_file(Path(os.environ["ProgramFiles"]) / "7-Zip" / notice, bundle / "licenses/7-Zip" / notice)
    archive = target.parent / "runtime.7z"
    subprocess.run(
        [
            str(Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe"), "a", "-t7z",
            "-mx=9", "-md=128m", "-mmt=8", "-ms=off", "-mf=BCJ",
            "-mtm=off", "-mtc=off", "-mta=off", str(archive), "runtime",
        ],
        cwd=bundle,
        check=True,
    )
    return compile_windows_setup(bundle, archive, target, version, signed=signed)


def build(
    rid: str,
    output_dir: Path,
    root: Path = ROOT,
    *,
    profile: str = "source",
    clean_unsplit: bool = False,
    skip_npm_ci: bool = False,
    with_downkyi: bool = True,
    sign_windows: bool = False,
) -> Path:
    root, output = Path(root).resolve(), Path(output_dir).resolve()
    version = project_version(root)
    if rid not in LOCKS:
        raise ValueError("Unsupported worker target")
    if profile not in ("source", "core", "runtime"):
        raise ValueError(f"Unsupported profile: {profile}")

    bundled = profile in ("core", "runtime")
    full_runtime = profile == "runtime"
    if bundled and (rid not in CORE_PYTHONS or sys.version_info[:2] != (3, 12)):
        raise ValueError("Bundled core/runtime requires win-x64 or osx-arm64 and a Python 3.12 builder")
    if full_runtime and native_rid() != rid:
        raise ValueError("Build the complete AI runtime on its native platform")

    name = f"tiny-ktv-Studio-{version}-{rid}-{profile}-worker"
    windows_runtime = full_runtime and rid == "win-x64"
    if windows_runtime:
        name = f"tiny-ktv-Studio-{version}-win-x64-setup"
    suffix = ".exe" if windows_runtime else ".zip"
    target = output / f"{name}{suffix}"
    checksum = target.with_suffix(f"{suffix}.sha256")
    if target.exists() or checksum.exists() or (
        windows_runtime and any(output.glob("tiny-ktv-runtime-cuda-win-x64-*.7z*"))
    ):
        raise FileExistsError("Bundle already exists; choose another output directory")

    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    local_dotnet = root / ".dotnet" / ("dotnet.exe" if os.name == "nt" else "dotnet")
    dotnet = str(local_dotnet) if local_dotnet.is_file() else shutil.which("dotnet")
    if not npm or (with_downkyi and (not dotnet or not Path(dotnet).is_file())):
        raise RuntimeError("Building requires Node.js/npm" + (" and the .NET 10 SDK" if with_downkyi else ""))

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".studio-build-", dir=output) as temporary:
        work = Path(temporary)
        if not skip_npm_ci:
            subprocess.run([npm, "--prefix", "web", "ci"], cwd=root, check=True)
        subprocess.run([npm, "--prefix", "web", "run", "build", "--", "--mode", "release"], cwd=root, check=True)
        bridge_dir = None
        if with_downkyi:
            bridge_dir = work / "bridge"
            subprocess.run(
                [
                    dotnet,
                    "publish",
                    "bridge/BiliKtv.Bridge.csproj",
                    "-c",
                    "Release",
                    "-r",
                    rid,
                    "--self-contained",
                    "true",
                    "-p:PublishTrimmed=false",
                    "-p:DebugType=None",
                    "-o",
                    str(bridge_dir),
                ],
                cwd=root,
                check=True,
            )

        bundle = work / name
        if windows_runtime and sign_windows and bridge_dir:
            subprocess.run(
                ["pwsh.exe", "-NoProfile", "-File", str(root / "packaging/sign_studio.ps1"),
                 str(bridge_dir / "BiliKtv.Bridge.exe")],
                check=True,
            )
        assemble(root, bridge_dir, bundle, rid)
        manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
        manifest["source_commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        (bundle / "bundle.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        if bundled:
            uv = shutil.which("uv")
            if not uv:
                subprocess.run([sys.executable, "-m", "pip", "install", "uv==0.11.21"], check=True)
            uv_command = [uv] if uv else [sys.executable, "-m", "uv"]
            managed = work / "managed-python"
            site = work / "core-site"
            environment = {**os.environ, "MACOSX_DEPLOYMENT_TARGET": "14.0"} if rid == "osx-arm64" else os.environ.copy()
            subprocess.run(
                [*uv_command, "python", "install", CORE_PYTHONS[rid], "--install-dir", str(managed), "--no-bin"],
                cwd=root,
                env=environment,
                check=True,
            )
            if full_runtime:
                subprocess.run(
                    [*uv_command, "pip", "sync", "--target", str(site), "--python", sys.executable, str(root / LOCKS[rid])],
                    cwd=root,
                    env=environment,
                    check=True,
                )
            else:
                subprocess.run(
                    [
                        *uv_command,
                        "pip",
                        "install",
                        "--target",
                        str(site),
                        "--python",
                        sys.executable,
                        "--python-platform",
                        "x86_64-pc-windows-msvc" if rid == "win-x64" else "aarch64-apple-darwin",
                        "--python-version",
                        "3.12",
                        "--only-binary",
                        ":all:",
                        "-r",
                        str(root / "requirements-core.lock"),
                    ],
                    cwd=root,
                    env=environment,
                    check=True,
                )
            add_core_runtime(bundle, managed / CORE_PYTHONS[rid], site, rid, full_runtime=full_runtime)

            if full_runtime:
                if rid == "osx-arm64":
                    add_mac_samplerate(bundle)
                runtime = bundle / "runtime/python"
                if rid == "win-x64":
                    system = Path(os.environ["SystemRoot"]) / "System32"
                    for filename in (
                        "msvcp140.dll",
                        "msvcp140_1.dll",
                        "msvcp140_2.dll",
                        "msvcp140_atomic_wait.dll",
                        "msvcp140_codecvt_ids.dll",
                        "vcruntime140.dll",
                        "vcruntime140_1.dll",
                        "vcruntime140_threads.dll",
                        "concrt140.dll",
                        "vcomp140.dll",
                    ):
                        copy_file(system / filename, runtime / filename)
                    for path in (site / "Library/bin").glob("*.dll"):
                        if not path.name.endswith("_debug.dll"):
                            copy_file(path, runtime / path.name)
                    if (site / "Library/share/doc").is_dir():
                        shutil.copytree(site / "Library/share/doc", bundle / "licenses/Intel-runtime", dirs_exist_ok=True)
                    (runtime / "Lib/site-packages/onnxruntime/capi/onnxruntime_providers_tensorrt.dll").unlink(missing_ok=True)

                verifier = root / "scripts/verify_studio_runtime.py"
                copy_file(verifier, bundle / "scripts/verify_studio_runtime.py")
                executable = runtime / ("python.exe" if rid == "win-x64" else "bin/python3.12")
                clean_env = {
                    **environment,
                    "PYTHONNOUSERSITE": "1",
                    "PYTHONPATH": str(bundle),
                    "PATH": str(Path(os.environ["SystemRoot"]) / "System32") if rid == "win-x64" else "/usr/bin:/bin:/usr/sbin:/sbin",
                }
                subprocess.run(
                    [str(executable), "-s", "-B", "-X", "utf8", str(bundle / "scripts/verify_studio_runtime.py")],
                    cwd=bundle,
                    env=clean_env,
                    check=True,
                )
                if rid == "win-x64":
                    if importlib.util.find_spec("pefile") is None:
                        subprocess.run([sys.executable, "-m", "pip", "install", "pefile==2024.8.26"], check=True)
                    subprocess.run(
                        [sys.executable, str(root / "scripts/audit_native.py"), str(bundle), str(bundle / "native-audit.json")],
                        cwd=root,
                        check=True,
                    )
                manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
                manifest["runtime_verified"] = True
                manifest["component_bytes"]["runtime"] = sum(
                    path.stat().st_size for path in runtime.rglob("*") if path.is_file()
                )
                (bundle / "bundle.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        archive = work / target.name
        if windows_runtime:
            runtime_asset = pack_windows_runtime(bundle, archive, version, signed=sign_windows)
            for asset in (runtime_asset, runtime_asset.with_suffix(".7z.sha256")):
                shutil.move(str(asset), str(output / asset.name))
        else:
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as handle:
                for path in sorted(bundle.rglob("*")):
                    if path.is_file():
                        arcname = (Path(name) / path.relative_to(bundle)).as_posix()
                        if bundled and rid == "osx-arm64":
                            info = zipfile.ZipInfo.from_file(path, arcname)
                            info.create_system = 3
                            info.compress_type = zipfile.ZIP_DEFLATED
                            is_exec = (
                                arcname.endswith(("/start.sh", "/bin/python3.12", "/runtime/python/bin/deno", "/.build/BiliKtv.Bridge"))
                                or "/imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-" in arcname
                            )
                            info.external_attr = (0o100755 if is_exec else 0o100644) << 16
                            with path.open("rb") as source, handle.open(info, "w") as target_file:
                                shutil.copyfileobj(source, target_file)
                        else:
                            handle.write(path, arcname)
        shutil.move(str(archive), str(target))

    digest = file_sha256(target)
    checksum.write_text(f"{digest}  {target.name}\n", encoding="ascii")

    if not windows_runtime and target.stat().st_size > DEFAULT_PART_BYTES:
        parts = split_archive(target, part_bytes=DEFAULT_PART_BYTES)
        for part in parts:
            part_digest = file_sha256(part)
            part.with_suffix(part.suffix + ".sha256").write_text(f"{part_digest}  {part.name}\n", encoding="ascii")
        write_extractors(output, root / "packaging/extract_release.ps1", target.name, digest, len(parts))
        if clean_unsplit:
            target.unlink()
            checksum.unlink()
            return parts[0]

    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rid", choices=LOCKS, default=native_rid())
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument(
        "--profile",
        choices=("source", "core", "runtime"),
        default=None,
        help="Bundle profile: source (default), core, or runtime",
    )
    parser.add_argument("--sign-windows", action="store_true", help="Sign Windows setup, uninstaller and bridge")
    parser.add_argument("--clean-unsplit", action="store_true", help="Remove unsplit >2 GiB archive after splitting")
    parser.add_argument("--skip-npm-ci", action="store_true", help="Reuse existing web/node_modules without running npm ci")
    parser.add_argument("--without-downkyi", action="store_true", help="Build bundle without Downkyi .NET bridge provider")
    legacy = parser.add_mutually_exclusive_group()
    legacy.add_argument("--source-only", action="store_true", help=argparse.SUPPRESS)
    legacy.add_argument("--core-runtime", action="store_true", help=argparse.SUPPRESS)
    legacy.add_argument("--full-runtime", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.rid is None:
        parser.error("Select an explicit supported --rid")
    selected_profile = (
        args.profile
        or ("runtime" if args.full_runtime else "core" if args.core_runtime else "source")
    )
    print(
        build(
            args.rid,
            args.output_dir,
            profile=selected_profile,
            clean_unsplit=args.clean_unsplit,
            skip_npm_ci=args.skip_npm_ci,
            with_downkyi=not args.without_downkyi,
            sign_windows=args.sign_windows,
        )
    )


if __name__ == "__main__":
    main()
