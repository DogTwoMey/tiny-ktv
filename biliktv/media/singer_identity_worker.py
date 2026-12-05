import functools
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio.functional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from biliktv.media.singer_identity import match_embeddings


# region Identity encoder
@functools.lru_cache(maxsize=1)
def load_encoder(path, size, modified, device):
    return torch.jit.load(path, map_location=device).eval()


def encode_audio(path, start, end, model, device, settings):
    with sf.SoundFile(path) as audio:
        duration = len(audio) / audio.samplerate
        end = duration if end is None else end
        if not 0 <= start < end <= duration + .02:
            raise ValueError("参考片段或歌词时间超出人声音轨")
        rate = audio.samplerate
        stop = min(len(audio), round(end * rate))
        first = round(start * rate)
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
    path = Path(request["model"])
    stat = path.stat()
    model = load_encoder(str(path), stat.st_size, stat.st_mtime_ns, device)
    settings = request["settings"]
    if abs(sf.info(request["vocals"]).duration - request["duration"]) > .5:
        raise ValueError("人声音轨与歌词工程时长不一致")
    references = []
    for reference in request["references"]:
        embeddings = encode_audio(reference["path"], reference["start"], reference["end"], model, device, settings)
        if embeddings:
            references.append({**reference, "embeddings": embeddings})
    events = []
    for original in request["events"]:
        event = dict(original)
        if event["status"] == "pending":
            query = encode_audio(request["vocals"], event["start"], event["end"], model, device, settings)
            if query:
                event.update(match_embeddings(query, references, request["identities"], settings))
            else:
                event.update(status="insufficient_evidence", reason="short_or_quiet_vocals")
        events.append(event)
    return {"events": events, "receipt": {"model": "SonyCSLParis/ssl-singer-identity", "format": "torchscript",
                                           "device": device, "fallback_reason": "CUDA unavailable" if device == "cpu" else None,
                                           "input_sample_rate": 44100, "embedding_dimension": 1000,
                                           "audio_preprocessing": "channel_mean; raw_rms_gate; peak_normalization; resample_44100",
                                           "usable_references": len(references), "seconds": round(time.perf_counter() - started, 3)}}


def main():
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result = run(request)
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
