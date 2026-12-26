"""Assign lyric singers from retained male/female stems and local timbre embeddings."""
import copy
from pathlib import Path
from collections import Counter, defaultdict

import numpy as np
import soundfile as sf

from ..lyrics.subtitles import default_singer_names, is_default_singer_name, is_harmony_cue
from .timbre import DEFAULT_THRESHOLDS, MATCH_MARGIN, available_encoder, cluster_embeddings, extract_timbre_embedding
from .vocal_activity import ensemble_lines, overlap_scores, vocal_profile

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
def _audio_slice(audio, start, end, *, stereo=False):
    rate = audio.samplerate
    margin = min(0.15, max(0, (end - start) / 6))
    first = max(0, int((start + margin) * rate))
    last = min(len(audio), int((end - margin) * rate))
    if last <= first:
        return np.empty((0, audio.channels) if stereo else 0, dtype=np.float32)
    audio.seek(first)
    samples = audio.read(min(last - first, 8 * rate), dtype="float32", always_2d=True)
    return samples if stereo else samples.mean(axis=1)


# Measure stem RMS energy inside a lyric line.
def _level(samples):
    if not np.isfinite(samples).all():
        raise ValueError("声部音轨包含无效采样")
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64)))) if len(samples) else 0.0


def _stem_role(a, b, rate, male, female):
    strong, weak = max(male, female), min(male, female)
    if strong < MIN_LEVEL:
        return "lead"
    if weak >= max(MIN_LEVEL, DUET_RATIO * strong) and (weak >= DUET_LEVEL or weak * DOMINANCE >= strong):
        # NOTE: Whole-line RMS cannot distinguish simultaneous voices from a handoff within one line.
        size = min(len(a), len(b))
        if not size:
            return "lead"
        frame = min(size, max(1, round(rate * 0.1)))
        levels = np.array([
            np.sqrt(np.mean(np.square(clip[:size // frame * frame].reshape(-1, frame), dtype=np.float64), axis=1))
            for clip in (a, b)
        ])
        high = levels.max(axis=0)
        active = high >= max(MIN_LEVEL, high.max() * 0.15)
        if not active.any():
            return "lead"
        m, f = levels[:, active]
        if np.mean(m >= DOMINANCE * f) >= 2 / 3:
            return "male"
        if np.mean(f >= DOMINANCE * m) >= 2 / 3:
            return "female"
        if np.mean((m >= DOMINANCE * f) | (f >= DOMINANCE * m)) >= 2 / 3:
            return "lead"
        joint = np.minimum(m, f) >= np.maximum(MIN_LEVEL, DUET_RATIO * high[active])
        return "duet" if joint.mean() >= 0.5 else "lead"
    if strong < DOMINANCE * weak:
        return "lead"
    return "male" if male > female else "female"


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


def _match_duets(cues, features, duets, overlapping, threshold):
    solos = {i: sig for group in features.values() for i, sig in group
             if cues[i].get("role_source") == "manual" and i not in overlapping}
    if not duets or len({cues[i]["singer_id"] for i in solos}) < 2:
        return
    solo_refs = np.stack(list(solos.values()))
    duet_refs = np.stack(duets)
    for group in features.values():
        keep = []
        for i, sig in group:
            if i not in solos and i not in overlapping:
                score = float(np.max(duet_refs @ sig))
                if score >= threshold and score - float(np.max(solo_refs @ sig)) >= MATCH_MARGIN:
                    cues[i].update(role="duet", role_score=round(min(score, 1.), 3))
                    continue
            keep.append((i, sig))
        group[:] = keep


def _assign_groups(cues, groups, role, observed, overlapping, routes, signatures, threshold):
    reserved = {cue["singer_id"] for cue in cues if cue.get("singer_id")}
    free = (f"{role}-{n}" for n in range(1, MAX_SINGERS + 1) if f"{role}-{n}" not in reserved)
    assigned = set()
    for group in groups:
        anchors = {cues[index]["singer_id"] for index, _ in group if cues[index].get("singer_id")}
        if len(anchors) > 1:
            continue
        singer = next(iter(anchors)) if anchors else next(free, None)
        if not singer:
            continue
        label = singer.split("-", 1)[0]
        if label != role:
            # NOTE: A manual label can correct the role, but the audio stays on its measured stem.
            if observed[singer] != {role} or any(i in overlapping for i, _ in group):
                continue
            routes[singer] = role
            refs = np.stack([signatures[i] for i, _ in group if cues[i].get("role_source") == "manual"])
        assigned.add(singer)
        for index, score in group:
            if cues[index].get("role_source") != "auto":
                continue
            if label != role:
                similarity = float(np.max(refs @ signatures[index]))
                if similarity < threshold + MATCH_MARGIN:
                    continue
                cues[index].update(role=label, role_score=round(min(similarity, 1.), 3))
            cues[index].update(singer_id=singer, singer_score=score)
    return assigned


def _spectral_groups(features):
    clusters = []
    for index, signature in features:
        matches = [(min(float(np.dot(signature, other)) for _, other in cluster), position)
                   for position, cluster in enumerate(clusters)]
        best = max(matches, default=(-1, -1))
        if best[0] >= MATCH:
            clusters[best[1]].append((index, signature))
        elif len(clusters) < MAX_SINGERS:
            clusters.append([(index, signature)])
    groups = []
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        groups.append([
            (index, round(max(0, min(1, min(float(np.dot(signature, other)) for _, other in cluster))), 3))
            for index, signature in cluster
        ])
    return groups


def _norm_lyric_key(cue) -> str:
    text = "".join(t.get("text", "") for t in cue.get("tokens", []))
    return "".join(ch for ch in text if ch.isalnum())


def _protect_doubled_solos(cues, features, candidates, audio, encoder):
    for role, group in features.items():
        if len(group) < 10:
            continue
        center = np.mean([vector for _, vector in group], axis=0)
        strength = np.linalg.norm(center)
        if strength < .8:
            continue
        center /= strength
        for index, (stem, score) in candidates.items():
            if stem != role:
                continue
            cue = cues[index]
            clip = _audio_slice(audio, cue["start"], cue["end"])
            vector = extract_timbre_embedding(clip, audio.samplerate, encoder)
            if vector is not None and center @ vector >= .7:
                cue.update(role=stem, role_score=score)
                group.append((index, vector))
        group.sort(key=lambda item: item[0])


def _neural_groups(cues, features, encoder_name, profiles):
    threshold = DEFAULT_THRESHOLDS.get(encoder_name, 0.47)
    strengths = [profiles[i].periodicity for i, _ in features if i in profiles]
    if len(strengths) >= 12 and not any(cues[i].get("role_source") == "manual" for i, _ in features):
        low_periodicity = np.quantile(strengths, .8) < .75
        stable = np.median(strengths) > .85 and np.linalg.norm(np.mean([v for _, v in features], axis=0)) >= .74
        if low_periodicity or stable:
            threshold += .08
    line_keys = [(_norm_lyric_key(cues[idx]), float(cues[idx]["end"]) - float(cues[idx]["start"])) for idx, _ in features]
    return cluster_embeddings(features, distance_threshold=threshold, max_singers=MAX_SINGERS, line_meta=line_keys)


def _split_registers(cues, singers, profiles, routes, overlapping):
    if any(c.get("role_source") == "manual" for c in cues):
        return
    reserved = {cue.get("singer_id") for cue in cues}
    for stem, target in (("male", "female"), ("female", "male")):
        groups = defaultdict(list)
        for i, cue in enumerate(cues):
            name = cue.get("singer_id")
            if name in singers and name not in routes and cue.get("role") == stem and cue.get("role_source") == "auto":
                groups[name].append(i)
        registers = {}
        for name, indices in groups.items():
            pitches = [profiles[i].pitch for i in indices if i in profiles and profiles[i].periodicity >= .70]
            if len(pitches) >= max(3, len(indices) * .55) and not overlapping.intersection(indices):
                registers[name] = np.quantile(pitches, [.25, .75])
        if len(registers) < 2:
            continue
        low = min(registers, key=lambda name: registers[name][1])
        high = max(registers, key=lambda name: registers[name][0])
        lower, upper = registers[low][1], registers[high][0]
        if lower > 250 or upper < max(340, 1.6 * lower):
            continue
        old = low if stem == "female" else high
        new = next((f"{target}-{n}" for n in range(1, MAX_SINGERS + 1)
                    if f"{target}-{n}" not in reserved), None)
        if new:
            for i in groups[old]:
                cues[i].update(role=target, singer_id=new, role_score=min(cues[i]["role_score"], .7))
            reserved.add(new)
            routes[new] = stem
            singers.remove(old)
            singers.add(new)


def _display_names(previous, cues, mode):
    old_cues = previous["cues"]
    old_names = previous.get("singers", {})
    grouped = {}
    for index, cue in enumerate(cues):
        if cue.get("singer_id"):
            grouped.setdefault(cue["singer_id"], []).append(index)
    defaults = default_singer_names(grouped)
    names, claimed, used_names = {}, set(), set()
    manual = {cue.get("singer_id") for cue in cues if cue.get("role_source") == "manual"}
    for singer_id in sorted(grouped, key=lambda name: name not in manual):
        indices = grouped[singer_id]
        if mode == "gender" or singer_id in manual:
            old_id, existing = singer_id, old_names.get(singer_id, {})
        else:
            overlaps = Counter(old_cues[index].get("singer_id") for index in indices if index < len(old_cues))
            old_id, count = overlaps.most_common(1)[0] if overlaps else (None, 0)
            existing = old_names.get(old_id, {}) if old_id and old_id not in claimed and count * 2 >= len(indices) else {}
        gender, number = singer_id.split("-", 1)
        palette = _SINGER_PALETTE.get(gender, ("#B8CCD4",))
        palette_upper = {c.upper() for c in palette}
        default_color = palette[(max(1, int(number)) - 1) % len(palette)]

        raw_name = (existing.get("display_name") or "").strip()
        is_custom_name = bool(raw_name and not is_default_singer_name(old_id, raw_name)
                              and raw_name not in used_names and raw_name not in defaults.values())
        raw_color = (existing.get("color") or "").strip()
        is_custom_color = bool(raw_color and (is_custom_name or raw_color.upper() not in palette_upper))
        if is_custom_name or is_custom_color:
            claimed.add(old_id)

        chosen_name = raw_name if is_custom_name else defaults[singer_id]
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
    spectral = {"male": [], "female": []}
    analyzed = set()
    observed = defaultdict(set)
    duets = []

    vocals_file = None
    if mode == "voices" and vocals_path is not None:
        vp = Path(vocals_path)
        if vp.is_file() and vp.stat().st_size > 44:
            try:
                vocals_file = sf.SoundFile(vp)
            except sf.LibsndfileError:
                vocals_file = None
    calibrate_duets = (
        vocals_file is not None and selected_encoder != "spectral"
        and len({c["singer_id"] for c in cues if c.get("role_source") == "manual" and c.get("singer_id")}) >= 2
        and any(c.get("role_source") == "manual" and c.get("role") == "duet" for c in cues)
    )
    profiles, ensemble, candidates = {}, {}, {}
    overlaps = None
    try:
        if vocals_file is not None and selected_encoder != "spectral" and not calibrate_duets:
            overlaps = overlap_scores(vocals_file, cues)
            for i, cue in enumerate(cues):
                if (is_harmony_cue(cue) or cue.get("role_source") == "manual"
                        or cue.get("overlap_state") in ("suspected", "confirmed")
                        or (cue.get("alignment") or {}).get("estimated")):
                    continue
                samples = _audio_slice(vocals_file, cue["start"], cue["end"], stereo=True)
                profile = vocal_profile(samples, vocals_file.samplerate)
                if profile:
                    profiles[i] = profile
            ensemble = ensemble_lines(profiles, overlaps, cues)
        with sf.SoundFile(male_path) as male, sf.SoundFile(female_path) as female:
            if male.samplerate != female.samplerate:
                raise ValueError("男声与女声音轨采样率不一致")
            for index, cue in enumerate(cues):
                if is_harmony_cue(cue):
                    if cue.get("role_source") != "manual":
                        for field in ("role", "role_source", "role_score", "singer_id", "singer_score"):
                            cue.pop(field, None)
                    continue
                if (cue.get("alignment") or {}).get("estimated"):
                    if cue.get("role_source") == "auto":
                        cue["role_score"] = 0
                        cue.pop("singer_id", None)
                        cue.pop("singer_score", None)
                    continue
                manual = cue.get("role_source") == "manual"
                if manual:
                    if calibrate_duets and cue.get("role") == "duet":
                        clip = _audio_slice(vocals_file, cue["start"], cue["end"])
                        signature = extract_timbre_embedding(clip, vocals_file.samplerate, selected_encoder)
                        if signature is not None:
                            duets.append(signature)
                    if mode != "voices" or not cue.get("singer_id"):
                        continue
                elif cue.get("role_source") != "auto" and cue.get("role", "lead") != "lead":
                    continue
                a = _audio_slice(male, cue["start"], cue["end"])
                b = _audio_slice(female, cue["start"], cue["end"])
                male_level, female_level = _level(a), _level(b)
                strongest, weakest = max(male_level, female_level), min(male_level, female_level)
                role = _stem_role(a, b, male.samplerate, male_level, female_level)
                if manual:
                    if strongest >= MIN_LEVEL:
                        observed[cue["singer_id"]].add(role)
                    if role != cue.get("role") and (selected_encoder == "spectral" or weakest >= BLEED_RATIO * strongest):
                        continue
                else:
                    analyzed.add(index)
                    cue.pop("singer_id", None)
                    cue.pop("singer_score", None)
                    cue.update(role_source="auto", role=role)
                    cue["role_score"] = round(strongest ** 2 / (male_level ** 2 + female_level ** 2), 3) if strongest else 0.0
                if role not in ("male", "female"):
                    continue
                if index in ensemble and not manual:
                    candidates[index] = (role, cue["role_score"])
                    cue.update(role="duet", role_score=ensemble[index])
                    continue
                if mode == "gender":
                    cue["singer_id"] = f"{role}-1"
                elif cue.get("overlap_state") not in ("suspected", "confirmed"):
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
                            if fallback is not None and (not manual or role == cue.get("role")):
                                spectral[role].append((index, fallback))
                    if signature is not None:
                        features[role].append((index, signature))
        if candidates:
            _protect_doubled_solos(cues, features, candidates, vocals_file, selected_encoder)
    finally:
        if vocals_file is not None:
            vocals_file.close()

    # Preserve opposite-gender overlaps when stem energy is ambiguous
    preserved = set()
    overlapping = set()
    active = []
    for index, cue in enumerate(cues):
        if is_harmony_cue(cue):
            continue
        active = [other for other in active if cues[other]["end"] > cue["start"]]
        for other in active:
            overlapping.update((other, index))
            old_roles = {project["cues"][other].get("role", "lead"), project["cues"][index].get("role", "lead")}
            new_roles = {cues[other].get("role", "lead"), cue.get("role", "lead")}
            if old_roles == {"male", "female"} and new_roles != old_roles:
                # NOTE: Existing opposite-gender overlaps remain valid when stem energy is ambiguous.
                for affected in (other, index):
                    original = project["cues"][affected]
                    if affected in preserved or affected not in analyzed:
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

    assigned = sum(index not in preserved and cues[index]["role"] != "lead" for index in analyzed)
    uncertain = len(analyzed) - assigned

    routes = {}
    if mode == "voices":
        if not any(features.values()) and any(spectral.values()):
            features = spectral
            selected_encoder = "spectral"
        if preserved:
            features = {role: [(idx, sig) for idx, sig in items if idx not in preserved]
                        for role, items in features.items()}
        is_spectral = selected_encoder == "spectral"
        identity_method = "spectral-clustering-v1" if is_spectral else f"{selected_encoder}-upgma"
        singers = set()
        threshold = 1 - DEFAULT_THRESHOLDS.get(selected_encoder, 0.47)
        if duets and not is_spectral:
            _match_duets(cues, features, duets, overlapping, threshold)
        for role, items in features.items():
            groups = _spectral_groups(items) if is_spectral else _neural_groups(cues, items, selected_encoder, profiles)
            singers.update(_assign_groups(cues, groups, role, observed, overlapping, routes, dict(items), threshold))
        if any(cues[i].get("role") == "duet" for i in candidates) and not is_spectral:
            _split_registers(cues, singers, profiles, routes, overlapping)
        identities = {role: sum(name.startswith(role + "-") for name in singers) for role in features}
    else:
        identities = {}
        identity_method = None

    result["singers"] = _display_names(project, cues, mode)
    result["singer_analysis"] = {
        "mode": mode,
        "method": "bs-roformer-stem-energy",
        "identity_method": identity_method,
        **({"overlap_method": "m0tet-linear" if overlaps is not None else "vocal-texture"} if profiles else {}),
        "assigned": assigned,
        "uncertain": uncertain,
        "identities": identities,
        **({"stem_by_singer": routes} if routes else {}),
    }
    if mode == "voices":
        result["singer_analysis"]["unmatched"] = sum(
            i in preserved or (cues[i]["role"] != "duet" and not cues[i].get("singer_id")) for i in analyzed
        )
    return result
# endregion
