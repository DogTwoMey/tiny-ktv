"""Local, cancellable Whisper transcription worker."""
import json
import sys
import time
from pathlib import Path
from ..core.models import CATALOG, model_path, prepare
from .subtitles import MODELS, aligned_words, annotate


def prepare_model(model_name="turbo"):
    """Locate or download verified Whisper weights for inference and packaging."""
    if model_name not in MODELS:
        raise ValueError("未知字幕模型")
    prepare(model_name)
    name, _, _, digest = CATALOG[model_name]['files'][0]
    return model_path(name), digest


def transcribe(source, target, model_name="turbo", language=None):
    """Transcribe unshifted vocals while retaining reliable acoustic word timings."""
    import whisper
    import stable_whisper
    import soundfile as sf
    from .alignment import character_timing_ready, refine_character_segments, timing_quality
    from ..media.separate import select_device
    device, fallback = select_device()
    target_model, digest = prepare_model(model_name)
    started = time.perf_counter()
    model = stable_whisper.load_model(str(target_model), device=device)
    result = model.transcribe(str(source), language=language, task="transcribe", verbose=False,
                              fp16=device.type == "cuda", condition_on_previous_text=False,
                              word_timestamps=True, vad=False, q_levels=100, k_size=3,
                              regroup=False).to_dict()
    duration = sf.info(source).duration
    segments, refined = refine_character_segments(model, source, result["segments"], result["language"])
    cues = []
    previous = 0
    for segment in segments:
        text = segment["text"].strip()
        start, end = max(previous, float(segment["start"])), min(duration, float(segment["end"]))
        if text and end > start:
            cue = {"start": round(start, 3), "end": round(end, 3),
                   "tokens": annotate(text, result["language"]), "reviewed": False,
                   "alignment": timing_quality(segment.get("words", []))}
            if not cue["alignment"]["uncertain"]:
                words = aligned_words(cue, segment.get("words", []))
                if words and (result["language"] != "zh" or character_timing_ready(text, segment.get("words", []))):
                    cue["words"] = words
            if result["language"] == "zh" and "words" not in cue:
                cue["alignment"]["word_detail"] = "unavailable"
            cues.append(cue)
            previous = end
    Path(target).write_text(json.dumps({"language": result["language"], "cues": cues,
        "generator": {"name": "openai-whisper", "version": whisper.__version__, "model": model_name,
                      "timing": "stable-ts", "timing_version": stable_whisper.__version__,
                      "character_refined": refined,
                      "model_sha256": digest, "device": device.type, "fallback_reason": fallback,
                      "seconds": round(time.perf_counter() - started, 3)}}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    transcribe(sys.argv[1], sys.argv[2], sys.argv[3], None if sys.argv[4] == "auto" else sys.argv[4])
