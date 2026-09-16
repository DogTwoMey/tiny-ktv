"""Separate in a cancellable child process. No Bilibili credentials enter this process."""
import logging
import os
import shutil
import sys
from pathlib import Path
from .runtime import MODEL_ROOT, PACKAGED
from .models import ensure_file, sha256

VOCAL_MODEL = "UVR-MDX-NET-Inst_HQ_3.onnx"
GENDER_MODEL = "bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt"


def prepare_models(mode="all"):
    models = MODEL_ROOT
    if PACKAGED:
        import json
        manifest = json.loads((models / "manifest.json").read_text(encoding="utf-8"))
        for name, info in manifest.items():
            if name == GENDER_MODEL and mode == "all":
                continue
            path = models / name
            if not path.is_file() or path.stat().st_size != info["size"] or sha256(path) != info["sha256"]:
                raise RuntimeError("内置模型缺失或损坏，请重新解压完整发布包")
        return models
    models.mkdir(exist_ok=True)
    installed = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ultimate Vocal Remover/models/MDX_Net_Models" / VOCAL_MODEL
    if installed.is_file() and not (models / VOCAL_MODEL).exists():
        shutil.copy2(installed, models / VOCAL_MODEL)
    ensure_file(models / VOCAL_MODEL,
        "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/" + VOCAL_MODEL,
        66759214, "317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc")
    if mode in ("male", "female"):
        ensure_file(models / GENDER_MODEL,
            "https://github.com/nomadkaraoke/python-audio-separator/releases/download/model-configs/" + GENDER_MODEL,
            527119779, "3cf11736d1b42a11ae55d8299316585921477dd2a671b24b663660846ca9861b")
    return models


def separate(source, work, mode):
    from audio_separator.separator import Separator
    import numpy as np
    import soundfile as sf
    models = prepare_models(mode)
    separator = Separator(log_level=logging.ERROR, model_file_dir=str(models), output_dir=str(work),
        output_format="WAV", normalization_threshold=1.0, amplification_threshold=0.0,
        mdx_params={"hop_length": 1024, "segment_size": 256, "overlap": 0.25, "batch_size": 1, "enable_denoise": False},
        mdxc_params={"segment_size": 128, "override_model_segment_size": False, "overlap": 8, "batch_size": 1})
    separator.load_model(model_filename=VOCAL_MODEL)
    separator.separate(str(source), custom_output_names={"Instrumental": "instrumental", "Vocals": "vocals"})
    instrumental = work / "instrumental.wav"
    if mode == "all":
        shutil.copy2(instrumental, work / "processed.wav")
        return
    separator.load_model(model_filename=GENDER_MODEL)
    separator.separate(str(work / "vocals.wav"), custom_output_names={"Male": "male", "Female": "female"})
    keep = work / ("female.wav" if mode == "male" else "male.wav")
    if not keep.exists():
        raise RuntimeError("The gender model did not return the required stem")
    inst, rate = sf.read(instrumental, always_2d=True, dtype="float32")
    voice, voice_rate = sf.read(keep, always_2d=True, dtype="float32")
    if rate != voice_rate or inst.shape[1] != voice.shape[1]:
        raise RuntimeError("Incompatible stem sample formats")
    # Preserve full accompaniment length; pad/truncate separated voice at the end.
    mixed = inst.copy()
    count = min(len(inst), len(voice))
    mixed[:count] += voice[:count]
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.99:
        mixed *= 0.99 / peak
    sf.write(work / "processed.wav", mixed, rate, subtype="FLOAT")


if __name__ == "__main__":
    separate(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
