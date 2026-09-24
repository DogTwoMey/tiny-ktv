"""Assign lyric singers from retained male and female vocal stems."""
import copy
from collections import Counter

import numpy as np
import soundfile as sf


MIN_LEVEL = 0.008
DOMINANCE = 1.8
DUET_LEVEL = 0.04
DUET_RATIO = 0.3
# NOTE: Song-local spectral similarity is a cautious experiment, not a speaker identity score.
MATCH = 0.92
MAX_SINGERS = 4


def _audio_slice(audio, start, end):
    """Read one bounded lyric interval without loading the full song."""
    rate = audio.samplerate
    margin = min(0.15, max(0, (end - start) / 6))
    first = max(0, int((start + margin) * rate))
    last = min(len(audio), int((end - margin) * rate))
    if last <= first:
        return np.empty(0, dtype=np.float32)
    audio.seek(first)
    samples = audio.read(min(last - first, 8 * rate), dtype="float32", always_2d=True)
    return samples.mean(axis=1)


def _level(samples):
    """Measure stem energy inside a lyric line."""
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64)))) if len(samples) else 0.0


def _signature(samples, rate):
    """Summarize vocal spectral shape for conservative same-song clustering."""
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


def _assign_identities(cues, features, role):
    """Number only repeated, strongly matching timbres within one gender."""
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


def _display_names(previous, cues, mode):
    """Keep edited names only when the new cluster matches earlier cue assignments."""
    old_cues = previous["cues"]
    old_names = previous.get("singers", {})
    grouped = {}
    for index, cue in enumerate(cues):
        if cue.get("singer_id"):
            grouped.setdefault(cue["singer_id"], []).append(index)
    names, claimed = {}, set()
    for singer_id, indices in grouped.items():
        if mode == "gender":
            old_id, existing = singer_id, old_names.get(singer_id, {})
        else:
            overlaps = Counter(old_cues[index].get("singer_id") for index in indices)
            old_id, count = overlaps.most_common(1)[0]
            existing = old_names.get(old_id, {}) if old_id and old_id not in claimed and count * 2 >= len(indices) else {}
        if existing:
            claimed.add(old_id)
        gender, number = singer_id.split("-", 1)
        names[singer_id] = {"display_name": existing.get("display_name") or f"{'男声' if gender == 'male' else '女声'} {number}"}
        if existing.get("color"):
            names[singer_id]["color"] = existing["color"]
    return names


def identify_singers(project, male_path, female_path, mode="gender"):
    """Classify lyric lines by gender and optionally cluster recurring voices."""
    if mode not in ("gender", "voices"):
        raise ValueError("请选择有效的演唱者识别方式")
    result = copy.deepcopy(project)
    cues = result["cues"]
    features = {"male": [], "female": []}
    assigned = uncertain = 0
    with sf.SoundFile(male_path) as male, sf.SoundFile(female_path) as female:
        if male.samplerate != female.samplerate:
            raise ValueError("男声与女声音轨采样率不一致")
        for index, cue in enumerate(cues):
            if cue.get("role_source") == "manual" or cue.get("role_source") != "auto" and cue.get("role", "lead") != "lead":
                continue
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
                uncertain += 1
                continue
            if weakest >= DUET_LEVEL and weakest >= DUET_RATIO * strongest:
                cue["role"] = "duet"
                assigned += 1
                continue
            if strongest < DOMINANCE * max(weakest, 1e-6):
                cue["role"] = "lead"
                uncertain += 1
                continue
            role = "male" if male_level > female_level else "female"
            cue["role"] = role
            assigned += 1
            if mode == "gender":
                cue["singer_id"] = f"{role}-1"
            if mode == "voices":
                signature = _signature(a if role == "male" else b, male.samplerate)
                if signature is not None:
                    features[role].append((index, signature))
    identities = {role: _assign_identities(cues, group, role) for role, group in features.items()} if mode == "voices" else {}
    result["singers"] = _display_names(project, cues, mode)
    result["singer_analysis"] = {"mode": mode, "method": "bs-roformer-stem-energy",
                                 "identity_method": "spectral-clustering-v1" if mode == "voices" else None,
                                 "assigned": assigned, "uncertain": uncertain, "identities": identities}
    return result
