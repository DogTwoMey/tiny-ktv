"""Build a Studio worker with a browser client and self-contained .NET bridge."""
import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import io
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import tomllib
import tarfile
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LOCKS = {"win-x64": "requirements.lock", "linux-x64": "requirements-linux.lock", "osx-arm64": "requirements-macos.lock"}
DOCS = ("README.md", "STUDIO.md", "STUDIO_VALIDATION.md", "SUBTITLES.md", "SUBTITLE_REQUIREMENTS.md", "BENCHMARK.md", "THIRD_PARTY_NOTICES.md", "LICENSE", "pyproject.toml", "docs/PLATFORM_REVIEW.md", "docs/MODEL_DISTRIBUTION.md", "docs/MODEL_OPTIONS.md", "docs/MODEL_VALIDATION.md")
WEB_TYPES = {".html", ".js", ".css", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff", ".woff2", ".webmanifest", ".txt"}
CORE_PYTHONS = {"win-x64": "cpython-3.12.13-windows-x86_64-none",
                "osx-arm64": "cpython-3.12.13-macos-aarch64-none"}


def native_rid():
    """Select only worker platforms with a committed dependency lock."""
    return {("Windows", "amd64"): "win-x64", ("Windows", "x86_64"): "win-x64",
            ("Linux", "x86_64"): "linux-x64", ("Darwin", "arm64"): "osx-arm64"}.get((platform.system(), platform.machine().lower()))


def copy_file(source, target):
    """Copy a regular allowlisted file without following filesystem links."""
    source, target = Path(source), Path(target)
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Expected a regular bundle source: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def copy_types(source, target, suffixes, names=()):
    """Copy allowed source or generated types, excluding development directories."""
    source, target = Path(source), Path(target)
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if any(part.startswith(".") or part in ("node_modules", "bin", "obj", "__pycache__") for part in relative.parts):
            continue
        if path.is_file() and (path.suffix.lower() in suffixes or path.name in names):
            if any(parent.is_symlink() for parent in (path, *path.parents) if parent.is_relative_to(source)):
                raise ValueError("Bundle source contains a filesystem link")
            copy_file(path, target / relative)


def assemble(root, bridge, destination, rid):
    """Assemble only code, fresh build outputs, dependency locks and notices."""
    root, bridge, destination = Path(root), Path(bridge), Path(destination)
    lock = LOCKS[rid]
    destination.mkdir()
    for name in (*DOCS, lock, "requirements-web.lock", "requirements-core.lock"):
        copy_file(root / name, destination / name)
    copy_types(root / "docs", destination / "docs", {".md"})
    copy_types(root / "docs/assets", destination / "docs/assets", WEB_TYPES)
    for path in sorted((root / "biliktv").glob("*.py")):
        if not path.name.startswith("."):
            copy_file(path, destination / "biliktv" / path.name)
    copy_types(root / "web/dist", destination / "web/dist", WEB_TYPES)
    if not (destination / "web/dist/index.html").is_file():
        raise ValueError("Build the browser client before assembling the bundle")
    copy_types(bridge, destination / ".build", {".dll", ".exe", ".so", ".dylib"},
               ("BiliKtv.Bridge", "BiliKtv.Bridge.deps.json", "BiliKtv.Bridge.runtimeconfig.json", "LICENSE.txt", "ThirdPartyNotices.txt"))
    apphost = "BiliKtv.Bridge.exe" if rid == "win-x64" else "BiliKtv.Bridge"
    if not (destination / ".build" / apphost).is_file():
        raise ValueError("The target bridge apphost is missing")

    # Include corresponding working-tree source for the linked GPL bridge.
    copy_types(root / "bridge", destination / "bridge", {".cs", ".csproj"})
    vendor = Path("vendor/downkyicore")
    for name in ("LICENSE", "README.md", ".editorconfig", "Directory.Build.props", "Directory.Build.targets", "Directory.Packages.props", "global.json", "version.txt"):
        copy_file(root / vendor / name, destination / vendor / name)
    for folder in ("DownKyi.Core", "src/DownKyi.Application", "src/DownKyi.Domain", "src/DownKyi.Infrastructure"):
        copy_types(root / vendor / folder, destination / vendor / folder, {".cs", ".csproj", ".proto", ".md"})
    for name in ("package.json", "package-lock.json", "index.html", "guest.html", "vite.config.ts", "tsconfig.json"):
        copy_file(root / "web" / name, destination / "web" / name)
    copy_types(root / "web/src", destination / "web/src", {".ts", ".tsx", ".css"})
    copy_types(root / "web/public", destination / "web/public", WEB_TYPES)
    copy_file(root / "scripts/build_studio.py", destination / "scripts/build_studio.py")
    copy_types(root / "android", destination / "android", {".java", ".xml", ".md"})
    copy_file(root / "scripts/build_android.py", destination / "scripts/build_android.py")
    packages = json.loads((root / "web/package-lock.json").read_text(encoding="utf-8"))["packages"]
    for package in packages:
        if not package.startswith("node_modules/") or ".." in Path(package).parts:
            continue
        for path in (root / "web" / package).glob("*"):
            if path.is_file() and path.name.lower().startswith(("license", "notice", "copying")):
                copy_file(path, destination / "licenses/web" / package.removeprefix("node_modules/") / path.name)
    assets = root / "bridge/obj/project.assets.json"
    if assets.is_file():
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
        install = '@echo off\ncd /d "%~dp0"\nwhere uv >nul 2>nul || exit /b 1\nif not exist ".venv\\Scripts\\python.exe" uv venv --python 3.12 .venv\nif errorlevel 1 exit /b 1\nuv pip sync --python .venv\\Scripts\\python.exe ' + lock + ' requirements-web.lock\n'
        start = (root / "start.cmd").read_text(encoding="utf-8")
        extension = "cmd"
    else:
        install = '#!/usr/bin/env sh\nset -eu\ncd "$(dirname "$0")"\ncommand -v uv >/dev/null\nif [ ! -x .venv/bin/python ]; then uv venv --python 3.12 .venv; fi\nuv pip sync --python .venv/bin/python ' + lock + ' requirements-web.lock\nchmod +x .build/BiliKtv.Bridge\n'
        start = '#!/usr/bin/env sh\nset -eu\ncd "$(dirname "$0")"\nexec .venv/bin/python -m biliktv.server "$@"\n'
        extension = "sh"
    core_install = install.replace(lock + " requirements-web.lock", "requirements-core.lock")
    for name, content in (("install", install), ("install-core", core_install), ("install-ai", install), ("start", start)):
        path = destination / f"{name}.{extension}"
        path.write_text(content, encoding="utf-8", newline="\r\n" if extension == "cmd" else "\n")
        path.chmod(0o755)
    (destination / "BUNDLE.md").write_text(
        f"# BiliKTV Studio source-worker ({rid})\n\nInstall uv and Python 3.12, then run `install-core.{extension}`"
        f" (use `sh install-core.sh` on macOS/Linux). Run `start.{extension}` to open the studio.\n\n"
        "The core profile supports local media, manual lyrics, mixing, song harmony analysis, DAW exports and stage displays. "
        f"For local AI separation, transcription and alignment, run `install-ai.{extension}`. "
        f"The existing `install.{extension}` entry point also installs the complete AI environment. "
        "Switching profiles synchronizes this bundle's Python environment; install-core removes AI dependencies.\n\n"
        "The browser client and self-contained .NET bridge are included. Python, dependencies and models are installed on the worker. "
        "See STUDIO.md for platform requirements, account storage and LAN setup. Native device acceptance is required.\n",
        encoding="utf-8")
    sizes = {}
    for path in destination.rglob("*"):
        if path.is_file():
            section = path.relative_to(destination).parts[0]
            sizes[section] = sizes.get(section, 0) + path.stat().st_size
    (destination / "bundle.json").write_text(json.dumps({"kind": "source-worker", "rid": rid,
        "python": "3.12", "dependency_lock": lock, "core_lock": "requirements-core.lock",
        "models_included": False, "component_bytes": sizes}, indent=2) + "\n", encoding="utf-8")


def add_core_runtime(bundle, python, site, rid, *, full_runtime=False):
    """Include the target interpreter and installed core wheels in a runnable bundle."""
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
    for source in (python, site):
        if any(path.is_symlink() and not path.resolve().is_relative_to(source.resolve()) for path in source.rglob("*")):
            raise ValueError("A bundled runtime contains an external filesystem link")
    if full_runtime and not all((site / name).is_dir() for name in ("torch", "torchaudio", "audio_separator", "whisper", "stable_whisper", "transformers")):
        raise ValueError("The AI runtime dependencies are incomplete")
    runtime = bundle / "runtime/python"
    runtime.mkdir(parents=True)
    sources = (path for path in python.iterdir() if path.name != "Scripts") if windows else (python / name for name in ("bin", "include", "lib", "share"))
    for path in sources:
        if path.is_dir():
            ignore = shutil.ignore_patterns("pip", "pip-*.dist-info") if path.name.lower() == "lib" else None
            shutil.copytree(path, runtime / path.name, ignore=ignore)
        else:
            copy_file(path, runtime / path.name)
    target = runtime / site_path
    for path in site.iterdir():
        if path.name == "bin" or (windows and path.name == "Library"):
            continue  # Cross-platform uv generates Windows console wrappers on Windows builders.
        if path.is_dir():
            shutil.copytree(path, target / path.name, dirs_exist_ok=True)
        else:
            copy_file(path, target / path.name)
    extension = "cmd" if windows else "sh"
    for name in ("install", "install-core", "install-ai"):
        (bundle / f"{name}.{extension}").unlink()
    if windows:
        (bundle / "start.cmd").write_text(
            (bundle / "start.cmd").read_text(encoding="utf-8").replace(".venv\\Scripts", "runtime\\python"),
            encoding="utf-8", newline="")
    else:
        (bundle / "start.sh").write_text(
            '#!/usr/bin/env sh\nset -eu\ncd "$(dirname "$0")"\n'
            'if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then\n'
            '  echo "This package requires an Apple Silicon Mac." >&2\n  exit 1\nfi\n'
            'for executable in runtime/python/bin/python3.12 .build/BiliKtv.Bridge '
            'runtime/python/lib/python3.12/site-packages/imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-*; do\n'
            '  if [ ! -x "$executable" ]; then chmod +x "$executable"; fi\n'
            'done\nexec runtime/python/bin/python3.12 -m biliktv.server "$@"\n',
            encoding="utf-8", newline="\n")
    profile = "runtime" if full_runtime else "core"
    (bundle / "BUNDLE.md").write_text(
        f"# BiliKTV Studio {rid} {profile} worker\n\n"
        f"Extract the complete ZIP and run `start.{extension}` in its folder. "
        + ("Requires Windows 10/11 x64. " if windows else "Requires macOS 14 or later on Apple Silicon. ")
        + "Python 3.12, all core Python dependencies, the browser client, FFmpeg and the .NET bridge are included. "
        "No system Python, uv, Node.js or .NET SDK is needed.\n\n"
        "The core profile supports local media, manual lyrics, mixing, song harmony analysis, "
        "DAW exports and stage displays. "
        + ("AI separation, transcription and alignment libraries are included. Download model weights through the model panel before inference. " if full_runtime else "Models and AI processing dependencies are separate. ")
        + "Model weights are external and are not downloaded at startup. "
        "See STUDIO.md for account storage, LAN setup and platform acceptance status.\n",
        encoding="utf-8")
    manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
    manifest.update(kind=f"{profile}-worker", python="3.12.13",
                    dependency_lock=LOCKS[rid] if full_runtime else "requirements-core.lock",
                    core_dependencies_included=True, ai_dependencies_included=full_runtime)
    manifest["dependencies"] = sorted(
        ({"name": distribution.metadata["Name"], "version": distribution.version}
         for distribution in importlib.metadata.distributions(path=[str(site)])), key=lambda item: item["name"].lower())
    sizes = {}
    for path in bundle.rglob("*"):
        if path.is_file():
            section = path.relative_to(bundle).parts[0]
            sizes[section] = sizes.get(section, 0) + path.stat().st_size
    manifest["component_bytes"] = sizes
    (bundle / "bundle.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def add_mac_samplerate(bundle):
    digest = "3c6892acfead8a6b32ede92a5f1eb1d4a4dc8a75e6c295b469875d50ec05e019"
    with urlopen("https://ghcr.io/token?service=ghcr.io&scope=repository:homebrew/core/libsamplerate:pull", timeout=60) as response:
        token = json.load(response)["token"]
    request = Request("https://ghcr.io/v2/homebrew/core/libsamplerate/blobs/sha256:" + digest,
                      headers={"Authorization": "Bearer " + token})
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
    loader.write_text(original.replace(needle, "lib_filename = _os.path.join(_os.path.dirname(__file__), '_samplerate_data', 'libsamplerate.dylib')"), encoding="utf-8")
    license_path = Path(bundle) / "licenses/libsamplerate/COPYING"
    license_path.parent.mkdir(parents=True, exist_ok=True)
    license_path.write_bytes(license_text)
    manifest_path = Path(bundle) / "bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["native_dependencies"] = {"libsamplerate": {"version": "0.2.2", "bottle_sha256": digest,
        "library_sha256": hashlib.sha256(library).hexdigest(), "architecture": "arm64"}}
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def build(rid, output_dir, root=ROOT, *, core_runtime=False, full_runtime=False):
    """Build fresh assets and publish one ZIP without replacing existing outputs."""
    root, output = Path(root).resolve(), Path(output_dir).resolve()
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if rid not in LOCKS or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", version):
        raise ValueError("Unsupported worker target or project version")
    bundled = core_runtime or full_runtime
    if bundled and (rid not in CORE_PYTHONS or sys.version_info[:2] != (3, 12)):
        raise ValueError("Bundled core runtime requires win-x64 or osx-arm64 and a Python 3.12 builder")
    if full_runtime and native_rid() != rid:
        raise ValueError("Build the complete AI runtime on its native platform")
    profile = "runtime" if full_runtime else "core" if core_runtime else "source"
    name = f"BiliKTV-Studio-{version}-{rid}-{profile}-worker"
    target = output / f"{name}.zip"
    checksum = target.with_suffix(".zip.sha256")
    if target.exists() or checksum.exists():
        raise FileExistsError("Bundle already exists; choose another output directory")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    local_dotnet = root / ".dotnet" / ("dotnet.exe" if os.name == "nt" else "dotnet")
    dotnet = str(local_dotnet) if local_dotnet.is_file() else shutil.which("dotnet")
    if not npm or not dotnet or not Path(dotnet).is_file():
        raise RuntimeError("Building requires Node.js/npm and the .NET 10 SDK")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".studio-build-", dir=output) as temporary:
        work = Path(temporary)
        subprocess.run([npm, "--prefix", "web", "ci"], cwd=root, check=True)
        subprocess.run([npm, "--prefix", "web", "run", "build"], cwd=root, check=True)
        subprocess.run([dotnet, "publish", "bridge/BiliKtv.Bridge.csproj", "-c", "Release", "-r", rid,
                        "--self-contained", "true", "-p:PublishTrimmed=false", "-p:DebugType=None", "-o", str(work / "bridge")], cwd=root, check=True)
        bundle = work / name
        assemble(root, work / "bridge", bundle, rid)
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
            subprocess.run([*uv_command, "python", "install", CORE_PYTHONS[rid], "--install-dir", str(managed), "--no-bin"],
                           cwd=root, env=environment, check=True)
            if full_runtime:
                native_locks = [str(root / "packaging/requirements.lock")] if rid == "win-x64" else []
                subprocess.run([*uv_command, "pip", "sync", "--target", str(site), "--python", sys.executable,
                                str(root / LOCKS[rid]), str(root / "requirements-web.lock"), *native_locks],
                               cwd=root, env=environment, check=True)
            else:
                subprocess.run([*uv_command, "pip", "install", "--target", str(site), "--python", sys.executable,
                            "--python-platform", "x86_64-pc-windows-msvc" if rid == "win-x64" else "aarch64-apple-darwin", "--python-version", "3.12",
                            "--only-binary", ":all:", "-r", str(root / "requirements-core.lock")],
                           cwd=root, env=environment, check=True)
            add_core_runtime(bundle, managed / CORE_PYTHONS[rid], site, rid, full_runtime=full_runtime)
            if full_runtime:
                if rid == "osx-arm64":
                    add_mac_samplerate(bundle)
                runtime = bundle / "runtime/python"
                if rid == "win-x64":
                    copy_file(root / "packaging/requirements.lock", bundle / "release-requirements.lock")
                    system = Path(os.environ["SystemRoot"]) / "System32"
                    for filename in ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
                                     "msvcp140_codecvt_ids.dll", "vcruntime140.dll", "vcruntime140_1.dll",
                                     "vcruntime140_threads.dll", "concrt140.dll", "vcomp140.dll"):
                        copy_file(system / filename, runtime / filename)
                    for path in (site / "Library/bin").glob("*.dll"):
                        if not path.name.endswith("_debug.dll"):
                            copy_file(path, runtime / path.name)
                    shutil.copytree(site / "Library/share/doc", bundle / "licenses/Intel-runtime", dirs_exist_ok=True)
                    (runtime / "Lib/site-packages/onnxruntime/capi/onnxruntime_providers_tensorrt.dll").unlink(missing_ok=True)
                verifier = root / "scripts/verify_studio_runtime.py"
                copy_file(verifier, bundle / "scripts/verify_studio_runtime.py")
                executable = runtime / ("python.exe" if rid == "win-x64" else "bin/python3.12")
                clean_environment = {**environment, "PYTHONNOUSERSITE": "1", "PYTHONPATH": str(bundle),
                                     "PATH": str(system) if rid == "win-x64" else "/usr/bin:/bin:/usr/sbin:/sbin"}
                subprocess.run([str(executable), str(bundle / "scripts/verify_studio_runtime.py")],
                               cwd=bundle, env=clean_environment, check=True)
                if rid == "win-x64":
                    if importlib.util.find_spec("pefile") is None:
                        subprocess.run([sys.executable, "-m", "pip", "install", "pefile==2024.8.26"], check=True)
                    subprocess.run([sys.executable, str(root / "packaging/audit_native.py"), str(bundle), str(bundle / "native-audit.json")],
                                   cwd=root, check=True)
                manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
                manifest["runtime_verified"] = True
                if rid == "win-x64":
                    manifest["native_lock"] = "release-requirements.lock"
                manifest["component_bytes"]["runtime"] = sum(path.stat().st_size for path in runtime.rglob("*") if path.is_file())
                (bundle / "bundle.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        archive = work / "bundle.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as handle:
            for path in sorted(bundle.rglob("*")):
                if path.is_file():
                    arcname = (Path(name) / path.relative_to(bundle)).as_posix()
                    if bundled and rid == "osx-arm64":
                        info = zipfile.ZipInfo.from_file(path, arcname)
                        info.create_system = 3
                        info.compress_type = zipfile.ZIP_DEFLATED
                        executable = arcname.endswith(("/start.sh", "/bin/python3.12", "/.build/BiliKtv.Bridge")) or "/imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-" in arcname
                        info.external_attr = ((0o100755 if executable else 0o100644) << 16)
                        with path.open("rb") as source, handle.open(info, "w") as target_file:
                            shutil.copyfileobj(source, target_file)
                    else:
                        handle.write(path, arcname)
        os.link(archive, target)
    with target.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    with checksum.open("x", encoding="ascii") as handle:
        handle.write(f"{digest}  {target.name}\n")
    if target.stat().st_size > 1900 * 1024 * 1024:
        parts = runpy.run_path(str(root / "packaging/build_release.py"))["split_archive"](target)
        for part in parts:
            with part.open("rb") as source:
                part_digest = hashlib.file_digest(source, "sha256").hexdigest()
            part.with_suffix(part.suffix + ".sha256").write_text(f"{part_digest}  {part.name}\n", encoding="ascii")
        extractor = (root / "packaging/extract_release.ps1").read_text(encoding="utf-8")
        extractor = extractor.replace("@ARCHIVE@", target.name).replace("@CHECKSUM@", digest).replace("@PARTS@", str(len(parts)))
        extractor = extractor.replace("BiliKTV.exe", "start.cmd")
        (output / "Extract-BiliKTV.ps1").write_text(extractor, encoding="utf-8")
    return target


def main():
    """Expose a native-default CLI for the three source-worker targets."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rid", choices=LOCKS, default=native_rid())
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--core-runtime", action="store_true", help="Bundle core runtime dependencies")
    profiles.add_argument("--full-runtime", action="store_true", help="Bundle all runtime dependencies; keep model weights external")
    profiles.add_argument("--source-only", action="store_true", help="Leave Python dependencies to the worker")
    args = parser.parse_args()
    if args.rid is None:
        parser.error("Select an explicit supported --rid")
    print(build(args.rid, args.output_dir, core_runtime=args.core_runtime,
                full_runtime=args.full_runtime or (args.rid in CORE_PYTHONS and not args.core_runtime and not args.source_only)))


if __name__ == "__main__":
    main()
