from types import SimpleNamespace
import pytest
from biliktv.media.separate import select_device, verify_model_device

torch = pytest.importorskip("torch")


def test_separation_runs_only_the_models_needed_for_each_input(tmp_path, monkeypatch):
    import json
    import numpy as np
    import soundfile as sf
    from biliktv.media import separate as worker
    source = tmp_path / "source.wav"
    sf.write(source, np.full((100, 2), .2), 44100, subtype="FLOAT")
    for name in (worker.VOCAL_MODEL, worker.GENDER_MODEL, worker.KARAOKE_MODEL):
        (tmp_path / name).write_bytes(b"model")
    loaded = []
    prepared = []

    class Separator:
        model_instance = SimpleNamespace(
            sample_rate=44100, primary_stem_name="Instrumental", secondary_stem_name="Vocals",
            prepare_mix=lambda source: sf.read(source, dtype="float32")[0].T,
            demix=lambda mix: mix * .25, compensate=1,
        )

        def load_model(self, model_filename):
            loaded.append(model_filename)

        def separate(self, audio, custom_output_names):
            for name in custom_output_names.values():
                sf.write(tmp_path / f"{name}.wav", np.zeros((100, 2)), 44100, subtype="FLOAT")

    monkeypatch.setattr(worker, "prepare_models", lambda mode, **_kwargs: prepared.append(mode) or tmp_path)
    monkeypatch.setattr(worker, "select_device", lambda: (SimpleNamespace(type="cpu"), None))
    monkeypatch.setattr(worker, "create_separator", lambda *_: Separator())
    monkeypatch.setattr(worker, "verify_model_device", lambda *_: "CPUExecutionProvider")
    worker.separate(source, tmp_path, "all", model_id="gender")
    assert prepared == ["roles"]
    assert loaded == [worker.VOCAL_MODEL, worker.GENDER_MODEL]
    receipt = json.loads((tmp_path / "inference.json").read_text())
    assert receipt["model_id"] == "gender" and len(receipt["stages"]) == 2
    assert (tmp_path / "male.wav").is_file() and (tmp_path / "female.wav").is_file()
    assert sf.info(tmp_path / "processed.wav").frames == 100

    np.testing.assert_allclose(sf.read(tmp_path / "instrumental.wav")[0], .05)
    np.testing.assert_allclose(sf.read(tmp_path / "vocals.wav")[0], .15)
    loaded.clear()
    worker.separate(tmp_path / "vocals.wav", tmp_path, "singers")
    assert loaded == [worker.GENDER_MODEL] and prepared[-1] == "singers"
    loaded.clear()
    worker.separate(tmp_path / "vocals.wav", tmp_path, "backing")
    assert loaded == [worker.KARAOKE_MODEL]
    assert sf.info(tmp_path / "harmony.wav").frames == 100


def test_gpu_first_and_unavailable_cpu(monkeypatch):
    monkeypatch.setattr(torch.cuda, 'is_available', lambda: False)
    assert select_device()[0].type == 'cpu'
    monkeypatch.setattr(torch.cuda, 'is_available', lambda: True)
    monkeypatch.setattr(torch, 'ones', lambda *a, **k: SimpleNamespace(add_=lambda n: None))
    monkeypatch.setattr(torch.cuda, 'synchronize', lambda: None)
    assert select_device() == (torch.device('cuda'), None)


@pytest.mark.parametrize('error,fallback', [
    (RuntimeError('CUDA driver initialization error'), True),
    (torch.cuda.OutOfMemoryError('out of memory'), False),
    (RuntimeError('unexpected model failure'), False),
])
def test_only_unavailable_cuda_falls_back(monkeypatch, error, fallback):
    monkeypatch.setattr(torch.cuda, 'is_available', lambda: True)
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(torch, 'ones', fail)
    if fallback:
        assert select_device()[0].type == 'cpu'
    else:
        with pytest.raises(type(error)):
            select_device()


def test_onnx_silent_cpu_fallback_is_rejected():
    ort_inference_session = SimpleNamespace(get_providers=lambda: ['CPUExecutionProvider'], disable_fallback=lambda: None)
    model = SimpleNamespace(uses_pytorch_inference=False, model_run=lambda: ort_inference_session)
    separator = SimpleNamespace(model_instance=model, torch_device=torch.device('cuda'))
    with pytest.raises(RuntimeError, match='CUDA model initialization failed'):
        verify_model_device(separator)
    disabled = []
    ort_inference_session.get_providers = lambda: ['CUDAExecutionProvider', 'CPUExecutionProvider']
    ort_inference_session.disable_fallback = lambda: disabled.append(True)
    assert verify_model_device(separator) == 'CUDAExecutionProvider'
    assert disabled == [True]
