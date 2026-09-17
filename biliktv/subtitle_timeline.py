"""Local waveform navigation and Windows audio transport for subtitle timing."""
import ctypes
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import uuid


class WaveAudio:
    """Own a Windows MCI WAV device and expose positions in seconds."""
    def __init__(self, path):
        self.alias = "lyrics" + uuid.uuid4().hex
        self.dll = ctypes.WinDLL("winmm")
        self.dll.mciSendStringW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        self.dll.mciSendStringW.restype = ctypes.c_uint
        self.opened = False
        try:
            self.command(f'open "{Path(path).resolve()}" type waveaudio alias {self.alias}')
            self.opened = True
            self.command(f"set {self.alias} time format milliseconds")
        except Exception:
            self.close()
            raise

    def command(self, text):
        """Run a device command without exposing native buffers to the UI."""
        result = ctypes.create_unicode_buffer(256)
        code = self.dll.mciSendStringW(text, result, len(result), None)
        if code:
            raise RuntimeError(f"原声播放失败（Windows 音频错误 {code}）")
        return result.value

    def position(self):
        """Read the native playback cursor in seconds."""
        return int(self.command(f"status {self.alias} position")) / 1000

    def duration(self):
        """Read the playable WAV duration in seconds."""
        return int(self.command(f"status {self.alias} length")) / 1000

    def play(self, start, end):
        """Play one bounded time interval."""
        self.command(f"play {self.alias} from {round(start * 1000)} to {round(end * 1000)}")

    def pause(self):
        """Pause while retaining the native cursor."""
        self.command(f"pause {self.alias}")

    def close(self):
        """Release the native device once."""
        if self.opened:
            self.dll.mciSendStringW(f"close {self.alias}", None, 0, None)
            self.opened = False


def waveform(path, bins=1600):
    """Read bounded sample blocks and return min/max amplitudes for drawing."""
    import numpy as np
    import soundfile as sf
    with sf.SoundFile(path) as source:
        step = max(1, (len(source) + bins - 1) // bins)
        peaks = []
        for block in source.blocks(blocksize=step, dtype="float32", always_2d=True):
            mono = block.mean(axis=1)
            peaks.append((float(np.min(mono)), float(np.max(mono))))
    return peaks


class Timeline(ttk.Frame):
    """Draw waveform/cues and keep playback, seeking and boundary drags together."""
    def __init__(self, parent, path, project, changed, frame, status):
        super().__init__(parent)
        self.project, self.changed, self.frame, self.status = project, changed, frame, status
        self.path, self.audio, self.playing, self.position = path, None, False, 0.0
        self.current, self.drag, self.timer, self.stop_at = None, None, None, 0.0
        self.peaks = []
        controls = ttk.Frame(self)
        controls.pack(fill="x")
        self.play_button = ttk.Button(controls, text="播放 / 暂停", command=self.toggle)
        self.play_button.pack(side="left")
        self.loop = tk.BooleanVar()
        ttk.Checkbutton(controls, text="循环当前行", variable=self.loop).pack(side="left", padx=6)
        ttk.Label(controls, text="波形范围").pack(side="left")
        self.zoom = tk.StringVar(value="全曲")
        box = ttk.Combobox(controls, textvariable=self.zoom, values=("全曲", "30 秒", "10 秒"), width=7, state="readonly")
        box.pack(side="left", padx=5)
        box.bind("<<ComboboxSelected>>", lambda _: self.draw())
        self.clock = ttk.Label(controls, text="00:00.000")
        self.clock.pack(side="right")
        self.canvas = tk.Canvas(self, height=100, background="#162231", highlightthickness=0)
        self.canvas.pack(fill="x", pady=4)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.motion)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.load_timer = self.after_idle(self.load_wave)

    def load_wave(self):
        """Load preview peaks without making media a prerequisite for editing."""
        self.load_timer = None
        try:
            self.peaks = waveform(self.path)
        except (OSError, RuntimeError):
            self.status("原声 review.wav 不可读取；仍可编辑字幕，播放和波形需恢复媒体。")
        self.draw()

    def viewport(self):
        duration = self.project()["duration"]
        span = duration if self.zoom.get() == "全曲" else min(duration, float(self.zoom.get().split()[0]))
        left = max(0, min(duration - span, self.position - span / 2))
        return left, span

    def draw(self):
        """Render visible cue ranges, waveform and the audio playhead."""
        canvas, project = self.canvas, self.project()
        width = max(1, canvas.winfo_width())
        left, span = self.viewport()
        canvas.delete("all")
        duration = project["duration"]
        for i, (low, high) in enumerate(self.peaks):
            t = (i + 0.5) / max(1, len(self.peaks)) * duration
            if left <= t <= left + span:
                x = (t - left) / span * width
                canvas.create_line(x, 56 - high * 32, x, 56 - low * 32, fill="#638cab")
        for i, cue in enumerate(project["cues"]):
            a, b = (cue["start"] - left) / span * width, (cue["end"] - left) / span * width
            if b < 0 or a > width:
                continue
            color = "#53d5a4" if cue.get("reviewed") else "#6780a1"
            canvas.create_rectangle(a, 80, b, 98, fill=color, outline="#162231")
            if i == self.current:
                canvas.create_rectangle(a, 1, b, 99, outline="#ffd75e", width=2)
                for x in (a, b):
                    canvas.create_rectangle(x - 4, 22, x + 4, 76, fill="#ffd75e", outline="")
        for fraction in (0, .25, .5, .75):
            canvas.create_text(fraction * width + 4, 8, text=f"{left + span * fraction:.1f}s", fill="#d8e4f0", anchor="w")
        x = (self.position - left) / span * width
        canvas.create_line(x, 0, x, 100, fill="#ff7f79", width=2)
        self.clock.configure(text=f"{int(self.position)//60:02}:{self.position%60:06.3f}")

    def seek(self, seconds):
        """Move the playhead and resume playback if it was active."""
        active = self.playing
        self.stop()
        self.position = max(0, min(self.project()["duration"], seconds))
        self.draw()
        self.frame(self.position)
        if active:
            self.toggle()

    def toggle(self, end=None):
        """Play from the cursor, or pause at the native audio position."""
        if self.playing:
            self.stop()
            return
        bounded = end is not None
        try:
            if self.audio is None:
                self.audio = WaveAudio(self.path)
            end = self.project()["duration"] if end is None else end
            if self.loop.get() and self.current is not None:
                cue = self.project()["cues"][self.current]
                end = cue["end"]
                if not cue["start"] <= self.position < end:
                    self.position = cue["start"]
            end = min(end, self.audio.duration())
            if self.position >= end:
                if self.loop.get() or bounded:
                    raise RuntimeError("该字幕超出原声可播放范围，请检查媒体与时间。")
                self.position = 0
            self.audio.play(self.position, end)
            self.stop_at, self.playing = end, True
            self.timer = self.after(80, self.tick)
        except (OSError, RuntimeError) as error:
            self.playing = False
            self.status(str(error))

    def tick(self):
        """Refresh from the device clock instead of accumulating timer drift."""
        if not self.playing:
            return
        try:
            self.position = self.audio.position()
            self.draw()
            self.frame(self.position)
            if self.position >= self.stop_at - .02:
                self.playing = False
                if self.loop.get() and self.current is not None:
                    self.position = self.project()["cues"][self.current]["start"]
                    self.toggle()
                    return
            if self.playing:
                self.timer = self.after(80, self.tick)
        except RuntimeError as error:
            self.stop()
            self.status(str(error))

    def stop(self):
        """Cancel updates and release the running audio operation."""
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if self.audio and self.playing:
            try:
                self.position = self.audio.position()
                self.audio.pause()
            except RuntimeError:
                pass
        self.playing = False

    def playhead(self):
        """Read the native device clock at the exact user action, including paused marks."""
        if self.audio and self.playing:
            self.position = min(self.project()["duration"], self.audio.position())
        return self.position

    def event_time(self, event):
        left, span = self.viewport()
        return max(0, min(self.project()["duration"], left + event.x / max(1, self.canvas.winfo_width()) * span))

    def press(self, event):
        """Choose a selected-cue boundary or seek to an arbitrary waveform point."""
        left, span = self.viewport()
        if self.current is not None:
            cue = self.project()["cues"][self.current]
            for boundary in ("start", "end"):
                if abs(event.x - (cue[boundary] - left) / span * self.canvas.winfo_width()) <= 7:
                    self.stop()
                    self.drag = (boundary, self.event_time(event), left, span)
                    return
        self.seek(self.event_time(event))

    def motion(self, event):
        if self.drag:
            boundary, _, left, span = self.drag
            value = max(0, min(self.project()["duration"], left + event.x / max(1, self.canvas.winfo_width()) * span))
            self.drag = (boundary, value, left, span)
            self.canvas.delete("drag")
            self.canvas.create_line(event.x, 0, event.x, 100, fill="#ffffff", dash=(3, 2), tags="drag")

    def release(self, event):
        if self.drag:
            boundary, value, _, _ = self.drag
            self.drag = None
            self.changed(boundary, round(value, 3))
            self.draw()

    def destroy(self):
        if self.load_timer:
            self.after_cancel(self.load_timer)
            self.load_timer = None
        self.stop()
        if self.audio:
            self.audio.close()
        super().destroy()
