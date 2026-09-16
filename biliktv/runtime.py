import json
import os
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ffmpeg_path():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def media_environment():
    # audio-separator expects the literal ffmpeg executable on PATH.
    import shutil
    tools = ROOT / ".tools"
    tools.mkdir(exist_ok=True)
    target = tools / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not target.exists():
        shutil.copy2(ffmpeg_path(), target)
    env = os.environ.copy()
    env["PATH"] = str(tools) + os.pathsep + env.get("PATH", "")
    env["PYTHONUTF8"] = "1"
    return env


class Cancelled(Exception):
    pass


class Bridge:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None

    def call(self, op, **args):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                executable = ROOT / ".build" / "BiliKtv.Bridge.exe"
                if not executable.exists():
                    raise RuntimeError("请先运行 setup.ps1 构建下载组件")
                self.process = subprocess.Popen([str(executable)], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                    creationflags=CREATE_NO_WINDOW, env={**os.environ, "DOTNET_ROOT": str(ROOT / ".dotnet")})
            self.process.stdin.write(json.dumps({"op": op, **args}) + "\n")
            self.process.stdin.flush()
            line = self.process.stdout.readline()
            if not line:
                raise Cancelled("下载组件已停止，请重新登录后重试")
            reply = json.loads(line)
            if not reply["ok"]:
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

    def run(self, args, env=None):
        self.check()
        process = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW, env=env)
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
