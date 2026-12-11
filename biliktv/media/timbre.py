"""Local vocal timbre encoders and UPGMA clustering. See docs/TIMBRE_DIARIZATION.md."""
import functools
import math
import os
import sys
from pathlib import Path

import numpy as np

from ..core.models import model_path, prepare

ERES2NETV2_FILE = "voice-matching/3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx"
CAMPPLUS_FILE = "voice-matching/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
SONY_BYOL_FILE = "singer-identity/byol/model.ts"

# NOTE: 0.65/0.35 balances ERes2NetV2 cross-style stability with CAM++ multi-singer separation.
FUSION_WEIGHTS = (0.65, 0.35)
DEFAULT_THRESHOLDS = {
    "3dspeaker-fusion": 0.47,
    "3dspeaker-eres2netv2": 0.48,
    "3dspeaker-campplus": 0.48,
    "sony-byol": 0.28,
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
    chunks = []
    for start in range(0, len(samples) - win + 1, hop):
        chunk = samples[start : start + win]
        if float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64)))) >= min_rms:
            chunks.append(chunk)
    if len(samples) - len(chunks) * hop > int(min_seconds * rate):
        tail = samples[-win:]
        if float(np.sqrt(np.mean(np.square(tail, dtype=np.float64)))) >= min_rms:
            chunks.append(tail)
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
    except ImportError:
        return False
    if _resolve_weight(ERES2NETV2_FILE) and _resolve_weight(CAMPPLUS_FILE):
        return True
    prepare("3dspeaker-timbre", progress=progress, check=check)
    return bool(_resolve_weight(ERES2NETV2_FILE) and _resolve_weight(CAMPPLUS_FILE))


def _sony_weight() -> Path | None:
    env_root = os.environ.get("BILIKTV_SINGER_IDENTITY_ROOT")
    candidates = (
        [Path(env_root) / "model.ts", Path(env_root) / "byol/model.ts"]
        if env_root
        else [model_path(SONY_BYOL_FILE)]
    )
    return next((p.resolve() for p in candidates if p.is_file()), None)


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
    except ImportError:
        ort_ok = False
    try:
        import scipy.signal  # noqa: F401
        import torch  # noqa: F401

        torch_ok = True
    except ImportError:
        torch_ok = False

    eres = _resolve_weight(ERES2NETV2_FILE) if ort_ok else None
    camp = _resolve_weight(CAMPPLUS_FILE) if ort_ok else None
    sony = _sony_weight() if torch_ok else None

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
    if preferred == "sony-byol":
        if sony:
            return "sony-byol"
        raise ValueError("缺少 Sony 唱声身份权重或推理依赖")
    if preferred != "auto":
        raise ValueError(f"未知音色编码器: {preferred}")

    if eres and camp:
        return "3dspeaker-fusion"
    if eres:
        return "3dspeaker-eres2netv2"
    if camp:
        return "3dspeaker-campplus"
    if sony:
        return "sony-byol"
    return "spectral"


@functools.lru_cache(maxsize=4)
def _load_onnx_session(path: str, size: int, mtime_ns: int):
    import onnxruntime as ort
    import torch

    providers = ["CPUExecutionProvider"]
    if torch.cuda.is_available():
        if "torch" not in sys.modules:
            try:
                ort.preload_dlls()
            except Exception:
                pass
        if "CUDAExecutionProvider" in ort.get_available_providers():
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(path, sess_options=options, providers=providers)
    meta = session.get_modelmeta().custom_metadata_map
    normalized = meta.get("normalize_samples") == "1"
    return session, session.get_inputs()[0].name, (1.0 if normalized else 32768.0), ("povey" if normalized else "hamming")


@functools.lru_cache(maxsize=2)
def _load_sony_jit(path: str, size: int, mtime_ns: int, device: str):
    import torch

    return torch.jit.load(path, map_location=device).eval()


def _encode_onnx_16k(chunks_16k: list[np.ndarray], weight: Path) -> np.ndarray | None:
    import torch
    import torchaudio

    stat = weight.stat()
    session, input_name, scale, window_type = _load_onnx_session(str(weight.resolve()), stat.st_size, stat.st_mtime_ns)
    vectors = []
    for chunk in chunks_16k:
        if float(np.max(np.abs(chunk))) < 1e-6:
            continue
        waveform = torch.from_numpy(chunk.astype(np.float32))[None] * scale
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
        raw = session.run(None, {input_name: features.numpy()[None]})[0].reshape(-1)
        if np.isfinite(raw).all() and np.linalg.norm(raw) > 1e-8:
            vectors.append(unit_vector(raw))
    if not vectors:
        return None
    return unit_vector(np.mean(vectors, axis=0))


def _encode_sony_44k(chunks_44k: list[np.ndarray], weight: Path) -> np.ndarray | None:
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    stat = weight.stat()
    model = _load_sony_jit(str(weight.resolve()), stat.st_size, stat.st_mtime_ns, device)
    vectors = []
    with torch.inference_mode():
        for chunk in chunks_44k:
            peak = float(np.max(np.abs(chunk)))
            if peak < 1e-6:
                continue
            tensor = torch.from_numpy((chunk / peak).astype(np.float32)).unsqueeze(0).to(device)
            raw = model(tensor)[0].cpu().numpy().reshape(-1)
            if np.isfinite(raw).all() and np.linalg.norm(raw) > 1e-8:
                vectors.append(unit_vector(raw))
    if not vectors:
        return None
    return unit_vector(np.mean(vectors, axis=0))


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
    if encoder in ("3dspeaker-fusion", "3dspeaker-eres2netv2", "3dspeaker-campplus"):
        wav_16k = resample_mono(samples, rate, 16000)
        chunks = voiced_windows(wav_16k, 16000, window_seconds=2.6, hop_seconds=0.8, min_seconds=min_seconds, min_rms=min_rms)
        if not chunks:
            return None
        if encoder == "3dspeaker-eres2netv2":
            return _encode_onnx_16k(chunks, _resolve_weight(ERES2NETV2_FILE))
        if encoder == "3dspeaker-campplus":
            return _encode_onnx_16k(chunks, _resolve_weight(CAMPPLUS_FILE))
        eres_vec = _encode_onnx_16k(chunks, _resolve_weight(ERES2NETV2_FILE))
        camp_vec = _encode_onnx_16k(chunks, _resolve_weight(CAMPPLUS_FILE))
        if eres_vec is None or camp_vec is None:
            return None
        w_eres, w_camp = FUSION_WEIGHTS
        # NOTE: Weighted concatenation of unit vectors preserves exact score-level cosine fusion under dot product.
        return unit_vector(np.concatenate([math.sqrt(w_eres) * eres_vec, math.sqrt(w_camp) * camp_vec]))
    if encoder == "sony-byol":
        wav_44k = resample_mono(samples, rate, 44100)
        chunks = voiced_windows(wav_44k, 44100, window_seconds=3.0, hop_seconds=1.0, min_seconds=min_seconds, min_rms=min_rms)
        if not chunks:
            return None
        return _encode_sony_44k(chunks, _sony_weight())
    raise ValueError(f"不支持的神经音色编码器: {encoder}")
# endregion


# region Clustering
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
    similarity = np.clip(matrix @ matrix.T, -1.0, 1.0)
    distance = np.clip(1.0 - similarity, 0.0, 2.0)
    np.fill_diagonal(distance, 0.0)

    # Agglomerative average-linkage merge up to distance_threshold
    clusters = [[pos] for pos in range(len(items))]
    while len(clusters) > 1:
        best_dist = 999.0
        best_pair = (-1, -1)
        for left in range(len(clusters)):
            for right in range(left + 1, len(clusters)):
                d = float(distance[np.ix_(clusters[left], clusters[right])].mean())
                if d < best_dist:
                    best_dist = d
                    best_pair = (left, right)
        if best_dist <= distance_threshold:
            left, right = best_pair
            clusters[left] = clusters[left] + clusters[right]
            clusters.pop(right)
        else:
            break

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
        for group in confident[1:]:
            cross_sim = float(similarity[np.ix_(dominant, group)].mean())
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
    for pos in range(len(items)):
        if pos in claimed:
            continue
        ranked = sorted(
            ((float(similarity[pos, group].mean()), g_idx) for g_idx, group in enumerate(confident)),
            reverse=True,
        )
        best_sim, best_group = ranked[0]
        margin = best_sim - ranked[1][0] if len(ranked) > 1 else 1.0
        if best_sim >= attach_floor and margin >= 0.035:
            confident[best_group].append(pos)

    # Order clusters by first lyric appearance and compute per-line cluster affinity
    confident.sort(key=lambda group: min(indices[p] for p in group))
    result = []
    for group in confident:
        members = []
        for pos in sorted(group, key=lambda p: indices[p]):
            others = [other for other in group if other != pos] or [pos]
            score = float(np.clip(similarity[pos, others].mean(), 0.0, 1.0))
            members.append((indices[pos], round(score, 3)))
        result.append(members)
    return result
# endregion
