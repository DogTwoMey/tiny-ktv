import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    import numpy as np
    import torch
    import torchaudio
    import onnxruntime as ort
    import onnx
    import soundfile as sf
    from deno import find_deno_bin
    from yt_dlp_ejs.yt import solver
    from biliktv.core.config import ffmpeg_path
    from biliktv.media.downkyi import Bridge, bridge_available

    for name in ("fastapi", "uvicorn", "av", "librosa", "diffq", "audio_separator.separator",
                 "whisper", "stable_whisper", "biliktv._vendor.hypersync.api", "pykakasi", "korean_romanizer", "keyring", "yt_dlp", "yt_dlp_ejs", "deno"):
        module = importlib.import_module(name)
        assert Path(module.__file__).resolve().is_relative_to(ROOT), (name, module.__file__)
    deno = Path(find_deno_bin()).resolve()
    assert deno.is_relative_to(ROOT / "runtime/python"), deno
    deno_version = subprocess.check_output([deno, "--version"], text=True, timeout=15).splitlines()[0]
    assert deno_version.startswith("deno "), deno_version
    assert solver.core() and solver.lib()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    tensor = torch.arange(8, dtype=torch.float32, device=device).reshape(1, -1)
    assert torch.equal(tensor * 2, tensor + tensor)
    assert torchaudio.functional.resample(tensor, 8, 4).shape == (1, 4)
    if device == "cuda":
        ort.preload_dlls()
        assert "CUDAExecutionProvider" in ort.get_available_providers()
    graph = onnx.helper.make_graph([onnx.helper.make_node("Add", ["x", "x"], ["y"])], "runtime-check",
                                  [onnx.helper.make_tensor_value_info("x", onnx.TensorProto.FLOAT, [1])],
                                  [onnx.helper.make_tensor_value_info("y", onnx.TensorProto.FLOAT, [1])])
    model = onnx.helper.make_model(graph, opset_imports=[onnx.helper.make_opsetid("", 18)], ir_version=10)
    provider = "CUDAExecutionProvider" if device == "cuda" else "CPUExecutionProvider"
    session = ort.InferenceSession(model.SerializeToString(), providers=[provider])
    session.disable_fallback()
    assert session.get_providers()[0] == provider
    assert session.run(None, {"x": np.array([2], dtype=np.float32)})[0].tolist() == [4]
    with tempfile.TemporaryDirectory() as temporary:
        audio = Path(temporary) / "audio.wav"
        sf.write(audio, np.zeros(8000, dtype=np.float32), 8000)
        subprocess.run([ffmpeg_path(), "-v", "error", "-i", str(audio), "-f", "null", "-"], check=True)
    if bridge_available(ROOT):
        bridge = Bridge(ROOT)
        try:
            assert bridge.call("ping")["ready"] is True
        finally:
            bridge.close()
    assert not (ROOT / ".models").exists()
    result = {"ok": True, "device": device, "torch": torch.__version__, "torchaudio": torchaudio.__version__,
              "onnxruntime": ort.__version__, "deno": deno_version, "models_included": False}
    (ROOT / "runtime-verification.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
