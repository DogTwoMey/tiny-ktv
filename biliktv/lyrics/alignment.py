"""Local forced alignment of approved lyric text against original vocals."""
import copy
import json
import math
from statistics import median
from pathlib import Path
import sys
import tempfile
import time
from ..core.config import Runner, alignment_command, media_environment, separator_command
from .subtitles import ROLES, aligned_words, annotate, cue_text, load_project, save_project, validate

ALIGN_OPTIONS = {"original_split": True, "token_step": 400, "verbose": None, "vad": False,
                 "q_levels": 100, "k_size": 3, "remove_instant_words": False}
# NOTE: Bound the extra per-line pass so long songs never trigger another full-song inference.
CHARACTER_REFINE_LIMIT = 64
CHARACTER_REFINE_SECONDS = 360
TRUSTED_LYRIC_PROBABILITY = .15


def timing_quality(words, minimum_probability=.35):
    """Flag unreliable boundaries and isolated timings for manual listening."""
    words = [w for w in words if any(c.isalnum() for c in w["word"])]
    probability = sum(w.get("probability", 0) for w in words) / max(1, len(words))
    lengths = [w["end"] - w["start"] for w in words]
    typical = median([t for t in lengths if t > 0] or [0])
    gap_limit = max(3, 6 * typical)
    # NOTE: Long sustained notes can also trigger a listening hint.
    uncertain = (not words or probability < minimum_probability or lengths[0] <= 0 or lengths[-1] <= 0
                 or sum(t <= 0 for t in lengths) / len(words) > .25
                 or max(lengths) > gap_limit
                 or any(b["start"] - a["end"] > gap_limit for a, b in zip(words, words[1:])))
    return {"uncertain": bool(uncertain), "probability": round(float(probability), 3)}


def character_timing_ready(text, source_words):
    """Check that every Chinese character has its own acoustic interval."""
    if not any("\u3400" <= char <= "\u9fff" for char in text):
        return True
    return bool(source_words) and all(sum(char.isalnum() for char in word.get("word", "")) <= 1
                                      for word in source_words)


def refine_character_segments(model, source, segments, language, minimum_probability=.35):
    """Try short, bounded Chinese character alignment using the loaded model."""
    if language != "zh" or not hasattr(model, "align"):
        return segments, 0
    import whisper
    audio, attempted, refined, seconds = None, 0, 0, 0
    for segment in segments:
        text = segment.get("text", "").strip()
        if not any("\u3400" <= char <= "\u9fff" for char in text):
            continue
        units = [char for char in text if not char.isspace()]
        start, end = float(segment["start"]), float(segment["end"])
        length = end - start
        cue = {"start": start, "end": end, "tokens": [{"text": text, "ruby": ""}]}
        current = segment.get("words", [])
        if (character_timing_ready(text, current) and not timing_quality(current, minimum_probability)["uncertain"]
                and aligned_words(cue, current)):
            continue
        if (not .02 <= length <= 12 or len(units) > 48 or attempted >= CHARACTER_REFINE_LIMIT
                or seconds + length > CHARACTER_REFINE_SECONDS):
            continue
        if audio is None:
            audio = whisper.load_audio(str(source))
        clip = audio[max(0, round(start * 16000)):round(end * 16000)]
        if len(clip) < 320:
            continue
        attempted += 1
        seconds += length
        try:
            aligned = model.align(clip, "\n".join(units), language=language,
                                  **{**ALIGN_OPTIONS, "token_step": 100})
        except (ValueError, RuntimeError):
            continue
        if aligned is None:
            continue
        words = [{**word, "start": round(float(word["start"]) + start, 3),
                  "end": round(float(word["end"]) + start, 3)}
                 for item in aligned.to_dict().get("segments", []) for word in item.get("words", [])]
        if (not character_timing_ready(text, words) or timing_quality(words, minimum_probability)["uncertain"]
                or not aligned_words(cue, words)):
            continue
        segment["words"] = words
        refined += 1
    return segments, refined


def alignment_model_cached(project):
    """Check the selected alignment weight without starting a download."""
    from ..core.models import CATALOG, model_path, sha256
    generator = project.get("generator")
    name = project.get("transcription_model") or (generator.get("model", "turbo") if isinstance(generator, dict) else "turbo")
    if name not in ("small", "turbo", "large-v3"):
        return False
    filename, _, size, digest = CATALOG[name]["files"][0]
    path = model_path(filename)
    return path.is_file() and path.stat().st_size == size and sha256(path) == digest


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
    trusted = (project.get("reference") or {}).get("reviewed") is True
    minimum_probability = TRUSTED_LYRIC_PROBABILITY if trusted else .35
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
        cue.pop("timing_blocks", None)
        cue.pop("word_timing_source", None)
        cue.update(reviewed=False, alignment=timing_quality(segment.get("words", [])))
        if project["language"] == "zh" and not character_timing_ready(cue_text(cue), segment.get("words", [])):
            cue["alignment"]["word_detail"] = "unavailable"
        acoustic = [word for word in segment.get("words", []) if any(char.isalnum() for char in word["word"])]
        characters = sum(char.isalnum() for char in cue_text(cue))
        length = end - start
        credible = (not acoustic or cue["alignment"]["probability"] >= minimum_probability)
        if trusted and acoustic:
            timed_characters = sum(sum(char.isalnum() for char in word["word"]) for word in acoustic
                                   if word["end"] > word["start"])
            credible = credible and timed_characters >= characters / 2
        if project["language"] == "zh":
            credible = credible and max(.18, .06 * characters) <= length <= max(10, 1.2 * characters)
        # NOTE: Reserve space for unlocated lines between acoustic anchors.
        if (credible and length >= .02 - 1e-6 and start >= boundary + .02 * (index - previous - 1)
                and end <= project["duration"] - .02 * (len(segments) - index - 1)):
            cue.update(start=start, end=end)
            if not cue["alignment"]["uncertain"] or trusted:
                words = aligned_words(cue, segment.get("words", []))
                if words and "word_detail" not in cue["alignment"]:
                    cue["words"] = words
                    cue["word_timing_source"] = "aligned"
                elif project["language"] == "zh":
                    cue["alignment"]["word_detail"] = "unavailable"
            anchors.append((index, end))
        else:
            cue["alignment"].update(uncertain=True, estimated=True)
            if project["language"] == "zh":
                cue["alignment"]["word_detail"] = "unavailable"
        if project["language"] == "zh" and "words" not in cue:
            cue["alignment"]["word_detail"] = "unavailable"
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


def repair_missing_segments(model, source, project, segments):
    if not segments or not hasattr(model, "align"):
        return segments, 0
    import whisper
    result = copy.deepcopy(segments)
    draft = apply_alignment(project, result)
    trusted = (project.get("reference") or {}).get("reviewed") is True
    missing = [bool(cue["alignment"].get("estimated")) for cue in draft["cues"]]
    audio, index, attempted, seconds = None, 0, 0, 0
    while index < len(result):
        if not missing[index]:
            index += 1
            continue
        left = index
        while index < len(result) and missing[index]:
            index += 1
        right = index
        # NOTE: Interpolated times can miss the sung phrase; only acoustic anchors bound the retry.
        start = draft["cues"][left - 1]["end"] if left else 0
        end = draft["cues"][right]["start"] if right < len(result) else project["duration"]
        windows = [(left, right, start, end)]
        if trusted:
            context_left, context_right = max(0, left - 1), min(len(result), right + 2)
            context_start = draft["cues"][context_left - 1]["end"] if context_left else 0
            context_end = draft["cues"][context_right]["start"] if context_right < len(result) else project["duration"]
            if context_end - start > 15:
                windows.append((left, context_right, max(start, context_end - 15), context_end))
            windows.append((context_left, context_right, context_start, context_end))
        for first, last, start, end in windows:
            if all(not cue["alignment"].get("estimated") for cue in apply_alignment(project, result)["cues"][left:right]):
                break
            texts = [cue_text(cue) for cue in project["cues"][first:last]]
            units = [[char for char in text if not char.isspace()] for text in texts]
            if not .02 <= end - start <= (45 if trusted else 30) or sum(map(len, units)) > 160:
                continue
            if audio is None:
                audio = whisper.load_audio(str(source))
            clip = audio[max(0, round(start * 16000)):round(end * 16000)]
            for characters in ((False, True) if project["language"] == "zh" else (False,)):
                if attempted >= CHARACTER_REFINE_LIMIT or seconds + end - start > CHARACTER_REFINE_SECONDS:
                    break
                attempted += 1
                seconds += end - start
                text = "\n".join("\n".join(chars) for chars in units) if characters else "\n".join(texts)
                aligned = model.align(clip, text, language=project["language"],
                                      **{**ALIGN_OPTIONS, "token_step": 100})
                if aligned is None:
                    continue
                candidates = aligned.to_dict().get("segments", [])
                if characters:
                    if len(candidates) != sum(map(len, units)):
                        continue
                    grouped, cursor = [], 0
                    for text, chars in zip(texts, units):
                        parts = candidates[cursor:cursor + len(chars)]
                        grouped.append({"text": text, "start": parts[0]["start"], "end": parts[-1]["end"],
                                        "words": [word for part in parts for word in part.get("words", [])]})
                        cursor += len(chars)
                    candidates = grouped
                if len(candidates) != last - first:
                    continue
                candidate = copy.deepcopy(result)
                for offset, segment in enumerate(candidates, first):
                    for item in [segment, *segment.get("words", [])]:
                        item.update(start=round(float(item["start"]) + start, 3),
                                    end=round(float(item["end"]) + start, 3))
                    candidate[offset] = segment
                try:
                    checked = apply_alignment(project, candidate)
                except ValueError:
                    continue
                current = apply_alignment(project, result)
                before = [bool(cue["alignment"].get("estimated")) for cue in current["cues"][first:last]]
                after = [bool(cue["alignment"].get("estimated")) for cue in checked["cues"][first:last]]
                if trusted and (sum(after) >= sum(before) or any(b and not a for a, b in zip(before, after))):
                    continue
                for offset in range(first, last):
                    if trusted or (current["cues"][offset]["alignment"].get("estimated")
                                   and not checked["cues"][offset]["alignment"].get("estimated")):
                        result[offset] = candidate[offset]
                if all(not cue["alignment"].get("estimated") for cue in apply_alignment(project, result)["cues"][left:right]):
                    break
    recovered = sum(missing) - sum(bool(cue["alignment"].get("estimated"))
                                   for cue in apply_alignment(project, result)["cues"])
    return result, recovered


def align_audio(source, project_path, target):
    """Run Whisper attention alignment in the isolated inference process."""
    import stable_whisper
    from .transcribe import prepare_model
    from ..media.separate import select_device
    project = load_project(project_path)
    device, fallback = select_device()
    generator = project.get("generator")
    model_name = project.get("transcription_model") or (generator.get("model", "turbo") if isinstance(generator, dict) else "turbo")
    if model_name not in ("small", "turbo", "large-v3"):
        raise ValueError("不支持的歌词对齐模型")
    model_path, digest = prepare_model(model_name)
    model = stable_whisper.load_model(str(model_path), device=device)
    started = time.perf_counter()
    segments, step = align_with_retry(model, source, project)
    segments, recovered = repair_missing_segments(model, source, project, segments)
    segments, repairs = repair_trailing_outliers(model, source, segments, project["language"])
    minimum_probability = TRUSTED_LYRIC_PROBABILITY if (project.get("reference") or {}).get("reviewed") is True else .35
    segments, refined = refine_character_segments(model, source, segments, project["language"], minimum_probability)
    result = apply_alignment(project, segments)
    result["alignment"] = {"method": "stable-ts", "version": stable_whisper.__version__, "model": model_name,
                           "model_sha256": digest, "device": device.type, "fallback_reason": fallback,
                           "token_step": step, "q_levels": 100, "k_size": 3,
                           "trusted_master": (project.get("reference") or {}).get("reviewed") is True,
                           "minimum_probability": minimum_probability,
                           "tail_repairs": repairs,
                           "missing_repairs": recovered,
                           "character_refined": refined,
                           "seconds": round(time.perf_counter() - started, 3)}
    save_project(target, result)


def _align_region(project, folder, runner, progress, *, source, separated):
    """Separate original vocals when needed and return an interruptible alignment draft."""
    validate(project)
    if not project["cues"]:
        raise ValueError("请先导入歌词或生成字幕")
    runner = runner or Runner()
    folder = Path(folder).resolve()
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


def alignment_regions(project, indices=None, role=None):
    """Bound selected singer runs by untouched lyrics and nearby audio context."""
    if role is not None and role not in ROLES:
        raise ValueError("对齐角色无效")
    cues = project["cues"]
    if indices is not None and (not isinstance(indices, list) or not indices or any(type(i) is not int or not 0 <= i < len(cues) for i in indices)):
        raise ValueError("请选择有效的歌词行进行对齐")
    selected = set(range(len(cues)) if indices is None else indices)
    selected = {i for i in selected if role is None or cues[i].get("role", "lead") == role}
    if not selected:
        raise ValueError("当前范围没有可对齐的歌词")
    regions = []
    for singer in ROLES:
        conflict = lambda cue: singer in ("lead", "duet") or cue.get("role", "lead") in ("lead", "duet", singer)
        run = []
        def finish():
            if not run:
                return
            preceding = max(((i, c) for i, c in enumerate(cues) if i < run[0] and conflict(c)),
                            key=lambda item: item[1]["end"], default=None)
            following = min(((i, c) for i, c in enumerate(cues) if i > run[-1] and conflict(c)),
                            key=lambda item: item[1]["start"], default=None)
            before = preceding[1]["end"] if preceding else 0
            after = following[1]["start"] if following else project["duration"]
            # NOTE: Two independently aligned conflicting roles must not both consume the original gap.
            if preceding and preceding[0] in selected:
                before = (before + cues[run[0]]["start"]) / 2
            if following and following[0] in selected:
                after = (cues[run[-1]]["end"] + after) / 2
            start = max(before, cues[run[0]]["start"] - 1.5) if indices is not None else before
            end = min(after, cues[run[-1]]["end"] + 1.5) if indices is not None else after
            regions.append({"indices": list(run), "role": singer, "start": max(0, start), "end": min(project["duration"], end)})
            run.clear()
        for i, cue in enumerate(cues):
            if i in selected and cue.get("role", "lead") == singer:
                run.append(i)
            elif conflict(cue):
                finish()
        finish()
    return regions


def alignment_source(project, folder, role):
    """Prefer saved singer stems, then complete vocals, then original audio."""
    stems = project.get("stems", {})
    if not isinstance(stems, dict):
        raise ValueError("工程音轨清单无效")
    for name in ((role, "vocals", "source") if role in ("male", "female") else ("vocals", "source")):
        relative = stems.get(name)
        path = (folder / relative).resolve() if isinstance(relative, str) else folder / ("review.wav" if name == "source" else name + ".wav")
        if not path.resolve().is_relative_to(folder):
            raise ValueError("对齐音轨不在工程目录中")
        if path.is_file():
            return path, name
    raise ValueError("缺少可用于对齐的原声或人声音轨，请恢复工程媒体")


def align_project(project, folder, runner=None, progress=lambda text: None, *, indices=None, role=None,
                  separate_source=True):
    """Align singer regions atomically while preserving every untouched cue."""
    validate(project)
    runner = runner or Runner()
    folder = Path(folder).resolve()
    regions = alignment_regions(project, indices, role)
    cues = project["cues"]
    realign_master = (indices is None and role is None and (project.get("reference") or {}).get("reviewed") is True
                      and any((cue.get("alignment") or {}).get("estimated") for cue in cues)
                      and all(cue.get("role_source") != "manual" for cue in cues)
                      and all(b["start"] >= a["end"] for a, b in zip(cues, cues[1:])))
    if realign_master:
        regions = [{"indices": list(range(len(cues))), "role": "lead", "start": 0, "end": project["duration"]}]
    result, passes = copy.deepcopy(project), []
    with tempfile.TemporaryDirectory(prefix=".alignment-regions-", dir=folder) as temporary:
        work = Path(temporary)
        for number, region in enumerate(regions):
            runner.check()
            start, end = region["start"], region["end"]
            source, source_kind = alignment_source(project, folder, region["role"])
            if start > 0 or end < project["duration"]:
                clip = work / f"clip-{number}.wav"
                runner.ffmpeg("-i", source, "-ss", str(start), "-t", str(end - start), "-vn", "-c:a", "pcm_s16le", clip)
                source = clip
            draft = copy.deepcopy(project)
            draft["duration"] = round(end - start, 6)
            draft["cues"] = [copy.deepcopy(project["cues"][i]) for i in region["indices"]]
            for cue in draft["cues"]:
                cue.update(start=round(cue["start"] - start, 6), end=round(cue["end"] - start, 6))
                for word in [*cue.get("words", []), *cue.get("timing_blocks", [])]:
                    word.update(start=round(word["start"] - start, 6), end=round(word["end"] - start, 6))
            label = {"male": "男声", "female": "女声", "vocals": "完整人声", "source": "原声"}[source_kind]
            progress(f"对齐 {number + 1}/{len(regions)} · {label} · {start:.1f}–{end:.1f} 秒")
            aligned = _align_region(draft, folder, runner, progress, source=source,
                                    separated=source_kind != "source" or not separate_source)
            runner.check()
            if len(aligned["cues"]) != len(region["indices"]):
                raise ValueError("局部对齐返回行数不符，工程保留原有内容")
            for index, cue in zip(region["indices"], aligned["cues"]):
                if cue_text(cue) != cue_text(project["cues"][index]):
                    raise ValueError("局部对齐更改了歌词文本，工程保留原有内容")
                cue.update(start=round(cue["start"] + start, 6), end=round(cue["end"] + start, 6), reviewed=False)
                for word in cue.get("words", []):
                    word.update(start=round(word["start"] + start, 6), end=round(word["end"] + start, 6))
                result["cues"][index] = cue
            passes.append({**region, "source": source_kind, **aligned.get("alignment", {})})
        result["cues"].sort(key=lambda cue: cue["start"])
        result["alignment"] = {**(passes[-1] if passes else {}), "regions": passes}
        if result.get("singer_mode") in ("gender", "voices"):
            from ..media.production import stem_paths
            from ..media.singers import identify_singers
            paths = stem_paths(result, folder)
            if "male" in paths and "female" in paths:
                result = identify_singers(result, paths["male"], paths["female"], result["singer_mode"])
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
