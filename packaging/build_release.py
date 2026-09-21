"""Windows x64 release builder. No credentials, caches or user media are copied."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tomllib
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MODELS = (
    "UVR-MDX-NET-Inst_HQ_3.onnx", "bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt",
    "config_chorus_male_female_bs_roformer.yaml", "download_checks.json", "mdx_model_data.json", "vr_model_data.json",
)


def run(args, **kwargs):
    result = subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True, **kwargs)
    return result.stdout if kwargs.get("capture_output") else None


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def copy_tree(source, target, *exclude):
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", *exclude), dirs_exist_ok=True)


def archive(folder, destination):
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as output:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                output.write(path, (Path(folder.name) / path.relative_to(folder)).as_posix())


def split_archive(path, part_size=1900 * 1024 * 1024):
    """Split a large ZIP into bounded GitHub release assets."""
    parts = []
    with path.open("rb") as source:
        remaining = path.stat().st_size
        while remaining:
            part = path.with_name(path.name + f".{len(parts) + 1:03d}")
            length = min(part_size, remaining)
            with part.open("xb") as output:
                left = length
                while left:
                    block = source.read(min(left, 1024 * 1024))
                    if not block:
                        raise EOFError("ZIP truncated while splitting")
                    output.write(block)
                    left -= len(block)
            parts.append(part)
            remaining -= length
    return parts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--quick-verify", action="store_true", help="Skip only model inference, never runtime checks")
    options = parser.parse_args()
    if sys.platform != "win32" or struct.calcsize("P") != 8 or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Build on Windows x64 with CPython 3.12 and full Tcl/Tk installed")
    version = options.version or tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", version):
        raise ValueError("Use a semantic version, for example 0.1.0 or 0.1.0-rc1")
    output = options.output_dir.resolve()
    name = f"BiliKTV-{version}-win-x64"
    final_zip, final_folder = output / f"{name}.zip", output / name
    if final_zip.exists() or final_folder.exists():
        raise FileExistsError("Release already exists; choose a new version or output directory")
    dotnet = ROOT / ".dotnet/dotnet.exe"
    if not dotnet.is_file() and shutil.which("dotnet"):
        dotnet = Path(shutil.which("dotnet"))
    if not dotnet.is_file() or shutil.which("uv") is None:
        raise RuntimeError("Build prerequisites missing: run setup.ps1; install uv")
    for module in ("downkyicore", "uvr"):
        run(["git", "-C", ROOT / "vendor" / module, "rev-parse", "HEAD"], capture_output=True)
    work = ROOT / ".release-build" / uuid.uuid4().hex
    work.mkdir(parents=True)
    bundle = work / name
    bundle.mkdir()
    env = {**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    print("[1/7] Publish self-contained native launchers and .NET runtime", flush=True)
    run([dotnet, "publish", "bridge/BiliKtv.Bridge.csproj", "-c", "Release", "-r", "win-x64", "--self-contained", "true",
         "-p:PublishTrimmed=false", "-o", bundle / "runtime/bridge"], env=env)
    run([dotnet, "publish", "launcher/BiliKTV.csproj", "-c", "Release", "-r", "win-x64", "--self-contained", "true",
         "-p:PublishSingleFile=true", "-p:IncludeNativeLibrariesForSelfExtract=true",
         "-p:EnableCompressionInSingleFile=true", "-p:PublishTrimmed=false", "-o", work / "launcher"], env=env)
    shutil.copy2(work / "launcher/BiliKTV.exe", bundle / "BiliKTV.exe")
    print("[2/7] Install exact Python lockfile into a clean build environment", flush=True)
    build_env = work / "venv"
    run([sys.executable, "-m", "venv", "--without-pip", build_env])
    build_python = build_env / "Scripts/python.exe"
    run(["uv", "pip", "sync", "--python", build_python, ROOT / "requirements.lock", ROOT / "requirements-web.lock", ROOT / "packaging/requirements.lock"])
    run(["npm.cmd", "--prefix", "web", "ci"])
    run(["npm.cmd", "--prefix", "web", "run", "build"])
    copy_tree(ROOT / "web/dist", bundle / "web/dist")
    print("[3/7] Bundle full CPython, Tcl/Tk, native libraries and FFmpeg", flush=True)
    python_home = Path(sys.base_prefix)
    python_dest = bundle / "runtime/python"
    python_dest.mkdir(parents=True)
    for item in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copy2(python_home / item, python_dest / item)
    copy_tree(python_home / "DLLs", python_dest / "DLLs")
    copy_tree(python_home / "Lib", python_dest / "Lib", "site-packages", "sitecustomize.py", "usercustomize.py", "test", "tests", "idlelib", "ensurepip")
    copy_tree(python_home / "tcl", python_dest / "tcl")
    copy_tree(build_env / "Lib/site-packages", python_dest / "Lib/site-packages")
    # CUDA execution uses the CUDA provider; TensorRT has separate SDK dependencies.
    (python_dest / "Lib/site-packages/onnxruntime/capi/onnxruntime_providers_tensorrt.dll").unlink(missing_ok=True)
    (python_dest / "python312._pth").write_text(".\nLib\nDLLs\nLib/site-packages\nimport site\n", encoding="utf-8")
    # App-local VC runtime: downstream native wheels may otherwise silently rely
    # on the build machine's globally installed redistributable.
    native_names = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
                    "msvcp140_codecvt_ids.dll", "vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll",
                    "concrt140.dll", "vcomp140.dll")
    system = Path(os.environ["SystemRoot"]) / "System32"
    native_manifest = []
    for filename in native_names:
        source = system / filename
        if not source.is_file():
            raise FileNotFoundError(f"Build machine needs current Microsoft Visual C++ x64 runtime: {filename}")
        for destination in (python_dest, bundle / "runtime/bridge", bundle):
            shutil.copy2(source, destination / filename)
        native_manifest.append({"file": filename, "sha256": digest(source)})
    # Intel wheels install DLLs outside site-packages. Include their release DLLs
    # beside python.exe, where the Windows loader finds Numba's TBB dependencies.
    for library in (build_env / "Library/bin").glob("*.dll"):
        if not library.name.endswith("_debug.dll"):
            shutil.copy2(library, python_dest / library.name)
    ffmpeg = Path(run([build_python, "-c", "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"], capture_output=True, text=True).strip())
    (bundle / "runtime/ffmpeg").mkdir(parents=True)
    shutil.copy2(ffmpeg, bundle / "runtime/ffmpeg/ffmpeg.exe")
    app = bundle / "runtime/app"
    copy_tree(ROOT / "biliktv", app / "biliktv")
    for file in ("bootstrap.py", "release_verify.py"):
        shutil.copy2(ROOT / "packaging" / file, app / file)
    copy_tree(ROOT / "packaging/fixtures", app / "fixtures")
    print("[4/7] Prepare and verify both models, copy metadata for fully offline inference", flush=True)
    run([build_python, ROOT / "packaging/prepare_models.py"])
    model_dest = bundle / "models"
    model_dest.mkdir()
    model_manifest = {}
    for filename in MODELS:
        shutil.copy2(ROOT / ".models" / filename, model_dest / filename)
        path = model_dest / filename
        model_manifest[filename] = {"size": path.stat().st_size, "sha256": digest(path)}
    (model_dest / "manifest.json").write_text(json.dumps(model_manifest, indent=2), encoding="utf-8")
    (model_dest / "whisper").mkdir()
    shutil.copy2(ROOT / ".models/whisper/large-v3-turbo.pt", model_dest / "whisper/large-v3-turbo.pt")
    copy_tree(ROOT / ".models/kana-asr", model_dest / "kana-asr")
    print("[5/7] Include license notices, source snapshots and provenance", flush=True)
    for file in ("LICENSE", "THIRD_PARTY_NOTICES.md", "requirements.lock", "requirements-web.lock", "STUDIO.md", "SUBTITLES.md", "SUBTITLE_REQUIREMENTS.md"):
        shutil.copy2(ROOT / file, bundle / file)
    shutil.copy2(ROOT / "packaging/RELEASE_README.txt", bundle / "使用说明.txt")
    licenses = bundle / "licenses"
    licenses.mkdir()
    ffmpeg_license = run([ffmpeg, "-L"], capture_output=True)
    (licenses / "FFmpeg.txt").write_bytes(ffmpeg_license)
    shutil.copy2(python_home / "LICENSE.txt", licenses / "Python.txt")
    copy_tree(build_env / "Library/share/doc", licenses / "Intel-runtime")
    shutil.copy2(ROOT / "packaging/requirements.lock", bundle / "release-requirements.lock")
    run([build_python, ROOT / "packaging/audit_native.py", bundle, bundle / "native-audit.json"])
    source_dir = bundle / "source"
    source_dir.mkdir()
    # Include tracked WORKING TREE contents, excluding gitlinks. This also makes
    # locally modified builds ship the exact application sources that they built.
    with zipfile.ZipFile(source_dir / "BiliKTV-source.zip", "w", zipfile.ZIP_DEFLATED) as source_zip:
        tracked = run(["git", "ls-files", "-z"], capture_output=True).split(b"\0")
        for entry in tracked:
            if entry:
                path = ROOT / entry.decode("utf-8")
                if path.is_file(): source_zip.write(path, entry.decode("utf-8"))
    upstream = {}
    for module in ("downkyicore", "uvr"):
        directory = ROOT / "vendor" / module
        upstream[module] = run(["git", "-C", directory, "rev-parse", "HEAD"], capture_output=True, text=True).strip()
        run(["git", "-C", directory, "archive", "--format=zip", "HEAD", "-o", source_dir / f"{module}-source.zip"])
    sizes = {}
    for path in bundle.rglob("*"):
        if path.is_file():
            parts = path.relative_to(bundle).parts
            section = "/".join(parts[:2]) if parts[0] == "runtime" else parts[0]
            sizes[section] = sizes.get(section, 0) + path.stat().st_size
    provenance = {"version": version, "target": "win-x64", "python": platform.python_version(), "component_bytes": sizes,
        "git_commit": run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).strip(),
        "working_tree_modified": bool(run(["git", "status", "--porcelain"], capture_output=True).strip()),
        "submodules": upstream, "vc_runtime": native_manifest,
        "verification": "quick" if options.quick_verify else "full-offline"}
    (bundle / "release.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    print("[6/7] Relocate to a Unicode path; run packaged EXE with development paths removed", flush=True)
    relocated_parent = work / "搬迁测试 with spaces"
    relocated_parent.mkdir()
    relocated = relocated_parent / name
    shutil.move(str(bundle), relocated)
    report = work / "verification.json"
    verify_env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "DOTNET"))}
    verify_env.update({"PATH": str(system), "BILIKTV_DATA_DIR": str(work / "verify-data"),
                       "DOTNET_ROOT": str(work / "no-installed-dotnet"), "DOTNET_ROOT_X64": str(work / "no-installed-dotnet"),
                       "DOTNET_MULTILEVEL_LOOKUP": "0", "BILIKTV_OFFLINE_TEST": "1"})
    arguments = [relocated / "BiliKTV.exe", "--verify", "--offline", "--report", report]
    if not options.quick_verify: arguments.append("--full")
    result = subprocess.run([str(arg) for arg in arguments], cwd=work, env=verify_env, timeout=900)
    if result.returncode or not report.exists() or not json.loads(report.read_text(encoding="utf-8"))["ok"]:
        raise RuntimeError(f"Packaged EXE verification failed; inspect {report}. No release was published.")
    shutil.copy2(report, relocated / "verification.json")
    if not options.quick_verify:
        cpu_report = work / "verification-cpu.json"
        cpu_args = [str(arg) for arg in arguments]
        cpu_args[cpu_args.index(str(report))] = str(cpu_report)
        result = subprocess.run(cpu_args, cwd=work, env={**verify_env, "CUDA_VISIBLE_DEVICES": "-1"}, timeout=1800)
        if result.returncode or not cpu_report.exists():
            raise RuntimeError("Packaged CPU fallback verification failed")
        cpu_result = json.loads(cpu_report.read_text(encoding="utf-8"))
        if not cpu_result["ok"] or cpu_result["compute"]["device"] != "cpu":
            raise RuntimeError("Packaged CPU fallback did not select CPU")
        shutil.copy2(cpu_report, relocated / "verification-cpu.json")
    print("[7/7] Hash all payload files and create the distributable ZIP", flush=True)
    manifest = {path.relative_to(relocated).as_posix(): digest(path) for path in sorted(relocated.rglob("*")) if path.is_file()}
    (relocated / "SHA256SUMS.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    output.mkdir(parents=True, exist_ok=True)
    temporary_zip = output / f".{name}-{uuid.uuid4().hex}.partial.zip"
    archive(relocated, temporary_zip)
    temporary_zip.rename(final_zip)
    shutil.move(str(relocated), final_folder)
    checksum = digest(final_zip)
    final_zip.with_suffix(".zip.sha256").write_text(f"{checksum}  {final_zip.name}\n", encoding="ascii")
    if final_zip.stat().st_size >= 2 * 1024 ** 3:
        parts = split_archive(final_zip)
        extractor = (ROOT / "packaging/extract_release.ps1").read_text(encoding="ascii")
        extractor = extractor.replace("@ARCHIVE@", final_zip.name).replace("@CHECKSUM@", checksum).replace("@PARTS@", str(len(parts)))
        (output / "Extract-BiliKTV.ps1").write_text(extractor, encoding="ascii")
        (output / "Extract-BiliKTV.cmd").write_text('@echo off\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Extract-BiliKTV.ps1"\npause\n', encoding="ascii")
        (output / "SHA256SUMS.txt").write_text("".join(f"{digest(part)}  {part.name}\n" for part in parts), encoding="ascii")
    print(json.dumps({"zip": str(final_zip), "folder": str(final_folder), "bytes": final_zip.stat().st_size,
                      "sha256": checksum, "verification": provenance["verification"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
