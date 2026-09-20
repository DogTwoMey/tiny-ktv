"""Local forced alignment of approved lyric text against original vocals."""
import copy
import json
import math
from statistics import median
from pathlib import Path
import sys
import tempfile
import time
from .runtime import Runner, alignment_command, media_environment, separator_command
from .subtitles import aligned_words, annotate, cue_text, load_project, save_project, validate

ALIGN_OPTIONS = {"original_split": True, "token_step": 400, "verbose": None, "vad": False,
                 "q_levels": 100, "k_size": 3, "remove_instant_words": False}


def timing_quality(words):
    """Flag unreliable boundaries and isolated timings for manual listening."""
    words = [w for w in words if any(c.isalnum() for c in w["word"])]
    probability = sum(w.get("probability", 0) for w in words) / max(1, len(words))
    lengths = [w["end"] - w["start"] for w in words]
    typical = median([t for t in lengths if t > 0] or [0])
    gap_limit = max(3, 6 * typical)
    # NOTE: Long sustained notes can also trigger a listening hint.
    uncertain = (not words or probability < .35 or lengths[0] <= 0 or lengths[-1] <= 0
                 or sum(t <= 0 for t in lengths) / len(words) > .25
                 or max(lengths) > gap_limit
                 or any(b["start"] - a["end"] > gap_limit for a, b in zip(words, words[1:])))
    return {"uncertain": bool(uncertain), "probability": round(float(probability), 3)}


def repair_trailing_outliers(model, source, segments, language):
    """Recheck a low-confidence final word stranded across a long instrumental gap."""
    import whisper
    result, repairs, audio = copy.deepcopy(segments), 0, None
    for segment in result:
        words = [w for w in segment.get("words", []) if any(c.isalnum() for c in w["word"])]
        if len(words) < 3:
            continue
        previous, last = words[-2:]
        typical = median(max(0, w["end"] - w["start"]) for w in words[:-1])
        if last.get("probability", 0) >= .35 or last["start"] - previous["end"] <= max(3, 6 * typical):
            continue
        if audio is None:
            audio = whisper.load_audio(str(source))
        start, end = max(0, segment["start"] - .5), min(last["start"], previous["end"] + 2)
        retry = model.align(audio[int(start * 16000):int(end * 16000)], segment["text"],
                            language=language, **ALIGN_OPTIONS)
        if retry is None:
            continue
        candidates = [w for s in retry.to_dict()["segments"] for w in s.get("words", [])
                      if any(c.isalnum() for c in w["word"])]
        if not candidates or "".join(w["word"] for w in candidates).split() != "".join(w["word"] for w in words).split():
            continue
        candidate = candidates[-1]
        a, b = max(previous["end"], candidate["start"] + start), candidate["end"] + start
        if (candidate.get("probability", 0) < .5 or candidate.get("probability", 0) < last.get("probability", 0) + .2
                or not previous["end"] - .25 <= candidate["start"] + start <= previous["end"] + .5
                or not a < b < end - .1):
            continue
        old_end = last["end"]
        last.update(candidate, start=round(a, 3), end=round(b, 3))
        # Move attached punctuation with the repaired final word.
        for word in segment.get("words", []):
            if word is not last and word["start"] >= old_end and not any(c.isalnum() for c in word["word"]):
                word.update(start=round(b, 3), end=round(b, 3))
        segment["end"] = round(b, 3)
        repairs += 1
    return result, repairs


def reference_project(project, text):
    """Prepare reference lines for alignment or a manual timing pass."""
    validate(project)
    if (project.get("reference") or {}).get("status", "lyrics_found") != "lyrics_found":
        raise ValueError("当前检索结果尚未取得歌词，请先导入正确版本的歌词")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or len(text) > 10000 or any(len(line) > 500 for line in lines):
        raise ValueError("母本需要包含歌词，整首最多 10000 字、每行最多 500 字")
    result = copy.deepcopy(project)
    step = project["duration"] / len(lines)
    result["cues"] = [{"start": round(i * step, 3), "end": round((i + 1) * step, 3),
                       "tokens": annotate(line, project["language"]), "reviewed": False}
                      for i, line in enumerate(lines)]
    validate(result)
    return result


def apply_alignment(project, segments):
    """Keep every reference line, marking missing timings as provisional."""
    result = copy.deepcopy(project)
    if len(segments) != len(result["cues"]):
        raise ValueError("音频与歌词未完整对齐，请核对演唱版本或使用听一遍打点")
    anchors = [(-1, 0.0)]
    for index, (cue, segment) in enumerate(zip(result["cues"], segments)):
        if "".join(segment["text"].split()) != "".join(cue_text(cue).split()):
            raise ValueError("对齐结果与母本分句不一致，请核对歌词版本")
        start, end = float(segment["start"]), float(segment["end"])
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError("模型返回了无效的对齐时间")
        start, end = round(start, 3), round(min(end, project["duration"]), 3)
        previous, boundary = anchors[-1]
        cue.pop("words", None)
        cue.update(reviewed=False, alignment=timing_quality(segment.get("words", [])))
        # NOTE: Reserve space for unlocated lines between acoustic anchors.
        if (end - start >= .02 - 1e-6 and start >= boundary + .02 * (index - previous - 1)
                and end <= project["duration"] - .02 * (len(segments) - index - 1)):
            cue.update(start=start, end=end)
            if not cue["alignment"]["uncertain"]:
                words = aligned_words(cue, segment.get("words", []))
                if words:
                    cue["words"] = words
            anchors.append((index, end))
        else:
            cue["alignment"].update(uncertain=True, estimated=True)
    anchors.append((len(segments), project["duration"]))
    for (left, start), (right, _) in zip(anchors, anchors[1:]):
        end = result["cues"][right]["start"] if right < len(segments) else project["duration"]
        count = right - left - 1
        for offset in range(count):
            cue = result["cues"][left + offset + 1]
            cue.update(start=round(start + (end - start) * offset / count, 3),
                       end=round(start + (end - start) * (offset + 1) / count, 3))
    validate(result)
    return result


def align_with_retry(model, source, project):
    """Retry collapsed timings with a shorter context and keep the better pass."""
    best, best_score, error = None, None, None
    text = "\n".join(cue_text(c) for c in project["cues"])
    for step in (ALIGN_OPTIONS["token_step"], 100):
        aligned = model.align(str(source), text, language=project["language"],
                              **{**ALIGN_OPTIONS, "token_step": step})
        if aligned is None:
            continue
        segments = aligned.to_dict()["segments"]
        try:
            draft = apply_alignment(project, segments)
        except ValueError as caught:
            error = caught
            continue
        score = (sum(bool(c["alignment"].get("estimated")) for c in draft["cues"]),
                 sum(c["alignment"]["uncertain"] for c in draft["cues"]))
        if best_score is None or score < best_score:
            best, best_score = (segments, step), score
        if not score[0]:
            break
    if best is None:
        raise ValueError("音频与歌词对齐失败，请核对版本或使用听一遍打点") from error
    return best


def align_audio(source, project_path, target):
    """Run Whisper attention alignment in the isolated inference process."""
    import stable_whisper
    from .transcribe import prepare_model
    from .separate import select_device
    project = load_project(project_path)
    device, fallback = select_device()
    model_path, digest = prepare_model("turbo")
    model = stable_whisper.load_model(str(model_path), device=device)
    started = time.perf_counter()
    segments, step = align_with_retry(model, source, project)
    segments, repairs = repair_trailing_outliers(model, source, segments, project["language"])
    result = apply_alignment(project, segments)
    result["alignment"] = {"method": "stable-ts", "version": stable_whisper.__version__, "model": "turbo",
                           "model_sha256": digest, "device": device.type, "fallback_reason": fallback,
                           "token_step": step, "q_levels": 100, "k_size": 3,
                           "tail_repairs": repairs,
                           "seconds": round(time.perf_counter() - started, 3)}
    save_project(target, result)


def align_project(project, folder, runner=None, progress=lambda text: None):
    """Separate original vocals when needed and return an interruptible alignment draft."""
    validate(project)
    if not project["cues"]:
        raise ValueError("请先导入歌词或生成字幕")
    runner = runner or Runner()
    folder = Path(folder).resolve()
    source = folder / "vocals.wav"
    separated = source.is_file()
    if not separated:
        source = folder / "review.wav"
    if not source.is_file() or not source.resolve().is_relative_to(folder):
        raise ValueError("缺少原声 review.wav，请将原声文件恢复到字幕工程目录")
    with tempfile.TemporaryDirectory(prefix=".alignment-", dir=folder) as temporary:
        work = Path(temporary)
        if not separated:
            progress("正在分离原声中的人声，用于歌词对齐…")
            runner.run(separator_command(source, work, "all"), env=media_environment())
            source = work / "vocals.wav"
        runner.check()
        progress("正在本地对齐歌词与人声；完成后请试听核对…")
        request, target = work / "request.json", work / "aligned.json"
        save_project(request, project)
        runner.run(alignment_command(source, request, target), env=media_environment())
        runner.check()
        if not target.exists():
            raise ValueError("音频与歌词未完整对齐，请核对演唱版本或使用听一遍打点")
        result = json.loads(target.read_text(encoding="utf-8"))
        if "alignment_error" in result:
            raise ValueError(result["alignment_error"])
        validate(result)
        return result


def main(args):
    """Return controlled alignment errors without exposing dependency diagnostics."""
    try:
        align_audio(*args)
    except ValueError:
        Path(args[2]).write_text(json.dumps({"alignment_error": "部分歌词未能完整对齐，请核对版本或使用听一遍打点。工程保留原有内容。"}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
