import copy
import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from biliktv.core.models import CAMPPLUS_ONNX, ERES2NETV2_ONNX
from biliktv.media.singer_identity import analyze_identities, cue_events, load_library, match_embeddings, match_settings


def library(tmp_path):
    for name in ("a.wav", "b.wav"):
        sf.write(tmp_path / name, np.ones(44100 * 2) * .1, 44100)
    manifest = tmp_path / "library.json"
    manifest.write_text(json.dumps({"version": 1, "settings": {"threshold": .8, "margin": .1},
        "identities": [{"singer_id": "singer-a", "character_id": "character-a", "voicebank_id": "bank-v2",
                        "references": [{"path": name, "confirmed": True, "overlap": False}
                                       for name in ("a.wav", "b.wav")]}]}), encoding="utf-8")
    return manifest


def test_multiple_references_keep_identity_layers_and_reject_unknown_or_ambiguous():
    identities = [{"singer_id": "a", "character_id": "character", "voicebank_id": "v2"},
                  {"singer_id": "b", "character_id": "character", "voicebank_id": "v1"}]
    references = [{"singer_id": singer, "reference_id": f"{singer}-{i}", "embeddings": [vector]}
                  for singer, vector in (("a", [1, 0, 0]), ("b", [0, 1, 0])) for i in range(2)]
    settings = match_settings({"threshold": .8, "margin": .1})
    result = match_embeddings([[1, .05, 0]], references, identities, settings)
    assert (result["status"], result["singer_id"], result["character_id"], result["voicebank_id"]) == (
        "known_identity", "a", "character", "v2")
    assert result["candidates"][0]["reference_count"] == 2
    assert result["candidates"][0]["score"] < 1
    assert match_embeddings([[0, 0, 1]], references, identities, settings)["status"] == "unknown_identity"
    assert match_embeddings([[1, 1, 0]], references, identities, settings)["singer_id"] is None
    assert match_embeddings([[1, 0, 0], [0, 1, 0]], references, identities, settings)["reason"] == "window_identity_disagreement"
    assert match_embeddings([[1, 0, 0]], references[:1], identities, settings)["status"] == "insufficient_evidence"
    assert match_embeddings([[1, 0, 0]], references[:2], identities, settings)["status"] == "insufficient_evidence"
    with pytest.raises(ValueError):
        match_embeddings([[float("nan"), 0, 0]], references, identities, settings)


def test_estimated_and_overlap_intervals_are_kept_separate_from_matching():
    project = {"duration": 10, "cues": [{"start": 0, "end": 3}, {"start": 2, "end": 4},
        {"start": 4, "end": 5, "alignment": {"estimated": True}},
        {"start": 5, "end": 7, "role": "duet"}, {"start": 7, "end": 10}]}
    original = copy.deepcopy(project)
    events = cue_events(project)
    assert [event["status"] for event in events] == ["overlap_detected", "overlap_detected",
        "insufficient_evidence", "overlap_detected", "pending"]
    assert all(event["score_is_probability"] is False for event in events)
    assert project == original


def test_null_alignment_is_unannotated_but_other_nondictionary_values_are_rejected():
    project = {"duration": 2, "cues": [{"start": 0, "end": 2, "alignment": None}]}
    assert cue_events(project)[0]["status"] == "pending"
    for value in (False, 0, "", []):
        project["cues"][0]["alignment"] = value
        with pytest.raises(ValueError, match="时间轴格式"):
            cue_events(project)


def test_cli_uses_shared_model_cache_and_protects_the_selected_checkpoint(tmp_path, monkeypatch):
    from biliktv.media import singer_identity

    manifest = library(tmp_path)
    model = tmp_path / "shared-model-cache" / CAMPPLUS_ONNX
    model.parent.mkdir(parents=True)
    model.write_bytes(b"checkpoint")
    project = tmp_path / "project.json"
    project.write_text(json.dumps({"duration": 2, "cues": [{"start": 0, "end": 2}]}), encoding="utf-8")
    output = tmp_path / "output.json"
    monkeypatch.setattr(singer_identity, "model_path", lambda name: model.parent / Path(name).name)

    def analyze(project, vocals, manifest, model_root):
        assert model_root is None
        return {"version": 1}

    monkeypatch.setattr(singer_identity, "analyze_identities", analyze)
    arguments = ["identity", str(project), str(tmp_path / "a.wav"), str(manifest), "--output"]
    monkeypatch.setattr(singer_identity.sys, "argv", [*arguments, str(output)])
    singer_identity.main()
    assert json.loads(output.read_text(encoding="utf-8")) == {"version": 1}
    monkeypatch.setattr(singer_identity.sys, "argv", [*arguments, str(model)])
    with pytest.raises(ValueError, match="不得覆盖"):
        singer_identity.main()
    assert model.read_bytes() == b"checkpoint"


@pytest.mark.parametrize("change", [
    lambda value: value["settings"].pop("threshold"),
    lambda value: value["settings"].update(margin=float("nan")),
    lambda value: value["identities"][0]["references"][0].update(confirmed=False),
    lambda value: value["identities"][0]["references"][0].update(overlap=True),
    lambda value: value["identities"][0]["references"][1].update(path="a.wav"),
])
def test_reference_library_rejects_unconfirmed_overlap_duplicate_and_unconfigured_thresholds(tmp_path, change):
    manifest = library(tmp_path)
    value = json.loads(manifest.read_text(encoding="utf-8"))
    change(value)
    manifest.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError):
        load_library(manifest)


def test_reference_root_bounds_manifest_and_resolved_audio_paths(tmp_path):
    manifest = library(tmp_path)
    assert len(load_library(manifest, tmp_path)["references"]) == 2
    boundary = tmp_path / "project"
    boundary.mkdir()
    local = boundary / "library.json"
    value = json.loads(manifest.read_text(encoding="utf-8"))
    value["identities"][0]["references"][0]["path"] = "../a.wav"
    value["identities"][0]["references"][1]["path"] = str(tmp_path / "b.wav")
    local.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="工程目录"):
        load_library(local, boundary)
    with pytest.raises(ValueError, match="工程目录"):
        load_library(manifest, boundary)


def test_worker_invocation_records_fingerprints_and_detects_reference_mutation(tmp_path):
    manifest = library(tmp_path)
    for name in (ERES2NETV2_ONNX, CAMPPLUS_ONNX):
        (tmp_path / name).write_bytes(b"local-checkpoint")
    project = {"duration": 2, "cues": [{"start": 0, "end": 2}]}
    original = manifest.read_bytes()

    class Runner:
        changed = False
        checks = 0

        def check(self):
            self.checks += 1

        def run(self, command, cwd=None):
            assert Path(command[1]).name == "singer_identity_worker.py"
            request = json.loads(Path(command[2]).read_text(encoding="utf-8"))
            assert [Path(item).name for item in request["models"]] == [ERES2NETV2_ONNX, CAMPPLUS_ONNX]
            event = request["events"][0]
            event.update(status="unknown_identity")
            Path(command[3]).write_text(json.dumps({"events": [event], "receipt": {"device": "cuda"}}), encoding="utf-8")
            if self.changed:
                (tmp_path / "a.wav").write_bytes(b"replaced")

    runner = Runner()
    result = analyze_identities(project, tmp_path / "a.wav", manifest, tmp_path, runner, reference_root=tmp_path)
    assert result["events"][0]["status"] == "unknown_identity"
    assert result["receipt"]["library_sha256"] and len(result["receipt"]["references"]) == 2
    assert len(result["receipt"]["references"][0]["audio_sha256"]) == 64
    assert manifest.read_bytes() == original and runner.checks > 4
    runner.changed = True
    with pytest.raises(ValueError, match="已改变"):
        analyze_identities(project, tmp_path / "a.wav", manifest, tmp_path, runner)


def test_encoder_change_requires_explicit_recalibration():
    with pytest.raises(ValueError, match="重新校准"):
        match_settings({"threshold": .8, "margin": .1, "encoder": "sony-byol"})


def test_worker_supports_3dspeaker_fusion_encoder(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    pytest.importorskip("scipy.signal")
    from biliktv.media import singer_identity_worker as worker

    manifest = library(tmp_path)
    value = json.loads(manifest.read_text(encoding="utf-8"))
    value["settings"]["encoder"] = "3dspeaker-fusion"
    manifest.write_text(json.dumps(value), encoding="utf-8")
    reference = load_library(manifest)
    assert reference["settings"]["encoder"] == "3dspeaker-fusion"
    w1, w2 = tmp_path / "eres.onnx", tmp_path / "camp.onnx"
    w1.write_bytes(b"eres")
    w2.write_bytes(b"camp")
    request = {
        **reference,
        "events": cue_events({"duration": 2, "cues": [{"start": 0, "end": 2}]}),
        "duration": 2,
        "vocals": str(tmp_path / "a.wav"),
        "models": [str(w1), str(w2)],
    }
    calls = []

    def encode(chunks, weights):
        assert weights == (w1, w2)
        assert len(chunks) == 1 and chunks[0].shape == (32000,)
        calls.append(1)
        return np.ones(384) / np.sqrt(384)

    monkeypatch.setattr(worker, "_encode_onnx_16k", encode)
    result = worker.run(request)
    assert result["events"][0]["status"] == "known_identity"
    assert result["receipt"]["format"] == "onnx"
    assert result["receipt"]["embedding_dimension"] == 384
    assert len(calls) == 3

    def fail(chunks, weights):
        calls.append(1)
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(worker, "_encode_onnx_16k", fail)
    with pytest.raises(RuntimeError, match="CUDA out of memory"):
        worker.run(request)
    assert len(calls) == 4
