"""Run isolated chord recognizers and parse their annotations."""
import json
import os
import hashlib
import re
import runpy
import sys
import types
from pathlib import Path


def crema():
    root, audio, target = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
    libraries = sorted(Path(sys.prefix).glob("lib/python*/site-packages/nvidia/*/lib"))
    library_path = ":".join([*(str(path) for path in libraries), "/usr/lib/wsl/lib", os.environ.get("LD_LIBRARY_PATH", "")])
    if os.environ.get("BILIKTV_CREMA_CUDA_LIBS") != "1":
        os.environ.update(LD_LIBRARY_PATH=library_path, BILIKTV_CREMA_CUDA_LIBS="1", TF_CPP_MIN_LOG_LEVEL="2")
        # NOTE: The dynamic loader reads LD_LIBRARY_PATH at process startup.
        os.execv(sys.executable, [sys.executable, *sys.argv])
    import tensorflow as tf
    import tf_keras

    for name in ("", ".models", ".backend", ".layers"):
        sys.modules["keras" + name] = tf_keras if not name else getattr(tf_keras, name[1:])
    tf.config.set_soft_device_placement(False)
    gpus = tf.config.list_physical_devices("GPU")
    if not gpus:
        raise RuntimeError("CREMA 的已配置 CUDA 环境未发现 GPU")
    for gpu in gpus:
        tf.config.experimental.set_memory_growth(gpu, True)
    sys.path.insert(0, str(root))
    from crema.models.chord import ChordModel

    # NOTE: CPU initialization avoids legacy random kernels failing on sm_120 before weights load.
    with tf.device("/CPU:0"):
        model = ChordModel()
    features = model.pump.transform(audio_f=audio)
    with tf.device("/GPU:0"):
        predict = tf.function(lambda inputs: model.model(inputs, training=False))
        tensors = predict([features[name] for name in model.model.input_names])
    if any("device:GPU:0" not in tensor.device for tensor in tensors):
        raise RuntimeError("CREMA 推理输出未使用配置的 GPU")
    outputs = {name: tensors[index][0].numpy() for index, name in enumerate(model.model.output_names)}
    annotation = model.predict(filename=audio, outputs=outputs)
    observations = [{"start": float(item.time), "end": float(item.time + item.duration),
                     **parse_chord(item.value), "confidence": float(item.confidence)} for item in annotation.data]
    target.write_text(json.dumps(observations, allow_nan=False), encoding="utf-8")
    receipt = {"device": "GPU:0", "tensorflow": tf.__version__, "model_version": model.version,
               "model_sha256": hashlib.sha256((root / "training/chords/resources/model.h5").read_bytes()).hexdigest(),
               "requirements_sha256": hashlib.sha256((root / "requirements.lock").read_bytes()).hexdigest()}
    if sys.argv[1] == "crema-probe":
        if not observations:
            raise RuntimeError("CREMA 烟测未生成和弦片段")
        (root / "ready.json").write_text(json.dumps(receipt), encoding="utf-8")
    print(json.dumps(receipt))


def load_chordformer(root):
    sys.path.insert(0, str(root))
    path = root / "confor_head16.py"
    source = path.read_text(encoding="utf-8")
    # NOTE: Upstream selects GPU 5 at import time; use visible GPU 0 without editing its files.
    source, count = re.subn(r"(?m)^set_specific_gpu\(\)\s*(?:#.*)?$", "set_specific_gpu(0)", source)
    if count != 1:
        raise RuntimeError("ChordFormer GPU 初始化入口与已核对的上游版本不一致")
    module = types.ModuleType("confor_head16")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


def chordformer():
    """Load the user's ChordFormer checkout without copying its source into tiny-ktv."""
    root, audio, target = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
    load_chordformer(root)
    sys.argv = [str(root / "chord_recognition.py"), audio, target]
    runpy.run_path(sys.argv[0], run_name="__main__")


def parse_chord(label):
    from mir_eval import chord

    if label in ("N", "X"):
        return {"root": None, "quality": "N", "confidence": 0.0, "symbol": label if label == "X" else None}
    root, bitmap, bass = chord.encode(label, reduce_extended_chords=True)
    _, quality, extensions, _ = chord.split(label)
    known = {"maj", "min", "7", "maj7", "min7", "dim", "sus2", "sus4"}
    category = quality if quality in known else "other"
    return {"root": int(root), "quality": category, "confidence": 0.0,
            "symbol": label if category == "other" or extensions or bass else None,
            "pitches": [int((root + index) % 12) for index, active in enumerate(bitmap) if active],
            "bass": int((root + bass) % 12) if bass else None}


def parse_labels(path, target):
    """Parse model labels with mir_eval from the model's isolated environment."""
    candidates = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) != 3:
            raise ValueError("模型和弦时间轴格式无效")
        label = parts[2].strip()
        if label in candidates:
            continue
        candidates[label] = parse_chord(label)
    target.write_text(json.dumps(candidates), encoding="utf-8")


def main():
    """Dispatch inference or annotation parsing in the selected model environment."""
    if sys.argv[1] == "chordformer":
        chordformer()
    elif sys.argv[1] in ("crema", "crema-probe"):
        crema()
    elif sys.argv[1] == "parse":
        parse_labels(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise ValueError("未知和弦模型操作")


if __name__ == "__main__":
    main()
