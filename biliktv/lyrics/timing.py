"""Reversible sentence tap-timing state machine for one-pass lyric marking."""
import copy
import math

from .subtitles import invalidate_word_timing, validate


class TapTiming:
    """Record reversible sentence start/end timestamps across a continuous listening pass."""

    def __init__(self, count: int, duration: float):
        self.count = count
        self.duration = duration
        self.intervals: list[tuple[float, float]] = []
        self.history: list[tuple[float, float | None, list[tuple[float, float]]]] = []
        self.start: float | None = None

    @property
    def index(self) -> int:
        return len(self.intervals)

    @property
    def complete(self) -> bool:
        return self.index == self.count

    def mark(self, seconds: float, gap: bool = False) -> None:
        if not math.isfinite(seconds) or not 0 <= seconds <= self.duration or self.complete:
            raise ValueError("打点必须在歌曲范围内")
        seconds = round(seconds, 3)
        previous = self.start if self.start is not None else (self.intervals[-1][1] if self.intervals else -1)
        if seconds - previous < 0.08:
            raise ValueError("请在上一打点之后记录，误点可先撤销")
        if gap and self.start is None:
            raise ValueError("当前正在等待下一句开始")
        if self.start is None and seconds >= self.duration:
            raise ValueError("歌曲已结束，请撤销打点并回听")
        self.history.append((seconds, self.start, list(self.intervals)))
        if self.start is not None:
            self.intervals.append((self.start, seconds))
        self.start = None if gap or self.complete else seconds

    def next(self, seconds: float) -> None:
        self.mark(seconds)

    def gap(self, seconds: float) -> None:
        self.mark(seconds, gap=True)

    def undo(self) -> float | None:
        if not self.history:
            return None
        seconds, self.start, self.intervals = self.history.pop()
        return seconds

    def apply(self, project: dict) -> dict:
        if not self.complete or len(project["cues"]) != self.count:
            raise ValueError("请完成每一句的起止打点")
        result = copy.deepcopy(project)
        for cue, (start, end) in zip(result["cues"], self.intervals):
            cue.update(start=start, end=end, reviewed=False)
            invalidate_word_timing(cue)
        result["alignment"] = {"method": "one-play"}
        validate(result)
        return result
