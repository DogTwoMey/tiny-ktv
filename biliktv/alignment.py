"""Local forced alignment of approved lyric text against original vocals."""
import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import time
from .runtime import Runner, alignment_command, media_environment, separator_command
from .subtitles import annotate, cue_text, load_project, save_project, validate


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
    """Apply model timestamps only when every original lyric line is accounted for."""
    result = copy.deepcopy(project)
    if len(segments) != len(result["cues"]):
        raise ValueError("音频与歌词未完整对齐，请核对演唱版本或使用听一遍打点")
    for cue, segment in zip(result["cues"], segments):
        if "".join(segment["text"].split()) != "".join(cue_text(cue).split()):
            raise ValueError("对齐结果与母本分句不一致，请核对歌词版本")
        start, end = float(segment["start"]), float(segment["end"])
        if not math.isfinite(start) or not math.isfinite(end) or end - start < .02:
            raise ValueError("部分歌词未能定位到音频，请核对版本或使用听一遍打点")
        words = [w for w in segment.get("words", []) if any(c.isalnum() for c in w["word"])]
        probability = sum(w.get("probability", 0) for w in words) / max(1, len(words))
        uncertain = bool(words) and (probability < .35 or sum(w["end"] <= w["start"] for w in words) / len(words) > .25)
        cue.update(start=round(start, 3), end=round(min(end, project["duration"]), 3), reviewed=False,
                   alignment={"uncertain": bool(uncertain), "probability": round(float(probability), 3)})
    validate(result)
    return result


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
    aligned = model.align(str(source), "\n".join(cue_text(c) for c in project["cues"]),
                          language=project["language"], original_split=True, token_step=400,
                          verbose=None, vad=False, q_levels=100, k_size=3, remove_instant_words=False)
    if aligned is None:
        raise ValueError("音频与歌词对齐失败，请核对版本或使用听一遍打点")
    result = apply_alignment(project, aligned.to_dict()["segments"])
    result["alignment"] = {"method": "stable-ts", "version": stable_whisper.__version__, "model": "turbo",
                           "model_sha256": digest, "device": device.type, "fallback_reason": fallback,
                           "token_step": 400, "q_levels": 100, "k_size": 3,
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
