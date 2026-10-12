import json
import os
import subprocess
import threading
import sys
import shutil
from pathlib import Path

PACKAGED = bool(os.environ.get("BILIKTV_BUNDLE_ROOT"))
ROOT = Path(os.environ["BILIKTV_BUNDLE_ROOT"]).resolve() if PACKAGED else Path(__file__).resolve().parents[1]
DATA_ROOT = Path(os.environ.get("BILIKTV_DATA_DIR", str(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BiliKTV"))) if PACKAGED else ROOT
MODEL_ROOT = ROOT / ("models" if PACKAGED else ".models")
DEFAULT_OUTPUT = Path.home() / "Videos" / "BiliKTV" if PACKAGED else ROOT / "output"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_WINDOWS = os.name == 'nt'


def ffmpeg_path():
    if PACKAGED:
        return str(ROOT / "runtime" / "ffmpeg" / ("ffmpeg.exe" if _WINDOWS else "ffmpeg"))
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def media_environment():
    # audio-separator expects the literal ffmpeg executable on PATH.
    import shutil
    tools = ROOT / "runtime" / "ffmpeg" if PACKAGED else ROOT / ".tools"
    if not PACKAGED:
        tools.mkdir(exist_ok=True)
    target = tools / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not target.exists():
        shutil.copy2(ffmpeg_path(), target)
    env = os.environ.copy()
    env["PATH"] = str(tools) + os.pathsep + env.get("PATH", "")
    env["PYTHONUTF8"] = "1"
    return env


def separator_command(source, work, mode, quality="standard", model_id=None):
    args = [str(source), str(work), mode] + ([quality] if quality != "standard" or model_id else []) + ([model_id] if model_id else [])
    if PACKAGED:
        return [str(ROOT / "runtime/python/python.exe"), "-I", "-B", "-X", "utf8",
                str(ROOT / "runtime/app/bootstrap.py"), "separate", *args]
    return [sys.executable, "-m", "biliktv.separate", *args]


def transcription_command(source, target, model, language):
    """Launch subtitle inference in an interruptible isolated process."""
    args = [str(source), str(target), model, language or "auto"]
    if PACKAGED:
        return [str(ROOT / "runtime/python/python.exe"), "-I", "-B", "-X", "utf8",
                str(ROOT / "runtime/app/bootstrap.py"), "transcribe", *args]
    return [sys.executable, "-m", "biliktv.transcribe", *args]


def alignment_command(source, project, target):
    """Launch forced alignment with the same isolated bundled runtime as ASR."""
    args = [str(source), str(project), str(target)]
    if PACKAGED:
        return [str(ROOT / "runtime/python/python.exe"), "-I", "-B", "-X", "utf8",
                str(ROOT / "runtime/app/bootstrap.py"), "align", *args]
    return [sys.executable, "-m", "biliktv.alignment", *args]


class Cancelled(Exception):
    pass


# Resolve native apphosts or a portable .NET DLL on each worker platform.
def bridge_command():
    directory = ROOT / ("runtime/bridge" if PACKAGED else ".build")
    apphost = directory / ("BiliKtv.Bridge.exe" if _WINDOWS else "BiliKtv.Bridge")
    if apphost.is_file() and (_WINDOWS or os.access(apphost, os.X_OK)):
        return [str(apphost)]
    assembly = directory / "BiliKtv.Bridge.dll"
    local_dotnet = ROOT / ".dotnet" / ("dotnet.exe" if _WINDOWS else "dotnet")
    dotnet = str(local_dotnet) if local_dotnet.is_file() else shutil.which('dotnet')
    if assembly.is_file() and dotnet:
        return [dotnet, str(assembly)]
    raise RuntimeError("请先构建下载组件：dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build")


class Bridge:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None

    def call(self, op, **args):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                env = {**os.environ, 'BILIKTV_PYTHON': sys.executable,
                       'BILIKTV_CREDENTIAL_HELPER': str(Path(__file__).with_name('credentials.py').resolve())}
                local_dotnet = ROOT / '.dotnet' / ('dotnet.exe' if _WINDOWS else 'dotnet')
                if not PACKAGED and local_dotnet.is_file():
                    env['DOTNET_ROOT'] = str(local_dotnet.parent)
                self.process = subprocess.Popen(bridge_command(), stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                    creationflags=CREATE_NO_WINDOW, env=env)
            self.process.stdin.write(json.dumps({"op": op, **args}) + "\n")
            self.process.stdin.flush()
            line = self.process.stdout.readline()
            if not line:
                raise Cancelled("下载组件已停止，请重新登录后重试")
            reply = json.loads(line)
            if not reply["ok"]:
                if reply.get('error') == 'SECURE_STORAGE_UNAVAILABLE':
                    raise RuntimeError('无法保存登录，请解锁系统钥匙串；Linux 需要运行 Secret Service')
                raise RuntimeError("哔哩哔哩请求失败（" + reply["error"] + "）。请检查网络、视频权限或重新扫码登录。")
            return reply["result"]

    def close(self):
        # Can interrupt a blocked download without acquiring call's lock.
        p = self.process
        if p and p.poll() is None:
            p.kill()
            p.wait(timeout=10)


class Runner:
    def __init__(self):
        self.cancelled = threading.Event()

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled("任务已取消")

    def run(self, args, env=None, cwd=None):
        self.check()
        process = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, env=env, cwd=cwd)
        try:
            while True:
                try:
                    _, error = process.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    self.check()
            self.check()
            if process.returncode:
                # Never relay arbitrary dependency diagnostics to the UI.
                raise RuntimeError("媒体处理失败。请检查模型文件、可用内存及音视频格式。")
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    # The Windows venv launcher can spawn a second python.exe.
                    # Kill the owned process tree so cancelled inference cannot linger.
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
                else:
                    process.kill()
                process.communicate()

    def ffmpeg(self, *args):
        self.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args])
