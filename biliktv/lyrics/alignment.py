"""Local forced alignment of approved lyric text against original vocals."""
import copy
import json
import math
from statistics import median
from pathlib import Path
import sys
import tempfile
import time
import numpy as np
from ..core.config import Runner, alignment_command, media_environment, separator_command
from ..core.models import CATALOG, model_path, prepare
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
)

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


def refine_character_segments(model, source, segments, language, minimum_probability=.35):
    """Try short, bounded Chinese character alignment using the loaded model."""
    if language != "zh" or not hasattr(model, "align"):
        return segments, 0
    import whisper
    audio, attempted, refined, seconds = None, 0, 0, 0
    audio_duration = None
    for seg_idx, segment in enumerate(segments):
        text = segment.get("text", "").strip()
        if not any("\u3400" <= char <= "\u9fff" for char in text):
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
            audio_duration = len(audio) / 16000.0 if len(audio) else end + 1.0
        clip = audio[max(0, round(start * 16000)):round(end * 16000)]
        if len(clip) < 320:
            continue
        prev_end = float(segments[seg_idx - 1]["end"]) if seg_idx > 0 else 0.0
        next_start = float(segments[seg_idx + 1]["start"]) if seg_idx + 1 < len(segments) else max(end, float(audio_duration or end))
        matched_words = None
        for sep, orig_split in (("\n", True), (" ", False)):
            if attempted >= CHARACTER_REFINE_LIMIT:
                break
            attempted += 1
            if orig_split:
                seconds += length
            try:
                aligned = model.align(clip, sep.join(units), language=language,
                                      **{**ALIGN_OPTIONS, "original_split": orig_split, "token_step": 100})
            except (ValueError, RuntimeError):
                continue
            if aligned is None:
                continue
            words = [
                {
                    **word,
                    "word": word["word"].strip() if not orig_split and word["word"].strip() else word["word"],
                    "start": round(float(word["start"]) + start, 3),
                    "end": round(float(word["end"]) + start, 3),
                }
                for item in aligned.to_dict().get("segments", [])
                for word in item.get("words", [])
                if orig_split or word.get("word", "").strip()
            ]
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


def repair_leading_outliers(model, source, segments, language):
    """Re-align lines whose leading words latched onto interlude noise across a silence gap."""
    if not hasattr(model, "align"):
        return segments, 0
    import whisper
    result, repairs, audio, active_thr = copy.deepcopy(segments), 0, None, None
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


def repair_trailing_outliers(model, source, segments, language):
    """Recheck a low-confidence final word stranded across a long instrumental gap."""
    if not hasattr(model, "align"):
        return segments, 0
    import whisper
    result, repairs, audio, active_thr = copy.deepcopy(segments), 0, None, None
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


# Transcribe unshifted vocals while retaining reliable acoustic word timings.
def transcribe(source, target, model_name: str = "turbo", language: str | None = None) -> None:
    import soundfile as sf
    import stable_whisper
    import whisper
    from ..media.separate import select_device

    device, fallback = select_device()
    target_model, digest = prepare_model(model_name)
    started = time.perf_counter()
    model = stable_whisper.load_model(str(target_model), device=device)
    result = model.transcribe(
        str(source),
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
    segments, refined = refine_character_segments(model, source, result["segments"], result["language"])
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
            if not cue["alignment"]["uncertain"]:
                words = aligned_words(cue, segment.get("words", []))
                if words and (result["language"] != "zh" or character_timing_ready(text, segment.get("words", []))):
                    cue["words"] = words
            if result["language"] == "zh" and "words" not in cue:
                cue["alignment"]["word_detail"] = "unavailable"
            cues.append(cue)
            previous = end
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
        if project["language"] == "zh" and not character_timing_ready(cue_text(cue), segment.get("words", [])):
            cue["alignment"]["word_detail"] = "unavailable"
        acoustic = [word for word in segment.get("words", []) if any(char.isalnum() for char in word["word"])]
        text = cue_text(cue)
        characters = sum(char.isalnum() for char in text)
        length = end - start
        credible = (not acoustic or cue["alignment"]["probability"] >= minimum_probability)
        if trusted and acoustic:
            timed_characters = sum(sum(char.isalnum() for char in word["word"]) for word in acoustic
                                   if word["end"] > word["start"])
            credible = credible and timed_characters >= characters / 2
        if cue["alignment"]["probability"] < .35:
            if trusted and acoustic and _has_severe_word_gap(acoustic):
                credible = False
            # NOTE: Reject low-confidence tokens hallucinated inside silent intros or interludes.
            if credible and audio is not None and active_thr is not None and end > start:
                seg_rms = _window_rms(audio, start, end)
                if len(seg_rms) and float(np.max(seg_rms, initial=0.0)) < active_thr * 0.5:
                    credible = False
        credible = credible and _credible_duration(project["language"], text, length)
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
            slot_start = round(start + (end - start) * offset / count, 3)
            slot_end = round(start + (end - start) * (offset + 1) / count, 3)
            # NOTE: Prevent trailing unanchored cues from stretching across multi-minute gaps to the end of the file.
            if right == len(segments) and slot_end - slot_start > 12.:
                slot_end = round(slot_start + 10., 3)
            cue.update(start=slot_start, end=slot_end)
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


def align_with_retry(model, source, project):
    """Retry collapsed timings with a shorter context and keep the better pass."""
    best, best_score, error = None, None, None
    text = "\n".join(cue_text(c) for c in project["cues"])
    can_repair = hasattr(model, "align") and Path(str(source)).is_file()
    audio, active_thr, lead_offset = None, None, 0.0
    if can_repair:
        import whisper
        audio = whisper.load_audio(str(source))
        active_thr = _audio_activity_threshold(audio)
        lead_offset = _detect_leading_vocal_offset(audio, active_thr)
    for step in (ALIGN_OPTIONS["token_step"], 100):
        # NOTE: Trim multi-second silent intros so Whisper's initial 30s window lands on actual singing.
        if lead_offset > 0:
            aligned = model.align(audio[round(lead_offset * 16000):], text, language=project["language"],
                                  **{**ALIGN_OPTIONS, "token_step": step})
            segments = _shift_segments(aligned.to_dict()["segments"], lead_offset) if aligned is not None else None
            if segments is None:
                aligned = model.align(str(source), text, language=project["language"],
                                      **{**ALIGN_OPTIONS, "token_step": step})
                segments = aligned.to_dict()["segments"] if aligned is not None else None
        else:
            aligned = model.align(str(source), text, language=project["language"],
                                  **{**ALIGN_OPTIONS, "token_step": step})
            segments = aligned.to_dict()["segments"] if aligned is not None else None
        if segments is None:
            continue
        if can_repair:
            segments, _ = repair_leading_outliers(model, source, segments, project["language"])
            segments, _ = repair_trailing_outliers(model, source, segments, project["language"])
        try:
            draft = apply_alignment(project, segments, audio=audio, active_thr=active_thr)
        except ValueError as caught:
            error = caught
            continue
        score = (sum(bool(c["alignment"].get("estimated")) for c in draft["cues"]),
                 sum(c["alignment"]["uncertain"] for c in draft["cues"]))
        if best_score is None or score < best_score:
            best, best_score = (segments, step), score
        if not score[0] or (len(project["cues"]) >= 12 and score[0] <= max(2, len(project["cues"]) // 20)):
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
    audio, active_thr = None, None
    if any(cue["alignment"]["uncertain"] for cue in draft["cues"]):
        audio = whisper.load_audio(str(source))
        active_thr = _audio_activity_threshold(audio)
        if active_thr is not None:
            draft = apply_alignment(project, result, audio=audio, active_thr=active_thr)
    missing = [bool(cue["alignment"].get("estimated")) for cue in draft["cues"]]
    index, attempted, seconds = 0, 0, 0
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
            tail_span = min(45.0, max(15.0, 4.0 * (context_right - left)))
            if context_end - start > tail_span:
                windows.append((left, context_right, max(start, context_end - tail_span), context_end))
            windows.append((context_left, context_right, context_start, context_end))
        for first, last, start, end in windows:
            if all(not cue["alignment"].get("estimated")
                   for cue in apply_alignment(project, result, audio=audio, active_thr=active_thr)["cues"][left:right]):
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
                candidate = copy.deepcopy(result)
                for offset, segment in enumerate(candidates, first):
                    for item in [segment, *segment.get("words", [])]:
                        item.update(start=round(float(item["start"]) + start, 3),
                                    end=round(float(item["end"]) + start, 3))
                    candidate[offset] = segment
                try:
                    checked = apply_alignment(project, candidate, audio=audio, active_thr=active_thr)
                except ValueError:
                    continue
                current = apply_alignment(project, result, audio=audio, active_thr=active_thr)
                before = [bool(cue["alignment"].get("estimated")) for cue in current["cues"][first:last]]
                after = [bool(cue["alignment"].get("estimated")) for cue in checked["cues"][first:last]]
                if trusted and (sum(after) >= sum(before) or any(b and not a for a, b in zip(before, after))):
                    continue
                for offset in range(first, last):
                    if trusted or (current["cues"][offset]["alignment"].get("estimated")
                                   and not checked["cues"][offset]["alignment"].get("estimated")):
                        result[offset] = candidate[offset]
                if all(not cue["alignment"].get("estimated")
                       for cue in apply_alignment(project, result, audio=audio, active_thr=active_thr)["cues"][left:right]):
                    break
    recovered = sum(missing) - sum(bool(cue["alignment"].get("estimated"))
                                   for cue in apply_alignment(project, result, audio=audio, active_thr=active_thr)["cues"])
    return result, recovered


def _align_harmony_runs(model, source, project, primary_cues, harmony_flags):
    """Align harmony runs on their independent lane with acoustic vocal-tail disappearance."""
    all_cues = project["cues"]
    overrides = {}
    if not hasattr(model, "align"):
        return overrides
    trusted = (project.get("reference") or {}).get("reviewed") is True
    audio = None
    active_thr = None
    audio_checked = False

    def ensure_audio():
        nonlocal audio, active_thr, audio_checked
        if not audio_checked:
            import whisper
            audio = whisper.load_audio(str(source))
            active_thr = _audio_activity_threshold(audio)
            audio_checked = True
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
                            staged[line_idx] = _prepare_harmony_cue(all_cues[line_idx], s, e, prob, uncertain=bool(prob < 0.62))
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
                            staged[line_idx] = _prepare_harmony_cue(all_cues[line_idx], s, e, prob, uncertain=bool(prob < 0.55))
                            cursor = e
                        else:
                            staged.clear()
                            break
                    if len(staged) == len(run_indices):
                        overrides.update(staged)
                        last_harmony_end = cursor
                        right_cue.pop("words", None)
                        right_cue.pop("timing_blocks", None)
                        right_cue.pop("word_timing_source", None)
                        right_cue.update(start=r_start, end=r_end, alignment=r_qual)
                        if not r_qual["uncertain"] or trusted:
                            r_words = aligned_words(right_cue, r_seg.get("words", []))
                            if r_words:
                                right_cue["words"] = r_words
                                right_cue["word_timing_source"] = "aligned"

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
                                    staged[line_idx] = _prepare_harmony_cue(all_cues[line_idx], s, e, prob, uncertain=bool(prob < 0.62))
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


def _prepare_harmony_cue(template, start, end, prob, *, uncertain):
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
    return cue_copy


def align_project_cues(model, source, project):
    """Align regular lyrics first, then place harmony lyrics into non-overlapping gaps."""
    trusted = (project.get("reference") or {}).get("reviewed") is True
    minimum_probability = TRUSTED_LYRIC_PROBABILITY if trusted else .35
    harmony_flags = [is_harmony_cue(cue) for cue in project["cues"]]
    audio, active_thr = None, None
    if hasattr(model, "align") and Path(str(source)).is_file():
        import whisper
        audio = whisper.load_audio(str(source))
        active_thr = _audio_activity_threshold(audio)

    if any(harmony_flags) and not all(harmony_flags):
        primary_project = copy.deepcopy(project)
        primary_project["cues"] = [copy.deepcopy(c) for c, is_h in zip(project["cues"], harmony_flags) if not is_h]
        segments, step = align_with_retry(model, source, primary_project)
        segments, recovered = repair_missing_segments(model, source, primary_project, segments)
        segments, lead_repairs = repair_leading_outliers(model, source, segments, project["language"])
        segments, repairs = repair_trailing_outliers(model, source, segments, project["language"])
        segments, _ = repair_instant_words(segments, primary_project["duration"], minimum_probability=minimum_probability)
        segments, refined = refine_character_segments(model, source, segments, project["language"], minimum_probability)
        aligned_primary = apply_alignment(primary_project, segments, audio=audio, active_thr=active_thr)
        overrides = _align_harmony_runs(model, source, project, aligned_primary["cues"], harmony_flags)
        result = copy.deepcopy(project)
        result["cues"] = place_harmony_cues_in_gaps(
            aligned_primary["cues"],
            project["cues"],
            harmony_flags,
            project["duration"],
            project["language"],
            aligned_overrides=overrides,
        )
        validate(result)
        return result, {
            "token_step": step,
            "minimum_probability": minimum_probability,
            "lead_repairs": lead_repairs,
            "tail_repairs": repairs,
            "missing_repairs": recovered,
            "character_refined": refined,
            "harmony_isolated": sum(harmony_flags),
        }

    segments, step = align_with_retry(model, source, project)
    segments, recovered = repair_missing_segments(model, source, project, segments)
    segments, lead_repairs = repair_leading_outliers(model, source, segments, project["language"])
    segments, repairs = repair_trailing_outliers(model, source, segments, project["language"])
    segments, _ = repair_instant_words(segments, project["duration"], minimum_probability=minimum_probability)
    segments, refined = refine_character_segments(model, source, segments, project["language"], minimum_probability)
    result = apply_alignment(project, segments, audio=audio, active_thr=active_thr)
    if all(harmony_flags):
        for cue in result["cues"]:
            if (cue.get("alignment") or {}).get("estimated"):
                chars = max(1, sum(c.isalnum() for c in strip_harmony_markup(cue_text(cue))))
                max_len = max(0.6, min(2.2, 0.18 * chars))
                cue["end"] = round(max(cue["start"] + 0.02, min(cue["end"], cue["start"] + max_len)), 3)
        validate(result)
    return result, {
        "token_step": step,
        "minimum_probability": minimum_probability,
        "lead_repairs": lead_repairs,
        "tail_repairs": repairs,
        "missing_repairs": recovered,
        "character_refined": refined,
        "harmony_isolated": sum(harmony_flags) if all(harmony_flags) else 0,
    }


def align_audio(source, project_path, target):
    """Run Whisper attention alignment in the isolated inference process."""
    import stable_whisper
    from ..media.separate import select_device
    project = load_project(project_path)
    device, fallback = select_device()
    generator = project.get("generator")
    model_name = project.get("transcription_model") or (generator.get("model", "turbo") if isinstance(generator, dict) else "turbo")
    if model_name not in ("small", "turbo", "large-v3"):
        raise ValueError("不支持的歌词对齐模型")
    weight_path, digest = prepare_model(model_name)
    model = stable_whisper.load_model(str(weight_path), device=device)
    started = time.perf_counter()
    result, stats = align_project_cues(model, source, project)
    result["alignment"] = {"method": "stable-ts", "version": stable_whisper.__version__, "model": model_name,
                           "model_sha256": digest, "device": device.type, "fallback_reason": fallback,
                           "token_step": stats["token_step"], "q_levels": 100, "k_size": 3,
                           "trusted_master": (project.get("reference") or {}).get("reviewed") is True,
                           "minimum_probability": stats["minimum_probability"],
                           "lead_repairs": stats["lead_repairs"],
                           "tail_repairs": stats["tail_repairs"],
                           "missing_repairs": stats["missing_repairs"],
                           "character_refined": stats["character_refined"],
                           "harmony_isolated": stats["harmony_isolated"],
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
                    (c["start"] for i, c in enumerate(cues) if i > run[-1]),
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


def align_project(project, folder, runner=None, progress=lambda text: None, *, indices=None, role=None,
                  separate_source=True):
    """Align singer regions atomically while preserving every untouched cue."""
    validate(project)
    runner = runner or Runner()
    folder = Path(folder).resolve()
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
        result["cues"].sort(key=lambda cue: (cue["start"], 1 if is_harmony_cue(cue) else 0))
        result["alignment"] = {**(passes[-1] if passes else {}), "regions": passes}
        if result.get("singer_mode") in ("gender", "voices"):
            from ..media.production import stem_paths
            from ..media.singers import identify_singers
            paths = stem_paths(result, folder)
            if "male" in paths and "female" in paths:
                extra = {"vocals_path": paths["vocals"]} if result["singer_mode"] == "voices" and "vocals" in paths else {}
                result = identify_singers(result, paths["male"], paths["female"], result["singer_mode"], **extra)
        validate(result)
    return result


def main(args):
    """Dispatch isolated Whisper transcription or forced alignment subprocesses."""
    if args and args[0] == "transcribe":
        transcribe(args[1], args[2], args[3], None if args[4] == "auto" else args[4])
        return
    try:
        align_audio(*args)
    except ValueError:
        Path(args[2]).write_text(
            json.dumps({"alignment_error": "部分歌词未能完整对齐，请核对版本或使用听一遍打点。工程保留原有内容。"}, ensure_ascii=False),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main(sys.argv[1:])
