import copy
import math
import numpy as np

KRUMHANSL_MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
KRUMHANSL_MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)


# region Musical structure
def track_beats(activations, fps):
    from madmom.features.beats import DBNBeatTrackingProcessor

    activations = np.asarray(activations, dtype=float)
    if (activations.ndim != 1 or not np.isfinite(activations).all()
            or np.any((activations < 0) | (activations > 1)) or not np.isfinite(fps) or fps <= 0):
        raise ValueError('节拍概率或采样率无效')
    decoder = DBNBeatTrackingProcessor(fps=fps, min_bpm=55, max_bpm=215,
                                      transition_lambda=100, threshold=.5)
    return decoder(np.clip(activations, 1e-5, 1 - 1e-5))


def make_bars(edges, downbeats, meter_sections=None):
    edges = np.asarray(edges, dtype=float)
    if edges.ndim != 1 or len(edges) < 2 or not np.isfinite(edges).all() or np.any(np.diff(edges) <= 0):
        raise ValueError("无法建立有效的歌曲拍点")
    positions = sorted({int(np.argmin(abs(edges - beat))) for beat in downbeats
                        if np.isfinite(beat) and edges[0] <= beat <= edges[-1]})
    boundaries = sorted({0, len(edges) - 1, *positions})
    meters = {}
    if meter_sections:
        anchors = [int(np.argmin(abs(edges - section['start']))) for section in meter_sections]
        if anchors[-1] >= len(edges) - 1 or any(a >= b for a, b in zip(anchors, anchors[1:])):
            raise ValueError('拍号变化点须对应不同的歌曲拍点')
        boundaries = [p for p in boundaries if p < anchors[0]]
        for section, first, last in zip(meter_sections, anchors, [*anchors[1:], len(edges) - 1]):
            numerator = section['numerator']
            if section['denominator'] != 4 or not 2 <= numerator <= 12:
                raise ValueError('分段拍号须为每小节 2–12 个四分音符拍')
            starts = range(first, last, numerator)
            boundaries.extend(starts)
            meters.update({start: numerator for start in starts})
        boundaries.append(len(edges) - 1)
    bars = []
    for start, end in zip(boundaries, boundaries[1:]):
        bars.append({"start": float(edges[start]), "end": float(edges[end]), "beats": end - start,
                     "bpm": float(60 / np.median(np.diff(edges[start:end + 1]))),
                     "complete": end - start == meters[start] if start in meters else start in positions and end in positions,
                     "quarter_beats_per_bar": meters.get(start),
                     "key": None, "pattern": []})
    return bars


def interval_mean(frames, hop, start, end):
    first = max(0, int(np.floor(start / hop)))
    last = min(len(frames), int(np.ceil(end / hop)))
    if first >= last:
        return np.zeros(frames.shape[1])
    times = np.arange(first, last) * hop
    weights = np.minimum(times + hop, end) - np.maximum(times, start)
    return np.average(frames[first:last], axis=0, weights=np.maximum(weights, 1e-10))


def estimate_keys(bars, melody, melody_hop, backing, backing_hop, cadences=None):
    major = np.array(KRUMHANSL_MAJOR)
    minor = np.array(KRUMHANSL_MINOR)
    profiles = np.array([np.roll(profile, root) for profile in (major, minor) for root in range(12)])
    profiles -= profiles.mean(axis=1, keepdims=True)
    profiles /= np.linalg.norm(profiles, axis=1, keepdims=True)
    emissions, supported = [], []
    for i, bar in enumerate(bars):
        left, right = max(0, i - 3), min(len(bars), i + 4)
        start, end = bars[left]['start'], bars[right - 1]['end']
        voice = interval_mean(melody, melody_hop, start, end)
        music = interval_mean(backing, backing_hop, start, end)
        histogram = (.7 * voice / max(voice.sum(), 1e-9) + .3 * music / max(music.sum(), 1e-9)
                     if voice.sum() > .01 else music)
        histogram -= histogram.mean()
        supported.append(np.linalg.norm(histogram) > 1e-7)
        score = profiles @ histogram / max(np.linalg.norm(histogram), 1e-9) * 6
        if cadences is not None:
            score += 4 * cadences[left:right].mean(axis=0)
        emissions.append(score)
    if not bars:
        return []
    emissions = np.array(emissions)
    transitions = np.full((24, 24), -4.)
    np.fill_diagonal(transitions, 0)
    for root in range(12):
        transitions[root, 12 + (root + 9) % 12] = -2.
        transitions[12 + (root + 9) % 12, root] = -2.
    path = decode_path(emissions, lambda _: transitions)
    result = []
    for index, state in enumerate(path):
        if not supported[index]:
            result.append(None)
            continue
        other = np.max(np.delete(emissions[index], state))
        result.append({"root": int(state % 12), "mode": "major" if state < 12 else "minor",
                       "confidence": float(np.clip((emissions[index, state] - other) / 2, 0, 1)),
                       "reviewed": False})
    return result


def cadence_evidence(bars, posterior, hop, candidates):
    weights = np.array([interval_mean(posterior, hop, bar['start'], bar['end']) for bar in bars])
    evidence = np.zeros((len(bars), 24))
    for mode in range(2):
        functions = ({0: ('maj', 'maj7'), 2: ('min', 'min7'), 4: ('min', 'min7'), 5: ('maj', 'maj7'),
                      7: ('maj', '7'), 9: ('min', 'min7'), 11: ('dim',)} if mode == 0 else
                     {0: ('min', 'min7'), 2: ('dim',), 3: ('maj', 'maj7'), 5: ('min', 'min7'),
                      7: ('min', 'min7', 'maj', '7'), 8: ('maj', 'maj7'), 10: ('maj', '7'), 11: ('dim',)})
        for root in range(12):
            tonic = [i for i, c in enumerate(candidates) if c['root'] == root
                     and c['quality'] in (('maj', 'maj7') if mode == 0 else ('min', 'min7'))]
            dominant = [i for i, c in enumerate(candidates) if c['root'] == (root + 7) % 12
                        and c['quality'] in ('maj', '7')]
            tonic_weight = weights[:, tonic].sum(axis=1)
            dominant_weight = weights[:, dominant].sum(axis=1)
            compatible = [i for i, c in enumerate(candidates) if c['root'] is not None
                          and c['quality'] in functions.get((c['root'] - root) % 12, ())]
            evidence[:, mode * 12 + root] = tonic_weight + 2 * weights[:, compatible].sum(axis=1)
            evidence[1:, mode * 12 + root] += 4 * dominant_weight[:-1] * tonic_weight[1:]
    return evidence
# endregion


# region Sequence decoding
def chord_segments(path, posterior, edges, candidates):
    segments, start = [], 0
    for end in range(1, len(path) + 1):
        if end < len(path) and path[end] == path[start]:
            continue
        choice = int(path[start])
        strengths = posterior[start:end].mean(axis=0)
        alternatives = np.argsort(-strengths, kind='stable')
        segments.append({**candidates[choice], 'start': float(edges[start]), 'end': float(edges[end]),
                         'confidence': float(strengths[choice]),
                         'alternatives': [{**candidates[int(i)], 'confidence': float(strengths[i])}
                                          for i in alternatives if i != choice][:3]})
        start = end
    return segments


def acoustic_chords(posterior, hop, duration, candidates, max_segments=10000):
    count = min(len(posterior), int(np.ceil(duration / hop)))
    if (count < 1 or posterior.ndim != 2 or posterior.shape[1] != len(candidates)
            or not np.isfinite(posterior).all() or np.any((posterior < 0) | (posterior > 1))):
        raise ValueError('原始和弦证据无效')
    choices = posterior[:count].argmax(axis=1)
    run_count = 1 + np.count_nonzero(np.diff(choices))
    # NOTE: ponytail: sample above the JSON segment cap; preserve full frame history in a separate artifact when needed.
    stride = max(1, int(np.ceil(count / max_segments))) if run_count > max_segments else 1
    indices = np.arange(0, count, stride)
    edges = np.r_[indices * hop, duration]
    return chord_segments(choices[indices], posterior[indices], edges, candidates), stride


def pitch_points(pitch, periodicity, first_frame, hop, duration, stride=1):
    if (not np.isfinite(periodicity).all() or np.any((periodicity < 0) | (periodicity > 1))
            or len(pitch) != len(periodicity)):
        raise ValueError('旋律周期性证据无效')
    result = []
    for index in range((-first_frame) % stride, len(pitch), stride):
        time = (first_frame + index) * hop
        if time >= duration:
            break
        hz = float(pitch[index]) if np.isfinite(pitch[index]) and pitch[index] > 0 else None
        value = float(periodicity[index])
        result.append({'time': round(time, 6), 'hz': round(hz, 4) if hz is not None else None,
                       'periodicity': round(value, 6), 'reliable': hz is not None and value >= .35})
    return result


def decode_path(emissions, transition):
    scores = emissions[0].copy()
    previous = np.zeros(emissions.shape, dtype=np.int32)
    for index in range(1, len(emissions)):
        choices = scores[:, None] + transition(index)
        previous[index] = np.argmax(choices, axis=0)
        scores = choices[previous[index], np.arange(len(scores))] + emissions[index]
    path = np.empty(len(emissions), dtype=np.int32)
    path[-1] = np.argmax(scores)
    for index in range(len(path) - 2, -1, -1):
        path[index] = previous[index + 1, path[index + 1]]
    return path


def decode_beats(log_scores, hop, edges, bars, candidates):
    if not np.isfinite(log_scores).all() or log_scores.shape[1] != len(candidates):
        raise ValueError("和弦候选概率无效")
    emissions = np.array([interval_mean(log_scores, hop, start, end) for start, end in zip(edges, edges[1:])])
    bar_starts = np.array([bar['start'] for bar in bars])
    bar_indices = np.maximum(0, np.searchsorted(bar_starts, edges[:-1], side='right') - 1)
    for index, bar_index in enumerate(bar_indices):
        key = bars[bar_index]['key']
        if key is None:
            continue
        scale = (0, 2, 4, 5, 7, 9, 11) if key['mode'] == 'major' else (0, 2, 3, 5, 7, 8, 10, 11)
        allowed = {(key['root'] + degree) % 12 for degree in scale}
        for state, candidate in enumerate(candidates):
            pitches = candidate.get('pitches', [])
            if pitches:
                emissions[index, state] -= .7 * key['confidence'] * sum(p not in allowed for p in pitches) / len(pitches)

    function_bonus = np.zeros((len(candidates), len(candidates)))
    for first, source in enumerate(candidates):
        for second, target in enumerate(candidates):
            if source['root'] is not None and target['root'] is not None:
                if (source['root'] - target['root']) % 12 == 7 and source['quality'] in ('maj', '7'):
                    function_bonus[first, second] = .25

    def transition(index):
        downbeat = abs(edges[index] - bars[bar_indices[index]]['start']) < 1e-5
        result = function_bonus - (1.2 if downbeat else 2.8)
        np.fill_diagonal(result, 0)
        return result

    path = decode_path(emissions, transition)
    posterior = np.exp(emissions - emissions.max(axis=1, keepdims=True))
    posterior /= posterior.sum(axis=1, keepdims=True)
    return path, posterior
# endregion


# region Structure corrections
# Recompute bar boundaries and local key overrides for user-adjusted beats and meter sections.
def derive_correction(analysis, correction):
    structure = analysis.get("structure")
    if not structure:
        raise ValueError("节拍校正需要已有结构化分析")
    duration = analysis["duration"]
    edges = correction["beats"]
    if (
        len(edges) < 2
        or edges[0] != 0
        or abs(edges[-1] - duration) > 1e-6
        or any(not math.isfinite(a) or not 0 <= a < b <= duration for a, b in zip(edges, edges[1:]))
    ):
        raise ValueError("校正拍点须严格递增，从零覆盖到歌曲末尾")
    edge_set = set(edges)
    sections = correction["meter_sections"]
    if (
        any(s["start"] not in edge_set or s["start"] >= duration for s in sections)
        or any(a["start"] >= b["start"] for a, b in zip(sections, sections[1:]))
    ):
        raise ValueError("首拍与拍号变化须位于不同的歌曲拍点")
    bars = make_bars(edges, [b["start"] for b in structure["bars"]], sections)
    boundaries = {bar["start"] for bar in bars} | {duration}
    previous = 0.0
    for interval in correction["local_keys"]:
        if (
            not previous <= interval["start"] < interval["end"] <= duration
            or interval["start"] not in boundaries
            or interval["end"] not in boundaries
        ):
            raise ValueError("局部调性须有序、无重叠并覆盖完整小节")
        previous = interval["end"]
    for bar in bars:
        original = next((b for b in structure["bars"] if b["start"] <= bar["start"] < b["end"]), None)
        bar["key"] = copy.deepcopy(original["key"]) if original else None
        override = next((k for k in correction["local_keys"] if k["start"] <= bar["start"] < k["end"]), None)
        if override:
            bar["key"] = {**override["key"], "confidence": 1.0, "reviewed": True}
    return {**correction, "bars": bars}


# Return the active beat/bar structure, preferring confirmed manual corrections when present.
def effective_structure(analysis, require_confirmed: bool = False):
    correction = analysis.get("structure_correction")
    if correction:
        if require_confirmed and not correction["confirmed"]:
            raise ValueError("节拍校正尚未确认应用，请先在和声页复核并保存")
        return {
            **analysis["structure"],
            "beats": correction["beats"],
            "bars": correction["bars"],
            "meter_sections": correction["meter_sections"],
            "manual": True,
        }
    return analysis.get("structure")
# endregion
