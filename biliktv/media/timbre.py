"""Local vocal timbre encoders and UPGMA clustering. See docs/TIMBRE_DIARIZATION.md."""
import functools
import hashlib
import math
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np

from ..core.models import CAMPPLUS_ONNX, ERES2NETV2_ONNX, model_path, prepare

ERES2NETV2_FILE = f"voice-matching/{ERES2NETV2_ONNX}"
CAMPPLUS_FILE = f"voice-matching/{CAMPPLUS_ONNX}"
ENCODER_FILES = {
    "3dspeaker-fusion": (ERES2NETV2_FILE, CAMPPLUS_FILE),
    "3dspeaker-eres2netv2": (ERES2NETV2_FILE,),
    "3dspeaker-campplus": (CAMPPLUS_FILE,),
}

# NOTE: 0.65/0.35 balances ERes2NetV2 cross-style stability with CAM++ multi-singer separation.
FUSION_WEIGHTS = (0.65, 0.35)
MATCH_MARGIN = 0.035
DEFAULT_THRESHOLDS = {
    "3dspeaker-fusion": 0.47,
    "3dspeaker-eres2netv2": 0.48,
    "3dspeaker-campplus": 0.48,
}


# region Audio windowing
# Normalize vectors to unit L2 norm along the last axis.
def unit_vector(vector: np.ndarray) -> np.ndarray:
    arr = np.asarray(vector, dtype=np.float64)
    norm = np.linalg.norm(arr, axis=-1, keepdims=True)
    return arr / np.maximum(norm, 1e-12)


# Resample mono waveform to target sample rate using polyphase filtering.
def resample_mono(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    if source_rate == target_rate or not len(samples):
        return np.asarray(samples, dtype=np.float32)
    from scipy.signal import resample_poly

    divisor = math.gcd(int(source_rate), int(target_rate))
    resized = resample_poly(samples, int(target_rate) // divisor, int(source_rate) // divisor)
    return np.asarray(resized, dtype=np.float32)


# Trim edge silence and slice voiced audio into overlapping analysis windows.
def voiced_windows(
    samples: np.ndarray,
    rate: int,
    *,
    window_seconds: float = 2.6,
    hop_seconds: float = 0.8,
    min_seconds: float = 0.6,
    min_rms: float = 0.005,
) -> list[np.ndarray]:
    if len(samples) < int(min_seconds * rate):
        return []
    frame = max(1, int(0.05 * rate))
    count = len(samples) // frame
    if count >= 4:
        blocks = samples[: count * frame].reshape(count, frame)
        rms = np.sqrt(np.mean(np.square(blocks, dtype=np.float64), axis=1))
        gate = max(float(np.max(rms)) * 0.18, min_rms)
        voiced = np.where(rms >= gate)[0]
        if len(voiced) >= 2:
            left = max(0, int(voiced[0]) * frame)
            right = min(len(samples), (int(voiced[-1]) + 1) * frame)
            if right - left >= int(min_seconds * rate):
                samples = samples[left:right]
    win = int(round(window_seconds * rate))
    hop = max(1, int(round(hop_seconds * rate)))
    if len(samples) <= win:
        level = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
        return [samples] if level >= min_rms else []
    last = len(samples) - win
    starts = list(range(0, last + 1, hop))
    if starts[-1] != last:
        starts.append(last)
    chunks = []
    for start in starts:
        chunk = samples[start : start + win]
        if float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64)))) >= min_rms:
            chunks.append(chunk)
    return chunks
# endregion


# region Neural encoders
def _resolve_weight(relative_name: str) -> Path | None:
    primary = model_path(relative_name)
    return primary if primary.is_file() else None


# Download and verify default 3D-Speaker ONNX weights when missing in AI environments.
def ensure_timbre_models(*, progress=lambda *_: None, check=lambda: None) -> bool:
    try:
        import onnxruntime  # noqa: F401
        import scipy.signal  # noqa: F401
        import torch  # noqa: F401
        import torchaudio  # noqa: F401
    except (ImportError, OSError):
        return False
    if _resolve_weight(ERES2NETV2_FILE) and _resolve_weight(CAMPPLUS_FILE):
        return True
    prepare("3dspeaker-timbre", progress=progress, check=check)
    return bool(_resolve_weight(ERES2NETV2_FILE) and _resolve_weight(CAMPPLUS_FILE))


# Detect the highest-priority local timbre encoder available in the current runtime.
def available_encoder(preferred: str = "auto") -> str:
    if preferred == "spectral":
        return "spectral"
    try:
        import onnxruntime  # noqa: F401
        import scipy.signal  # noqa: F401
        import torch  # noqa: F401
        import torchaudio  # noqa: F401

        ort_ok = True
    except (ImportError, OSError):
        ort_ok = False
    eres = _resolve_weight(ERES2NETV2_FILE) if ort_ok else None
    camp = _resolve_weight(CAMPPLUS_FILE) if ort_ok else None

    if preferred in ("3dspeaker-fusion", "eres2netv2+campplus"):
        if eres and camp:
            return "3dspeaker-fusion"
        raise ValueError("缺少 3D-Speaker 双声纹 ONNX 权重或推理依赖")
    if preferred in ("3dspeaker-eres2netv2", "eres2netv2"):
        if eres:
            return "3dspeaker-eres2netv2"
        raise ValueError("缺少 ERes2NetV2 ONNX 权重或推理依赖")
    if preferred in ("3dspeaker-campplus", "campplus"):
        if camp:
            return "3dspeaker-campplus"
        raise ValueError("缺少 CAM++ ONNX 权重或推理依赖")
    if preferred != "auto":
        raise ValueError(f"未知音色编码器: {preferred}")

    if eres and camp:
        return "3dspeaker-fusion"
    if eres:
        return "3dspeaker-eres2netv2"
    if camp:
        return "3dspeaker-campplus"
    return "spectral"


@functools.lru_cache(maxsize=4)
def _load_onnx_session(path: str, size: int, mtime_ns: int):
    import onnxruntime as ort
    import torch

    providers = ["CPUExecutionProvider"]
    if torch.cuda.is_available() and "CUDAExecutionProvider" in ort.get_available_providers():
        providers = [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}), "CPUExecutionProvider"]
    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(path, sess_options=options, providers=providers)
    meta = session.get_modelmeta().custom_metadata_map
    normalized = meta.get("normalize_samples") == "1"
    return session, session.get_inputs()[0].name, (1.0 if normalized else 32768.0), ("povey" if normalized else "hamming")


def _fbank(chunks, scale, window_type):
    import torch
    import torchaudio

    frames = []
    for chunk in chunks:
        if float(np.max(np.abs(chunk))) < 1e-6:
            continue
        waveform = torch.from_numpy(chunk)[None] * scale
        features = torchaudio.compliance.kaldi.fbank(
            waveform,
            num_mel_bins=80,
            frame_length=25,
            frame_shift=10,
            dither=0.0,
            sample_frequency=16000,
            window_type=window_type,
            use_energy=False,
        )
        # NOTE: Stationary pure tones collapse under CMVN; reject non-vocal stationary signals.
        if float(features.std(dim=0).mean()) < 0.60:
            continue
        features -= features.mean(dim=0, keepdim=True)
        frames.append(features.numpy())
    return np.stack(frames) if frames else None


def _weight_revision(path):
    stat = path.stat()
    return str(path), stat.st_size, stat.st_mtime_ns


def _encode_onnx_16k(chunks: list[np.ndarray], weights: tuple[Path, ...]) -> np.ndarray | None:
    embeddings = []
    previous = None
    for weight in weights:
        session, name, scale, window = _load_onnx_session(*_weight_revision(weight.resolve()))
        if previous != (scale, window):
            features = _fbank(chunks, scale, window)
            if features is None:
                return None
            previous = (scale, window)
        raw = session.run(None, {name: features})[0]
        valid = np.isfinite(raw).all(axis=1) & (np.linalg.norm(raw, axis=1) > 1e-8)
        if not valid.any():
            return None
        embeddings.append(unit_vector(unit_vector(raw[valid]).mean(axis=0)))
    if len(embeddings) == 1:
        return embeddings[0]
    # NOTE: Weighted concatenation of unit vectors preserves exact score-level cosine fusion under dot product.
    return unit_vector(np.concatenate([math.sqrt(w) * vec for w, vec in zip(FUSION_WEIGHTS, embeddings, strict=True)]))


_EMBEDDINGS = OrderedDict()
_CACHE_LOCK = threading.Lock()
_MAX_EMBEDDINGS = 512


# Extract a single L2-normalized timbre embedding for one vocal segment.
def extract_timbre_embedding(
    samples: np.ndarray,
    rate: int,
    encoder: str,
    *,
    min_seconds: float = 0.65,
    min_rms: float = 0.005,
) -> np.ndarray | None:
    if len(samples) < int(min_seconds * rate) or not np.isfinite(samples).all():
        return None
    if encoder not in ENCODER_FILES:
        raise ValueError(f"不支持的神经音色编码器: {encoder}")
    weights = tuple(model_path(name).resolve() for name in ENCODER_FILES[encoder])
    revisions = tuple(_weight_revision(path) for path in weights)
    digest = hashlib.blake2b(np.ascontiguousarray(samples), digest_size=16).digest()
    key = (digest, samples.dtype.str, rate, min_seconds, min_rms, revisions)
    with _CACHE_LOCK:
        if key in _EMBEDDINGS:
            _EMBEDDINGS.move_to_end(key)
            cached = _EMBEDDINGS[key]
            return cached.copy() if cached is not None else None
    wav_16k = resample_mono(samples, rate, 16000)
    chunks = voiced_windows(wav_16k, 16000, min_seconds=min_seconds, min_rms=min_rms)
    embedding = _encode_onnx_16k(chunks, weights) if chunks else None
    with _CACHE_LOCK:
        _EMBEDDINGS[key] = embedding.copy() if embedding is not None else None
        if len(_EMBEDDINGS) > _MAX_EMBEDDINGS:
            _EMBEDDINGS.popitem(last=False)
    return embedding
# endregion


# region Clustering
def _average_linkage(matrix, threshold):
    similarity = matrix @ matrix.T
    np.fill_diagonal(similarity, -np.inf)
    active = {pos: [pos] for pos in range(len(matrix))}
    chain, groups = [], []
    while active:
        if not chain:
            chain.append(next(iter(active)))
        left = chain[-1]
        right = int(similarity[left].argmax())
        if similarity[left, right] < 1 - threshold:
            groups.append(active.pop(chain.pop()))
            similarity[:, left] = -np.inf
            continue
        # NOTE: For average linkage, reciprocal nearest neighbors can merge without rescanning every pair.
        if len(chain) < 2 or similarity[left, right] > similarity[left, chain[-2]]:
            chain.append(right)
            continue
        right = chain[-2]
        del chain[-2:]
        a, b = len(active[left]), len(active[right])
        similarity[right] = (a * similarity[left] + b * similarity[right]) / (a + b)
        similarity[:, right] = similarity[right]
        similarity[:, left] = -np.inf
        active[right].extend(active.pop(left))
    return groups


# Group L2-normalized timbre embeddings with UPGMA average-linkage clustering and single-singer guard.
def cluster_embeddings(
    items: list[tuple[int, np.ndarray]],
    *,
    distance_threshold: float = 0.47,
    max_singers: int = 8,
    line_meta: list[tuple[str, float]] | None = None,
) -> list[list[tuple[int, float]]]:
    if len(items) < 2:
        return []
    indices = [idx for idx, _ in items]
    matrix = unit_vector(np.stack([vec for _, vec in items]))
    if not np.isfinite(matrix).all() or not 0 <= distance_threshold <= 2:
        raise ValueError("音色特征或聚类阈值无效")
    clusters = _average_linkage(matrix, distance_threshold)
    confident_candidates = [group for group in clusters if len(group) >= 2]
    # NOTE: Short identical-text refrain pairs share strong phonetic Fbank activation; dissolve them into attachment pool.
    if line_meta is not None and len(confident_candidates) > 1 and len(line_meta) == len(items):
        filtered = [
            group
            for group in confident_candidates
            if not (
                len(group) == 2
                and line_meta[group[0]][0]
                and len({line_meta[p][0] for p in group}) == 1
                and max(line_meta[p][1] for p in group) < 2.4
            )
        ]
        if filtered:
            confident_candidates = filtered

    confident = sorted(
        confident_candidates,
        key=lambda group: (-len(group), min(indices[p] for p in group)),
    )[:max_singers]
    if not confident:
        return []

    # Guard against splitting small style/register excursions in solo songs
    if len(confident) > 1 and len(confident[0]) >= 0.80 * len(items):
        dominant = confident[0]
        kept, absorbed = [dominant], []
        centroid = matrix[dominant].mean(axis=0)
        for group in confident[1:]:
            cross_sim = float(centroid @ matrix[group].mean(axis=0))
            if len(group) <= 3 and cross_sim >= 0.32:
                absorbed.extend(group)
            else:
                kept.append(group)
        if absorbed:
            kept[0] = sorted(kept[0] + absorbed)
        confident = kept

    # Attach isolated lines when closely and unambiguously matching an established singer cluster
    claimed = {pos for group in confident for pos in group}
    attach_floor = 1.0 - distance_threshold - 0.05
    cores = [matrix[group] for group in confident]
    centers = np.stack([core.mean(axis=0) for core in cores])
    nearest = unit_vector(centers)
    for pos in range(len(items)):
        if pos in claimed:
            continue
        scores = centers @ matrix[pos]
        best_group = int(scores.argmax())
        if len(scores) > 1 and scores[best_group] - np.partition(scores, -2)[-2] < MATCH_MARGIN:
            continue
        if scores[best_group] < attach_floor:
            matches = cores[best_group] @ matrix[pos]
            if np.partition(matches, -2)[-2:].mean() < attach_floor:
                if len(cores[best_group]) < 4 or scores[best_group] < attach_floor - .12:
                    continue
                votes = nearest @ matrix[pos]
                if votes[best_group] < attach_floor or (len(votes) > 1 and
                        votes[best_group] - np.max(np.delete(votes, best_group)) < 2 * MATCH_MARGIN):
                    continue
        confident[best_group].append(pos)

    # Order clusters by first lyric appearance and compute per-line cluster affinity
    confident.sort(key=lambda group: min(indices[p] for p in group))
    result = []
    for group in confident:
        positions = sorted(group, key=indices.__getitem__)
        vectors = matrix[positions]
        scores = np.einsum("ij,ij->i", vectors, vectors.sum(axis=0) - vectors) / (len(group) - 1)
        result.append([(indices[pos], round(float(score), 3)) for pos, score in zip(positions, np.clip(scores, 0, 1))])
    return result
# endregion
