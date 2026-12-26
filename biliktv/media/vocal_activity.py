"""Within-song vocal texture and optional multi-voice activity estimates."""
import os
from pathlib import Path
from typing import NamedTuple

import numpy as np

from .timbre import resample_mono


class Profile(NamedTuple):
    pitch: float
    periodicity: float
    spread: float
    width: float
    level: float


def vocal_profile(samples, rate):
    mono = samples.mean(axis=1)
    level = float(np.sqrt(np.mean(mono ** 2))) if len(mono) else 0.
    if not np.isfinite(level) or level < 0.005 or len(mono) < rate * .65:
        return None
    width = np.sqrt(np.mean((samples[:, 0] - mono) ** 2)) / level
    x = resample_mono(mono, rate, 8000)
    frames = np.lib.stride_tricks.sliding_window_view(x, 512)[::256]
    active = frames[np.mean(frames ** 2, axis=1) > (.4 * level) ** 2]
    if len(active) < 10:
        return None
    power = abs(np.fft.rfft(active * np.hanning(512), n=1024)) ** 2
    ac = np.fft.irfft(power)
    ac /= np.maximum(ac[:, :1], 1e-12)
    band = ac[:, 8:90]
    peaks = np.where((ac[:, 7:89] < band) & (ac[:, 9:91] < band), band, 0.)
    strength = peaks.max(axis=1)
    voiced = strength >= .55
    if voiced.sum() < 8:
        return None
    lag = 8 + np.argmax(peaks[voiced] >= .9 * strength[voiced, None], axis=1)
    power /= np.maximum(power.sum(axis=1, keepdims=True), 1e-12)
    spread = -(power * np.log2(power + 1e-12)).sum(axis=1).mean()
    return Profile(float(np.median(8000 / lag)), float(np.median(strength)), float(spread), float(width), level)


def ensemble_lines(profiles, overlaps, cues=None):
    if len(profiles) < 10:
        return {}
    lower, upper = np.quantile(list(profiles.values()), [.2, .8], axis=0)
    _, _, spread, width, level = lower
    if upper[1] < .75 or upper[1] - lower[1] < .10:
        return {}
    candidates = {}
    for i, p in profiles.items():
        if overlaps is not None and overlaps[i] >= .9 and p.periodicity < .90:
            candidates[i] = overlaps[i]
            continue
        if p.periodicity >= upper[1] - .06 or (p.width < .16 and p.periodicity >= .70):
            continue
        if overlaps is not None and overlaps[i] >= .80 and p.periodicity < .86:
            candidates[i] = overlaps[i]
            continue
        if p.periodicity >= .76 or p.spread < spread + .38:
            continue
        if p.width >= max(.18, width * 1.35) or (p.level >= 1.20 * level and p.spread >= spread + .55):
            candidates[i] = .7

    def adjacent(left, right):
        return cues is None or 0 <= cues[right]["start"] - cues[left]["end"] <= 2.0

    confirmed = {i: score for i, score in candidates.items()
                 if (i - 1 in candidates and adjacent(i - 1, i)) or (i + 1 in candidates and adjacent(i, i + 1))}
    if not confirmed:
        # NOTE: Equal-level or mono mixes can conceal the width and energy change between solo and ensemble.
        for i, p in profiles.items():
            if p.periodicity >= upper[1] - .15 or p.spread < spread + .75:
                continue
            for j in (i - 1, i + 1):
                other = profiles.get(j)
                if (other and adjacent(min(i, j), max(i, j)) and other.spread >= spread + .5
                        and other.periodicity < upper[1] - .12):
                    confirmed[i] = confirmed[j] = .6
        return confirmed
    if len(confirmed) >= 4:
        for step in (1, -1):
            for i in sorted(profiles, reverse=step < 0):
                p = profiles[i]
                if (i - step in confirmed and adjacent(min(i, i - step), max(i, i - step))
                        and p.spread > spread + .38 and p.periodicity < .74
                        and p.level > 1.05 * level and p.width >= .16):
                    confirmed.setdefault(i, .6)
    return confirmed


def overlap_scores(audio, cues):
    location = os.environ.get("BILIKTV_M0TET_DIR")
    if not location:
        return None
    folder = Path(location).resolve()
    if not all((folder / name).is_file() for name in ("model.safetensors", "train_config.yaml")):
        raise ValueError("请将 BILIKTV_M0TET_DIR 指向已下载的 M0TET linear 权重目录")
    try:
        import torch
        from m0tet import M0TET
    except ImportError as exc:
        raise RuntimeError("当前环境未安装 M0TET，详见音色区分文档") from exc
    model = M0TET.from_pretrained(str(folder), subfolder=None)
    audio.seek(0)
    spans = []
    frames = round(15 * model.sr / model.hop)
    block = round(frames * model.hop * audio.samplerate / model.sr)
    for samples in audio.blocks(blocksize=block, dtype="float32", always_2d=True):
        x = resample_mono(samples.mean(axis=1), audio.samplerate, model.sr)
        count = min(frames, (len(x) + model.hop - 1) // model.hop)
        if len(x) < model.sr:
            x = np.pad(x, (0, model.sr - len(x)))
        logits = model.segment(torch.from_numpy(x))["voicing_logits"]
        spans.append((logits[:count] > 0).sum(dim=1).cpu().numpy())
    activity = np.concatenate(spans) if spans else np.empty(0)
    hz = model.sr / model.hop
    scores = []
    for cue in cues:
        region = activity[round((cue["start"] + .12) * hz):max(0, round((cue["end"] - .12) * hz))]
        active = np.count_nonzero(region)
        scores.append(round(np.count_nonzero(region >= 2) / active, 3) if active >= hz * .45 else 0.)
    return scores
