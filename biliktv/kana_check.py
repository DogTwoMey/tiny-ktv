"""Local acoustic kana recognition and review evidence for Japanese lyrics."""
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

from .runtime import DATA_ROOT, MODEL_ROOT, PACKAGED, ROOT, Runner, media_environment, separator_command

MODEL_ID = "sakasegawa/japanese-wav2vec2-large-hiragana-ctc"
MODEL_REVISION = "d30d246cd24a225821d03d183de7bb2e769e18df"
# NOTE: Checkpoint label order from nyosegawa/hiragana-asr; index 0 is CTC blank.
KANA = " あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをんがぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽぁぃぅぇぉっゃゅょゎー"
MODEL_FILES = {
    "best-medium-ep5-inference.pt": (MODEL_ID, MODEL_REVISION, 631542555,
        "1c8d97f2c01560da21df4095cea800f0b6f12dd1269c8e2233e6db659b502e14"),
    "config.json": ("reazon-research/japanese-wav2vec2-large", "55969d3700533972fcc4ff0e3747f0bc3c21e4c1", 2044,
        "d629fa61c03867a32667073d781b6ef1cd3fb08afe667affdfa8fc92ed330792"),
    "preprocessor_config.json": ("reazon-research/japanese-wav2vec2-large", "55969d3700533972fcc4ff0e3747f0bc3c21e4c1", 214,
        "60ca5a31e13f69ee2fbf147504c8676db5f6398fd7a6b12294341dff838edfcf"),
}


def prepare_model():
    """Download pinned, verified model files or reuse the bundled offline copy."""
    from .models import ensure_file
    bundled = MODEL_ROOT / "kana-asr"
    folder = bundled if bundled.is_dir() or not PACKAGED else DATA_ROOT / ".models/kana-asr"
    folder.mkdir(parents=True, exist_ok=True)
    for name, (repo, revision, size, digest) in MODEL_FILES.items():
        ensure_file(folder / name, f"https://huggingface.co/{repo}/resolve/{revision}/{name}", size, digest)
    return folder


def normalize_kana(text):
    """Normalize kana scripts and punctuation while retaining long-vowel marks."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)
    return "".join(c for c in text if "ぁ" <= c <= "ゖ" or c == "ー")


def expected_reading(cue):
    """Combine saved readings with kana already present in the lyric."""
    return "".join(t.get("ruby") or t["text"] for t in cue["tokens"])


def cue_signature(cue):
    """Bind evidence to the exact lyric, reading and audio interval."""
    data = {key: cue[key] for key in ("start", "end", "tokens")}
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def check_status(cue):
    """Distinguish acoustic evidence from explicit human review and stale results."""
    report = cue.get("kana_check")
    if not report:
        return "未检查"
    signature = cue_signature(cue)
    if report.get("confirmed_signature") == signature:
        return "读音已听审"
    if report.get("signature") != signature:
        return "需重新检查"
    return {"match": "识别一致·待听审", "difference": "读音差异·待核",
            "empty": "未识别·待核", "unsupported": "混合文字·待核", "long": "请先拆分长句",
            "unreliable": "识别偏差大·请试听"}[report["status"]]


def reading_report(cue, heard, reason=None):
    """Compare independent acoustic kana with saved readings without rewriting them."""
    expected = expected_reading(cue)
    wanted, actual = normalize_kana(expected), normalize_kana(heard)
    mixed = bool(re.search(r"[A-Za-z0-9\u3400-\u9fff々]", unicodedata.normalize("NFKC", expected)))
    similarity = SequenceMatcher(None, wanted, actual, autojunk=False).ratio()
    status = reason or ("empty" if not actual else "unsupported" if mixed else "match" if wanted == actual
                        else "unreliable" if similarity < .6 else "difference")
    return {"signature": cue_signature(cue), "expected": expected, "heard": actual,
            "status": status, "similarity": round(similarity, 3)}


def decode_ctc(ids, vocabulary):
    """Collapse repeated CTC labels while preserving repetitions separated by blank."""
    result, previous = [], None
    for index in ids:
        if index and index != previous:
            result.append(vocabulary[index])
        previous = index
    return "".join(result)


def check_audio(source, project_path, target):
    """Recognize each timed vocal interval without conditioning on lyric text."""
    import numpy as np
    import soundfile as sf
    import torch
    from transformers import Wav2Vec2Config, Wav2Vec2Model, Wav2Vec2FeatureExtractor
    from .separate import select_device
    from .subtitles import load_project, save_project
    project = load_project(project_path)
    if project["language"] != "ja":
        raise ValueError("假名校对仅支持日语工程")
    folder = prepare_model()
    checkpoint = torch.load(folder / "best-medium-ep5-inference.pt", map_location="cpu", weights_only=True)
    config = Wav2Vec2Config.from_pretrained(folder, local_files_only=True)
    encoder = Wav2Vec2Model(config)
    weights = checkpoint["model_state_dict"]
    encoder.load_state_dict({k.removeprefix("encoder."): v for k, v in weights.items() if k.startswith("encoder.")})
    head = torch.nn.Linear(config.hidden_size, weights["kana_head.weight"].shape[0])
    head.load_state_dict({k.removeprefix("kana_head."): v for k, v in weights.items() if k.startswith("kana_head.")})
    vocabulary = KANA
    if head.out_features != len(vocabulary):
        raise ValueError("假名模型字表与权重不一致")
    device, fallback = select_device()
    encoder.to(device).eval()
    head.to(device).eval()
    extractor = Wav2Vec2FeatureExtractor.from_pretrained(folder, local_files_only=True)
    with sf.SoundFile(source) as audio:
        if audio.samplerate != 16000 or audio.channels != 1:
            raise ValueError("假名校对需要 16kHz 单声道人声")
        for cue in project["cues"]:
            if cue["end"] - cue["start"] > 30:
                cue["kana_check"] = reading_report(cue, "", "long")
            else:
                audio.seek(min(len(audio), int(cue["start"] * 16000)))
                samples = audio.read(int((cue["end"] - cue["start"]) * 16000), dtype="float32")
                heard = ""
                if len(samples) >= 400 and np.max(np.abs(samples)) > 1e-5:
                    # NOTE: Boundary silence reduces dropped leading kana on short crops.
                    inputs = extractor(np.pad(samples, (16000, 16000)), sampling_rate=16000, return_tensors="pt")
                    with torch.inference_mode():
                        hidden = encoder(inputs.input_values.to(device), attention_mask=inputs.attention_mask.to(device)).last_hidden_state
                        ids = head(hidden).argmax(-1)[0].tolist()
                    heard = decode_ctc(ids, vocabulary)
                cue["kana_check"] = reading_report(cue, heard)
            if cue["kana_check"]["status"] != "match":
                cue["reviewed"] = False
    project["kana_model"] = {"id": MODEL_ID, "revision": MODEL_REVISION,
                             "device": device.type, "fallback_reason": fallback, "boundary_silence": 1.0}
    save_project(target, project)


def check_project(project, folder, runner=None, progress=lambda text: None):
    """Run cancellable kana inference and preserve the draft until completion."""
    from .subtitles import validate, save_project, load_project
    validate(project)
    if project["language"] != "ja" or not project["cues"]:
        raise ValueError("请先载入已分句、已对轴的日语字幕")
    runner = runner or Runner()
    folder = Path(folder).resolve()
    source = folder / "vocals.wav"
    if not source.is_file():
        source = folder / "review.wav"
    if not source.is_file() or not source.resolve().is_relative_to(folder):
        raise ValueError("缺少工程内的原声文件")
    with tempfile.TemporaryDirectory(prefix=".kana-check-", dir=folder) as temporary:
        work = Path(temporary)
        if source.name != "vocals.wav":
            progress("正在分离原声中的人声，用于假名校对…")
            runner.run(separator_command(source, work, "all"), env=media_environment())
            source = work / "vocals.wav"
        progress("正在音频假名校对；首次使用会下载约 632 MB 模型，可随时取消…")
        audio, request, result = work / "audio.wav", work / "request.json", work / "result.json"
        runner.ffmpeg("-i", source, "-ar", "16000", "-ac", "1", audio)
        save_project(request, project)
        args = [str(audio), str(request), str(result)]
        command = ([str(ROOT / "runtime/python/python.exe"), "-I", "-B", "-X", "utf8",
                    str(ROOT / "runtime/app/bootstrap.py"), "kana-check", *args] if PACKAGED else
                   [sys.executable, "-m", "biliktv.kana_check", *args])
        runner.run(command, env=media_environment())
        runner.check()
        return load_project(result)


if __name__ == "__main__":
    check_audio(*sys.argv[1:])
