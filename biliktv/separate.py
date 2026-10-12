"""Separate in a cancellable child process. No Bilibili credentials enter this process."""
import inspect
import json
import logging
import time
import os
import shutil
import sys
from pathlib import Path
from .runtime import MODEL_ROOT, PACKAGED
from .models import model_lock, sha256
from .model_catalog import VOCAL_MODEL, GENDER_MODEL, VOCAL_FILES, prepare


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
    installed = Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs/Ultimate Vocal Remover/models/MDX_Net_Models' / VOCAL_MODEL
    target = models / VOCAL_MODEL
    if installed.is_file() and not target.exists():
        with model_lock(target):
            if not target.exists() and installed.stat().st_size == VOCAL_FILES[0][2] and sha256(installed) == VOCAL_FILES[0][3]:
                partial = target.with_suffix(target.suffix + '.part')
                shutil.copyfile(installed, partial)
                partial.replace(target)
    prepare('gender' if mode in ('male', 'female', 'roles') else 'vocal')
    return models


def select_device():
    """Probe CUDA once; only an unavailable CUDA runtime selects CPU."""
    import torch
    if not torch.cuda.is_available():
        return torch.device("cpu"), "CUDA unavailable"
    try:
        probe = torch.ones(1, device="cuda")
        probe.add_(1)
        torch.cuda.synchronize()
    except torch.cuda.OutOfMemoryError:
        raise
    except RuntimeError as error:
        unavailable = ("driver", "initialization error", "no kernel image", "unsupported", "no cuda-capable device")
        if not any(marker in str(error).lower() for marker in unavailable):
            raise
        return torch.device("cpu"), "CUDA initialization unavailable"
    return torch.device("cuda"), None


def verify_model_device(separator):
    """Check the loaded backend and disable ONNX Runtime's retry on CPU."""
    model = separator.model_instance
    expected = separator.torch_device.type
    if model.uses_pytorch_inference:
        actual = next(model.model_run.parameters()).device.type
        if actual != expected:
            raise RuntimeError(f"Model device mismatch: expected {expected}, got {actual}")
        return actual
    # NOTE: audio-separator 0.47.0 retains its ORT session in model_run's closure.
    session = inspect.getclosurevars(model.model_run).nonlocals["ort_inference_session"]
    required = "CUDAExecutionProvider" if expected == "cuda" else "CPUExecutionProvider"
    if session.get_providers()[0] != required:
        raise RuntimeError("CUDA model initialization failed; check the bundled runtime and NVIDIA driver")
    session.disable_fallback()
    return required


def create_separator(work, models, device, quality="standard"):
    """Create the shared release and benchmark separator with an explicit device."""
    from audio_separator.separator import Separator
    separator = Separator(info_only=True, log_level=logging.ERROR, model_file_dir=str(models), output_dir=str(work),
        output_format="WAV", use_soundfile=True, normalization_threshold=1.0, amplification_threshold=0.0,
        mdx_params={"hop_length": 1024, "segment_size": 256, "overlap": .5 if quality == "quality" else .25,
                    "batch_size": 1, "enable_denoise": quality == "quality"},
        mdxc_params={"segment_size": 128, "override_model_segment_size": False,
                     "overlap": 12 if quality == "quality" else 8, "batch_size": 1})
    separator.check_ffmpeg_installed()
    if device.type == "cuda":
        import onnxruntime as ort
        ort.preload_dlls()
        if "CUDAExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("CUDA backend missing from ONNX Runtime; reinstall the complete release")
    import torch
    separator.torch_device = device
    separator.torch_device_cpu = torch.device("cpu")
    separator.onnx_execution_provider = ["CUDAExecutionProvider" if device.type == "cuda" else "CPUExecutionProvider"]

    return separator


def separation_model(mode, model_id=None):
    expected = "gender" if mode in ("male", "female", "roles") else "vocal"
    if model_id is not None and model_id not in ({"vocal", "gender"} if mode == "all" else {expected}):
        raise ValueError("所选模型未接入该声部分离方式")
    return model_id or expected


def separate(source, work, mode, quality="standard", model_id=None):
    import numpy as np
    import soundfile as sf
    if mode not in ("all", "male", "female", "roles") or quality not in ("standard", "quality"):
        raise ValueError("未知分离模式或质量设置")
    selected_model = separation_model(mode, model_id)
    models = prepare_models("roles" if selected_model == "gender" else mode)
    device, fallback = select_device()
    source_info = sf.info(source)
    receipt = {"device": device.type, "fallback_reason": fallback, "quality": quality, "model_id": selected_model,
               "source": {"sample_rate": source_info.samplerate, "frames": source_info.frames,
                          "channels": source_info.channels}, "output_encoding": source_info.subtype,
               "parameters": {"mdx_overlap": .5 if quality == "quality" else .25,
                              "mdx_denoise": quality == "quality", "mdxc_overlap": 12 if quality == "quality" else 8},
               "stages": []}
    separator = create_separator(work, models, device, quality)

    def run_model(filename, audio, names):
        # Record actual backend and elapsed time for release verification.
        started = time.perf_counter()
        separator.load_model(model_filename=filename)
        backend = verify_model_device(separator)
        loaded = time.perf_counter()
        separator.separate(str(audio), custom_output_names=names)
        finished = time.perf_counter()
        receipt["stages"].append({"model": filename, "sha256": sha256(models / filename),
                                  "backend": backend, "seconds": finished - started,
                                  "load_seconds": loaded - started, "inference_seconds": finished - loaded})
        (work / "inference.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")

    run_model(VOCAL_MODEL, source, {"Instrumental": "instrumental", "Vocals": "vocals"})
    instrumental = work / "instrumental.wav"
    if mode == "all" and selected_model == "vocal":
        shutil.copy2(instrumental, work / "processed.wav")
        return
    run_model(GENDER_MODEL, work / "vocals.wav", {"Male": "male", "Female": "female"})
    if mode in ("roles", "all"):
        shutil.copy2(instrumental, work / "processed.wav")
        return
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
    separate(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "standard", sys.argv[5] if len(sys.argv) > 5 else None)
