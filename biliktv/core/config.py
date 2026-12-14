"""Runtime paths, isolated worker environments, and cancellable subprocess execution."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

# region Paths & environment
_WINDOWS = os.name == "nt"
PACKAGED = bool(os.environ.get("BILIKTV_BUNDLE_ROOT"))
ROOT = Path(os.environ["BILIKTV_BUNDLE_ROOT"]).resolve() if PACKAGED else Path(__file__).resolve().parents[2]
if not PACKAGED and ROOT.name == "site-packages":
    _venv = Path(sys.prefix)
    if _venv.name == ".venv" and (_venv.parent / "biliktv/server.py").is_file():
        ROOT = _venv.parent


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
    if bundled.is_file():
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


def worker_python(executable: str | Path | None = None) -> list[str]:
    return [str(executable or sys.executable), "-s", "-B", "-X", "utf8"]


def separator_command(source, work, mode, quality="standard", model_id=None, split_harmony=False) -> list[str]:
    args = [str(source), str(work), mode]
    if quality != "standard" or model_id or split_harmony:
        args.append(quality)
    if model_id or split_harmony:
        args.append(model_id or "")
    if split_harmony:
        args.append("harmony")
    return [*worker_python(), "-m", "biliktv.media.separate", *args]


def transcription_command(source, target, model, language) -> list[str]:
    return [*worker_python(), "-m", "biliktv.lyrics.alignment", "transcribe", str(source), str(target), model, language or "auto"]


def alignment_command(source, project, target) -> list[str]:
    return [*worker_python(), "-m", "biliktv.lyrics.alignment", str(source), str(project), str(target)]
# endregion


# region Process runner
class Cancelled(Exception):
    pass


class Runner:
    """Execute cancellable FFmpeg and inference subprocesses."""

    def __init__(self):
        self.cancelled = threading.Event()

    def check(self) -> None:
        if self.cancelled.is_set():
            raise Cancelled("任务已取消")

    def run(self, args, env=None, cwd=None, *, timeout_sec: float | None = None) -> bytes:
        self.check()
        deadline = time.monotonic() + timeout_sec if timeout_sec is not None else None
        process = subprocess.Popen(
            [str(a) for a in args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW,
            env=env,
            cwd=cwd,
            start_new_session=not _WINDOWS,
        )
        try:
            while True:
                try:
                    stdout, _ = process.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    self.check()
                    if deadline is not None and time.monotonic() >= deadline:
                        raise TimeoutError("媒体处理超时") from None
            self.check()
            if process.returncode:
                raise RuntimeError("媒体处理失败。请检查模型文件、可用内存及音视频格式。")
            return stdout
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
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.communicate()

    def ffmpeg(self, *args) -> None:
        self.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args])
# endregion
