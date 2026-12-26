"""Optional local HyperSync inference for a single continuous vocal lane."""
import copy
import logging
import math
import re
from pathlib import Path
import tempfile
from statistics import median
import unicodedata

from ..core.models import hypersync_directory
from .subtitles import cue_text, validate_words


def _letters(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def _reading(text):
    return re.sub(r"([\u3400-\u9fff])々", r"\1\1", text)


def dense_lyrics(project):
    if (project.get("reference") or {}).get("timing") == "synced_lrc":
        return False
    units = sum(len(re.findall(r"[A-Za-zÀ-ɏ]+(?:['’-][A-Za-zÀ-ɏ]+)*|[0-9]+|[^\W_]", cue_text(c)))
                for c in project["cues"])
    return units >= 2 * project["duration"]


def _words(text, prediction):
    reading = _reading(text)
    words, scores = [], []
    cursor = 0
    for unit in prediction:
        expected = _letters(unit["text"])
        if not expected:
            continue
        if unit["skipped"]:
            raise ValueError("skipped lyric unit")
        first = cursor
        width = 0
        while cursor < len(text) and width < len(expected):
            width += len(_letters(text[cursor]))
            cursor += 1
        if _letters(reading[first:cursor]) != expected:
            raise ValueError("unmatched lyric unit")
        start, end = round(unit["start"], 3), round(unit["end"], 3)
        if words and 0 < words[-1]["end"] - start <= .005:
            words[-1]["end"] = start
        words.append({"text": text[first:cursor], "start": start, "end": end})
        scores.append(float(unit["confidence"]))
    if not words or _letters(text[cursor:]) or not all(map(math.isfinite, scores)):
        raise ValueError("incomplete lyric timing")
    words[-1]["text"] += text[cursor:]
    return words, scores


def apply_singing_times(project, lines):
    if len(lines) != len(project["cues"]):
        raise ValueError("missing lyric lines")
    result = copy.deepcopy(project)
    previous = None
    for cue, line in zip(result["cues"], lines):
        if line["skipped"]:
            raise ValueError("missing lyric line")
        words, scores = _words(cue_text(cue), line["words"])
        start = words[0]["start"]
        end = min(words[-1]["end"], project["duration"])
        if previous and 0 < previous["end"] - start <= .005:
            previous["end"] = previous["words"][-1]["end"] = start
            validate_words(previous)
        if (previous and start < previous["end"]) or start >= end:
            raise ValueError("overlapping or empty lyric lines")
        words[-1]["end"] = end
        cue.pop("timing_blocks", None)
        # NOTE: HyperSync returns summed boundary logits, not a calibrated probability.
        score = median(scores)
        cue.update(start=start, end=end, words=words, reviewed=False, word_timing_source="aligned",
                   alignment={"source": "hypersync", "probability": 0., "boundary_score": score,
                              "uncertain": end - start < .02 or score < 5 or min(scores) < 0})
        validate_words(cue)
        previous = cue
    return result


def _retry_outro(aligner, source, lines, options, result):
    cues = result["cues"]
    if len(cues) < 4:
        return
    a, b, c, last = cues[-4:]
    gap = last["start"] - c["end"]
    steps = b["start"] - a["start"], c["start"] - b["start"]
    lengths = [len(row["words"]) for row in cues[-4:]]
    if (gap < 3 or any(row["alignment"]["uncertain"] for row in (a, b, c))
            or max(steps) > 1.5 * min(steps) or max(lengths) > 2 * min(lengths)
            or last["end"] - last["start"] < 2 * max(steps)
            or not any(y["start"] - x["end"] > 1 for x, y in zip(last["words"], last["words"][1:]))):
        return
    start = max(0., a["start"] - .25)
    end = min(last["start"], c["end"] + 2 * median(steps))
    if not 1 < end - start <= 30:
        return
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(source) as audio:
        rate = audio.samplerate
        audio.seek(round(start * rate))
        clip = audio.read(round((end - start) * rate), dtype="float32", always_2d=True)
    gap_audio = clip[round((c["end"] - start) * rate):]
    hop = max(1, rate // 25)
    frames = len(gap_audio) // hop
    if not frames:
        return
    power = np.mean(gap_audio[:frames * hop].reshape(frames, -1) ** 2, axis=1)
    if np.mean(power >= .015 ** 2) < .55:
        return
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ending.wav"
        sf.write(path, clip, rate, subtype="FLOAT")
        trial = aligner.align(path, lines[-4:], use_lrc=False, decoder_kwargs=options)
    region = apply_singing_times({"cues": cues[-4:], "duration": end - start}, trial.lines)
    candidate = region["cues"][-1]
    onset = round(candidate["start"] + start, 3)
    if (candidate["alignment"]["uncertain"] or not c["end"] <= onset <= c["end"] + min(2., gap / 2)
            or candidate["end"] - candidate["start"] > 1.5 * max(steps)):
        return
    for item in [candidate, *candidate["words"]]:
        item.update(start=round(item["start"] + start, 3), end=round(item["end"] + start, 3))
    cues[-1] = candidate


def align_singing(project, source, device):
    folder = hypersync_directory()
    if folder is None:
        return None
    try:
        from .._vendor.hypersync.api import HyperSync

        aligner = HyperSync.from_pretrained(folder, device=device)
        lines = [_reading(cue_text(c)) for c in project["cues"]]
        options = {}
        if (project.get("reference") or {}).get("timing") == "synced_lrc":
            options = {"line_onset_hints": [c["start"] for c in project["cues"]], "lrc_mode": "asymmetric"}
        elif dense_lyrics(project):
            options = {"band_radius_frames": 40, "allow_fast_20ms": False}
            lines = [re.sub(r"(?<=[ぁ-ゖァ-ヺー])ー", " ー", line) for line in lines]
        prediction = aligner.align(source, lines, use_lrc=False, decoder_kwargs=options)
        result = apply_singing_times(project, prediction.lines)
        if "line_onset_hints" not in options:
            try:
                _retry_outro(aligner, source, lines, options, result)
            except (OSError, ValueError, RuntimeError, LookupError, TypeError, ArithmeticError) as error:
                logging.getLogger(__name__).warning("HyperSync outro retry failed (%s)", type(error).__name__)
        return result
    except (ImportError, OSError, ValueError, RuntimeError, LookupError, TypeError, AttributeError, ArithmeticError) as error:
        logging.getLogger(__name__).warning("HyperSync unavailable (%s)", type(error).__name__)
        return None
