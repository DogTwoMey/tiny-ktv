"""A single listening pass records explicit sentence boundaries and instrumental gaps."""
import copy
import math
import tkinter as tk
from tkinter import ttk, messagebox
from .subtitles import cue_text, validate, invalidate_word_timing


class TapTiming:
    """Collect reversible timing marks without mutating the subtitle project."""
    def __init__(self, count, duration):
        self.count, self.duration = count, duration
        self.intervals, self.history = [], []
        self.start = None

    @property
    def index(self):
        return len(self.intervals)

    @property
    def complete(self):
        return self.index == self.count

    def mark(self, seconds, gap=False):
        """End the current sentence and optionally start the next at the device clock."""
        if not math.isfinite(seconds) or not 0 <= seconds <= self.duration or self.complete:
            raise ValueError("打点必须在歌曲范围内")
        seconds = round(seconds, 3)
        previous = self.start if self.start is not None else self.intervals[-1][1] if self.intervals else -1
        if seconds - previous < .08:
            raise ValueError("请在上一打点之后记录，误点可先撤销")
        if gap and self.start is None:
            raise ValueError("当前正在等待下一句开始")
        if self.start is None and seconds >= self.duration:
            raise ValueError("歌曲已结束，请撤销打点并回听")
        self.history.append((seconds, self.start, list(self.intervals)))
        if self.start is not None:
            self.intervals.append((self.start, seconds))
        self.start = None if gap or self.complete else seconds

    def next(self, seconds):
        self.mark(seconds)

    def gap(self, seconds):
        self.mark(seconds, gap=True)

    def undo(self):
        """Restore the last mark and return its audio position for a short replay."""
        if not self.history:
            return None
        seconds, self.start, self.intervals = self.history.pop()
        return seconds

    def apply(self, project):
        """Commit a complete timing pass as an unreviewed draft."""
        if not self.complete or len(project["cues"]) != self.count:
            raise ValueError("请完成每一句的起止打点")
        result = copy.deepcopy(project)
        for cue, (start, end) in zip(result["cues"], self.intervals):
            cue.update(start=start, end=end, reviewed=False)
            invalidate_word_timing(cue)
        result["alignment"] = {"method": "one-play"}
        validate(result)
        return result


class OnePlay(tk.Toplevel):
    """Keep playback continuous while the user advances lyric sentences."""
    def __init__(self, editor, project, done):
        super().__init__(editor)
        self.editor, self.project, self.done = editor, project, done
        self.timeline = editor.timeline
        self.timing = TapTiming(len(project["cues"]), project["duration"])
        self.timer = None
        self.title("听一遍打点 · One play")
        self.geometry("860x430")
        self.minsize(760, 400)
        self.transient(editor)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        panel = ttk.Frame(self, padding=18)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="首句开唱时点击“开始此句”；换句点击“下一句”。间奏时先结束本句，再等下一句开唱。",
                  wraplength=800).pack(anchor="w")
        self.info = tk.StringVar()
        ttk.Label(panel, textvariable=self.info).pack(anchor="w", pady=12)
        self.lyric = ttk.Label(panel, font=(editor.lyric_font, 20), wraplength=800, foreground="#1c5c84")
        self.lyric.pack(fill="both", expand=True)
        self.upcoming = ttk.Label(panel, font=(editor.lyric_font, 12), wraplength=800)
        self.upcoming.pack(fill="x", pady=10)
        controls = ttk.Frame(panel)
        controls.pack(fill="x")
        self.next_button = ttk.Button(controls, command=self.next)
        self.next_button.pack(side="left", padx=3)
        self.gap_button = ttk.Button(controls, text="结束本句 / 间奏 G", command=self.gap)
        self.gap_button.pack(side="left", padx=3)
        ttk.Button(controls, text="暂停 / 继续 P", command=self.pause).pack(side="left", padx=3)
        ttk.Button(controls, text="撤销打点 / 回听", command=self.undo).pack(side="left", padx=3)
        ttk.Button(controls, text="取消", command=self.cancel).pack(side="right")
        self.feedback = tk.StringVar(value="记录完末句后点击“应用时间轴”，随后核对歌词与假名并审核。")
        ttk.Label(panel, textvariable=self.feedback, wraplength=800).pack(anchor="w", pady=12)
        for key, callback in (("<KeyRelease-space>", self.next), ("<KeyRelease-g>", self.gap),
                              ("<KeyRelease-p>", self.pause), ("<KeyRelease-BackSpace>", self.undo)):
            handler = lambda event, fn=callback: (fn(), "break")[1]
            self.bind(key, handler)
            for button in controls.winfo_children():
                button.bind(key, handler)
        self.timeline.stop()
        self.timeline.loop.set(False)
        self.timeline.seek(0)
        self.timeline.toggle()
        self.grab_set()
        self.focus_set()
        self.refresh()
        self.tick()

    def refresh(self):
        """Show the sentence being marked independently of estimated timestamps."""
        tap, cues = self.timing, self.project["cues"]
        self.gap_button.configure(state="normal" if tap.start is not None else "disabled")
        if tap.complete:
            self.lyric.configure(text="整首打点完成")
            self.upcoming.configure(text="点击应用后保存为待审核字幕；可撤销最后一次打点。")
            self.next_button.configure(text="应用时间轴")
            self.timeline.stop()
        else:
            self.lyric.configure(text=cue_text(cues[tap.index]))
            self.upcoming.configure(text="下一句：" + (cue_text(cues[tap.index + 1]) if tap.index + 1 < tap.count else "末句结束"))
            self.next_button.configure(text="开始此句 Space" if tap.start is None else
                                       "结束末句 Space" if tap.index == tap.count - 1 else "下一句 Space")

    def tick(self):
        """Display the sampled audio clock without changing the selected editor row."""
        self.info.set(f"已记录 {self.timing.index} / {self.timing.count} 句 · {self.timeline.position:.2f} 秒 · "
                      + ("播放中" if self.timeline.playing else "已暂停"))
        self.timer = self.after(100, self.tick)

    def record(self, gap=False):
        at_end = self.timeline.stop_at > 0 and self.timeline.position >= self.timeline.stop_at - .03
        if not self.timeline.playing and not (at_end and self.timing.start is not None and self.timing.index == self.timing.count - 1):
            self.feedback.set("请先继续播放；歌曲已结束时可撤销并回听。")
            return
        try:
            seconds = self.timeline.playhead()
            self.timing.mark(seconds, gap)
            self.refresh()
            self.feedback.set("已记录；Space 换句，G 进入间奏，Backspace 撤销并回听。")
        except (ValueError, RuntimeError) as error:
            self.feedback.set(str(error))

    def next(self):
        if self.timing.complete:
            try:
                self.done(self.timing.apply(self.project))
                self.destroy()
            except (ValueError, OSError) as error:
                self.feedback.set(str(error))
        else:
            self.record()

    def gap(self):
        self.record(gap=True)

    def pause(self):
        if not self.timing.complete:
            self.timeline.toggle()

    def undo(self):
        """Replay just before the reverted mark so a correction needs one click."""
        seconds = self.timing.undo()
        if seconds is not None:
            self.timeline.stop()
            self.timeline.seek(max(0, seconds - 2))
            self.timeline.toggle()
            self.refresh()

    def cancel(self):
        if not self.timing.history or messagebox.askyesno("取消打点", "放弃这次尚未应用的打点？", parent=self):
            self.destroy()

    def destroy(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        self.timeline.stop()
        self.grab_release()
        super().destroy()
