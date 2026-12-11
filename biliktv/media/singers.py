"""Assign lyric singers from retained male/female stems and local timbre embeddings."""
import copy
from pathlib import Path
from collections import Counter
import re

import numpy as np
import soundfile as sf

from ..lyrics.subtitles import is_harmony_cue
from .timbre import DEFAULT_THRESHOLDS, available_encoder, cluster_embeddings, extract_timbre_embedding

MIN_LEVEL = 0.008
DOMINANCE = 1.8
DUET_LEVEL = 0.04
DUET_RATIO = 0.3
BLEED_RATIO = 0.22
# NOTE: Conservative fallback threshold when neural timbre weights are unavailable.
MATCH = 0.92
MAX_SINGERS = 8

_SINGER_PALETTE = {
    "male": ("#78C8FF", "#69D5C5", "#9CAEFF", "#6CB7E6", "#5EEAD4", "#818CF8", "#38BDF8", "#A5B4FC"),
    "female": ("#FF91C3", "#F4AD83", "#DCA5F0", "#F1BE77", "#FB7185", "#C084FC", "#FDBA74", "#F472B6"),
}


# region Utils
# Read one bounded lyric interval without loading the full song.
def _audio_slice(audio, start, end):
    rate = audio.samplerate
    margin = min(0.15, max(0, (end - start) / 6))
    first = max(0, int((start + margin) * rate))
    last = min(len(audio), int((end - margin) * rate))
    if last <= first:
        return np.empty(0, dtype=np.float32)
    audio.seek(first)
    samples = audio.read(min(last - first, 8 * rate), dtype="float32", always_2d=True)
    return samples.mean(axis=1)


# Measure stem RMS energy inside a lyric line.
def _level(samples):
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64)))) if len(samples) else 0.0


# Summarize vocal spectral shape for lightweight fallback clustering.
def _signature(samples, rate):
    length, hop = 4096, 2048
    if len(samples) < max(int(1.2 * rate), length):
        return None
    frames = np.lib.stride_tricks.sliding_window_view(samples, length)[::hop]
    if not len(frames):
        return None
    power = np.abs(np.fft.rfft(frames * np.hanning(length), axis=1)) ** 2
    energy = power.sum(axis=1)
    power = power[energy >= max(float(np.max(energy)) * 0.2, 1e-7)]
    if len(power) < 8:
        return None
    frequencies = np.fft.rfftfreq(length, 1 / rate)
    edges = np.geomspace(160, min(4000, rate * 0.45), 17)
    bands = np.stack([power[:, (frequencies >= left) & (frequencies < right)].sum(axis=1)
                      for left, right in zip(edges[:-1], edges[1:])], axis=1)
    envelope = np.median(np.log1p(bands), axis=0)
    envelope -= envelope.mean()
    norm = float(np.linalg.norm(envelope))
    return envelope / norm if norm > 1e-6 else None


def _assign_spectral(cues, features, role):
    clusters = []
    for index, signature in features:
        matches = [(min(float(np.dot(signature, other)) for _, other in cluster), position)
                   for position, cluster in enumerate(clusters)]
        best = max(matches, default=(-1, -1))
        if best[0] >= MATCH:
            clusters[best[1]].append((index, signature))
        elif len(clusters) < MAX_SINGERS:
            clusters.append([(index, signature)])
    confident = [cluster for cluster in clusters if len(cluster) >= 2]
    for number, cluster in enumerate(confident, 1):
        for index, signature in cluster:
            cues[index]["singer_id"] = f"{role}-{number}"
            cues[index]["singer_score"] = round(max(0, min(1, min(float(np.dot(signature, other)) for _, other in cluster))), 3)
    return len(confident)


_AUTO_ROLE_NAME_RE = re.compile(r"^(?:男声|女声)\s*\d+$")


def _norm_lyric_key(cue) -> str:
    text = "".join(t.get("text", "") for t in cue.get("tokens", []))
    return "".join(ch for ch in text if ch.isalnum())


def _assign_neural(cues, features, role, encoder_name):
    threshold = DEFAULT_THRESHOLDS.get(encoder_name, 0.47)
    line_keys = [(_norm_lyric_key(cues[idx]), float(cues[idx]["end"]) - float(cues[idx]["start"])) for idx, _ in features]
    groups = cluster_embeddings(features, distance_threshold=threshold, max_singers=MAX_SINGERS, line_meta=line_keys)
    for number, members in enumerate(groups, 1):
        for index, score in members:
            cues[index]["singer_id"] = f"{role}-{number}"
            cues[index]["singer_score"] = score
    return len(groups)


# Preserve user-edited singer names while keeping auto-numbered role labels unique and sequential.
def _display_names(previous, cues, mode):
    old_cues = previous["cues"]
    old_names = previous.get("singers", {})
    grouped = {}
    for index, cue in enumerate(cues):
        if cue.get("singer_id"):
            grouped.setdefault(cue["singer_id"], []).append(index)
    names, claimed, used_names = {}, set(), set()
    for singer_id, indices in grouped.items():
        if mode == "gender":
            old_id, existing = singer_id, old_names.get(singer_id, {})
        else:
            overlaps = Counter(old_cues[index].get("singer_id") for index in indices if index < len(old_cues))
            old_id, count = overlaps.most_common(1)[0] if overlaps else (None, 0)
            existing = old_names.get(old_id, {}) if old_id and old_id not in claimed and count * 2 >= len(indices) else {}
        gender, number = singer_id.split("-", 1)
        palette = _SINGER_PALETTE.get(gender, ("#B8CCD4",))
        palette_upper = {c.upper() for c in palette}
        default_name = f"{'男声' if gender == 'male' else '女声'} {number}"
        default_color = palette[(max(1, int(number)) - 1) % len(palette)]

        raw_name = (existing.get("display_name") or "").strip()
        is_custom_name = bool(raw_name and not _AUTO_ROLE_NAME_RE.match(raw_name) and raw_name not in used_names)
        raw_color = (existing.get("color") or "").strip()
        is_custom_color = bool(raw_color and (is_custom_name or raw_color.upper() not in palette_upper))
        if is_custom_name or is_custom_color:
            claimed.add(old_id)

        chosen_name = raw_name if is_custom_name else default_name
        used_names.add(chosen_name)
        names[singer_id] = {
            "display_name": chosen_name,
            "color": raw_color if is_custom_color else default_color,
        }
    return names
# endregion


# region Main solution
# Classify lyric lines by gender and cluster recurring same-gender voices by timbre.
def identify_singers(project, male_path, female_path, mode="gender", *, vocals_path=None, encoder="auto"):
    if mode not in ("gender", "voices"):
        raise ValueError("请选择有效的演唱者识别方式")
    selected_encoder = available_encoder(encoder) if mode == "voices" else None
    result = copy.deepcopy(project)
    cues = result["cues"]
    features = {"male": [], "female": []}
    analyzed = set()

    vocals_file = None
    if mode == "voices" and vocals_path is not None:
        vp = Path(vocals_path)
        if vp.is_file() and vp.stat().st_size > 44:
            try:
                vocals_file = sf.SoundFile(vp)
            except sf.LibsndfileError:
                vocals_file = None
    try:
        with sf.SoundFile(male_path) as male, sf.SoundFile(female_path) as female:
            if male.samplerate != female.samplerate:
                raise ValueError("男声与女声音轨采样率不一致")
            for index, cue in enumerate(cues):
                if is_harmony_cue(cue):
                    if cue.get("role_source") != "manual":
                        for field in ("role", "role_source", "role_score", "singer_id", "singer_score"):
                            cue.pop(field, None)
                    continue
                if cue.get("alignment", {}).get("estimated"):
                    if cue.get("role_source") == "auto":
                        cue["role_score"] = 0
                        cue.pop("singer_id", None)
                        cue.pop("singer_score", None)
                    continue
                if cue.get("role_source") == "manual" or cue.get("role_source") != "auto" and cue.get("role", "lead") != "lead":
                    continue
                analyzed.add(index)
                a = _audio_slice(male, cue["start"], cue["end"])
                b = _audio_slice(female, cue["start"], cue["end"])
                male_level, female_level = _level(a), _level(b)
                strongest, weakest = max(male_level, female_level), min(male_level, female_level)
                cue.pop("singer_id", None)
                cue.pop("singer_score", None)
                cue["role_source"] = "auto"
                cue["role_score"] = round(strongest ** 2 / (male_level ** 2 + female_level ** 2), 3) if strongest else 0.0
                if strongest < MIN_LEVEL:
                    cue["role"] = "lead"
                    continue
                if weakest >= DUET_LEVEL and weakest >= DUET_RATIO * strongest:
                    cue["role"] = "duet"
                    continue
                if strongest < DOMINANCE * max(weakest, 1e-6):
                    cue["role"] = "lead"
                    continue
                role = "male" if male_level > female_level else "female"
                cue["role"] = role
                if mode == "gender":
                    cue["singer_id"] = f"{role}-1"
                elif mode == "voices":
                    stem_clip = a if role == "male" else b
                    stem_rate = male.samplerate
                    if selected_encoder == "spectral":
                        signature = _signature(stem_clip, stem_rate)
                    else:
                        # NOTE: Use unmasked vocals.wav when opposite-gender bleed is negligible to avoid masking artifacts.
                        if vocals_file is not None and weakest < BLEED_RATIO * strongest:
                            clip = _audio_slice(vocals_file, cue["start"], cue["end"])
                            clip_rate = vocals_file.samplerate
                        else:
                            clip, clip_rate = stem_clip, stem_rate
                        signature = extract_timbre_embedding(clip, clip_rate, selected_encoder)
                        if signature is None:
                            # Fall back to spectral envelope for stationary synthetic test tones.
                            fallback = _signature(stem_clip, stem_rate)
                            if fallback is not None:
                                features.setdefault(f"{role}_spectral", []).append((index, fallback))
                    if signature is not None:
                        features[role].append((index, signature))
    finally:
        if vocals_file is not None:
            vocals_file.close()

    # Preserve opposite-gender overlaps when stem energy is ambiguous
    preserved = set()
    active = []
    for index, cue in enumerate(cues):
        if is_harmony_cue(cue):
            continue
        active = [other for other in active if cues[other]["end"] > cue["start"]]
        for other in active:
            if cues[other].get("alignment", {}).get("estimated") or cue.get("alignment", {}).get("estimated"):
                continue
            old_roles = {project["cues"][other].get("role", "lead"), project["cues"][index].get("role", "lead")}
            new_roles = {cues[other].get("role", "lead"), cue.get("role", "lead")}
            if old_roles == {"male", "female"} and new_roles != old_roles:
                # NOTE: Existing opposite-gender overlaps remain valid when stem energy is ambiguous.
                for affected in (other, index):
                    original = project["cues"][affected]
                    if affected in preserved or original.get("role_source") != "auto":
                        continue
                    current = cues[affected]
                    current.update(role=original["role"], role_score=0)
                    if original.get("singer_id"):
                        current["singer_id"] = original["singer_id"]
                    else:
                        current.pop("singer_id", None)
                    current.pop("singer_score", None)
                    preserved.add(affected)
        active.append(index)

    if preserved:
        features = {role: [(index, signature) for index, signature in items if index not in preserved]
                    for role, items in features.items()}
    assigned = sum(index not in preserved and cues[index]["role"] != "lead" for index in analyzed)
    uncertain = len(analyzed) - assigned

    if mode == "voices":
        if selected_encoder == "spectral" or (
            not features["male"] and not features["female"]
            and (features.get("male_spectral") or features.get("female_spectral"))
        ):
            spec_groups = {
                role: [(idx, sig) for idx, sig in features.get(f"{role}_spectral", features[role]) if idx not in preserved]
                for role in ("male", "female")
            }
            identities = {role: _assign_spectral(cues, group, role) for role, group in spec_groups.items()}
            identity_method = "spectral-clustering-v1"
        else:
            identities = {role: _assign_neural(cues, group, role, selected_encoder) for role, group in features.items()}
            identity_method = f"{selected_encoder}-upgma"
    else:
        identities = {}
        identity_method = None

    result["singers"] = _display_names(project, cues, mode)
    result["singer_analysis"] = {
        "mode": mode,
        "method": "bs-roformer-stem-energy",
        "identity_method": identity_method,
        "assigned": assigned,
        "uncertain": uncertain,
        "identities": identities,
    }
    return result
# endregion
