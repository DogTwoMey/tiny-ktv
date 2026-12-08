import json

from biliktv.core import models
from biliktv.harmony import external as harmony_models


def test_harmony_and_pitch_readiness_in_model_snapshot(monkeypatch):
    monkeypatch.setattr(
        harmony_models,
        "model_status",
        lambda: {
            "structured": {"label": "Structured", "ready": True, "order": 0, "capabilities": ["chords", "key", "beats", "pitch"]},
            "chordformer": {"label": "ChordFormer", "ready": False, "order": 1, "capabilities": ["chords", "key"]},
        },
    )
    monkeypatch.setattr(models, "CATALOG", {})
    result = models.ModelDownloads().snapshot()
    by_id = {m["id"]: m for m in result["models"]}
    assert result["model_bytes"] == 0 and result["active"] is None
    assert by_id["structured"]["runtime_ready"] is True
    assert by_id["chordformer"]["runtime_ready"] is False
    assert by_id["practice-crepe"]["runtime_ready"] is True
    assert by_id["practice-crepe"]["group"] == "pitch"
    assert "BILIKTV_" not in json.dumps(result)


def test_operation_readiness_combines_environment_and_selected_weights():
    entries = [
        {"id": "vocal", "installed": True, "verified": False, "runtime_status": "integrated"},
        {"id": "turbo", "installed": True, "verified": True, "runtime_status": "integrated"},
        {"id": "spectral", "group": "harmony", "runtime_ready": True, "runtime_status": "integrated"},
        {"id": "structured", "group": "harmony", "runtime_ready": False, "runtime_status": "integrated"},
    ]
    operations = {
        (item["id"], item.get("model_id")): item
        for item in models.operation_status(entries, {"separation": False, "transcription": True, "alignment": False}, True)
    }
    assert operations["export", None]["available"] is True
    assert operations["produce", None]["available"] is True
    assert operations["transcribe", "turbo"]["available"] is True
    assert operations["align", "turbo"]["blockers"] == [{"code": "missing_dependency", "dependency": "alignment"}]
    assert operations["separate", "vocal"]["blockers"] == [
        {"code": "missing_dependency", "dependency": "separation"},
        {"code": "unverified_weights", "model_id": "vocal"},
    ]
    assert operations["harmony", "spectral"]["available"] is True
    assert operations["harmony", "structured"]["available"] is False

    timbre_ops = {
        (item["id"], item.get("model_id")): item
        for item in models.operation_status(
            [{"id": "3dspeaker-timbre", "installed": False, "verified": False, "runtime_ready": False, "runtime_status": "integrated"}],
            {"separation": True},
            True,
        )
    }
    assert timbre_ops["singers", "3dspeaker-timbre"]["available"] is False
    assert timbre_ops["singers", "3dspeaker-timbre"]["blockers"] == [{"code": "missing_weights", "model_id": "3dspeaker-timbre"}]


def test_singer_identity_readiness_checks_cache_and_configured_interpreter(tmp_path, monkeypatch):
    checkpoint = tmp_path / "models/singer-identity/byol/model.ts"
    monkeypatch.delenv("BILIKTV_SINGER_IDENTITY_ROOT", raising=False)
    monkeypatch.delenv("BILIKTV_SINGER_IDENTITY_PYTHON", raising=False)
    monkeypatch.setattr(models, "model_path", lambda _name: checkpoint)
    monkeypatch.setattr(models.importlib.util, "find_spec", lambda _name: object())
    assert models.identity_status()["runtime_ready"] is False
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(b"file-presence-fixture")
    assert models.identity_status()["runtime_ready"] is True

    ext_ckpt = tmp_path / "ext/model.ts"
    ext_ckpt.parent.mkdir(parents=True)
    ext_ckpt.write_bytes(b"fixture")
    monkeypatch.setenv("BILIKTV_SINGER_IDENTITY_ROOT", str(ext_ckpt.parent))
    monkeypatch.setenv("BILIKTV_SINGER_IDENTITY_PYTHON", "fixture-python")
    seen = []

    def check(command, **options):
        seen.append(command)
        assert options["timeout"] == 3
        return models.subprocess.CompletedProcess(command, 0, stdout="True\n")

    monkeypatch.setattr(models.subprocess, "run", check)
    assert models.identity_status()["runtime_ready"] is True
    assert seen[0][0] == "fixture-python"


def test_timbre_model_readiness_checks_onnx_files_and_dependencies(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "MODEL_ROOT", tmp_path / "empty-root")
    monkeypatch.setattr(models, "model_path", lambda name: tmp_path / "cache" / name)
    monkeypatch.setattr(models.importlib.util, "find_spec", lambda _name: object())
    assert models.timbre_status()["runtime_ready"] is False
    for filename in (
        "voice-matching/3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx",
        "voice-matching/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
    ):
        target = tmp_path / "cache" / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"onnx-fixture")
    assert models.timbre_status()["runtime_ready"] is True


def test_candidate_urls_and_mirror_failover_preserve_sha256_integrity(tmp_path, monkeypatch):
    import hashlib
    import io
    import requests

    monkeypatch.setenv("BILIKTV_HF_ENDPOINT", "https://custom-mirror.example")
    eres_name = f"voice-matching/{models.ERES2NETV2_ONNX}"
    urls = models.candidate_urls(models.HF_SPEAKER + models.ERES2NETV2_ONNX, eres_name)
    assert urls == (
        f"https://custom-mirror.example/{models.SPEAKER_REPO}/resolve/{models.SPEAKER_REVISION}/{models.ERES2NETV2_ONNX}",
        models.HF_SPEAKER + models.ERES2NETV2_ONNX,
        f"https://hf-mirror.com/{models.SPEAKER_REPO}/resolve/{models.SPEAKER_REVISION}/{models.ERES2NETV2_ONNX}",
    )

    payload = b"verified-3dspeaker-onnx-bytes" * 64
    digest = hashlib.sha256(payload).hexdigest()
    target = tmp_path / "model.onnx"
    calls = []

    class FakeResponse:
        def __init__(self, data: bytes, status_code: int = 200, headers: dict | None = None):
            self._buf = io.BytesIO(data)
            self.status_code = status_code
            self.headers = headers or {"Content-Length": str(len(data))}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(f"HTTP {self.status_code}")

        def iter_content(self, size: int):
            while chunk := self._buf.read(size):
                yield chunk

    def fake_get(url, headers=None, **_kwargs):
        calls.append((url, (headers or {}).get("Range")))
        if url == "https://primary-broken.example/w.onnx":
            raise requests.ConnectTimeout("primary timed out")
        if url == "https://mirror-corrupt.example/w.onnx":
            return FakeResponse(b"x" * len(payload))
        return FakeResponse(payload)

    monkeypatch.setattr(models.requests, "get", fake_get)
    models.ensure_file(
        target,
        "https://primary-broken.example/w.onnx",
        len(payload),
        digest,
        fallbacks=("https://mirror-corrupt.example/w.onnx", "https://mirror-healthy.example/w.onnx"),
    )
    assert target.read_bytes() == payload
    assert [c[0] for c in calls] == [
        "https://primary-broken.example/w.onnx",
        "https://mirror-corrupt.example/w.onnx",
        "https://mirror-healthy.example/w.onnx",
    ]
