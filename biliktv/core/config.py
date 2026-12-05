"""Runtime paths, isolated subprocess execution, and .NET bridge IPC."""
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

# region Paths & environment
_WINDOWS = os.name == "nt"
PACKAGED = bool(os.environ.get("BILIKTV_BUNDLE_ROOT"))
ROOT = Path(os.environ["BILIKTV_BUNDLE_ROOT"]).resolve() if PACKAGED else Path(__file__).resolve().parents[2]


def _default_user_data() -> Path:
    if _WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BiliKTV"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "BiliKTV"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "biliktv"


DATA_ROOT = (
    Path(os.environ["BILIKTV_DATA_DIR"]).expanduser().resolve()
    if os.environ.get("BILIKTV_DATA_DIR")
    else (_default_user_data() if PACKAGED else ROOT)
)
MODEL_ROOT = ROOT / "models" if PACKAGED else DATA_ROOT / ".models"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# Resolve the bundled or imageio-provided FFmpeg binary.
def ffmpeg_path() -> str:
    bundled = ROOT / "runtime" / "ffmpeg" / ("ffmpeg.exe" if _WINDOWS else "ffmpeg")
    if PACKAGED or bundled.is_file():
        return str(bundled)
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


# Build a clean environment with literal ffmpeg on PATH and user-site disabled.
def media_environment() -> dict[str, str]:
    # NOTE: audio-separator invokes literal `ffmpeg` from PATH.
    tools = ROOT / "runtime" / "ffmpeg" if (ROOT / "runtime" / "ffmpeg").is_dir() else DATA_ROOT / ".tools"
    if not tools.is_dir():
        tools.mkdir(parents=True, exist_ok=True)
    target = tools / ("ffmpeg.exe" if _WINDOWS else "ffmpeg")
    if not target.exists():
        shutil.copy2(ffmpeg_path(), target)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONSTARTUP")}
    env["PATH"] = str(tools) + os.pathsep + env.get("PATH", "")
    env["PYTHONUTF8"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    return env


def _worker_python() -> list[str]:
    return [sys.executable, "-s", "-B", "-X", "utf8"]


def separator_command(source, work, mode, quality="standard", model_id=None) -> list[str]:
    args = [str(source), str(work), mode]
    if quality != "standard" or model_id:
        args.append(quality)
    if model_id:
        args.append(model_id)
    return [*_worker_python(), "-m", "biliktv.media.separate", *args]


def transcription_command(source, target, model, language) -> list[str]:
    return [*_worker_python(), "-m", "biliktv.lyrics.transcribe", str(source), str(target), model, language or "auto"]


def alignment_command(source, project, target) -> list[str]:
    return [*_worker_python(), "-m", "biliktv.lyrics.alignment", str(source), str(project), str(target)]
# endregion


# region .NET bridge & process runner
class Cancelled(Exception):
    pass


class BridgeError(RuntimeError):
    pass


# Locate the compiled .NET Bilibili bridge binary across dev and packaged layouts.
def bridge_command() -> list[str]:
    for folder in (ROOT / "runtime" / "bridge", ROOT / ".build"):
        apphost = folder / ("BiliKtv.Bridge.exe" if _WINDOWS else "BiliKtv.Bridge")
        if apphost.is_file() and (_WINDOWS or os.access(apphost, os.X_OK)):
            return [str(apphost)]
        assembly = folder / "BiliKtv.Bridge.dll"
        local_dotnet = ROOT / ".dotnet" / ("dotnet.exe" if _WINDOWS else "dotnet")
        dotnet = str(local_dotnet) if local_dotnet.is_file() else shutil.which("dotnet")
        if assembly.is_file() and dotnet:
            return [dotnet, str(assembly)]
    raise RuntimeError("请先构建下载组件：dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build")


class Bridge:
    """Manage a private stdin/stdout JSON-RPC child process for Bilibili operations."""

    def __init__(self):
        self.lock = threading.Lock()
        self.process = None

    def call(self, op: str, **args):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                helper = ROOT / "biliktv" / "media" / "credentials.py"
                env = {
                    **os.environ,
                    "BILIKTV_PYTHON": sys.executable,
                    "BILIKTV_CREDENTIAL_HELPER": str(helper.resolve()),
                }
                if os.environ.get("BILIKTV_DATA_DIR") or PACKAGED:
                    env["BILIKTV_DATA_DIR"] = str(DATA_ROOT)
                local_dotnet = ROOT / ".dotnet" / ("dotnet.exe" if _WINDOWS else "dotnet")
                if not PACKAGED and local_dotnet.is_file():
                    env["DOTNET_ROOT"] = str(local_dotnet.parent)
                self.process = subprocess.Popen(
                    bridge_command(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    creationflags=CREATE_NO_WINDOW,
                    env=env,
                )
            self.process.stdin.write(json.dumps({"op": op, **args}) + "\n")
            self.process.stdin.flush()
            line = self.process.stdout.readline()
            if not line:
                raise Cancelled("下载组件已停止，请重新登录后重试")
            reply = json.loads(line)
            if not reply["ok"]:
                if reply.get("error") == "SECURE_STORAGE_UNAVAILABLE":
                    raise BridgeError("无法保存登录，请解锁系统钥匙串；Linux 需要运行 Secret Service")
                raise BridgeError(f"哔哩哔哩请求失败（{reply['error']}）。请检查网络、视频权限或重新扫码登录。")
            return reply["result"]

    def close(self):
        # NOTE: Intentional lock-free kill so cancel() can interrupt a blocking read.
        proc = self.process
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


class Runner:
    """Execute cancellable FFmpeg and inference subprocesses."""

    def __init__(self):
        self.cancelled = threading.Event()

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled("任务已取消")

    def run(self, args, env=None, cwd=None):
        self.check()
        process = subprocess.Popen(
            [str(a) for a in args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW,
            env=env,
            cwd=cwd,
        )
        try:
            while True:
                try:
                    process.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    self.check()
            self.check()
            if process.returncode:
                raise RuntimeError("媒体处理失败。请检查模型文件、可用内存及音视频格式。")
        finally:
            if process.poll() is None:
                if _WINDOWS:
                    # NOTE: Kill the whole Windows process tree so venv shims do not leak GPU workers.
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=CREATE_NO_WINDOW,
                    )
                else:
                    process.kill()
                process.communicate()

    def ffmpeg(self, *args):
        self.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args])
# endregion
