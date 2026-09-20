"""Local, cancellable Whisper transcription worker."""
import json
import sys
import time
from pathlib import Path
from .runtime import DATA_ROOT, MODEL_ROOT
from .subtitles import MODELS, aligned_words, annotate


def prepare_model(model_name="turbo"):
    """Locate or download verified Whisper weights for inference and packaging."""
    import whisper
    from .models import ensure_file
    if model_name not in MODELS:
        raise ValueError("未知字幕模型")
    # NOTE: Reuse the bounded, resumable downloader; upstream urllib has no timeout.
    url = whisper._MODELS[model_name]
    filename = url.rsplit("/", 1)[1]
    size = {"turbo": 1617941637, "large-v3": 3087371615, "small": 483617219}[model_name]
    bundled = MODEL_ROOT / "whisper" / filename
    cache = DATA_ROOT / ".models/whisper"
    cache.mkdir(parents=True, exist_ok=True)
    target_model = bundled if bundled.is_file() and bundled.stat().st_size == size else cache / filename
    ensure_file(target_model, url, size, url.split("/")[-2])
    return target_model, url.split("/")[-2]


def transcribe(source, target, model_name="turbo", language=None):
    """Transcribe unshifted vocals while retaining reliable acoustic word timings."""
    import whisper
    import stable_whisper
    import soundfile as sf
    from .alignment import timing_quality
    from .separate import select_device
    device, fallback = select_device()
    target_model, digest = prepare_model(model_name)
    started = time.perf_counter()
    model = stable_whisper.load_model(str(target_model), device=device)
    result = model.transcribe(str(source), language=language, task="transcribe", verbose=False,
                              fp16=device.type == "cuda", condition_on_previous_text=False,
                              word_timestamps=True, vad=False, q_levels=100, k_size=3,
                              regroup=False).to_dict()
    duration = sf.info(source).duration
    cues = []
    previous = 0
    for segment in result["segments"]:
        text = segment["text"].strip()
        start, end = max(previous, float(segment["start"])), min(duration, float(segment["end"]))
        if text and end > start:
            cue = {"start": round(start, 3), "end": round(end, 3),
                   "tokens": annotate(text, result["language"]), "reviewed": False,
                   "alignment": timing_quality(segment.get("words", []))}
            if not cue["alignment"]["uncertain"]:
                words = aligned_words(cue, segment.get("words", []))
                if words:
                    cue["words"] = words
            cues.append(cue)
            previous = end
    Path(target).write_text(json.dumps({"language": result["language"], "cues": cues,
        "generator": {"name": "openai-whisper", "version": whisper.__version__, "model": model_name,
                      "timing": "stable-ts", "timing_version": stable_whisper.__version__,
                      "model_sha256": digest, "device": device.type, "fallback_reason": fallback,
                      "seconds": round(time.perf_counter() - started, 3)}}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    transcribe(sys.argv[1], sys.argv[2], sys.argv[3], None if sys.argv[4] == "auto" else sys.argv[4])
