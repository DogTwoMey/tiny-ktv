"""Recognize hard-coded lyric subtitles from video frames and turn them into timed cues."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import importlib.util
import re
from statistics import median
import unicodedata

SAMPLE_FPS = 3.0
MIN_SCORE = 0.7
# NOTE: A lyric line rarely stays on screen this long; longer runs are logos, titles or watermarks.
STATIC_SECONDS = 15.0
SAME_LINE_RATIO = 0.6
# NOTE: Flashing banners and scrolling credits stay < 1 s; sung lines practically never do.
MIN_LINE_SECONDS = 1.0
_CREDIT = re.compile(
    r"^\s*(作词|作詞|作曲|编曲|編曲|演唱|原唱|制作人?|製作|混音|母带|和声|吉他|贝斯|鼓|录音|監製|监制|出品|策划|发行|词|曲|"
    r"lyrics?|music|composer|arranger|vocals?|mix(ing)?|produced?\s*by)\s*[:：/／]",
    re.I,
)
_SCRIPTS = {
    "ja": "ぁ-ゖァ-ヺ",
    "ko": "\u1100-\u11ff\uac00-\ud7a3",
    "zh": "\u3400-\u9fff\uf900-\ufaff",
    "ru": "\u0400-\u0481\u048a-\u04ff",
    "th": "\u0e01-\u0e3a\u0e40-\u0e4e",
    "en": "A-Za-zÀ-ÖØ-öø-ÿĀ-ſ",
}
_LETTER = re.compile("[0-9ー" + "".join(_SCRIPTS.values()) + "]")


# region API
@dataclass
class TextBox:
    text: str
    score: float
    cx: float
    cy: float
    height: float


@dataclass
class Segment:
    start: float
    end: float
    lane: int
    height: float
    variants: Counter = field(default_factory=Counter)

    @property
    def text(self) -> str:
        return self.variants.most_common(1)[0][0]


def vision_available() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in ("rapidocr", "onnxruntime", "cv2"))


# Recognize on-screen lyric lines of a video file into project cues (empty when none are stable).
def video_lyric_cues(video, duration: float, language: str, runner=None, progress=lambda text: None,
                     fps: float = SAMPLE_FPS) -> list[dict]:
    frames = scan_video(video, duration, runner, progress, fps)
    return build_cues(frames, 1 / fps, duration, language)
# endregion


# region Frame scanning
def _engine():
    from rapidocr import RapidOCR

    # NOTE: limit_type=max stops the detector from upscaling 540p frames (3-4x faster on CPU).
    params = {"Global.log_level": "error", "Global.use_cls": False,
              "Det.limit_type": "max", "Det.limit_side_len": 960}
    if _cuda_ready():
        params["EngineConfig.onnxruntime.use_cuda"] = True
    return RapidOCR(params=params)


def _cuda_ready() -> bool:
    try:
        import onnxruntime

        if "CUDAExecutionProvider" not in onnxruntime.get_available_providers():
            return False
        # NOTE: Importing torch loads its bundled CUDA/cuDNN DLLs, which onnxruntime-gpu then reuses.
        import torch

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _signature(gray):
    import numpy as np

    h, w = gray.shape
    rows, cols = 12, 16
    trimmed = gray[: h - h % rows, : w - w % cols].astype(np.float32)
    return trimmed.reshape(rows, trimmed.shape[0] // rows, cols, trimmed.shape[1] // cols).mean(axis=(1, 3))


# Sample frames at a fixed rate and OCR only when the picture changed noticeably.
def scan_video(video, duration: float, runner=None, progress=lambda text: None, fps: float = SAMPLE_FPS):
    import av
    import numpy as np

    engine = _engine()
    frames: list[tuple[float, list[TextBox]]] = []
    previous_signature = None
    previous_boxes: list[TextBox] = []
    next_time = 0.0
    reported = -1
    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        for frame in container.decode(stream):
            if frame.time is None or frame.time + 1e-6 < next_time:
                continue
            next_time = frame.time + 1 / fps
            if runner is not None:
                runner.check()
            width = min(960, frame.width)
            height = max(2, round(frame.height * width / frame.width / 2) * 2)
            image = frame.to_ndarray(format="bgr24", width=width, height=height)
            signature = _signature(image.mean(axis=2))
            # NOTE: Block-wise change detection keeps karaoke colour wipes cheap while catching line swaps.
            if previous_signature is not None and float(np.abs(signature - previous_signature).max()) < 4.0:
                frames.append((float(frame.time), previous_boxes))
                continue
            previous_signature = signature
            previous_boxes = _recognize(engine, image)
            frames.append((float(frame.time), previous_boxes))
            percent = int(100 * frame.time / duration) if duration else 0
            if percent // 10 != reported:
                reported = percent // 10
                progress(f"正在识别画面歌词… {min(percent, 100)}%")
    return frames


def _recognize(engine, image) -> list[TextBox]:
    result = engine(image)
    if result is None or result.txts is None:
        return []
    height, width = image.shape[:2]
    boxes = []
    for box, text, score in zip(result.boxes, result.txts, result.scores):
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        boxes.append(TextBox(
            text=str(text).strip(),
            score=float(score),
            cx=(min(xs) + max(xs)) / 2 / width,
            cy=(min(ys) + max(ys)) / 2 / height,
            height=(max(ys) - min(ys)) / height,
        ))
    return boxes
# endregion


# region Cue assembly
def normalize(text: str) -> str:
    return "".join(_LETTER.findall(unicodedata.normalize("NFKC", text))).lower()


def similar(a: str, b: str) -> float:
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _rows(boxes: list[TextBox]) -> list[TextBox]:
    """Join boxes on the same visual row (OCR splits phrases separated by wide gaps)."""
    rows: list[list[TextBox]] = []
    for box in sorted(boxes, key=lambda b: b.cy):
        if rows and abs(box.cy - rows[-1][0].cy) < 0.5 * max(box.height, rows[-1][0].height):
            rows[-1].append(box)
        else:
            rows.append([box])
    joined = []
    for row in rows:
        row.sort(key=lambda b: b.cx)
        joined.append(TextBox(
            text=" ".join(b.text for b in row),
            score=min(b.score for b in row),
            cx=sum(b.cx for b in row) / len(row),
            cy=sum(b.cy for b in row) / len(row),
            height=max(b.height for b in row),
        ))
    return joined


def _candidates(frames, step: float) -> list[tuple[float, list[TextBox]]]:
    cleaned = []
    for time, boxes in frames:
        kept = [b for b in boxes if b.score >= MIN_SCORE and len(normalize(b.text)) >= 1 and not _CREDIT.match(b.text)]
        cleaned.append((time, _rows(kept)))
    # Drop texts that stay unchanged for too long (logos, titles, watermarks).
    longest: dict[str, float] = defaultdict(float)
    runs: dict[str, tuple[float, float]] = {}
    for time, rows in cleaned:
        present = {normalize(r.text) for r in rows}
        for key in present:
            first, last = runs.get(key, (time, time - step))
            if time - last > 2.5 * step:
                first = time
            runs[key] = (first, time)
            longest[key] = max(longest[key], time - first + step)
    static = {key for key, seconds in longest.items() if seconds > STATIC_SECONDS}
    return [(time, [r for r in rows if normalize(r.text) not in static]) for time, rows in cleaned]


def _lanes(frames) -> list[float]:
    """Cluster row centres into horizontal lanes and keep the busy ones."""
    rows = [r for _, items in frames for r in items]
    if not rows:
        return []
    tolerance = 0.6 * median(r.height for r in rows)
    clusters: list[list[TextBox]] = []
    for row in sorted(rows, key=lambda r: r.cy):
        if clusters and row.cy - clusters[-1][-1].cy <= tolerance:
            clusters[-1].append(row)
        else:
            clusters.append([row])
    distinct = [len({normalize(r.text) for r in cluster}) for cluster in clusters]
    best = max(distinct)
    return [median(r.cy for r in cluster) for cluster, count in zip(clusters, distinct)
            if count >= 3 and count >= 0.35 * best]


def _absorb_jitter(runs: list[Segment], step: float) -> list[Segment]:
    """Fold short OCR misreads into the neighbouring run of a similar text."""
    short = 3 * step - 1e-6
    changed = True
    while changed:
        changed = False
        for index, run in enumerate(runs):
            if run.end - run.start >= short:
                continue
            neighbours = [n for n in (index - 1, index + 1) if 0 <= n < len(runs)
                          and abs(runs[n].start - run.end if n > index else run.start - runs[n].end) <= 1.5 * step
                          and similar(runs[n].text, run.text) >= SAME_LINE_RATIO]
            if not neighbours:
                continue
            host = runs[max(neighbours, key=lambda n: runs[n].end - runs[n].start)]
            host.start, host.end = min(host.start, run.start), max(host.end, run.end)
            host.variants.update(run.variants)
            del runs[index]
            changed = True
            break
    merged: list[Segment] = []
    for run in runs:
        last = merged[-1] if merged else None
        if last and normalize(last.text) == normalize(run.text) and run.start - last.end <= 1.5 * step:
            last.end = max(last.end, run.end)
            last.variants.update(run.variants)
        else:
            merged.append(run)
    return merged


def _segments(frames, lanes: list[float], step: float) -> list[Segment]:
    runs: dict[int, list[Segment]] = defaultdict(list)
    for time, rows in frames:
        seen = set()
        for row in rows:
            lane = min(range(len(lanes)), key=lambda i: abs(lanes[i] - row.cy))
            if abs(lanes[lane] - row.cy) > 1.5 * row.height or lane in seen:
                continue
            seen.add(lane)
            current = runs[lane][-1] if runs[lane] else None
            if current and time - current.end <= 1.5 * step and normalize(current.text) == normalize(row.text):
                current.end = time + step
                current.variants[row.text] += row.score
            else:
                runs[lane].append(Segment(time, time + step, lane, row.height, Counter({row.text: row.score})))
    result = []
    for lane_runs in runs.values():
        result.extend(s for s in _absorb_jitter(lane_runs, step) if s.end - s.start >= max(2 * step, MIN_LINE_SECONDS) - 1e-6)
    return result


def _script_counts(text: str) -> dict[str, int]:
    text = unicodedata.normalize("NFKC", text)
    return {code: len(re.findall(f"[{letters}]", text)) for code, letters in _SCRIPTS.items()}


def _script_score(text: str, language: str) -> float:
    counts = _script_counts(text)
    total = max(1, sum(counts.values()))
    if language == "auto":
        distinctive = max(counts[code] for code in ("ja", "ko", "ru", "th"))
        return distinctive / total if distinctive >= 0.1 * total else 0.0
    if language in ("fr", "es", "de", "it", "pt"):
        language = "en"
    return counts.get(language, 0) / total


def _choose_lanes(segments: list[Segment], language: str) -> set[int]:
    """Keep one lane per synchronized group (lyric + translation) but all alternating karaoke lanes."""
    by_lane: dict[int, list[Segment]] = defaultdict(list)
    for segment in segments:
        by_lane[segment.lane].append(segment)

    def paired(a: list[Segment], b: list[Segment]) -> bool:
        hits = sum(any(abs(x.start - y.start) <= 0.7 for y in b) for x in a)
        return hits >= 0.6 * min(len(a), len(b))

    def preference(lane: int):
        items = by_lane[lane]
        script = _script_score("\n".join(s.text for s in items), language)
        return (script, median(s.height for s in items), len(items))

    chosen: list[int] = []
    for lane in sorted(by_lane, key=lambda k: -len(by_lane[k])):
        rival = next((c for c in chosen if paired(by_lane[c], by_lane[lane])), None)
        if rival is None:
            chosen.append(lane)
        elif preference(lane) > preference(rival):
            chosen[chosen.index(rival)] = lane
    return set(chosen)


# Convert sampled OCR frames into ordered, non-overlapping lyric cues.
def build_cues(frames, step: float, duration: float, language: str) -> list[dict]:
    from .subtitles import annotate

    frames = _candidates(frames, step)
    lanes = _lanes(frames)
    if not lanes:
        return []
    segments = _segments(frames, lanes, step)
    keep = _choose_lanes(segments, language)
    ordered = sorted((s for s in segments if s.lane in keep), key=lambda s: s.start)

    merged: list[Segment] = []
    for segment in ordered:
        last = merged[-1] if merged else None
        if last and normalize(last.text) == normalize(segment.text) and segment.start - last.end <= 1.0:
            last.end = max(last.end, segment.end)
            last.variants.update(segment.variants)
        else:
            merged.append(segment)

    cues = []
    for index, segment in enumerate(merged):
        start = max(0.0, segment.start)
        end = min(segment.end, duration)
        if index + 1 < len(merged):
            # NOTE: Two-line karaoke shows the next line early; hand the screen over at its appearance.
            end = min(end, merged[index + 1].start)
        if cues and start < cues[-1]["end"]:
            start = cues[-1]["end"]
        if end - start < 0.2:
            continue
        text = re.sub(r"\s+", " ", segment.text).strip()
        cues.append({"start": round(start, 3), "end": round(end, 3),
                     "tokens": annotate(text, language), "reviewed": False})
    return cues


def cues_text(cues: list[dict]) -> str:
    return "\n".join("".join(token["text"] for token in cue["tokens"]) for cue in cues)


# Infer the lyric language from recognized script mix (None when nothing conclusive).
def guess_language(text: str) -> str | None:
    text = re.sub(r"\[(?:[a-z_]+|\d+):[^\]\r\n]*\]|<\d+:\d+(?:\.\d+)?>", "", text, flags=re.I)
    counts = _script_counts("\n".join(line for line in text.splitlines() if not _CREDIT.match(line)))
    if counts["ja"] >= 0.1 * (counts["ja"] + counts["zh"]):
        counts["ja"] += counts["zh"]
    return max(counts, key=counts.get) if any(counts.values()) else None
# endregion
