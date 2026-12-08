import functools
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio.functional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from biliktv.media.singer_identity import match_embeddings
from biliktv.media.timbre import FUSION_WEIGHTS, _encode_onnx_16k, resample_mono, unit_vector


# region Identity encoder
@functools.lru_cache(maxsize=1)
def load_encoder(path, size, modified, device):
    return torch.jit.load(path, map_location=device).eval()


def _encode_onnx_windows(samples, rate, weights, settings):
    wav_16k = resample_mono(samples, rate, 16000)
    win = round(settings["window_seconds"] * 16000)
    min_len = round(settings["min_seconds"] * 16000)
    embeddings = []
    for offset in range(0, len(wav_16k), win):
        chunk = wav_16k[offset : min(len(wav_16k), offset + win)]
        if len(chunk) < min_len:
            continue
        if float(np.sqrt(np.mean(np.square(chunk, dtype=float)))) < settings["min_rms"]:
            continue
        if len(weights) == 2:
            e1 = _encode_onnx_16k([chunk], weights[0])
            e2 = _encode_onnx_16k([chunk], weights[1])
            if e1 is None or e2 is None:
                continue
            w1, w2 = FUSION_WEIGHTS
            vec = unit_vector(np.concatenate([math.sqrt(w1) * e1, math.sqrt(w2) * e2]))
        else:
            vec = _encode_onnx_16k([chunk], weights[0])
            if vec is None:
                continue
        embeddings.append(vec)
    return embeddings


def encode_audio(path, start, end, model, device, settings, *, encoder="sony-byol", onnx_weights=()):
    with sf.SoundFile(path) as audio:
        duration = len(audio) / audio.samplerate
        end = duration if end is None else end
        if not 0 <= start < end <= duration + .02:
            raise ValueError("参考片段或歌词时间超出人声音轨")
        rate = audio.samplerate
        stop = min(len(audio), round(end * rate))
        first = round(start * rate)
        if encoder != "sony-byol":
            if stop <= first:
                return []
            audio.seek(first)
            samples = audio.read(stop - first, dtype="float32", always_2d=True).mean(axis=1)
            if not np.isfinite(samples).all():
                raise ValueError("人声音轨包含无效采样")
            return _encode_onnx_windows(samples, rate, onnx_weights, settings)
        window = round(settings["window_seconds"] * rate)
        embeddings = []
        for offset in range(first, stop, window):
            count = min(window, stop - offset)
            if count / rate < settings["min_seconds"]:
                continue
            audio.seek(offset)
            samples = audio.read(count, dtype="float32", always_2d=True).mean(axis=1)
            if not np.isfinite(samples).all():
                raise ValueError("人声音轨包含无效采样")
            if float(np.sqrt(np.mean(np.square(samples, dtype=float)))) < settings["min_rms"]:
                continue
            peak = float(np.max(np.abs(samples)))
            if peak < 1e-8:
                continue
            tensor = torch.from_numpy(samples / peak).unsqueeze(0)
            if rate != 44100:
                tensor = torchaudio.functional.resample(tensor, rate, 44100)
            with torch.inference_mode():
                embedding = model(tensor.to(device))
            if embedding.shape != (1, 1000) or not torch.isfinite(embedding).all():
                raise ValueError("Sony 唱声编码器必须输出 batch×1000 特征")
            embeddings.append(embedding[0].cpu().numpy())
        return embeddings
# endregion


def run(request):
    started = time.perf_counter()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    settings = request["settings"]
    if "encoder" in request:
        encoder = request["encoder"]
    elif str(request.get("model", "")).endswith(".ts") and "models" not in request:
        encoder = "sony-byol"
    else:
        encoder = settings.get("encoder", "3dspeaker-fusion")
    if abs(sf.info(request["vocals"]).duration - request["duration"]) > .5:
        raise ValueError("人声音轨与歌词工程时长不一致")
    if encoder == "sony-byol":
        path = Path(request["model"])
        stat = path.stat()
        model = load_encoder(str(path), stat.st_size, stat.st_mtime_ns, device)
        onnx_weights = ()
    else:
        model = None
        onnx_weights = tuple(Path(item) for item in request.get("models", [request["model"]]))
    references = []
    for reference in request["references"]:
        embeddings = encode_audio(
            reference["path"], reference["start"], reference["end"], model, device, settings,
            encoder=encoder, onnx_weights=onnx_weights,
        )
        if embeddings:
            references.append({**reference, "embeddings": embeddings})
    events = []
    for original in request["events"]:
        event = dict(original)
        if event["status"] == "pending":
            query = encode_audio(
                request["vocals"], event["start"], event["end"], model, device, settings,
                encoder=encoder, onnx_weights=onnx_weights,
            )
            if query:
                event.update(match_embeddings(query, references, request["identities"], settings))
            else:
                event.update(status="insufficient_evidence", reason="short_or_quiet_vocals")
        events.append(event)
    if encoder == "sony-byol":
        receipt_meta = {
            "model": "SonyCSLParis/ssl-singer-identity",
            "format": "torchscript",
            "input_sample_rate": 44100,
            "embedding_dimension": 1000,
            "audio_preprocessing": "channel_mean; raw_rms_gate; peak_normalization; resample_44100",
        }
    else:
        dim = 384 if encoder == "3dspeaker-fusion" else 192
        receipt_meta = {
            "model": f"3D-Speaker/{encoder}",
            "format": "onnx",
            "input_sample_rate": 16000,
            "embedding_dimension": dim,
            "audio_preprocessing": "channel_mean; raw_rms_gate; resample_16000; kaldi_fbank_80_cmvn",
        }
    return {
        "events": events,
        "receipt": {
            **receipt_meta,
            "device": device,
            "fallback_reason": "CUDA unavailable" if device == "cpu" else None,
            "usable_references": len(references),
            "seconds": round(time.perf_counter() - started, 3),
        },
    }


def main():
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result = run(request)
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
