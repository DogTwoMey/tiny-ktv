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
