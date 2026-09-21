"""Build a source-worker ZIP with a browser client and self-contained .NET bridge."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LOCKS = {"win-x64": "requirements.lock", "linux-x64": "requirements-linux.lock", "osx-arm64": "requirements-macos.lock"}
DOCS = ("README.md", "STUDIO.md", "STUDIO_VALIDATION.md", "SUBTITLES.md", "SUBTITLE_REQUIREMENTS.md", "BENCHMARK.md", "THIRD_PARTY_NOTICES.md", "LICENSE", "pyproject.toml", "docs/PLATFORM_REVIEW.md")
WEB_TYPES = {".html", ".js", ".css", ".svg", ".png", ".webp", ".ico", ".woff", ".woff2", ".webmanifest", ".txt"}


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
    for name in ("package.json", "package-lock.json", "index.html", "vite.config.ts", "tsconfig.json"):
        copy_file(root / "web" / name, destination / "web" / name)
    copy_types(root / "web/src", destination / "web/src", {".ts", ".tsx", ".css"})
    copy_types(root / "web/public", destination / "web/public", WEB_TYPES)
    copy_file(root / "scripts/build_studio.py", destination / "scripts/build_studio.py")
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
        start = '@echo off\ncd /d "%~dp0"\nif not exist ".venv\\Scripts\\pythonw.exe" (echo Run install.cmd first. & exit /b 1)\nstart "" ".venv\\Scripts\\pythonw.exe" -m biliktv.server %*\n'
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


def build(rid, output_dir, root=ROOT):
    """Build fresh assets and publish one ZIP without replacing existing outputs."""
    root, output = Path(root).resolve(), Path(output_dir).resolve()
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if rid not in LOCKS or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", version):
        raise ValueError("Unsupported worker target or project version")
    name = f"BiliKTV-Studio-{version}-{rid}-source-worker"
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
        archive = work / "bundle.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as handle:
            for path in sorted(bundle.rglob("*")):
                if path.is_file():
                    handle.write(path, (Path(name) / path.relative_to(bundle)).as_posix())
        os.link(archive, target)
    with target.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    with checksum.open("x", encoding="ascii") as handle:
        handle.write(f"{digest}  {target.name}\n")
    return target


def main():
    """Expose a native-default CLI for the three source-worker targets."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rid", choices=LOCKS, default=native_rid())
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if args.rid is None:
        parser.error("Select an explicit supported --rid")
    print(build(args.rid, args.output_dir))


if __name__ == "__main__":
    main()
