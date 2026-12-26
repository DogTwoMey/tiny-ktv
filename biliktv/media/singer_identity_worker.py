import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from biliktv.media.singer_identity import match_embeddings
from biliktv.media.timbre import _encode_onnx_16k, resample_mono


def encode_audio(path, start, end, weights, settings):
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
        audio.seek(first)
        for offset in range(first, stop, window):
            count = min(window, stop - offset)
            if count / rate < settings["min_seconds"]:
                break
            samples = audio.read(count, dtype="float32", always_2d=True).mean(axis=1)
            if not np.isfinite(samples).all():
                raise ValueError("人声音轨包含无效采样")
            if float(np.sqrt(np.mean(np.square(samples, dtype=float)))) < settings["min_rms"]:
                continue
            chunk = resample_mono(samples, rate, 16000)
            vector = _encode_onnx_16k([chunk], weights)
            if vector is not None:
                embeddings.append(vector)
        return embeddings


def run(request):
    started = time.perf_counter()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    settings = request["settings"]
    encoder = settings["encoder"]
    weights = tuple(Path(item) for item in request["models"])
    if abs(sf.info(request["vocals"]).duration - request["duration"]) > .5:
        raise ValueError("人声音轨与歌词工程时长不一致")
    references = []
    for reference in request["references"]:
        embeddings = encode_audio(
            reference["path"], reference["start"], reference["end"], weights, settings,
        )
        if embeddings:
            references.append({**reference, "embeddings": embeddings})
    events = []
    for original in request["events"]:
        event = dict(original)
        if event["status"] == "pending":
            query = encode_audio(
                request["vocals"], event["start"], event["end"], weights, settings,
            )
            if query:
                event.update(match_embeddings(query, references, request["identities"], settings))
            else:
                event.update(status="insufficient_evidence", reason="short_or_quiet_vocals")
        events.append(event)
    return {
        "events": events,
        "receipt": {
            "model": f"3D-Speaker/{encoder}",
            "format": "onnx",
            "input_sample_rate": 16000,
            "embedding_dimension": 192 * len(weights),
            "audio_preprocessing": "channel_mean; raw_rms_gate; resample_16000; kaldi_fbank_80_cmvn",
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
