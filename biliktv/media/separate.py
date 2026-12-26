"""Separate in a cancellable child process. No Bilibili credentials enter this process."""
import inspect
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path

from ..core.config import DATA_ROOT, MODEL_ROOT, PACKAGED
from ..core.models import (
    CATALOG, GENDER_MODEL, KARAOKE_FILES, KARAOKE_MODEL, VOCAL_FILES, VOCAL_MODEL,
    ensure_file, model_lock, sha256,
)


def _required_files(need_gender, need_karaoke, *, reuse_vocals=False):
    groups = ["vocal"]
    if need_gender:
        groups.append("gender")
    if need_karaoke:
        groups.append("karaoke")
    return {name: (url, size, digest) for group in groups for name, url, size, digest in CATALOG[group]["files"]
            if not reuse_vocals or name != VOCAL_MODEL}


def _packaged_models(files):
    manifest_path = MODEL_ROOT / "manifest.json"
    if not manifest_path.exists() and not manifest_path.is_symlink():
        cache = DATA_ROOT / ".models"
        for name, (url, size, digest) in files.items():
            ensure_file(cache / name, url, size, digest, name=name)
        return cache

    invalid = "内置模型缺失或损坏，请重新解压完整发布包"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(invalid) from error
    if not isinstance(manifest, dict) or not files.keys() <= manifest.keys():
        raise RuntimeError(invalid)
    for name, info in manifest.items():
        if name in (VOCAL_MODEL, GENDER_MODEL, KARAOKE_MODEL) and name not in files:
            continue
        if not isinstance(info, dict) or Path(name).name != name:
            raise RuntimeError(invalid)
        size, digest = info.get("size"), info.get("sha256")
        if name in files and (size, digest) != files[name][1:]:
            raise RuntimeError(invalid)
        path = MODEL_ROOT / name
        if not path.is_file() or path.stat().st_size != size or sha256(path) != digest:
            raise RuntimeError(invalid)
    return MODEL_ROOT


def prepare_models(mode="all", *, split_harmony=False):
    models = MODEL_ROOT
    need_gender = mode in ("male", "female", "roles", "singers")
    need_karaoke = split_harmony or mode in ("harmony", "backing")
    files = _required_files(need_gender, need_karaoke, reuse_vocals=mode in ("backing", "singers"))
    if PACKAGED:
        return _packaged_models(files)
    for filename, spec in ((VOCAL_MODEL, VOCAL_FILES[0]), (KARAOKE_MODEL, KARAOKE_FILES[-1])):
        if filename not in files:
            continue
        installed = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ultimate Vocal Remover/models/MDX_Net_Models" / filename
        target = models / filename
        if installed.is_file() and not target.exists():
            with model_lock(target):
                if not target.exists() and installed.stat().st_size == spec[2] and sha256(installed) == spec[3]:
                    partial = target.with_suffix(target.suffix + ".part")
                    shutil.copyfile(installed, partial)
                    partial.replace(target)
    for name, (url, size, digest) in files.items():
        ensure_file(models / name, url, size, digest, name=name)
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

    use_fp16 = device.type == "cuda"
    roformer_overlap = 4 if quality == "quality" else 2
    separator = Separator(
        info_only=True,
        log_level=logging.ERROR,
        model_file_dir=str(models),
        output_dir=str(work),
        output_format="WAV",
        use_soundfile=True,
        normalization_threshold=1.0,
        amplification_threshold=0.0,
        use_native_fp16=use_fp16,
        mdx_params={
            "hop_length": 1024,
            "segment_size": 256,
            "overlap": .5 if quality == "quality" else .25,
            "batch_size": 1,
            "enable_denoise": quality == "quality",
        },
        mdxc_params={
            "segment_size": 128,
            "override_model_segment_size": False,
            "overlap": roformer_overlap,
            "batch_size": 1,
        },
    )
    separator.check_ffmpeg_installed()
    if device.type == "cuda":
        import onnxruntime as ort

        ort.preload_dlls()
        if "CUDAExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("CUDA backend missing from ONNX Runtime; reinstall the complete release")
    import torch

    separator.torch_device = device
    separator.torch_device_cpu = torch.device("cpu")
    separator.onnx_execution_provider = (
        [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"})]
        if device.type == "cuda" else ["CPUExecutionProvider"]
    )
    return separator


def separation_model(mode, model_id=None):
    if mode in ("harmony", "backing"):
        allowed = {"karaoke", "gender"}
        expected = "karaoke"
    elif mode in ("male", "female", "roles", "singers"):
        allowed = {"gender"}
        expected = "gender"
    else:
        allowed = {"vocal", "karaoke", "gender"}
        expected = "vocal"
    if model_id is not None and model_id not in allowed:
        raise ValueError("所选模型未接入该声部分离方式")
    return model_id or expected


def _split_mdx(model, audio, work, names):
    import numpy as np
    import soundfile as sf

    mix = model.prepare_mix(str(audio))
    peak = float(np.max(np.abs(mix)))
    # NOTE: audio-separator 0.47.0 scales only the primary estimate by the input peak before subtraction.
    primary = model.demix(mix / peak) * (peak * model.compensate) if peak else np.zeros_like(mix)
    if primary.shape != mix.shape or not np.isfinite(primary).all():
        raise RuntimeError("人声分离结果含无效采样或长度不匹配")
    outputs = {key.lower(): work / f"{value}.wav" for key, value in names.items()}
    sf.write(outputs[model.primary_stem_name.lower()], primary.T, model.sample_rate, subtype="FLOAT")
    sf.write(outputs[model.secondary_stem_name.lower()], (mix - primary).T, model.sample_rate, subtype="FLOAT")


def _mix_stems(base_path, extra_paths, target_path):
    import numpy as np
    import soundfile as sf

    mixed, rate = sf.read(base_path, always_2d=True, dtype="float32")
    mixed = mixed.copy()
    for extra in extra_paths:
        voice, voice_rate = sf.read(extra, always_2d=True, dtype="float32")
        if rate != voice_rate or mixed.shape[1] != voice.shape[1]:
            raise RuntimeError("Incompatible stem sample formats")
        count = min(len(mixed), len(voice))
        mixed[:count] += voice[:count]
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.99:
        mixed *= 0.99 / peak
    sf.write(target_path, mixed, rate, subtype="FLOAT")


def separate(source, work, mode, quality="standard", model_id=None, split_harmony=False):
    import soundfile as sf

    if isinstance(model_id, str) and not model_id:
        model_id = None
    if mode not in ("all", "male", "female", "roles", "singers", "harmony", "backing") or quality not in ("standard", "quality"):
        raise ValueError("未知分离模式或质量设置")
    selected_model = separation_model(mode, model_id)
    want_harmony = bool(split_harmony or mode in ("harmony", "backing") or selected_model == "karaoke")
    want_gender = bool(mode in ("male", "female", "roles") or selected_model == "gender")
    preparation = "roles" if want_gender and mode not in ("singers", "backing") else mode
    models = prepare_models(preparation, split_harmony=want_harmony)
    device, fallback = select_device()
    source_info = sf.info(source)
    receipt = {
        "device": device.type,
        "fallback_reason": fallback,
        "quality": quality,
        "model_id": selected_model,
        "split_harmony": want_harmony,
        "source": {
            "sample_rate": source_info.samplerate,
            "frames": source_info.frames,
            "channels": source_info.channels,
        },
        "output_encoding": source_info.subtype if mode == "singers" else "FLOAT",
        "parameters": {
            "mdx_overlap": .5 if quality == "quality" else .25,
            "mdx_denoise": quality == "quality",
            "mdxc_overlap": 4 if quality == "quality" else 2,
            "roformer_fp16": device.type == "cuda",
        },
        "stages": [],
    }
    separator = create_separator(work, models, device, quality)
    files = _required_files(want_gender, want_harmony)

    def run_model(filename, audio, names):
        started = time.perf_counter()
        separator.load_model(model_filename=filename)
        backend = verify_model_device(separator)
        loaded = time.perf_counter()
        if filename in (VOCAL_MODEL, KARAOKE_MODEL):
            _split_mdx(separator.model_instance, audio, work, names)
        else:
            separator.separate(str(audio), custom_output_names=names)
        finished = time.perf_counter()
        receipt["stages"].append({
            "model": filename,
            "sha256": files[filename][2],
            "backend": backend,
            "seconds": finished - started,
            "load_seconds": loaded - started,
            "inference_seconds": finished - loaded,
        })
        (work / "inference.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")

    if mode == "singers":
        run_model(GENDER_MODEL, source, {"Male": "male", "Female": "female"})
        return
    if mode == "backing":
        run_model(KARAOKE_MODEL, source, {"Vocals": "lead_vocals", "Instrumental": "harmony"})
        return

    run_model(VOCAL_MODEL, source, {"Instrumental": "instrumental", "Vocals": "vocals"})
    instrumental = work / "instrumental.wav"
    gender_input = work / "vocals.wav"

    if want_harmony:
        # NOTE: Running Karaoke MDX on isolated vocals yields pure backing harmony without accompaniment bleed.
        run_model(KARAOKE_MODEL, work / "vocals.wav", {"Vocals": "lead_vocals", "Instrumental": "harmony"})
        if (work / "lead_vocals.wav").is_file():
            gender_input = work / "lead_vocals.wav"

    if want_gender:
        run_model(GENDER_MODEL, gender_input, {"Male": "male", "Female": "female"})

    if mode in ("roles", "all"):
        shutil.copy2(instrumental, work / "processed.wav")
        return
    if mode == "harmony":
        harmony_path = work / "harmony.wav"
        if not harmony_path.is_file():
            raise RuntimeError("The karaoke model did not return the harmony stem")
        _mix_stems(instrumental, [harmony_path], work / "processed.wav")
        return

    keep = work / ("female.wav" if mode == "male" else "male.wav")
    if not keep.exists():
        raise RuntimeError("The gender model did not return the required stem")
    extras = [keep]
    if want_harmony and (work / "harmony.wav").is_file():
        extras.append(work / "harmony.wav")
    _mix_stems(instrumental, extras, work / "processed.wav")


if __name__ == "__main__":
    separate(
        Path(sys.argv[1]),
        Path(sys.argv[2]),
        sys.argv[3],
        sys.argv[4] if len(sys.argv) > 4 else "standard",
        (sys.argv[5] or None) if len(sys.argv) > 5 else None,
        len(sys.argv) > 6 and sys.argv[6] == "harmony",
    )
