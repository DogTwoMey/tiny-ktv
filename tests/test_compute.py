from types import SimpleNamespace
import pytest
import torch
from biliktv.separate import select_device, verify_model_device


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
