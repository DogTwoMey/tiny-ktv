"""Local forced alignment of approved lyric text against original vocals."""
from collections import Counter
import copy
import json
import math
import re
from statistics import median
from pathlib import Path
import sys
import tempfile
import time
import numpy as np
from ..core.config import Runner, alignment_command, media_environment, separator_command
from ..core.models import CATALOG, hypersync_directory, model_path, prepare
from .ruby import refine_readings
from .subtitles import (
    MODELS,
    ROLES,
    aligned_words,
    annotate,
    cue_text,
    is_harmony_cue,
    load_project,
    place_harmony_cues_in_gaps,
    save_project,
    strip_harmony_markup,
    validate,
    validate_words,
)

ALIGN_OPTIONS = {"original_split": True, "token_step": 400, "verbose": None, "vad": False,
                 "q_levels": 100, "k_size": 3, "remove_instant_words": False}
# NOTE: Bound the extra per-line pass so long songs never trigger another full-song inference.
CHARACTER_REFINE_LIMIT = 64
CHARACTER_REFINE_SECONDS = 360
TRUSTED_LYRIC_PROBABILITY = .15
LONG_GAP_SECONDS_PER_LINE = 12.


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


def _japanese_line(text, language):
    return bool(re.search(r"[ぁ-ゖァ-ヺ]", text) or language == "ja" and re.search(r"[\u3400-\u9fff]", text))


def _character_tokenizer(model, language):
    from whisper.tokenizer import get_tokenizer

    # NOTE: The shared tokenizer must keep its normal BPE for transcription and retries.
    base = get_tokenizer(multilingual=True, num_languages=model.num_languages, language=language)
    tokenizer = copy.copy(base)

    def encode(text):
        parts = re.split(r"( ?[ぁ-ゖァ-ヺー\u3400-\u9fff])", text)
        return [token for part in parts if part for token in base.encode(part)]

    tokenizer.encode = encode
    return tokenizer


def _japanese_tokens(model, units):
    from whisper.tokenizer import get_tokenizer

    # NOTE: Encoding each glyph separately prevents BPE merges without inserting pauses between kana.
    tokenizer = get_tokenizer(multilingual=True, num_languages=model.num_languages, language="ja")
    tokens = tokenizer.encode(" " + units[0])
    for char in units[1:]:
        tokens.extend(tokenizer.encode(char))
    return tokens


def character_timing_ready(text, source_words):
    if not re.search(r"[ぁ-ゖァ-ヺ\u3400-\u9fff]", text):
        return True
    return bool(source_words) and all(
        not re.search(r"[ぁ-ゖァ-ヺ\u3400-\u9fff]", word) or sum(char.isalnum() for char in word) <= 1
        for word in (item.get("word", "") for item in source_words)
    )


def has_detailed_timing(cue):
    if not cue.get("words"):
        return False
    if cue.get("word_timing_source") == "manual" or cue.get("timing_blocks"):
        return True
    for word in cue["words"]:
        text = word["text"].strip()
        if (not character_timing_ready(text, [{"word": text}])
                or len(re.findall(r"[^\W_]+(?:['’\-][^\W_]+)*", text)) > 1):
            return False
    return True


def _apply_word_timing(cue, source_words, language, *, trusted=False):
    text = cue_text(cue)
    words = aligned_words(cue, source_words) if trusted or not cue["alignment"]["uncertain"] else []
    if language == "zh" or _japanese_line(text, language):
        if not words or not character_timing_ready(text, source_words):
            cue["alignment"]["word_detail"] = "unavailable"
            if language == "zh":
                return
    if words:
        cue["words"] = words


def _character_words_acceptable(text, cue, words, minimum_probability):
    if not character_timing_ready(text, words) or not aligned_words(cue, words):
        return False
    tq = timing_quality(words, minimum_probability)
    if not tq["uncertain"]:
        return True
    if minimum_probability < .35 and tq["probability"] >= minimum_probability:
        acoustic = [w for w in words if any(c.isalnum() for c in w.get("word", ""))]
        return bool(acoustic) and all(w["end"] > w["start"] for w in acoustic) and not _has_severe_word_gap(acoustic)
    return False


def _line_words(model, clip, query, language, offset, original_split):
    aligned = model.align(clip, query, language=language,
                          **{**ALIGN_OPTIONS, "original_split": original_split, "token_step": 100})
    if aligned is None:
        return []
    return [
        {
            **word,
            "word": word["word"].strip() if not original_split else word["word"],
            "start": round(float(word["start"]) + offset, 3),
            "end": round(float(word["end"]) + offset, 3),
        }
        for item in aligned.to_dict().get("segments", [])
        for word in item.get("words", [])
        if original_split or word.get("word", "").strip()
    ]


def refine_character_segments(model, source, segments, language, minimum_probability=.35, *, audio=None):
    """Try short, bounded Chinese character alignment using the loaded model."""
    if language != "zh" or not hasattr(model, "align"):
        return segments, 0
    import whisper
    attempted = refined = seconds = 0
    for seg_idx, segment in enumerate(segments):
        text = segment.get("text", "").strip()
        if _japanese_line(text, language) or not any("\u3400" <= char <= "\u9fff" for char in text):
            continue
        units = [char for char in text if not char.isspace()]
        start, end = float(segment["start"]), float(segment["end"])
        length = end - start
        cue = {"start": start, "end": end, "tokens": [{"text": text, "ruby": ""}]}
        current = segment.get("words", [])
        if _character_words_acceptable(text, cue, current, minimum_probability):
            continue
        if (not .02 <= length <= 12 or len(units) > 48 or attempted >= CHARACTER_REFINE_LIMIT
                or seconds + length > CHARACTER_REFINE_SECONDS):
            continue
        if audio is None:
            audio = whisper.load_audio(str(source))
        audio_duration = len(audio) / 16000.0
        clip = audio[max(0, round(start * 16000)):round(end * 16000)]
        if len(clip) < 320:
            continue
        prev_end = float(segments[seg_idx - 1]["end"]) if seg_idx > 0 else 0.0
        next_start = float(segments[seg_idx + 1]["start"]) if seg_idx + 1 < len(segments) else max(end, audio_duration)
        matched_words = None
        for sep, orig_split in (("\n", True), (" ", False)):
            if attempted >= CHARACTER_REFINE_LIMIT:
                break
            attempted += 1
            if orig_split:
                seconds += length
            try:
                words = _line_words(model, clip, sep.join(units), language, start, orig_split)
            except (ValueError, RuntimeError):
                continue
            if not words:
                continue
            local_segs = [
                {"start": prev_end, "end": prev_end, "words": []},
                {"start": start, "end": end, "text": text, "words": words},
                {"start": next_start, "end": next_start, "words": []},
            ]
            repaired_local, _ = repair_instant_words(local_segs, max(next_start, end), minimum_probability=minimum_probability)
            cand_seg = repaired_local[1]
            cand_cue = {"start": float(cand_seg["start"]), "end": float(cand_seg["end"]), "tokens": [{"text": text, "ruby": ""}]}
            cand_words = cand_seg["words"]
            if _character_words_acceptable(text, cand_cue, cand_words, minimum_probability):
                segment["start"] = cand_seg["start"]
                segment["end"] = cand_seg["end"]
                matched_words = cand_words
                break
        if matched_words is not None:
            segment["words"] = matched_words
            refined += 1
    return segments, refined


def singing_region(project):
    cues = project.get("cues") or []
    return (12 <= project.get("duration", 0) <= 360
            and sum(ch.isalnum() for c in cues for ch in cue_text(c)) <= 1800
            and any(not is_harmony_cue(c) for c in cues))


def alignment_model_cached(project):
    return (singing_region(project) and hypersync_directory() is not None) or whisper_model_cached(project)


def whisper_model_cached(project):
    from ..core.models import CATALOG, model_path, sha256
    generator = project.get("generator")
    name = project.get("transcription_model") or (generator.get("model", "turbo") if isinstance(generator, dict) else "turbo")
    if name not in ("small", "turbo", "large-v3"):
        return False
    filename, _, size, digest = CATALOG[name]["files"][0]
    path = model_path(filename)
    return path.is_file() and path.stat().st_size == size and sha256(path) == digest


def repair_instant_words(segments, duration, minimum_probability=.35):
    """Give DTW-collapsed boundary or isolated words a valid acoustic slice when the line itself aligned well."""
    result = copy.deepcopy(segments)
    repaired = 0
    for seg_idx, segment in enumerate(result):
        raw_words = segment.get("words") or []
        acoustic_indices = [i for i, w in enumerate(raw_words) if any(c.isalnum() for c in w.get("word", ""))]
        if len(acoustic_indices) < 2:
            continue
        acoustic = [raw_words[i] for i in acoustic_indices]
        avg_prob = sum(w.get("probability", 0) for w in acoustic) / len(acoustic)
        zeros = [i for i in acoustic_indices if float(raw_words[i]["end"]) <= float(raw_words[i]["start"])]
        if not zeros or avg_prob < minimum_probability or len(zeros) > max(1, len(acoustic) // 3):
            continue
        prev_seg_end = float(result[seg_idx - 1]["end"]) if seg_idx > 0 else 0.0
        next_seg_start = float(result[seg_idx + 1]["start"]) if seg_idx + 1 < len(result) else float(duration)
        changed = False
        # Process trailing zero runs in reverse so consecutive trailing collapsed tokens can borrow sequentially.
        zero_positions = [acoustic_indices.index(i) for i in zeros]
        runs, cursor = [], 0
        while cursor < len(zero_positions):
            run_end = cursor + 1
            while run_end < len(zero_positions) and zero_positions[run_end] == zero_positions[run_end - 1] + 1:
                run_end += 1
            runs.append(zero_positions[cursor:run_end])
            cursor = run_end
        if any(len(r) > 2 for r in runs):
            continue
        for run in runs:
            k = len(run)
            first_pos, last_pos = run[0], run[-1]
            w_start = float(raw_words[acoustic_indices[first_pos]]["start"])
            if first_pos == 0 and last_pos < len(acoustic_indices) - 1:
                nxt = raw_words[acoustic_indices[last_pos + 1]]
                n_start, n_end = float(nxt["start"]), float(nxt["end"])
                gap_before = n_start - prev_seg_end
                if abs(w_start - n_start) < 1e-3 and gap_before >= .08 * k + .02:
                    shift = round(min(.16 * k, gap_before - .02), 3)
                    if shift >= .04 * k:
                        new_start = round(n_start - shift, 3)
                        for idx_in_run, pos in enumerate(run):
                            s = round(new_start + shift * idx_in_run / k, 3)
                            e = round(n_start if idx_in_run == k - 1 else new_start + shift * (idx_in_run + 1) / k, 3)
                            raw_words[acoustic_indices[pos]].update(start=s, end=e)
                        segment["start"] = min(round(float(segment["start"]), 3), new_start)
                        changed = True
                        continue
                if abs(w_start - n_start) < 1e-3 and n_end - n_start >= .12 * (k + 1):
                    take = round(min(.16 * k, (n_end - n_start) * (.35 if k == 1 else .5)), 3)
                    if take >= .04 * k:
                        split = round(n_start + take, 3)
                        for idx_in_run, pos in enumerate(run):
                            s = round(n_start + take * idx_in_run / k, 3)
                            e = round(split if idx_in_run == k - 1 else n_start + take * (idx_in_run + 1) / k, 3)
                            raw_words[acoustic_indices[pos]].update(start=s, end=e)
                        nxt["start"] = split
                        changed = True
            elif last_pos == len(acoustic_indices) - 1 and first_pos > 0:
                prv = raw_words[acoustic_indices[first_pos - 1]]
                p_start, p_end = float(prv["start"]), float(prv["end"])
                gap_after = next_seg_start - p_end
                if abs(w_start - p_end) < 1e-3 and p_end - p_start >= .16 * (k + .5):
                    take = round(min(.6, (p_end - p_start) * (.35 if k == 1 else .5)), 3)
                    if take >= .04 * k:
                        split = round(p_end - take, 3)
                        prv["end"] = split
                        for idx_in_run, pos in enumerate(run):
                            s = round(split + take * idx_in_run / k, 3)
                            e = round(p_end if idx_in_run == k - 1 else split + take * (idx_in_run + 1) / k, 3)
                            raw_words[acoustic_indices[pos]].update(start=s, end=e)
                        changed = True
                elif abs(w_start - p_end) < 1e-3 and gap_after >= .08 * k + .02:
                    ext = round(min(.16 * k, gap_after - .02), 3)
                    if ext >= .04 * k:
                        new_end = round(p_end + ext, 3)
                        for idx_in_run, pos in enumerate(run):
                            s = round(p_end + ext * idx_in_run / k, 3)
                            e = round(new_end if idx_in_run == k - 1 else p_end + ext * (idx_in_run + 1) / k, 3)
                            raw_words[acoustic_indices[pos]].update(start=s, end=e)
                        segment["end"] = max(round(float(segment["end"]), 3), new_end)
                        changed = True
            elif first_pos > 0 and last_pos < len(acoustic_indices) - 1:
                prv = raw_words[acoustic_indices[first_pos - 1]]
                nxt = raw_words[acoustic_indices[last_pos + 1]]
                p_start, p_end = float(prv["start"]), float(prv["end"])
                n_start, n_end = float(nxt["start"]), float(nxt["end"])
                open_gap = n_start - p_end
                if open_gap >= .04 * k and p_end - 1e-3 <= w_start <= n_start + 1e-3:
                    use_gap = min(open_gap, .24 * k)
                    base = round(n_start - use_gap if abs(w_start - n_start) < abs(w_start - p_end) else p_end, 3)
                    for idx_in_run, pos in enumerate(run):
                        s = round(base + use_gap * idx_in_run / k, 3)
                        e = round(base + use_gap * (idx_in_run + 1) / k, 3)
                        raw_words[acoustic_indices[pos]].update(start=s, end=e)
                    changed = True
                    continue
                can_nxt = abs(w_start - n_start) < 1e-3 and n_end - n_start >= .12 * (k + 1)
                can_prv = abs(w_start - p_end) < 1e-3 and p_end - p_start >= .12 * (k + 1)
                if can_nxt and (not can_prv or n_end - n_start >= p_end - p_start):
                    take = round(min(.12 * k, (n_end - n_start) * (.3 if k == 1 else .45)), 3)
                    if take >= .03 * k:
                        split = round(n_start + take, 3)
                        for idx_in_run, pos in enumerate(run):
                            s = round(n_start + take * idx_in_run / k, 3)
                            e = round(split if idx_in_run == k - 1 else n_start + take * (idx_in_run + 1) / k, 3)
                            raw_words[acoustic_indices[pos]].update(start=s, end=e)
                        nxt["start"] = split
                        changed = True
                elif can_prv:
                    take = round(min(.12 * k, (p_end - p_start) * (.3 if k == 1 else .45)), 3)
                    if take >= .03 * k:
                        split = round(p_end - take, 3)
                        prv["end"] = split
                        for idx_in_run, pos in enumerate(run):
                            s = round(split + take * idx_in_run / k, 3)
                            e = round(p_end if idx_in_run == k - 1 else split + take * (idx_in_run + 1) / k, 3)
                            raw_words[acoustic_indices[pos]].update(start=s, end=e)
                        changed = True
        if changed:
            # Keep non-alphanumeric punctuation clamped monotonically between neighbors.
            for idx, item in enumerate(raw_words):
                if any(c.isalnum() for c in item.get("word", "")):
                    continue
                prev_end = float(raw_words[idx - 1]["end"]) if idx > 0 else float(segment["start"])
                next_start = float(raw_words[idx + 1]["start"]) if idx + 1 < len(raw_words) else float(segment["end"])
                if float(item["start"]) == float(item["end"]):
                    clamped = round(min(max(float(item["start"]), prev_end), max(prev_end, next_start)), 3)
                    item.update(start=clamped, end=clamped)
            repaired += 1
    return result, repaired


def _find_silence_valleys(audio, start, end, quiet_thr, min_frames=5, hop=0.04):
    """Return (start, end) intervals of consecutive quiet 40ms frames."""
    if quiet_thr is None or end - start < min_frames * hop:
        return []
    rms = _window_rms(audio, start, end, hop=hop)
    valleys, run_start = [], None
    for idx, val in enumerate(rms):
        if val < quiet_thr:
            if run_start is None:
                run_start = idx
        elif run_start is not None:
            if idx - run_start >= min_frames:
                valleys.append((round(start + run_start * hop, 3), round(start + idx * hop, 3)))
            run_start = None
    if run_start is not None and len(rms) - run_start >= min_frames:
        valleys.append((round(start + run_start * hop, 3), round(start + len(rms) * hop, 3)))
    return valleys


def repair_leading_outliers(model, source, segments, language, audio=None, active_thr=None):
    """Re-align lines whose leading words latched onto interlude noise across a silence gap."""
    if not hasattr(model, "align"):
        return segments, 0
    import whisper
    result, repairs = copy.deepcopy(segments), 0
    for seg_idx, segment in enumerate(result):
        words = [w for w in segment.get("words", []) if any(c.isalnum() for c in w["word"])]
        if len(words) < 3:
            continue
        typical = median([max(0.0, float(w["end"]) - float(w["start"])) for w in words[1:]] or [0.0])
        gap_limit = max(1.4, 4.0 * typical)
        max_prefix = min(3, len(words) - 2)
        split_idx = next(
            (k for k in range(1, max_prefix + 1) if float(words[k]["start"]) - float(words[k - 1]["end"]) >= gap_limit),
            None,
        )
        first_dur = float(words[0]["end"]) - float(words[0]["start"])
        stretched_first = (
            split_idx is None
            and first_dur >= max(1.5, 4.5 * typical)
            and words[0].get("probability", 0) < 0.45
        )
        if split_idx is None and not stretched_first:
            continue
        if audio is None:
            audio = whisper.load_audio(str(source))
            active_thr = _audio_activity_threshold(audio)
        quiet_thr = active_thr * 0.65 if active_thr is not None else None
        prev_end = float(result[seg_idx - 1]["end"]) if seg_idx > 0 else 0.0
        seg_end = float(segment["end"])
        audio_end = len(audio) / 16000.0 if len(audio) else seg_end + 0.5
        next_start = float(result[seg_idx + 1]["start"]) if seg_idx + 1 < len(result) else audio_end

        if split_idx is not None:
            gap_size = float(words[split_idx]["start"]) - float(words[split_idx - 1]["end"])
            severe_chasm = gap_size >= max(2.2, 5.0 * typical)
            prefix_low_conf = min(w.get("probability", 0) for w in words[:split_idx]) < 0.45
            valleys = _find_silence_valleys(audio, float(words[0]["start"]), float(words[split_idx]["start"]), quiet_thr)
            if not valleys and not prefix_low_conf and not severe_chasm:
                continue
            valid_valleys = [v for v in valleys if seg_end - v[1] >= 0.35]
            if valid_valleys:
                clip_start = max(prev_end, round(valid_valleys[-1][1] - 0.04, 3))
            elif severe_chasm:
                search_left = max(prev_end, float(words[split_idx - 1]["end"]), float(words[split_idx]["start"]) - 1.4)
                search_right = max(search_left + 0.08, float(words[split_idx]["start"]) - 0.08)
                env = _window_rms(audio, search_left, search_right, hop=0.04)
                dip_offset = int(np.argmin(env)) * 0.04 if len(env) else 0.0
                clip_start = max(prev_end, round(search_left + dip_offset, 3))
            else:
                clip_start = max(prev_end, float(words[split_idx - 1]["end"]),
                                 round(float(words[split_idx]["start"]) - min(1.8, 0.9 * split_idx), 3))
        else:
            valleys = _find_silence_valleys(audio, float(words[0]["start"]), float(words[0]["end"]), quiet_thr, min_frames=6)
            valid_valleys = [
                (v_s, v_e) for v_s, v_e in valleys
                if float(words[0]["end"]) - v_e >= 0.12
                and seg_end - v_e >= 0.35
                and active_thr is not None
                and int(np.sum(_window_rms(audio, v_e, float(words[0]["end"])) >= active_thr)) >= 2
            ]
            if not valid_valleys:
                continue
            clip_start = max(prev_end, round(valid_valleys[-1][1] - 0.04, 3))

        clip_end = min(audio_end, max(seg_end + 0.05, min(next_start, seg_end + 0.35)))
        if clip_end - clip_start < 0.35:
            continue
        clip = audio[max(0, round(clip_start * 16000)):round(clip_end * 16000)]
        if len(clip) < 1600:
            continue
        retry = model.align(clip, segment["text"], language=language, **{**ALIGN_OPTIONS, "token_step": 100})
        if retry is None:
            continue
        raw_candidates = [w for s in retry.to_dict().get("segments", []) for w in s.get("words", [])]
        candidates = [w for w in raw_candidates if any(c.isalnum() for c in w["word"])]
        expected_norm = "".join("".join(w["word"] for w in words).split())
        candidate_norm = "".join("".join(w["word"] for w in candidates).split())
        if not candidates or candidate_norm != expected_norm:
            continue
        max_early_gap = max(
            (float(candidates[i]["start"]) - float(candidates[i - 1]["end"]) for i in range(1, min(4, len(candidates)))),
            default=0.0,
        )
        avg_prob = sum(w.get("probability", 0) for w in candidates) / len(candidates)
        min_accept_prob = 0.32 if (split_idx is not None and severe_chasm and max_early_gap < 0.4) else 0.45
        if max_early_gap >= max(1.0, 3.0 * typical) or avg_prob < min_accept_prob:
            continue
        shifted = []
        for item in raw_candidates:
            w_start = round(min(clip_end, max(prev_end, float(item["start"]) + clip_start)), 3)
            w_end = round(min(clip_end, max(w_start, float(item["end"]) + clip_start)), 3)
            shifted.append({**item, "start": w_start, "end": w_end})
        if shifted[-1]["end"] <= shifted[0]["start"]:
            continue
        segment.update(start=shifted[0]["start"], end=shifted[-1]["end"], words=shifted)
        repairs += 1
    return result, repairs


def repair_trailing_outliers(model, source, segments, language, audio=None, active_thr=None):
    """Recheck a low-confidence final word stranded across a long instrumental gap."""
    if not hasattr(model, "align"):
        return segments, 0
    import whisper
    result, repairs = copy.deepcopy(segments), 0
    for segment in result:
        words = [w for w in segment.get("words", []) if any(c.isalnum() for c in w["word"])]
        if len(words) < 3:
            continue
        previous, last = words[-2:]
        typical = median(max(0, w["end"] - w["start"]) for w in words[:-1])
        jumped_tail = last["start"] - previous["end"] > max(3, 6 * typical)
        stretched_tail = not jumped_tail and (last["end"] - last["start"] > max(3.5, 7 * typical))
        if last.get("probability", 0) >= .35 or (not jumped_tail and not stretched_tail):
            continue
        if audio is None:
            audio = whisper.load_audio(str(source))
            active_thr = _audio_activity_threshold(audio)
        start = max(0, segment["start"] - .5)
        end = min(last["start"] if jumped_tail else last["end"], previous["end"] + 2)
        if end - start < .35:
            continue
        retry = model.align(audio[int(start * 16000):int(end * 16000)], segment["text"],
                            language=language, **ALIGN_OPTIONS)
        candidates = (
            [w for s in retry.to_dict()["segments"] for w in s.get("words", []) if any(c.isalnum() for c in w["word"])]
            if retry is not None
            else []
        )
        expected_norm = "".join("".join(w["word"] for w in words).split())
        candidate_norm = "".join("".join(w["word"] for w in candidates).split())
        patched = None
        if candidates and candidate_norm == expected_norm:
            candidate = candidates[-1]
            a, b = max(previous["end"], candidate["start"] + start), candidate["end"] + start
            strict_ok = (
                candidate.get("probability", 0) >= .5
                and candidate.get("probability", 0) >= last.get("probability", 0) + .2
                and previous["end"] - .25 <= candidate["start"] + start <= previous["end"] + .5
                and a < b < end - .1
            )
            acoustic_ok = (
                not strict_ok
                and active_thr is not None
                and last.get("probability", 0) < .12
                and a < b <= end
                and b - previous["end"] <= 1.6
                and float(np.max(_window_rms(audio, a, b), initial=0.0)) >= active_thr
                and bool(_find_silence_valleys(audio, b, float(segment["end"]), active_thr * 0.65, min_frames=10))
            )
            if strict_ok or acoustic_ok:
                patched = (candidate, round(a, 3), round(b, 3))
        if patched is None and active_thr is not None and last.get("probability", 0) < .08:
            tail_end = _detect_tail_cutoff(audio, float(previous["end"]), float(previous["end"]), min(float(segment["end"]), float(previous["end"]) + 1.5), active_thr)
            if (
                tail_end >= float(previous["end"]) + .14
                and float(np.max(_window_rms(audio, float(previous["end"]), tail_end), initial=0.0)) >= active_thr
                and bool(_find_silence_valleys(audio, tail_end, float(segment["end"]), active_thr * 0.65, min_frames=12))
            ):
                patched = (last, round(float(previous["end"]), 3), round(tail_end, 3))
        if patched is None:
            continue
        meta, new_a, new_b = patched
        old_end = last["end"]
        last.update(meta, start=new_a, end=new_b)
        # Move attached punctuation with the repaired final word.
        for word in segment.get("words", []):
            if word is not last and word["start"] >= old_end and not any(c.isalnum() for c in word["word"]):
                word.update(start=new_b, end=new_b)
        segment["end"] = new_b
        repairs += 1
    return result, repairs


# Locate or download verified Whisper weights for transcription and alignment.
def prepare_model(model_name: str = "turbo") -> tuple[Path, str]:
    if model_name not in MODELS:
        raise ValueError("未知字幕模型")
    prepare(model_name)
    name, _, _, digest = CATALOG[model_name]["files"][0]
    return model_path(name), digest


def _load_timing_model(name, path, device):
    import stable_whisper

    model = stable_whisper.load_model(str(path), device=device)
    # NOTE: Whisper only installs its tuned timing heads for named loads; our verified local path skips them.
    if hasattr(model, "set_alignment_heads"):
        import whisper
        model.set_alignment_heads(whisper._ALIGNMENT_HEADS[name])
    if str(device).split(":")[0] == "cuda":
        # NOTE: stable-ts supplies FP32 mels; Whisper selects the entire encoder's compute dtype from this input.
        model.encoder.register_forward_pre_hook(lambda _, inputs: (inputs[0].half(),))
    return model


# Transcribe unshifted vocals while retaining reliable acoustic word timings.
def transcribe(source, target, model_name: str = "turbo", language: str | None = None) -> None:
    import soundfile as sf
    import stable_whisper
    import whisper
    from ..media.separate import select_device

    device, fallback = select_device()
    target_model, digest = prepare_model(model_name)
    started = time.perf_counter()
    model = _load_timing_model(model_name, target_model, device)
    audio = whisper.load_audio(str(source)) if Path(source).is_file() else None
    result = model.transcribe(
        audio if audio is not None else str(source),
        language=language,
        task="transcribe",
        verbose=False,
        fp16=device.type == "cuda",
        condition_on_previous_text=False,
        word_timestamps=True,
        vad=False,
        q_levels=100,
        k_size=3,
        regroup=False,
    ).to_dict()
    duration = sf.info(source).duration
    segments, refined = refine_character_segments(model, source, result["segments"], result["language"], audio=audio)
    cues = []
    previous = 0.0
    for segment in segments:
        text = segment["text"].strip()
        start, end = max(previous, float(segment["start"])), min(duration, float(segment["end"]))
        if text and end > start:
            cue = {
                "start": round(start, 3),
                "end": round(end, 3),
                "tokens": annotate(text, result["language"]),
                "reviewed": False,
                "alignment": timing_quality(segment.get("words", [])),
            }
            _apply_word_timing(cue, segment.get("words", []), result["language"])
            cues.append(cue)
            previous = end
    supplemented = _supplement_timing(model, source, cues, result["language"], duration, audio,
                                      _audio_activity_threshold(audio))
    if any(t.get("ruby") for cue in cues for t in cue["tokens"]):
        refine_readings(model, cues, result["language"], audio)
    Path(target).write_text(
        json.dumps(
            {
                "language": result["language"],
                "cues": cues,
                "generator": {
                    "name": "openai-whisper",
                    "version": whisper.__version__,
                    "model": model_name,
                    "timing": "stable-ts",
                    "timing_version": stable_whisper.__version__,
                    "character_refined": refined,
                    "second_pass_repaired": supplemented,
                    "model_sha256": digest,
                    "device": device.type,
                    "fallback_reason": fallback,
                    "seconds": round(time.perf_counter() - started, 3),
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _credible_duration(language, text, length):
    """Check whether an aligned line duration is plausible for its language and length."""
    characters = sum(char.isalnum() for char in text)
    if language == "zh" or any("\u3040" <= char <= "\u9fff" for char in text):
        return max(.18, .06 * characters) <= length <= max(10., 1.2 * characters)
    words = max(1, len([token for token in text.split() if any(char.isalnum() for char in token)]))
    return max(.18, .08 * words) <= length <= max(12., 1.8 * words)


def _has_severe_word_gap(acoustic):
    """Detect broken low-confidence alignments that jump across long unrelated audio gaps."""
    if not acoustic:
        return False
    lengths = [w["end"] - w["start"] for w in acoustic]
    typical = median([t for t in lengths if t > 0] or [0])
    gap_limit = max(3., 6. * typical)
    return max(lengths) > gap_limit or any(b["start"] - a["end"] > gap_limit for a, b in zip(acoustic, acoustic[1:]))


def _set_estimated_span(cue, start, end, next_cue, audio, active_thr):
    if end - start > LONG_GAP_SECONDS_PER_LINE:
        start, end = _trim_silent_edges(audio, start, end, active_thr)
        if end - start > LONG_GAP_SECONDS_PER_LINE:
            if next_cue:
                span = min(10., max(2., next_cue["end"] - next_cue["start"]))
                start = round(end - span, 3)
            else:
                end = round(start + 10., 3)
    cue.update(start=start, end=end)


def apply_alignment(project, segments, *, audio=None, active_thr=None):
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
        text = cue_text(cue)
        acoustic = [word for word in segment.get("words", []) if any(char.isalnum() for char in word["word"])]
        characters = sum(char.isalnum() for char in text)
        length = end - start
        credible = (not acoustic or cue["alignment"]["probability"] >= minimum_probability)
        if trusted and acoustic:
            timed_characters = sum(sum(char.isalnum() for char in word["word"]) for word in acoustic
                                   if word["end"] > word["start"])
            credible = credible and timed_characters >= characters / 2
        low_confidence = cue["alignment"]["probability"] < .35
        if low_confidence and trusted and acoustic and _has_severe_word_gap(acoustic):
            credible = False
        credible = credible and _credible_duration(project["language"], text, length)
        if credible and audio is not None and active_thr is not None:
            # NOTE: Text confidence alone can place repeated choruses entirely inside a silent interlude.
            floor = active_thr * (.5 if low_confidence else .05)
            credible = float(np.max(_window_rms(audio, start, end), initial=0.0)) >= floor
        # NOTE: Reserve space for unlocated lines between acoustic anchors.
        if (credible and length >= .02 - 1e-6 and start >= boundary + .02 * (index - previous - 1)
                and end <= project["duration"] - .02 * (len(segments) - index - 1)):
            cue.update(start=start, end=end)
            _apply_word_timing(cue, segment.get("words", []), project["language"], trusted=trusted)
            if cue.get("words"):
                cue["word_timing_source"] = "aligned"
            anchors.append((index, end))
        else:
            cue["alignment"].update(uncertain=True, estimated=True)
            if project["language"] == "zh" or _japanese_line(text, project["language"]):
                cue["alignment"]["word_detail"] = "unavailable"
    anchors.append((len(segments), project["duration"]))
    for (left, start), (right, _) in zip(anchors, anchors[1:]):
        next_cue = result["cues"][right] if right < len(segments) else None
        end = next_cue["start"] if next_cue else project["duration"]
        count = right - left - 1
        for offset in range(count):
            cue = result["cues"][left + offset + 1]
            slot_start = round(start + (end - start) * offset / count, 3)
            slot_end = round(start + (end - start) * (offset + 1) / count, 3)
            _set_estimated_span(cue, slot_start, slot_end, next_cue, audio, active_thr)
    validate(result)
    return result


def _shift_segments(segments, offset):
    """Offset aligned segment and word timestamps back to full-track time."""
    if not offset:
        return segments
    shifted = copy.deepcopy(segments)
    for segment in shifted:
        for item in [segment, *segment.get("words", [])]:
            item.update(
                start=round(float(item["start"]) + offset, 3),
                end=round(float(item["end"]) + offset, 3),
            )
    return shifted


def align_with_retry(model, source, project, audio=None, active_thr=None):
    """Retry collapsed timings with a shorter context and keep the better pass."""
    best, best_score, error = None, None, None
    text = "\n".join(cue_text(c) for c in project["cues"])
    language = project["language"]
    if audio is None and Path(source).is_file():
        import whisper
        audio = whisper.load_audio(str(source))
        active_thr = _audio_activity_threshold(audio)
    lead_offset = _detect_leading_vocal_offset(audio, active_thr)
    clipped_tail = False
    for step, pad_tail in ((ALIGN_OPTIONS["token_step"], False), (100, False), (100, True)):
        if pad_tail and (best is not None or not clipped_tail):
            break
        options = {**ALIGN_OPTIONS, "language": language, "token_step": step}
        if step == ALIGN_OPTIONS["token_step"] and language in ("zh", "ja") and hasattr(model, "num_languages"):
            options["tokenizer"] = _character_tokenizer(model, language)
        # NOTE: Trim multi-second silent intros so Whisper's initial 30s window lands on actual singing.
        clip = audio[round(lead_offset * 16000):] if audio is not None else str(source)
        if pad_tail:
            # NOTE: stable-ts can repeat the preceding token at zero duration when a clip ends mid-phoneme.
            clip = np.pad(clip, (0, round(.4 * 16000)))
        aligned = model.align(clip, text, **options)
        segments = _shift_segments(aligned.to_dict()["segments"], lead_offset) if aligned is not None else None
        if segments is None and lead_offset and not pad_tail:
            aligned = model.align(audio, text, **options)
            segments = aligned.to_dict()["segments"] if aligned is not None else None
        if segments is None:
            continue
        if pad_tail:
            limit = min(project["duration"], len(audio) / 16000)
            if any(item["end"] > limit for seg in segments for item in [seg, *seg.get("words", [])]):
                continue
        if audio is not None:
            segments, _ = repair_leading_outliers(model, source, segments, language, audio, active_thr)
            segments, _ = repair_trailing_outliers(model, source, segments, language, audio, active_thr)
        try:
            draft = apply_alignment(project, segments, audio=audio, active_thr=active_thr)
        except ValueError as caught:
            error = caught
            if audio is not None and segments and segments[-1].get("words"):
                last = segments[-1]["words"][-1]
                clipped_tail |= last["start"] == last["end"] and abs(last["end"] - len(audio) / 16000) <= .02
            continue
        score = (sum(bool(c["alignment"].get("estimated")) for c in draft["cues"]),
                 sum(c["alignment"]["uncertain"] for c in draft["cues"]),
                 sum(not has_detailed_timing(c) for c in draft["cues"]))
        if best_score is None or score < best_score:
            best, best_score = (segments, step), score
        if not score[0] or (len(project["cues"]) >= 12 and score[0] <= max(2, len(project["cues"]) // 20)):
            break
    if best is None:
        raise ValueError("音频与歌词对齐失败，请核对版本或使用听一遍打点") from error
    return best


def _retry_displaced_tail(model, project, segments, draft, missing, audio, active_thr):
    count = len(segments)
    if (active_thr is None or audio is None or count < 6
            or not {count - 1, count - 2} <= missing):
        return None
    rows = draft["cues"]
    for first in range(count - 3, max(2, count - 25), -1):
        previous = rows[first - 3:first]
        if any(row["alignment"]["uncertain"] for row in previous):
            continue
        start = previous[-1]["end"]
        gap = rows[first]["start"] - start
        if gap < 4:
            continue
        energy = _window_rms(audio, start, start + gap)
        if not energy.size or np.mean(energy >= active_thr) < .55:
            continue
        # NOTE: A repeated vocal figure can pull the final lines one chorus late, past the last usable anchor.
        steps = [b["start"] - a["start"] for a, b in zip(previous, previous[1:])]
        width = [sum(c.isalnum() for c in cue_text(row)) for row in rows[first - 3:]]
        if min(width) == 0 or max(width) > 2 * min(width) or max(steps) > 1.3 * min(steps):
            continue
        end = min(project["duration"], start + (count - first + 1) * median(steps))
        if not 1 < end - start <= 30:
            continue
        clip = audio[round(start * 16000):round(end * 16000)]
        query = "\n".join(cue_text(c) for c in rows[first:])
        language = project["language"]
        options = {**ALIGN_OPTIONS, "language": language}
        if language in ("zh", "ja") and hasattr(model, "num_languages"):
            options["tokenizer"] = _character_tokenizer(model, language)
        try:
            aligned = model.align(clip, query, **options)
            if aligned is None:
                return None
            candidate = segments[:first] + _shift_segments(aligned.to_dict()["segments"], start)
            checked = apply_alignment(project, candidate, audio=audio, active_thr=active_thr)
        except ValueError:
            return None
        remaining = {i for i, c in enumerate(checked["cues"]) if c["alignment"].get("estimated")}
        if (remaining < missing and len(missing - remaining) >= 2
                and checked["cues"][first]["start"] - start < min(2., gap / 2)
                and all(rows[i]["alignment"]["uncertain"] or not checked["cues"][i]["alignment"]["uncertain"]
                        for i in range(first, count))):
            return candidate, checked, remaining
        return None


def repair_missing_segments(model, source, project, segments, audio=None, active_thr=None):
    if not segments or not hasattr(model, "align"):
        return segments, 0
    import whisper
    result = copy.deepcopy(segments)
    draft = apply_alignment(project, result, audio=audio, active_thr=active_thr)
    trusted = (project.get("reference") or {}).get("reviewed") is True
    if audio is None and any(cue["alignment"]["uncertain"] for cue in draft["cues"]):
        audio = whisper.load_audio(str(source))
        active_thr = _audio_activity_threshold(audio)
        if active_thr is not None:
            draft = apply_alignment(project, result, audio=audio, active_thr=active_thr)
    missing = {i for i, cue in enumerate(draft["cues"]) if cue["alignment"].get("estimated")}
    initial_count = len(missing)
    retried = _retry_displaced_tail(model, project, result, draft, missing, audio, active_thr)
    if retried is not None:
        result, draft, missing = retried
    index, attempted, seconds = 0, 0, 0
    while index < len(result) and missing:
        if index not in missing:
            index += 1
            continue
        left = index
        while index in missing:
            index += 1
        right = index
        # NOTE: Interpolated times can miss the sung phrase; only acoustic anchors bound the retry.
        start = draft["cues"][left - 1]["end"] if left else 0
        end = draft["cues"][right]["start"] if right < len(result) else project["duration"]
        windows = [(left, right, start, end)]
        gap_limit = LONG_GAP_SECONDS_PER_LINE * (right - left)
        long_gap = right < len(result) and end - start > gap_limit
        if long_gap:
            # NOTE: The next onset can clip the missing phrase after an interlude.
            context_end = draft["cues"][right]["end"]
            windows.insert(0, (left, right + 1, max(start, context_end - gap_limit), context_end))
        if trusted:
            context_left, context_right = max(0, left - 1), min(len(result), right + 2)
            context_start = draft["cues"][context_left - 1]["end"] if context_left else 0
            context_end = draft["cues"][context_right]["start"] if context_right < len(result) else project["duration"]
            tail_span = min(45.0, max(15.0, 4.0 * (context_right - left)))
            if context_end - start > tail_span:
                windows.append((left, context_right, max(start, context_end - tail_span), context_end))
            windows.append((context_left, context_right, context_start, context_end))
        for first, last, start, end in windows:
            if missing.isdisjoint(range(left, right)):
                break
            texts = [cue_text(cue) for cue in project["cues"][first:last]]
            units = [[char for char in text if not char.isspace()] for text in texts]
            if audio is None and end > start:
                audio = whisper.load_audio(str(source))
                active_thr = _audio_activity_threshold(audio)
            start, end = _trim_silent_edges(audio, start, end, active_thr)
            if not .02 <= end - start <= (45 if trusted else 30) or sum(map(len, units)) > 160:
                continue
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
                candidate = result.copy()
                candidate[first:last] = _shift_segments(candidates, start)
                # NOTE: Context helps locate the missing phrase but should move only an anchor clipping it.
                if first < left and candidate[left]["start"] >= result[left - 1]["end"]:
                    candidate[first:left] = result[first:left]
                if last > right:
                    stop = right + int(candidate[right - 1]["end"] > result[right]["start"])
                    candidate[stop:last] = result[stop:last]
                try:
                    checked = apply_alignment(project, candidate, audio=audio, active_thr=active_thr)
                except ValueError:
                    continue
                before, after = draft["cues"], checked["cues"]
                if any(
                    candidate[i] is not result[i] and (
                        ((long_gap or not before[i]["alignment"]["uncertain"]) and after[i]["alignment"]["uncertain"])
                        or after[i]["alignment"]["probability"] < before[i]["alignment"]["probability"]
                        or (before[i].get("words") and not after[i].get("words"))
                        or (long_gap and after[i]["end"] > before[i]["end"])
                    )
                    for i in range(first, last) if i not in missing
                ):
                    continue
                new_missing = {i for i, cue in enumerate(after) if cue["alignment"].get("estimated")}
                if not new_missing < missing:
                    continue
                result, draft, missing = candidate, checked, new_missing
                if missing.isdisjoint(range(left, right)):
                    break
    return result, initial_count - len(missing)


# region Independent vocal lanes
def _refine_lead_entries(segments, flags, vocals, backing, language):
    if vocals is None or len(segments) != flags.count(False):
        return 0
    size = min(len(vocals), len(backing))
    vocals, backing = vocals[:size], backing[:size]
    duration = size / 16000
    mix_rms = _window_rms(vocals, 0., duration)
    backing_rms = _window_rms(backing, 0., duration)
    active = backing_rms >= .015
    if not np.any(active):
        return 0
    # NOTE: The separator normalizes its outputs independently. Backing-dominant frames give the relative gain.
    gain = np.clip(np.percentile(mix_rms[active] / backing_rms[active], 10), .5, 2.)
    lead = vocals - float(gain) * backing
    threshold = _audio_activity_threshold(lead)
    if threshold is None:
        return 0
    refined = 0
    primary = iter(segments)
    for i, harmony in enumerate(flags):
        if harmony:
            continue
        segment = next(primary)
        if not i or not flags[i - 1] or not segment.get("words"):
            continue
        start, end = float(segment["start"]), float(segment["end"])
        if not .6 <= end - start <= 30:
            continue
        onset, _ = _trim_silent_edges(lead, start, end, threshold, min_trim=.35, preroll=0)
        if not .35 <= onset - start <= 2.5 or not _credible_duration(language, segment["text"], end - onset):
            continue
        # NOTE: Only trim a prefix cancelled by the backing stem, not a quiet main vocal.
        mix = _window_rms(vocals, start, onset)
        residual = _window_rms(lead, start, onset)
        if not len(mix) or np.mean((mix >= threshold) & (residual < .2 * mix)) < .8:
            continue
        candidate = copy.deepcopy(segment)
        candidate["start"] = onset
        for word in candidate["words"]:
            word.update(start=max(onset, word["start"]), end=max(onset, word["end"]))
        repaired, _ = repair_instant_words([{"end": onset}, candidate], end)
        words = repaired[1]["words"]
        if not timing_quality(words)["uncertain"] and aligned_words(
            {"start": onset, "end": end, "tokens": [{"text": segment["text"]}]}, words
        ):
            segment.update(start=onset, words=words)
            refined += 1
    return refined


def _align_backing_run(model, audio, threshold, cues, indices, language, start, end, weight):
    span = _detect_gap_vocal_span(audio, start, end, threshold, weight)
    if span is None:
        return {}
    a, b = span
    # NOTE: A preceding held note can bleed into the backing stem across the entire search boundary.
    if (len(indices) == 1 and a == start and b < end - .2
            and np.any(_window_rms(audio, a - .2, a) >= threshold)):
        a = max(a, round(b - max(1.9, weight), 3))
    group = [cues[i] for i in indices]
    cuts = _voiced_cuts(audio, threshold, group, a, b)
    staged = {}
    for i, left, right in zip(indices, cuts, cuts[1:]):
        if not .25 <= right - left <= 30:
            return {}
        try:
            match = _align_line_words(model, audio, threshold, cues[i], language, left, right, anchored=False)
        except RuntimeError:
            return {}
        if not match:
            return {}
        words, quality = match
        onset, offset = words[0]["start"], words[-1]["end"]
        if not _credible_duration(language, strip_harmony_markup(cue_text(cues[i])), offset - onset):
            return {}
        if right - offset <= .8 and right < end - .2:
            words[-1]["end"] = offset = right
        cue = _prepare_harmony_cue(cues[i], onset, offset, quality["probability"], uncertain=False)
        cue.update(words=words, word_timing_source="aligned")
        staged[i] = cue
    return staged


def _align_harmony_runs(model, source, project, primary_cues, harmony_flags, backing=None, audio=None, active_thr=None):
    """Align harmony runs on their independent lane with acoustic vocal-tail disappearance."""
    all_cues = project["cues"]
    overrides = {}
    if not hasattr(model, "align"):
        return overrides
    trusted = (project.get("reference") or {}).get("reviewed") is True
    backing_thr = _audio_activity_threshold(backing)
    attempted = 0

    def ensure_audio():
        nonlocal audio, active_thr
        if audio is None:
            import whisper
            audio = whisper.load_audio(str(source))
            active_thr = _audio_activity_threshold(audio)
        return audio, active_thr

    p_cursor = 0
    idx = 0
    total = len(all_cues)
    last_harmony_end = 0.0
    while idx < total:
        if not harmony_flags[idx]:
            p_cursor += 1
            idx += 1
            continue
        run_start = idx
        while idx < total and harmony_flags[idx]:
            idx += 1
        run_indices = list(range(run_start, idx))
        left_cue = primary_cues[p_cursor - 1] if p_cursor > 0 else None
        right_cue = primary_cues[p_cursor] if p_cursor < len(primary_cues) else None
        gap_start = left_cue["end"] if left_cue is not None else 0.0
        gap_end = right_cue["start"] if right_cue is not None else float(project["duration"])
        free_start = max(gap_start, last_harmony_end)
        texts = [strip_harmony_markup(cue_text(all_cues[i])) for i in run_indices]
        if any(not t or not any(ch.isalnum() for ch in t) for t in texts):
            continue
        weights = [
            max(0.75, min(2.3, 0.16 * max(1, sum(c.isalnum() for c in txt))))
            for txt in texts
        ]
        weight_sum = sum(weights)
        alpha_chars = [ch for t in texts for ch in t if ch.isalpha()]
        lang = (
            "en"
            if project["language"] in ("zh", "ja") and alpha_chars and all(ord(ch) < 128 for ch in alpha_chars)
            else project["language"]
        )

        if (backing_thr is not None and attempted + len(run_indices) <= CHARACTER_REFINE_LIMIT
                and all(len(text) <= 160 for text in texts)):
            attempted += len(run_indices)
            lower = max(last_harmony_end, left_cue["start"] if left_cue else 0.,
                        min(gap_start, round(gap_end - .6 * weight_sum, 3)))
            upper = min(float(project["duration"]), right_cue["end"] if right_cue else gap_end,
                        gap_end + min(3., max(1.5, weight_sum)))
            staged = _align_backing_run(model, backing, backing_thr, all_cues, run_indices, lang,
                                        lower, upper, weight_sum)
            if staged:
                overrides.update(staged)
                last_harmony_end = staged[run_indices[-1]]["end"]
                continue

        # Pass 1: try free inter-cue gap via Whisper alignment, then trim trailing silence.
        if 1.0 <= gap_end - free_start <= 45:
            wav, thr = ensure_audio()
            clip = wav[max(0, round(free_start * 16000)):round(gap_end * 16000)]
            if len(clip) >= 6400:
                try:
                    aligned = model.align(clip, "\n".join(texts), language=lang, **{**ALIGN_OPTIONS, "token_step": 100})
                except (ValueError, RuntimeError):
                    aligned = None
                segs = aligned.to_dict().get("segments", []) if aligned is not None else []
                if len(segs) == len(run_indices):
                    cursor = free_start
                    staged = {}
                    for line_idx, txt, seg in zip(run_indices, texts, segs):
                        words = [w for w in seg.get("words", []) if any(c.isalnum() for c in w.get("word", ""))]
                        prob = sum(w.get("probability", 0) for w in words) / max(1, len(words)) if words else 0.0
                        s = round(float(seg["start"]) + free_start, 3)
                        e = round(min(gap_end, float(seg["end"]) + free_start), 3)
                        if thr is not None and e > s:
                            e = _trim_vocal_tail(wav, s, e, thr)
                        chars = max(1, sum(c.isalnum() for c in txt))
                        if prob >= 0.38 and 0.25 <= e - s <= max(4.8, 0.55 * chars) and s >= cursor and e <= gap_end:
                            staged[line_idx] = _prepare_harmony_cue(
                                all_cues[line_idx], s, e, prob, uncertain=bool(prob < 0.62), segment=seg, offset=free_start
                            )
                            cursor = e
                        else:
                            staged.clear()
                            break
                    if len(staged) == len(run_indices):
                        overrides.update(staged)
                        last_harmony_end = cursor

        # Pass 2: check if right_cue swallowed a sequential call-and-response phrase in the same language.
        if (
            right_cue is not None
            and not (right_cue.get("alignment") or {}).get("estimated")
            and lang == project["language"]
            and not any(i in overrides for i in run_indices)
        ):
            right_text = cue_text(right_cue)
            if any(ch.isalnum() for ch in right_text):
                wav, thr = ensure_audio()
                context_modes = [False]
                if (
                    left_cue is not None
                    and not (left_cue.get("alignment") or {}).get("estimated")
                    and left_cue["start"] >= last_harmony_end - 0.1
                    and float(right_cue["end"]) - float(left_cue["start"]) <= 16.0
                    and any(ch.isalnum() for ch in cue_text(left_cue))
                ):
                    context_modes.append(True)
                for include_left in context_modes:
                    if any(i in overrides for i in run_indices):
                        break
                    win_start = float(left_cue["start"]) if include_left else free_start
                    win_end = float(right_cue["end"])
                    if not 1.5 <= win_end - win_start <= 30.0:
                        continue
                    clip = wav[max(0, round(win_start * 16000)):round(win_end * 16000)]
                    if len(clip) < 12000:
                        continue
                    query_lines = [cue_text(left_cue), *texts, right_text] if include_left else [*texts, right_text]
                    try:
                        joint = model.align(clip, "\n".join(query_lines), language=lang, **{**ALIGN_OPTIONS, "token_step": 100})
                    except (ValueError, RuntimeError):
                        joint = None
                    segs = joint.to_dict().get("segments", []) if joint is not None else []
                    if len(segs) != len(query_lines):
                        continue
                    for seg in segs:
                        for item in [seg, *seg.get("words", [])]:
                            item.update(
                                start=round(float(item["start"]) + win_start, 3),
                                end=round(min(win_end, float(item["end"]) + win_start), 3),
                            )
                    segs, _ = repair_instant_words(segs, win_end)
                    harm_segs = segs[1:-1] if include_left else segs[:-1]
                    r_seg = segs[-1]
                    r_qual = timing_quality(r_seg.get("words", []))
                    r_start, r_end = float(r_seg["start"]), float(r_seg["end"])
                    old_prob = (right_cue.get("alignment") or {}).get("probability", 0.0)
                    r_ok = (
                        r_qual["probability"] >= min(0.55, max(0.35, old_prob - 0.15))
                        and r_start >= right_cue["start"] + 0.15
                        and _credible_duration(lang, right_text, r_end - r_start)
                    )
                    if not r_ok:
                        continue
                    min_cursor = max(last_harmony_end, float(left_cue["start"]) + 0.2 if left_cue else 0.0)
                    cursor = max(min_cursor, free_start if not include_left else min(free_start, float(harm_segs[0]["start"])))
                    staged = {}
                    min_harm_prob = 0.15 if trusted else 0.35
                    for line_idx, txt, seg in zip(run_indices, texts, harm_segs):
                        words = [w for w in seg.get("words", []) if any(c.isalnum() for c in w.get("word", ""))]
                        prob = sum(w.get("probability", 0) for w in words) / max(1, len(words)) if words else 0.0
                        s, e = float(seg["start"]), float(seg["end"])
                        if thr is not None and e > s:
                            e = min(r_start, _trim_vocal_tail(wav, s, e, thr))
                        chars = max(1, sum(c.isalnum() for c in txt))
                        has_vocal = thr is not None and float(np.max(_window_rms(wav, s, e), initial=0.0)) >= thr
                        released_lead = (
                            r_start >= right_cue["start"] + 0.35
                            and r_qual["probability"] >= min(0.55, max(0.38, old_prob - 0.10))
                            and ((trusted and prob >= 0.02) or has_vocal)
                        )
                        if (prob >= min_harm_prob or released_lead) and 0.25 <= e - s <= max(4.8, 0.55 * chars) and s >= cursor and e <= r_start:
                            staged[line_idx] = _prepare_harmony_cue(
                                all_cues[line_idx], s, e, prob, uncertain=bool(prob < 0.55), segment=seg
                            )
                            cursor = e
                        else:
                            staged.clear()
                            break
                    if len(staged) == len(run_indices):
                        overrides.update(staged)
                        last_harmony_end = cursor

        # Pass 3: detect vocal energy endpoint in free interlude gaps (e.g. non-Whisper chants like Swahili).
        if not any(i in overrides for i in run_indices) and 1.0 <= gap_end - free_start <= 45:
            wav, thr = ensure_audio()
            if thr is not None:
                detected = _detect_gap_vocal_span(wav, free_start, gap_end, thr, weight_sum)
                if detected is not None and detected[1] - detected[0] >= 0.35 * len(run_indices):
                    v_start, v_end = detected
                    cursor = v_start
                    for offset, (line_idx, w) in enumerate(zip(run_indices, weights)):
                        piece = (v_end - v_start) * (w / weight_sum)
                        s = round(cursor, 3)
                        e = round(v_end if offset == len(run_indices) - 1 else min(v_end, s + piece), 3)
                        if e > s:
                            overrides[line_idx] = _prepare_harmony_cue(all_cues[line_idx], s, e, 0.0, uncertain=True)
                            cursor = e
                    last_harmony_end = cursor

        # Pass 4: align simultaneous overlapping harmony underneath left_cue with exact vocal-tail cutoff.
        if (
            not any(i in overrides for i in run_indices)
            and left_cue is not None
            and gap_end - free_start < 1.2
            and left_cue["end"] - left_cue["start"] >= 1.2
        ):
            wav, thr = ensure_audio()
            if thr is not None:
                lead_pad = min(0.6, (left_cue["end"] - left_cue["start"]) * 0.25)
                min_start = max(last_harmony_end, round(left_cue["start"] + lead_pad, 3))
                breath = 0.04 if right_cue is not None and gap_end - left_cue["end"] >= 0.12 else 0.0
                max_end = round(min(float(project["duration"]), gap_end - breath), 3)
                if max_end - min_start >= 0.5 * len(run_indices) and float(np.max(_window_rms(wav, min_start, max_end), initial=0.0)) >= thr:
                    clip = wav[max(0, round(min_start * 16000)):round(max_end * 16000)]
                    matched_whisper = False
                    if len(clip) >= 8000:
                        try:
                            ov_align = model.align(clip, "\n".join(texts), language=lang, **{**ALIGN_OPTIONS, "token_step": 100})
                        except (ValueError, RuntimeError):
                            ov_align = None
                        segs = ov_align.to_dict().get("segments", []) if ov_align is not None else []
                        if len(segs) == len(run_indices):
                            cursor = min_start
                            staged = {}
                            for line_idx, txt, seg in zip(run_indices, texts, segs):
                                words = [w for w in seg.get("words", []) if any(c.isalnum() for c in w.get("word", ""))]
                                prob = sum(w.get("probability", 0) for w in words) / max(1, len(words)) if words else 0.0
                                s = round(float(seg["start"]) + min_start, 3)
                                e = _trim_vocal_tail(wav, s, round(min(max_end, float(seg["end"]) + min_start), 3), thr)
                                chars = max(1, sum(c.isalnum() for c in txt))
                                if prob >= 0.42 and 0.3 <= e - s <= max(4.5, 0.55 * chars) and s >= cursor and e <= max_end:
                                    staged[line_idx] = _prepare_harmony_cue(
                                        all_cues[line_idx], s, e, prob, uncertain=bool(prob < 0.62), segment=seg, offset=min_start
                                    )
                                    cursor = e
                                else:
                                    staged.clear()
                                    break
                            if len(staged) == len(run_indices):
                                overrides.update(staged)
                                last_harmony_end = cursor
                                matched_whisper = True
                    if not matched_whisper:
                        h_end = _detect_tail_cutoff(wav, float(left_cue["end"]), min_start, max_end, thr)
                        h_start = max(min_start, round(h_end - weight_sum, 3))
                        if h_end - h_start >= 0.3 * len(run_indices):
                            cursor = h_start
                            for offset, (line_idx, w) in enumerate(zip(run_indices, weights)):
                                piece = (h_end - h_start) * (w / weight_sum)
                                s = round(cursor, 3)
                                e = round(h_end if offset == len(run_indices) - 1 else min(h_end, s + piece), 3)
                                if e > s:
                                    overrides[line_idx] = _prepare_harmony_cue(all_cues[line_idx], s, e, 0.0, uncertain=True)
                                    cursor = e
                            last_harmony_end = cursor
    return overrides
# endregion


def _window_rms(audio, start, end, hop=0.04):
    """Compute 40ms frame RMS envelope on 16kHz mono vocal audio."""
    first = max(0, round(start * 16000))
    last = min(len(audio), max(first, round(end * 16000)))
    step = max(1, round(hop * 16000))
    count = (last - first) // step
    if count <= 0:
        clip = audio[first:last]
        val = float(np.sqrt(np.mean(np.square(clip, dtype=np.float64)))) if len(clip) else 0.0
        return np.array([val], dtype=np.float32) if len(clip) else np.empty(0, dtype=np.float32)
    frames = audio[first:first + count * step].reshape(count, step)
    return np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1)).astype(np.float32)


def _audio_activity_threshold(audio):
    """Derive adaptive vocal-activity RMS threshold from separated vocals, or None if silent."""
    if audio is None or len(audio) < 640 or float(np.max(np.abs(audio))) <= 1e-4:
        return None
    rms = _window_rms(audio, 0.0, len(audio) / 16000.0)
    nonzero = rms[rms > 0.004]
    if not len(nonzero):
        return None
    return max(0.015, min(0.038, float(np.percentile(nonzero, 75)) * 0.33))


def _detect_leading_vocal_offset(audio, active_thr, min_silence=2.0, preroll=0.35, hop=0.04):
    """Find pre-rolled first vocal onset offset when an intro has multi-second silence."""
    if audio is None or active_thr is None:
        return 0.0
    duration = len(audio) / 16000.0
    rms = _window_rms(audio, 0.0, duration, hop=hop)
    if len(rms) < 5:
        return 0.0
    onset_idx = next(
        (i for i in range(len(rms) - 4) if int(np.sum(rms[i:i + 5] >= active_thr)) >= 3),
        None,
    )
    if onset_idx is None:
        active = np.flatnonzero(rms >= active_thr)
        onset_idx = int(active[0]) if len(active) else None
    if onset_idx is None:
        return 0.0
    onset = onset_idx * hop
    if onset < min_silence:
        return 0.0
    offset = round(max(0.0, onset - preroll), 3)
    return offset if duration - offset >= 1.0 else 0.0


def _trim_silent_edges(audio, start, end, active_thr, min_trim=1.5, preroll=0.35, postroll=0.25, hop=0.04):
    """Shrink a retry window across long leading or trailing silence while preserving active vocals."""
    if audio is None or active_thr is None or end - start <= min_trim:
        return start, end
    rms = _window_rms(audio, start, end, hop=hop)
    active = np.flatnonzero(rms >= active_thr)
    if not len(active):
        return start, end
    min_hits = min(3, len(active))
    onset_idx = next(
        (int(i) for i in active if int(np.sum(rms[int(i):min(len(rms), int(i) + 5)] >= active_thr)) >= min_hits),
        int(active[0]),
    )
    cand_start = round(max(start, start + onset_idx * hop - preroll), 3)
    cand_end = round(min(end, start + (int(active[-1]) + 1) * hop + postroll), 3)
    new_start = cand_start if cand_start - start >= min_trim else start
    new_end = cand_end if end - cand_end >= min_trim else end
    return (new_start, new_end) if new_end - new_start >= 0.2 else (start, end)


def _trim_vocal_tail(audio, start, end, active_thr, min_len=0.32, hop=0.04):
    """Trim trailing silent frames so a harmony cue disappears right when singing stops."""
    if active_thr is None or end - start <= min_len:
        return round(end, 3)
    rms = _window_rms(audio, start, end, hop=hop)
    active = np.flatnonzero(rms >= active_thr)
    if not len(active):
        return round(end, 3)
    trimmed = start + (int(active[-1]) + 1) * hop
    return round(min(end, max(start + min_len, trimmed)), 3)


def _detect_gap_vocal_span(audio, gap_start, gap_end, active_thr, weight_sum, hop=0.04):
    """Locate a contiguous singing burst inside an inter-cue gap for unaligned harmony chants."""
    search_end = min(gap_end, gap_start + max(6.0, weight_sum * 2.5))
    rms = _window_rms(audio, gap_start, search_end, hop=hop)
    if len(rms) < 4:
        return None
    max_onset_frame = max(1, round(min(2.5, search_end - gap_start) / hop))
    onset = None
    for i in range(min(len(rms) - 1, max_onset_frame)):
        if rms[i] >= active_thr and rms[i + 1] >= active_thr:
            onset = i
            break
    if onset is None:
        return None
    max_frames = max(6, round(max(4.5, weight_sum * 2.4) / hop))
    last_active = onset + 1
    quiet_run = 0
    for j in range(onset + 2, min(len(rms), onset + max_frames)):
        if rms[j] >= active_thr:
            last_active = j
            quiet_run = 0
        else:
            quiet_run += 1
            # NOTE: Stop at the first >=240ms silence valley so subsequent vocal phrases are not merged.
            if quiet_run >= 6:
                break
    v_start = round(gap_start + onset * hop, 3)
    v_end = round(min(gap_end - (0.04 if gap_end - gap_start > 0.5 else 0.0), gap_start + (last_active + 1) * hop), 3)
    return (v_start, v_end) if v_end > v_start + 0.25 else None


def _detect_tail_cutoff(audio, left_end, min_start, max_end, active_thr, hop=0.04):
    """Find exact disappearance time of a simultaneous harmony continuing up to or slightly past left_end."""
    if max_end > left_end + hop:
        tail_rms = _window_rms(audio, left_end, max_end, hop=hop)
        if len(tail_rms) and tail_rms[0] >= active_thr:
            last_active = 0
            quiet_run = 0
            for i in range(1, len(tail_rms)):
                if tail_rms[i] >= active_thr:
                    last_active = i
                    quiet_run = 0
                else:
                    quiet_run += 1
                    if quiet_run >= 4:
                        break
            return round(min(max_end, left_end + (last_active + 1) * hop), 3)
    return _trim_vocal_tail(audio, min_start, min(max_end, left_end), active_thr, hop=hop)


# region Local lyric timing
def _restore_markup(words, visible, text):
    if words and visible != text:
        offset = visible.rindex(text)
        words[0]["text"] = visible[:offset] + words[0]["text"]
        words[-1]["text"] += visible[offset + len(text):]


def _align_line_words(model, audio, active_thr, cue, language, start, end, *, anchored):
    visible = cue_text(cue)
    text = strip_harmony_markup(visible) if is_harmony_cue(cue) else visible
    units = "".join(text.split())
    if active_thr is None or not any(c.isalnum() for c in units):
        return None
    clip = audio[round(start * 16000):round(end * 16000)]
    if len(clip) < 320 or not np.any(_window_rms(audio, start, end) >= active_thr):
        return None
    chinese = language == "zh" and any("\u3400" <= c <= "\u9fff" for c in units)
    japanese = _japanese_line(text, language)
    if japanese:
        language = "ja"
        queries = [(_japanese_tokens(model, units), False)]
    elif chinese:
        queries = [("\n".join(units), True), (" ".join(units), False)]
    else:
        queries = [(text, False)]
    minimum = TRUSTED_LYRIC_PROBABILITY if anchored else .35
    for query, split in queries:
        try:
            words = _line_words(model, clip, query, language, start, split)
        except ValueError:
            continue
        if not words or ((chinese or japanese) and not character_timing_ready(text, words)):
            continue
        local = [{"end": start}, {"start": start, "end": end, "words": words}]
        repaired, _ = repair_instant_words(local, end, minimum)
        words = repaired[1]["words"]
        quality = timing_quality(words, minimum)
        if quality["uncertain"] or not 0 <= quality["probability"] <= 1:
            continue
        timed = aligned_words({"tokens": [{"text": text}], "start": start, "end": end}, words)
        if not timed:
            continue
        voiced = [w for w in timed if any(c.isalnum() for c in w["text"])]
        audible = [np.any(_window_rms(audio, w["start"], w["end"]) >= active_thr) for w in voiced]
        if japanese:
            # NOTE: A short sokuon can be a silent closure between two voiced syllables.
            for i in range(1, len(voiced) - 1):
                w = voiced[i]
                if (w["text"].strip() in ("っ", "ッ") and audible[i - 1] and audible[i + 1]
                        and voiced[i + 1]["start"] - voiced[i - 1]["end"] <= .25):
                    audible[i] = True
        if sum(audible) < len(voiced) / 2 or (quality["probability"] < .35 and not all(audible)):
            continue
        _restore_markup(timed, visible, text)
        return timed, quality
    return None


def _voiced_cuts(audio, active_thr, group, start, end):
    if len(group) == 1:
        return [start, end]
    hop = .04
    active = np.flatnonzero(_window_rms(audio, start, end, hop) >= active_thr)
    if len(active) < 2 * len(group):
        return []
    weights = [max(1, sum(c.isalnum() for c in cue_text(item))) for item in group]
    # NOTE: Split by voiced frames so instrumental gaps do not consume a lyric's share.
    cuts = [start]
    for fraction in np.cumsum(weights)[:-1] / sum(weights):
        pos = min(len(active) - 1, max(1, round(len(active) * fraction)))
        midpoint = (int(active[pos - 1]) + 1 + int(active[pos])) / 2
        cut = round(start + midpoint * hop, 3)
        if cut <= cuts[-1] or cut >= end:
            return []
        cuts.append(cut)
    return [*cuts, end]


def _internal_gap(words):
    return max((b["start"] - a["end"] for a, b in zip(words, words[1:])), default=0.)


def _repeated_run(words):
    if len(words) < 6 or _internal_gap(words) <= 1:
        return False
    counts = Counter(w["text"].strip() for w in words)
    return max(counts.values()) > len(words) / 2


def _recheck_compressed(model, cues, language, audio, active_thr):
    if language not in ("zh", "en") or not hasattr(model, "align"):
        return 0
    targets = set()
    for i, cue in enumerate(cues):
        flags = cue.get("alignment") or {}
        words = cue.get("words") or []
        if (flags.get("source") != "hypersync" or flags.get("uncertain")
                or _japanese_line(cue_text(cue), language) or len(words) < 2):
            continue
        clipped = sum(w["end"] - w["start"] <= .04 for w in words)
        if clipped >= 2 or _internal_gap(words) > .45:
            targets.add(i)
    repaired = 0
    covered = -1
    seconds = 0
    for index in sorted(targets):
        if index <= covered:
            continue
        first, stop = max(0, index - 4), min(len(cues), index + 5)
        start = max(0., cues[first]["start"] - .45)
        end = min(len(audio) / 16000, cues[stop - 1]["end"] + .45)
        if not 1 <= end - start <= 27 or seconds + end - start > 120:
            continue
        covered = stop - 1
        seconds += end - start
        text = "\n".join(cue_text(c) for c in cues[first:stop])
        options = {**ALIGN_OPTIONS, "language": language}
        if language == "zh" and hasattr(model, "num_languages"):
            options["tokenizer"] = _character_tokenizer(model, language)
        try:
            aligned = model.align(audio[round(start * 16000):round(end * 16000)], text, **options)
            if aligned is None:
                continue
            segments = _shift_segments(aligned.to_dict()["segments"], start)
        except (ValueError, RuntimeError):
            continue
        if len(segments) != stop - first:
            continue
        for i in range(index, stop):
            if i not in targets:
                continue
            cue = cues[i]
            raw = segments[i - first].get("words", [])
            quality = timing_quality(raw, .8 if language == "zh" else .5)
            if quality["uncertain"] or not quality["probability"] <= 1:
                continue
            left = cues[i - 1]["end"] if i else 0.
            right = cues[i + 1]["start"] if i + 1 < len(cues) else end
            words = aligned_words({**cue, "start": max(left, start), "end": min(right, end)}, raw)
            if not words or len(words) != len(cue["words"]) or _internal_gap(words) > .45:
                continue
            if (any(w["end"] - w["start"] <= .04 for w in words)
                    or not _credible_duration(language, cue_text(cue), words[-1]["end"] - words[0]["start"])):
                continue
            anchors = sum(abs(a["start"] - b["start"]) <= .2 for a, b in zip(words, cue["words"]))
            if anchors * 2 < len(words) or not all(
                    np.any(_window_rms(audio, w["start"], w["end"]) >= active_thr) for w in words):
                continue
            cue.update(start=words[0]["start"], end=words[-1]["end"], words=words, alignment=quality)
            repaired += 1
    return repaired


def _supplement_timing(model, source, cues, language, duration, audio=None, active_thr=None):
    if not hasattr(model, "align"):
        return 0
    recovered = attempted = seconds = 0
    index = 0
    while index < len(cues) and attempted < CHARACTER_REFINE_LIMIT:
        first = index
        cue = cues[first]
        flags = cue.get("alignment") or {}
        index += 1
        if not (flags.get("uncertain") or flags.get("estimated") or flags.get("word_detail") == "unavailable"):
            continue
        if flags.get("source") == "hypersync" and _repeated_run(cue.get("words", [])):
            continue
        if audio is None:
            import whisper
            audio = whisper.load_audio(str(source))
            active_thr = _audio_activity_threshold(audio)
        if active_thr is None:
            break
        estimated = flags.get("estimated")
        if estimated:
            while index < len(cues) and cues[index]["alignment"].get("estimated"):
                index += 1
        left = cues[first - 1] if first else None
        right = cues[index] if index < len(cues) else None
        lower = left["end"] if left else 0.
        upper = right["start"] if right else duration
        anchored = all(c and not (c.get("alignment") or {}).get("uncertain") for c in (left, right))
        if estimated:
            start, end = lower, upper
        elif flags.get("uncertain"):
            start, end = max(lower, cue["start"] - .75), min(upper, cue["end"] + .75)
        else:
            start, end = cue["start"], cue["end"]
            if _japanese_line(cue_text(cue), language):
                anchored = anchored or flags.get("probability", 0) >= .35
                end = min(upper, end + .4)
        group = cues[first:index]
        cuts = _voiced_cuts(audio, active_thr, group, start, end)
        for item, a, b in zip(group, cuts, cuts[1:]):
            a, b = _trim_silent_edges(audio, a, b, active_thr, min_trim=.3, preroll=.12, postroll=.12)
            if not .18 <= b - a <= 30 or len(cue_text(item)) > 160:
                continue
            if attempted >= CHARACTER_REFINE_LIMIT or seconds + b - a > CHARACTER_REFINE_SECONDS:
                break
            seconds += b - a
            attempted += 1
            match = _align_line_words(model, audio, active_thr, item, language, a, b, anchored=anchored)
            if not match:
                continue
            words, quality = match
            if (flags.get("source") == "hypersync" and not flags.get("uncertain")
                    and _internal_gap(item.get("words", [])) < .45):
                merged = _fill_synced_words(item, {**item, "words": words, "alignment": quality})
                if merged is not item:
                    item.update(merged)
                    recovered += 1
                continue
            if (item.get("words") and flags.get("word_detail") != "unavailable"
                    and quality["probability"] < flags.get("probability", 0)):
                continue
            if flags.get("uncertain"):
                onset, offset = words[0]["start"], words[-1]["end"]
                if not _credible_duration(language, cue_text(item), offset - onset):
                    continue
                item.update(start=onset, end=offset)
            elif words[-1]["end"] > item["end"]:
                if not np.any(_window_rms(audio, item["end"], words[-1]["end"]) >= active_thr):
                    continue
                item["end"] = words[-1]["end"]
            item.update(words=words, word_timing_source="aligned", alignment=quality)
            recovered += 1
        if estimated and any(not item["alignment"].get("estimated") for item in group):
            for item, a, b in zip(group, cuts, cuts[1:]):
                if item["alignment"].get("estimated"):
                    _set_estimated_span(item, a, b, right, audio, active_thr)
    return recovered
# endregion


def _prepare_harmony_cue(template, start, end, prob, *, uncertain, segment=None, offset=0.):
    """Build an aligned harmony cue while keeping automatic lead-singer gender unassigned."""
    cue_copy = copy.deepcopy(template)
    for field in ("words", "timing_blocks", "word_timing_source"):
        cue_copy.pop(field, None)
    if cue_copy.get("role_source") != "manual":
        for field in ("role", "role_source", "role_score", "singer_id", "singer_score"):
            cue_copy.pop(field, None)
    cue_copy.update(
        start=round(start, 3),
        end=round(end, 3),
        reviewed=False,
        alignment={"uncertain": bool(uncertain), "probability": round(float(prob), 3)},
    )
    if segment and not uncertain:
        raw = _shift_segments([segment], offset)[0].get("words", [])
        visible = cue_text(template)
        text = strip_harmony_markup(visible)
        if character_timing_ready(text, raw) and not timing_quality(raw)["uncertain"]:
            words = aligned_words({**cue_copy, "tokens": [{"text": text}]}, raw)
            if words:
                _restore_markup(words, visible, text)
                cue_copy.update(words=words, word_timing_source="aligned")
    return cue_copy


def align_project_cues(model, source, project, *, harmony_source=None, device=None):
    """Align regular and backing vocals on independent timelines."""
    trusted = (project.get("reference") or {}).get("reviewed") is True
    minimum_probability = TRUSTED_LYRIC_PROBABILITY if trusted else .35
    harmony_flags = [is_harmony_cue(cue) for cue in project["cues"]]
    audio, active_thr = None, None
    if (model is None or hasattr(model, "align")) and Path(str(source)).is_file():
        import whisper
        audio = whisper.load_audio(str(source))
        active_thr = _audio_activity_threshold(audio)

    mixed = any(harmony_flags) and not all(harmony_flags)
    primary = project
    if mixed:
        primary = {**project, "cues": [c for c, harmony in zip(project["cues"], harmony_flags) if not harmony]}
    elif harmony_flags and all(harmony_flags):
        primary = copy.deepcopy(project)
        for cue in primary["cues"]:
            text = strip_harmony_markup(cue_text(cue))
            if text:
                cue["tokens"] = [{"text": text, "ruby": ""}]
    backing = None
    if mixed and harmony_source is not None and hasattr(model, "align"):
        import whisper
        try:
            backing = whisper.load_audio(str(harmony_source))
            if audio is not None and abs(len(backing) - len(audio)) > 4000:
                backing = None
        except (OSError, RuntimeError):
            backing = None
    result = None
    if audio is not None and active_thr and not all(harmony_flags) and singing_region(primary):
        from .singing import align_singing, dense_lyrics

        result = align_singing(primary, source, getattr(model, "device", device))
    if result is None:
        if model is None:
            raise ValueError("HyperSync 无法可靠对齐本段，请准备 Whisper 后重试。")
        segments, step = align_with_retry(model, source, primary, audio, active_thr)
        segments, recovered = repair_missing_segments(model, source, primary, segments, audio, active_thr)
        lead_repairs = repairs = 0
        if recovered or audio is None:
            segments, lead_repairs = repair_leading_outliers(model, source, segments, project["language"], audio, active_thr)
            segments, repairs = repair_trailing_outliers(model, source, segments, project["language"], audio, active_thr)
        segments, _ = repair_instant_words(segments, primary["duration"], minimum_probability=minimum_probability)
        segments, refined = refine_character_segments(model, source, segments, project["language"], minimum_probability,
                                                      audio=audio)
        entries = 0
        if backing is not None:
            entries = _refine_lead_entries(segments, harmony_flags, audio, backing, project["language"])
        result = apply_alignment(primary, segments, audio=audio, active_thr=active_thr)
        engine = "stable-ts"
    else:
        step = lead_repairs = repairs = recovered = refined = entries = 0
        engine = "hypersync"
        for cue in result["cues"]:
            a, b = cue["start"], cue["end"]
            if (not _credible_duration(primary["language"], cue_text(cue), b - a)
                    or _repeated_run(cue["words"])
                    or float(np.max(_window_rms(audio, a, b), initial=0.)) < active_thr * .5):
                cue["alignment"]["uncertain"] = True
            if not has_detailed_timing(cue):
                cue["alignment"]["word_detail"] = "unavailable"
    supplemented = _supplement_timing(model, source, result["cues"], project["language"], project["duration"],
                                      audio, active_thr)
    if engine == "hypersync" and dense_lyrics(primary):
        supplemented += _recheck_compressed(model, result["cues"], project["language"], audio, active_thr)
    if mixed:
        overrides = _align_harmony_runs(model, source, project, result["cues"], harmony_flags, backing, audio, active_thr)
        result["cues"] = place_harmony_cues_in_gaps(
            result["cues"], project["cues"], harmony_flags, project["duration"], project["language"],
            aligned_overrides=overrides,
        )
    elif all(harmony_flags):
        for cue, original in zip(result["cues"], project["cues"]):
            _restore_markup(cue.get("words"), cue_text(original), cue_text(cue))
            cue["tokens"] = copy.deepcopy(original["tokens"])
            if (cue.get("alignment") or {}).get("estimated"):
                chars = max(1, sum(c.isalnum() for c in strip_harmony_markup(cue_text(cue))))
                max_len = max(0.6, min(2.2, 0.18 * chars))
                cue["end"] = round(max(cue["start"] + 0.02, min(cue["end"], cue["start"] + max_len)), 3)
    if model is None:
        refine_readings(None, result["cues"], project["language"], None)
    elif mixed:
        refine_readings(model, [c for c in result["cues"] if not is_harmony_cue(c)], project["language"], audio)
        refine_readings(model, [c for c in result["cues"] if is_harmony_cue(c)], project["language"], backing)
    else:
        refine_readings(model, result["cues"], project["language"], audio)
    validate(result)
    return result, {
        "method": engine,
        "token_step": step,
        "minimum_probability": minimum_probability,
        "lead_repairs": lead_repairs,
        "tail_repairs": repairs,
        "missing_repairs": recovered,
        "character_refined": refined,
        "second_pass_repaired": supplemented,
        "harmony_isolated": sum(harmony_flags),
        "lead_entries_refined": entries,
        "harmony_words_aligned": sum(bool(c.get("words")) for c in result["cues"] if is_harmony_cue(c)),
    }


def align_audio(source, project_path, target, *, words_only=False, harmony_source=None):
    """Align provided lyrics in the isolated inference process."""
    import stable_whisper
    from ..media.separate import select_device
    project = load_project(project_path)
    device, fallback = select_device()
    generator = project.get("generator")
    model_name = project.get("transcription_model") or (generator.get("model", "turbo") if isinstance(generator, dict) else "turbo")
    if model_name not in ("small", "turbo", "large-v3"):
        raise ValueError("不支持的歌词对齐模型")
    standalone = (not words_only and singing_region(project) and hypersync_directory() is not None
                  and not whisper_model_cached(project))
    model = None
    if not standalone:
        weight_path, digest = prepare_model(model_name)
        model = _load_timing_model(model_name, weight_path, device)
    if words_only:
        import whisper
        cue, = project["cues"]
        audio = whisper.load_audio(str(source))
        active_thr = _audio_activity_threshold(audio)
        start, end = _trim_silent_edges(audio, cue["start"], cue["end"], active_thr, min_trim=.3, preroll=.12, postroll=.12)
        match = _align_line_words(model, audio, active_thr, cue, project["language"], start, end, anchored=True)
        if match is None:
            raise ValueError("本句逐字时间不可靠")
        cue["words"], cue["alignment"] = match
        cue["word_timing_source"] = "aligned"
        refine_readings(model, [cue], project["language"], audio)
        save_project(target, project)
        return
    started = time.perf_counter()
    result, stats = align_project_cues(model, source, project, harmony_source=harmony_source, device=device)
    settings = {}
    if model is not None:
        settings = {"version": stable_whisper.__version__, "model": model_name,
                    "model_sha256": digest, "q_levels": 100, "k_size": 3}
    if stats["method"] == "hypersync":
        settings = {"model": "HyperSync-420M v4", **({"whisper": settings} if settings else {})}
    result["alignment"] = {**settings, "device": device.type, "fallback_reason": fallback, **stats,
                           "trusted_master": (project.get("reference") or {}).get("reviewed") is True,
                           "seconds": round(time.perf_counter() - started, 3)}
    save_project(target, result)


def _align_region(project, folder, runner, progress, *, source, separated, words_only=False, harmony_source=None):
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
        progress("正在已确认的句内逐字打点…" if words_only else "正在对齐歌词，并按前后句补打待核对的歌词…")
        request, target = work / "request.json", work / "aligned.json"
        save_project(request, project)
        command = alignment_command(source, request, target)
        if harmony_source is not None:
            command.extend(["--harmony-source", str(harmony_source)])
        if words_only:
            command.append("--words-only")
        runner.run(command, env=media_environment())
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
        run = []
        def conflict(other, run_has_harmony=False):
            if run_has_harmony:
                return is_harmony_cue(other)
            if is_harmony_cue(other):
                return False
            return singer in ("lead", "duet") or other.get("role", "lead") in ("lead", "duet", singer)
        def finish():
            if not run:
                return
            has_harm = any(is_harmony_cue(cues[idx]) for idx in run)
            all_harm = all(is_harmony_cue(cues[idx]) for idx in run)
            if all_harm:
                before = max(
                    (c["end"] if is_harmony_cue(c) else c["start"] for i, c in enumerate(cues) if i < run[0]),
                    default=0,
                )
                after = min(
                    (c["start"] if is_harmony_cue(c) else max(c["end"], cues[run[-1]]["end"])
                     for i, c in enumerate(cues) if i > run[-1]),
                    default=project["duration"],
                )
                start = max(before, cues[run[0]]["start"] - 2.5) if indices is not None else before
                end = min(after, cues[run[-1]]["end"] + 1.5) if indices is not None else after
            else:
                preceding = max(((i, c) for i, c in enumerate(cues) if i < run[0] and conflict(c, has_harm)),
                                key=lambda item: item[1]["end"], default=None)
                following = min(((i, c) for i, c in enumerate(cues) if i > run[-1] and conflict(c, has_harm)),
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
                if run and (i > run[-1] + 1 and is_harmony_cue(cue) or (indices is not None and is_harmony_cue(cue) != is_harmony_cue(cues[run[-1]]))):
                    finish()
                run.append(i)
            elif conflict(cue, any(is_harmony_cue(cues[idx]) for idx in run)):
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


def _backing_tracks(project, folder, work, runner, progress, separate_source, *, words_only):
    from ..core.models import sha256
    from ..media.production import stem_paths

    paths = stem_paths(project, folder)
    if "harmony" in paths or (words_only and not separate_source):
        return paths.get("harmony"), None
    try:
        source, kind = alignment_source(project, folder, "lead")
    except ValueError:
        return None, None
    if kind == "source" and not separate_source:
        return None, None
    for name, _, size, digest in CATALOG["karaoke"]["files"]:
        weight = model_path(name)
        if not weight.is_file() or weight.stat().st_size != size or sha256(weight, runner.check) != digest:
            return None, None
    progress("正在临时分离和声，用于独立打点…")
    mode = "backing" if kind == "vocals" else "all"
    try:
        runner.run(separator_command(source, work, mode, split_harmony=True), env=media_environment())
    except RuntimeError:
        progress("和声分离未完成，继续使用完整人声打点…")
        return None, None
    backing = work / "harmony.wav"
    vocals = work / "vocals.wav"
    return backing if backing.is_file() else None, vocals if vocals.is_file() else None


# region Project tempo
def _onset_bpm(onsets, fps):
    if len(onsets) < 4 * fps or not np.isfinite(onsets).all():
        return None
    pulse = np.convolve(onsets, [1., 2., 1.], mode="same")
    if pulse.sum() < 8 * pulse.max():
        return None
    pulse -= pulse.mean()
    power = np.dot(pulse, pulse)
    if power < 1e-8:
        return None
    correlation = np.correlate(pulse, pulse, mode="full")[len(pulse) - 1:] / power
    bpms = np.linspace(40, 240, 2001)
    lags = 60 * fps * np.arange(1, 7)[:, None] / bpms
    peaks = np.interp(lags, np.arange(len(correlation)), correlation, right=0)
    support = np.average(peaks, axis=0, weights=(2, 1, 1, 1, 1, 1))
    octave_prior = np.exp(-.2 * np.log2(bpms / 145) ** 2)
    best = np.argmax(support * octave_prior)
    return round(float(bpms[best]), 1) if support[best] >= .12 else None


def _audio_bpm(path, runner):
    import soundfile as sf

    with sf.SoundFile(path) as audio:
        rate = audio.samplerate
        if not 8000 <= rate <= 96000 or audio.channels > 2:
            return None
        frames = min(len(audio), rate * 60)
        audio.seek((len(audio) - frames) // 2)
        hop = round(rate / 100)
        window = np.hanning(2 * hop).astype("float32")
        onsets = []
        for block in audio.blocks(blocksize=502 * hop, overlap=2 * hop, frames=frames, dtype="float32", always_2d=True):
            runner.check()
            if len(block) < 3 * hop:
                break
            windows = np.lib.stride_tricks.sliding_window_view(block.mean(axis=1), len(window))[::hop]
            spectrum = np.log1p(np.abs(np.fft.rfft(windows * window)))
            onsets.extend(np.maximum(np.diff(spectrum, axis=0), 0).mean(axis=1))
        return _onset_bpm(onsets, rate / hop)


def detect_project_bpm(project, folder, runner, progress):
    from ..media.production import _project_structure, stem_paths

    if project.get("bpm") is not None:
        return
    runner.check()
    progress("正在估算原曲拍速…")
    try:
        # NOTE: First and last grid entries are the file boundaries, not detected beats.
        beats = (_project_structure(project) or {}).get("beats", [])[1:-1]
        if len(beats) >= 3:
            intervals = np.diff(beats)
            spacing = median(intervals)
            if .25 <= spacing <= 1.5 and np.all(intervals > 0):
                project["bpm"] = round(60 / float(spacing), 1)
                return
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        pass
    try:
        stems = {"source": "review.wav", **project.get("stems", {})}
        paths = stem_paths({**project, "stems": stems}, folder)
        track = paths.get("instrumental") or paths.get("source") or paths.get("processed")
        bpm = _audio_bpm(track, runner) if track else None
    except (OSError, RuntimeError, TypeError, ValueError):
        bpm = None
    runner.check()
    if bpm is not None:
        project["bpm"] = bpm
# endregion


def get_confirmed_line(project, indices, role):
    if (role is not None or not isinstance(indices, list) or len(indices) != 1
            or type(indices[0]) is not int or not 0 <= indices[0] < len(project["cues"])):
        raise ValueError("逐字打点请选择单句歌词")
    cue = project["cues"][indices[0]]
    flags = cue.get("alignment") or {}
    if cue.get("reviewed") is not True or flags.get("estimated") or flags.get("uncertain"):
        raise ValueError("请先确认本句起止时间")
    return cue


def _fill_synced_words(original, prediction):
    if (has_detailed_timing(original) or not has_detailed_timing(prediction)
            or (prediction.get("alignment") or {}).get("uncertain")):
        return original
    supplied = original.get("words") or [dict(text=cue_text(original), start=original["start"], end=original["end"])]
    fine = prediction["words"]
    merged = []
    i = 0
    for span in supplied:
        width = len("".join(span["text"].split()))
        first = i
        while width > 0 and i < len(fine):
            width -= len("".join(fine[i]["text"].split()))
            i += 1
        if width != 0 or i == first:
            return original
        if original.get("words") and first + 1 == i:
            merged.append(span)
            continue
        group = copy.deepcopy(fine[first:i])
        if group[0]["start"] < span["start"] - .2 or group[-1]["end"] > span["end"] + .2:
            return original
        if original.get("words"):
            if abs(group[0]["start"] - span["start"]) > .25:
                return original
            group[0]["start"] = span["start"]
            group[-1]["end"] = span["end"]
        else:
            group[0]["start"] = max(span["start"], group[0]["start"])
            group[-1]["end"] = min(span["end"], group[-1]["end"])
        merged.extend(group)
    cue = {**original, "words": merged, "word_timing_source": "aligned", "alignment": prediction["alignment"],
           "tokens": prediction["tokens"], "reviewed": False}
    try:
        validate_words(cue)
    except ValueError:
        return original
    return cue


def restore_synced_lines(original, aligned):
    if (original.get("reference") or {}).get("format") == "lrc" or any(
            c.get("word_timing_source") == "synced_lrc" for c in original["cues"]):
        source, cues = original["cues"], aligned["cues"]
        if len(source) != len(cues) or any(cue_text(a) != cue_text(b) for a, b in zip(source, cues)):
            return copy.deepcopy(original)
        merged = [_fill_synced_words(a, b) for a, b in zip(source, cues)]
        return {**aligned, "cues": copy.deepcopy(merged)}

    source, cues = original["cues"], aligned["cues"]
    missing = {i for i, c in enumerate(cues) if (c.get("alignment") or {}).get("estimated")}
    if not missing or any(c.get("reviewed") or c.get("words") or c.get("timing_blocks") or c.get("alignment")
                          for c in source):
        return aligned
    if len(source) != len(cues) or any(cue_text(a) != cue_text(b) for a, b in zip(source, cues)):
        return copy.deepcopy(original)
    offsets = {
        i: cue["start"] - source[i]["start"] for i, cue in enumerate(cues)
        if (quality := cue.get("alignment")) and not quality["uncertain"] and not quality.get("estimated")
        and quality["probability"] >= .35
    }
    if len(offsets) < 2:
        return copy.deepcopy(original)
    # NOTE: A different intro can shift every line; do not splice absolute LRC times into a shifted performance.
    shift = median(offsets.values())
    if abs(shift) > .5 and sum(abs(t - shift) <= .35 for t in offsets.values()) * 3 >= len(cues) * 2:
        return aligned

    merged = copy.deepcopy(aligned)
    for first in sorted(missing):
        if first - 1 in missing:
            continue
        right = first + 1
        while right in missing:
            right += 1
        left = first - 1
        if left not in offsets or right not in offsets:
            return copy.deepcopy(original)
        if max(abs(offsets[left]), abs(offsets[right]), abs(offsets[left] - offsets[right])) > .5:
            return copy.deepcopy(original)
        if source[first]["start"] < cues[left]["end"]:
            return copy.deepcopy(original)
        for i in range(first, right):
            end = min(source[i]["end"], cues[right]["start"])
            if end - source[i]["start"] < .18:
                return copy.deepcopy(original)
            restored = copy.deepcopy(source[i])
            restored.update(end=end, alignment={"uncertain": True, "probability": 0., "source": "synced_lrc"})
            merged["cues"][i] = restored
    validate(merged)
    return merged


def align_project(project, folder, runner=None, progress=lambda text: None, *, indices=None, role=None,
                  separate_source=True, words_only=False):
    """Align singer regions atomically while preserving every untouched cue."""
    validate(project)
    runner = runner or Runner()
    folder = Path(folder).resolve()
    if words_only:
        line = get_confirmed_line(project, indices, role)
        regions = [{"indices": indices, "role": line.get("role", "lead"), "start": line["start"], "end": line["end"]}]
    else:
        regions = alignment_regions(project, indices, role)
    cues = project["cues"]
    regular_cues = [cue for cue in cues if not is_harmony_cue(cue)]
    auto_roles_only = (
        any(cue.get("role_source") == "auto" for cue in cues)
        and all(cue.get("role", "lead") == "lead" or cue.get("role_source") == "auto" for cue in cues)
    )
    realign_master = (
        indices is None
        and role is None
        and all(cue.get("role_source") != "manual" for cue in cues)
        and (
            auto_roles_only
            or (
                all(b["start"] >= a["end"] for a, b in zip(regular_cues, regular_cues[1:]))
                and (project.get("reference") or {}).get("reviewed") is True
                and any((cue.get("alignment") or {}).get("estimated") or is_harmony_cue(cue) for cue in cues)
            )
        )
    )
    if realign_master:
        regions = [{"indices": list(range(len(cues))), "role": "lead", "start": 0, "end": project["duration"]}]
    result, passes = copy.deepcopy(project), []
    with tempfile.TemporaryDirectory(prefix=".alignment-regions-", dir=folder) as temporary:
        work = Path(temporary)
        backing = vocals = None
        if any(is_harmony_cue(cues[i]) for region in regions for i in region["indices"]):
            backing, vocals = _backing_tracks(project, folder, work, runner, progress, separate_source, words_only=words_only)
        for number, region in enumerate(regions):
            runner.check()
            start, end = region["start"], region["end"]

            def clip(track, label):
                if start == 0 and end == project["duration"]:
                    return track
                target = work / f"{label}-{number}.wav"
                runner.ffmpeg("-i", track, "-ss", str(start), "-t", str(end - start), "-vn", "-c:a", "pcm_s16le", target)
                return target

            flags = [is_harmony_cue(cues[i]) for i in region["indices"]]
            harmony_options = {}
            if backing and all(flags):
                source, source_kind = backing, "harmony"
            else:
                stem = region["role"]
                routes = project.get("singer_analysis", {}).get("stem_by_singer", {})
                if routes and stem in ("male", "female"):
                    tracks = {routes.get(cues[i].get("singer_id"), stem) for i in region["indices"]}
                    stem = next(iter(tracks)) if len(tracks) == 1 else "lead"
                source, source_kind = alignment_source(project, folder, stem)
                if source_kind == "source" and vocals:
                    source, source_kind = vocals, "vocals"
                if backing and any(flags):
                    harmony_options["harmony_source"] = clip(backing, "harmony")
            source = clip(source, "clip")
            draft = copy.deepcopy(project)
            draft.pop("practice_bookmarks", None)
            draft["duration"] = round(end - start, 6)
            draft["cues"] = [copy.deepcopy(project["cues"][i]) for i in region["indices"]]
            if words_only:
                for field in ("words", "timing_blocks", "word_timing_source"):
                    draft["cues"][0].pop(field, None)
            for cue in draft["cues"]:
                cue.update(start=round(cue["start"] - start, 6), end=round(cue["end"] - start, 6))
                for word in [*cue.get("words", []), *cue.get("timing_blocks", [])]:
                    word.update(start=round(word["start"] - start, 6), end=round(word["end"] - start, 6))
            label = {"male": "男声", "female": "女声", "vocals": "完整人声", "source": "原声", "harmony": "和声"}[source_kind]
            if harmony_options:
                label += " + 和声分轨"
            progress(f"对齐 {number + 1}/{len(regions)} · {label} · {start:.1f}–{end:.1f} 秒")
            separated = source_kind != "source" or not separate_source
            if words_only:
                aligned = _align_region(draft, folder, runner, progress, source=source, separated=separated, words_only=True)
                runner.check()
                timed, = aligned["cues"]
                if cue_text(timed) != cue_text(line) or not timed.get("words"):
                    raise ValueError("未能获得本句的逐字时间，请试听并调整起止时间")
                target = result["cues"][indices[0]]
                target.pop("timing_blocks", None)
                target.update(tokens=timed["tokens"], words=timed["words"], word_timing_source="aligned",
                              alignment=timed["alignment"])
                for word in target["words"]:
                    word.update(start=round(word["start"] + start, 6), end=round(word["end"] + start, 6))
                validate(result)
                return result
            aligned = _align_region(draft, folder, runner, progress, source=source, separated=separated, **harmony_options)
            runner.check()
            if len(aligned["cues"]) != len(region["indices"]):
                raise ValueError("局部对齐返回行数不符，工程保留原有内容")
            # NOTE: Independent lanes can cross in time; match in lyric order within each lane.
            lanes = {flag: iter([c for c in aligned["cues"] if is_harmony_cue(c) == flag]) for flag in set(flags)}
            for index, flag in zip(region["indices"], flags):
                cue = next(lanes[flag], None)
                if cue is None or cue_text(cue) != cue_text(project["cues"][index]):
                    raise ValueError("局部对齐更改了歌词文本，工程保留原有内容")
                cue.update(start=round(cue["start"] + start, 6), end=round(cue["end"] + start, 6), reviewed=False)
                for word in cue.get("words", []):
                    word.update(start=round(word["start"] + start, 6), end=round(word["end"] + start, 6))
                result["cues"][index] = cue
            passes.append({**region, "source": source_kind, **aligned.get("alignment", {})})
        result["cues"].sort(key=lambda cue: (cue["start"], 1 if is_harmony_cue(cue) else 0))
        result["alignment"] = {**(passes[-1] if passes else {}), "regions": passes,
                               **{key: sum(region.get(key, 0) for region in passes) for key in
                                  ("second_pass_repaired", "harmony_words_aligned", "lead_entries_refined")}}
        if indices is None and role is None and ((project.get("reference") or {}).get("timing") == "synced_lrc"
                or any(c.get("word_timing_source") == "synced_lrc" for c in cues)):
            result = restore_synced_lines(project, result)
        if result.get("singer_mode") in ("gender", "voices"):
            from ..media.production import stem_paths
            from ..media.singers import identify_singers
            paths = stem_paths(result, folder)
            if "male" in paths and "female" in paths:
                extra = {"vocals_path": paths["vocals"]} if result["singer_mode"] == "voices" and "vocals" in paths else {}
                result = identify_singers(result, paths["male"], paths["female"], result["singer_mode"], **extra)
        detect_project_bpm(result, folder, runner, progress)
        validate(result)
    return result


def main(args):
    """Dispatch isolated Whisper transcription or forced alignment subprocesses."""
    if args and args[0] == "transcribe":
        transcribe(args[1], args[2], args[3], None if args[4] == "auto" else args[4])
        return
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--words-only", action="store_true")
    parser.add_argument("--harmony-source")
    options = parser.parse_args(args[3:])
    words_only = options.words_only
    try:
        align_audio(*args[:3], words_only=words_only, harmony_source=options.harmony_source)
    except ValueError:
        message = ("未能获得可靠的逐字时间，请试听本句并调整起止时间，或使用色块打点。" if words_only else
                   "部分歌词未能完整对齐，请核对版本或使用听一遍打点。工程保留原有内容。")
        Path(args[2]).write_text(
            json.dumps({"alignment_error": message}, ensure_ascii=False),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main(sys.argv[1:])
