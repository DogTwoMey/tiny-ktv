"""Verify source-bound song harmony through the authenticated HTTP workflow."""
import copy
import json
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from biliktv.core.config import Runner
from biliktv.server import create_app
from biliktv.lyrics.subtitles import load_project, save_project

TOKEN = "harmony-http-test-access-token"


def song(path, roots=(0, 9, 5, 7), qualities=("maj", "min", "maj", "maj")):
    """Write four audible two-second chords with measured fundamental pitches."""
    sample_rate = 22050
    t = np.arange(sample_rate * 2) / sample_rate
    chunks = []
    for root, quality in zip(roots, qualities):
        notes = np.array((0, 3 if quality == "min" else 4, 7)) + 48 + root
        frequencies = 440 * 2 ** ((notes - 69) / 12)
        signal = sum(np.sin(2 * np.pi * frequency * t) for frequency in frequencies) * .18
        signal[:220] *= np.linspace(0, 1, 220)
        signal[-220:] *= np.linspace(1, 0, 220)
        chunks.append(signal)
    sf.write(path, np.concatenate(chunks), sample_rate, subtype="PCM_16")
    return path


def wait_job(client, identifier):
    """Wait for one bounded local analysis or bundle operation."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        job = next(value for value in client.get("/api/state").json()["jobs"] if value["id"] == identifier)
        if job["status"] not in ("running", "queued"):
            return job
        time.sleep(.03)
    raise AssertionError("Harmony job timed out")


def analyze(client, identifier, source="auto"):
    """Submit the public analysis request and verify its final queue status."""
    response = client.post(f"/api/assets/{identifier}/harmony/analyze", json={"source": source})
    assert response.status_code == 202, response.text
    job = wait_job(client, response.json()["id"])
    assert job["status"] in ("completed", "review"), job
    return client.get(f"/api/assets/{identifier}/harmony").json()


@pytest.fixture
def workspace(tmp_path):
    app = create_app(tmp_path / "state", token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000),
                    headers={"Authorization": "Bearer " + TOKEN}) as client:
        yield client, app.state.studio, tmp_path


def test_actual_audio_analysis_manual_correction_and_authenticated_listening(workspace):
    client, studio, folder = workspace
    path = song(folder / "progression.wav")
    identifier = studio.register(path)["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    assert client.get(endpoint).json()["analysis"] is None
    for method, url, kwargs in (("get", endpoint, {}), ("post", endpoint + "/analyze", {"json": {}}),
                                ("put", endpoint, {"json": {}}), ("get", endpoint + "/audio", {})):
        assert getattr(client, method)(url, headers={"Authorization": ""}, **kwargs).status_code == 401
    result = analyze(client, identifier)
    analysis = result["analysis"]
    assert not result["source_changed"]
    assert analysis["source"]["kind"] == "source"
    assert analysis["duration"] == pytest.approx(8, abs=.05)
    assert analysis["chroma"] and len(analysis["chroma"][0]["values"]) == 12
    for at, root, quality in ((1, 0, "maj"), (3, 9, "min"), (5, 5, "maj"), (7, 7, "maj")):
        segment = next(s for s in analysis["segments"] if s["start"] <= at < s["end"])
        assert (segment["root"], segment["quality"]) == (root, quality)
    assert str(folder) not in json.dumps(result)
    audio = client.get(endpoint + "/audio", params={"revision": result["revision"]}, headers={"Range": "bytes=0-99"})
    assert audio.status_code == 206 and audio.content.startswith(b"RIFF") and len(audio.content) == 100
    assert audio.headers["cache-control"] == "no-store"
    assert client.head(endpoint + "/audio?token=" + TOKEN, headers={"Authorization": ""}).status_code == 200
    playback = studio.harmony_audio(identifier)
    info = sf.info(playback)
    assert info.samplerate == 44100 and info.channels == 2 and info.subtype == "PCM_16"
    edited = copy.deepcopy(analysis)
    edited["key"] = {"root": 9, "mode": "minor", "confidence": 1, "reviewed": True}
    edited["segments"][0].update(root=2, quality="min", reviewed=True)
    saved = client.put(endpoint, json={"revision": result["revision"], "analysis": edited})
    assert saved.status_code == 200, saved.text
    current = saved.json()
    assert current["analysis"]["segments"][0]["reviewed"] is True
    assert current["analysis"]["key"]["root"] == 9
    assert current["analysis"]["chroma"] == analysis["chroma"]
    assert client.get(endpoint).json() == current
    assert client.put(endpoint, json={"revision": result["revision"], "analysis": edited}).status_code == 409
    assert client.get(endpoint + "/audio", params={"revision": result["revision"]}).status_code == 409
    tampered = {**current["analysis"], "source": {"path": str(folder / "secret")}}
    assert client.put(endpoint, json={"revision": current["revision"], "analysis": tampered}).status_code == 400
    invalid = copy.deepcopy(current["analysis"])
    invalid["segments"][1]["start"] = 0
    assert client.put(endpoint, json={"revision": current["revision"], "analysis": invalid}).status_code == 400


def test_model_selection_reaches_job_and_survives_retry(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony

    client, studio, folder = workspace
    identifier = studio.register(song(folder / "model-selection.wav"))["id"]
    models = client.get(f"/api/assets/{identifier}/harmony").json()["models"]
    assert {"spectral", "chordmini-btc", "chordmini-chordnet", "chordformer"} <= models.keys()
    selected = []

    def fake(path, runner, progress, model):
        selected.append(model)
        if len(selected) == 1:
            raise RuntimeError("synthetic model startup failure")
        return {"version": 1, "duration": 8., "hop_seconds": .2, "key": None,
                "segments": [{"start": 0., "end": 8., "root": None, "quality": "N", "confidence": 0.}],
                "chroma": [], "method": model, "warnings": [], "backend": model}

    monkeypatch.setattr(harmony, "analyze_harmony", fake)
    response = client.post(f"/api/assets/{identifier}/harmony/analyze", json={"model": "chordmini-btc"})
    assert response.status_code == 202, response.text
    first = wait_job(client, response.json()["id"])
    assert first["status"] == "failed" and selected == ["chordmini-btc"]
    retry = client.post(f"/api/jobs/{first['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait_job(client, retry.json()["id"])["status"] == "completed"
    assert selected == ["chordmini-btc", "chordmini-btc"]
    assert client.get(f"/api/assets/{identifier}/harmony").json()["analysis"]["method"] == "chordmini-btc"


def test_meter_sections_reach_analysis_survive_retry_and_are_saved(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony

    client, studio, folder = workspace
    identifier = studio.register(song(folder / "meter.wav"))["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    sections = [{"start": 0., "numerator": 5, "denominator": 4},
                {"start": 5., "numerator": 3, "denominator": 4}]
    received = []

    def fake(path, runner, progress, model, **kwargs):
        received.append(kwargs["meter_sections"])
        if len(received) == 1:
            raise RuntimeError("synthetic startup failure")
        bars = [{"start": start, "end": end, "beats": count, "bpm": 60., "complete": True,
                 "quarter_beats_per_bar": count, "key": None, "pattern": [0.] * (count * 2)}
                for start, end, count in ((0., 5., 5), (5., 8., 3))]
        return {"version": 1, "duration": 8., "hop_seconds": .2, "key": None,
                "segments": [{"start": 0., "end": 8., "root": None, "quality": "N", "confidence": 0.}],
                "chroma": [], "method": model, "warnings": [], "backend": model,
                "structure": {"version": 1, "beats": list(map(float, range(9))), "bars": bars,
                              "melody_source": "unavailable", "melody_coverage": 0., "method": "test",
                              "meter_sections": kwargs["meter_sections"]}}

    monkeypatch.setattr(harmony, "analyze_harmony", fake)
    response = client.post(endpoint + "/analyze", json={"model": "structured", "meter_sections": sections})
    assert response.status_code == 202, response.text
    first = wait_job(client, response.json()["id"])
    assert first["status"] == "failed"
    retry = client.post(f"/api/jobs/{first['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait_job(client, retry.json()["id"])["status"] == "completed"
    assert received == [sections, sections]
    stored = client.get(endpoint).json()["analysis"]["structure"]
    assert stored["meter_sections"] == sections
    assert [bar["quarter_beats_per_bar"] for bar in stored["bars"]] == [5, 3]


def test_reanalysis_reuses_listening_audio_while_it_is_open(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony

    client, studio, folder = workspace
    source = song(folder / "open-song.wav")
    project_path = folder / "open-project.json"
    save_project(project_path, {"version": 1, "title": "Open song", "duration": 8, "key": 0,
                                "language": "zh", "cues": [], "video": source.name, "audio": source.name})
    identifier = studio.register(project_path)["id"]
    analyze(client, identifier)
    playback = studio.harmony_audio(identifier)
    original_audio = playback.read_bytes()
    original_analysis = load_project(project_path)["harmony"]["analysis"]

    def fake(path, runner, progress, model):
        return {**original_analysis, "method": model, "backend": model}

    replace = Path.replace

    def locked_replace(path, target):
        if target == playback:
            raise PermissionError(5, "listening audio is open")
        return replace(path, target)

    monkeypatch.setattr(harmony, "analyze_harmony", fake)
    monkeypatch.setattr(Path, "replace", locked_replace)
    response = client.post(f"/api/assets/{identifier}/harmony/analyze", json={"model": "chordmini-btc"})
    assert response.status_code == 202, response.text
    job = wait_job(client, response.json()["id"])
    assert job["status"] == "completed", job
    assert studio.harmony(identifier)["analysis"]["method"] == "chordmini-btc"
    assert playback.read_bytes() == original_audio


def test_model_analyses_remain_independent_through_selection_and_correction(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony

    client, studio, folder = workspace
    source = song(folder / "compare.wav")
    project_path = folder / "compare.json"
    save_project(project_path, {"version": 1, "title": "Compare", "duration": 8, "key": 0,
                                "language": "zh", "cues": [], "video": source.name, "audio": source.name})
    identifier = studio.register(project_path)["id"]
    spectral = analyze(client, identifier)["analysis"]
    original = load_project(project_path)["harmony"]["analysis"]

    def fake(path, runner, progress, model):
        return {**original, "method": model, "backend": model,
                "segments": [{**segment, "root": 0 if model == "chordmini-btc" else 7,
                              "quality": "maj"} for segment in original["segments"]]}

    monkeypatch.setattr(harmony, "analyze_harmony", fake)
    endpoint = f"/api/assets/{identifier}/harmony"
    for model in ("chordmini-btc", "chordmini-chordnet"):
        response = client.post(endpoint + "/analyze", json={"model": model})
        assert wait_job(client, response.json()["id"])["status"] == "completed"

    current = client.get(endpoint).json()
    assert current["current_model"] == "chordmini-chordnet"
    assert set(current["analyses"]) == {"spectral", "chordmini-btc", "chordmini-chordnet"}
    assert current["analyses"]["spectral"]["analysis"]["segments"] == spectral["segments"]
    assert all(value["same_source"] and not value["source_changed"] for value in current["analyses"].values())

    response = client.put(endpoint + "/select", json={"revision": current["revision"], "model": "chordmini-btc"})
    assert response.status_code == 200, response.text
    selected = response.json()
    assert selected["current_model"] == "chordmini-btc"
    corrected = copy.deepcopy(selected["analysis"])
    corrected["segments"][0]["root"] = 2
    corrected["segments"][0]["reviewed"] = True
    response = client.put(endpoint, json={"revision": selected["revision"], "analysis": corrected})
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["analyses"]["chordmini-btc"]["analysis"]["segments"][0]["root"] == 2
    assert saved["analyses"]["chordmini-chordnet"]["analysis"]["segments"][0]["root"] == 7
    assert client.put(endpoint + "/select", json={"revision": selected["revision"], "model": "chordmini-chordnet"}).status_code == 409
    assert client.put(endpoint + "/select", json={"revision": saved["revision"], "model": "chordmini-chordnet"}).json()["analysis"]["segments"][0]["root"] == 7


@pytest.mark.parametrize("model", ["chordformer", "crema"])
def test_audio_asset_keeps_each_model_analysis(workspace, monkeypatch, model):
    from biliktv.harmony import analyzer as harmony

    client, studio, folder = workspace
    identifier = studio.register(song(folder / "model-audio.wav"))["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    original = analyze(client, identifier)["analysis"]
    original.pop("source")
    monkeypatch.setattr(harmony, "analyze_harmony", lambda path, runner, progress, model:
                        {**original, "method": model, "backend": model})
    response = client.post(endpoint + "/analyze", json={"model": model})
    assert response.status_code == 202, response.text
    assert wait_job(client, response.json()["id"])["status"] == "completed"
    saved = client.get(endpoint).json()
    assert set(saved["analyses"]) == {"spectral", model}
    assert saved["current_model"] == model
    selected = client.put(endpoint + "/select", json={"revision": saved["revision"], "model": "spectral"})
    assert selected.status_code == 200, selected.text
    assert selected.json()["analysis"]["segments"] == original["segments"]
    assert set(client.get(endpoint).json()["analyses"]) == {"spectral", model}
    restored = client.put(endpoint + "/select", json={"revision": selected.json()["revision"], "model": model})
    assert restored.status_code == 200 and restored.json()["current_model"] == model


def test_project_analysis_survives_zip_and_retains_original_pitch(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony

    client, studio, folder = workspace
    project_dir = folder / "project"
    project_dir.mkdir()
    song(project_dir / "original.wav", (2, 11, 7, 9))
    song(project_dir / "instrumental.wav")
    song(project_dir / "vocals.wav")
    Runner().ffmpeg("-f", "lavfi", "-i", "color=size=64x64:rate=10:duration=8", "-an", "-c:v", "libx264", project_dir / "video.mp4")
    project = {"version": 1, "title": "Actual song", "duration": 8, "key": 5, "language": "zh", "cues": [],
               "video": "video.mp4", "audio": "instrumental.wav", "stems": {"source": "original.wav", "instrumental": "instrumental.wav", "vocals": "vocals.wav"}}
    path = project_dir / "project.json"
    save_project(path, project)
    identifier = studio.register(path)["id"]
    result = analyze(client, identifier)
    assert result["analysis"]["source"]["kind"] == "instrumental"
    assert next(s for s in result["analysis"]["segments"] if s["start"] <= 1 < s["end"])["root"] == 0
    correction = copy.deepcopy(result["analysis"])
    correction["segments"][0].update(root=2, quality="min", reviewed=True)
    response = client.put(f"/api/assets/{identifier}/harmony", json={"revision": result["revision"], "analysis": correction})
    assert response.status_code == 200, response.text
    result = response.json()
    assert load_project(path)["harmony"]["analysis"]["segments"] == result["analysis"]["segments"]
    edited_project = client.get(f"/api/assets/{identifier}/project").json()
    edited_project["harmony"]["binding"]["selector"] = "source"
    assert client.put(f"/api/assets/{identifier}/project", json=edited_project).status_code == 400
    spectral_segments = result["analysis"]["segments"]
    original = load_project(path)["harmony"]["analysis"]
    def recognize(source, runner, progress, model, **kwargs):
        value = {**original, "method": model, "backend": model}
        if model == 'structured':
            assert kwargs['rhythm_path'] == project_dir / 'original.wav'
            assert kwargs['melody_path'] == project_dir / 'vocals.wav'
            beats = sorted({0., original['duration'], *(s[k] for s in original['segments'] for k in ('start', 'end'))})
            value['structure'] = {'version': 1, 'beats': beats, 'melody_source': 'vocals', 'melody_coverage': .8,
                                  'method': 'test', 'bars': [{'start': 0., 'end': original['duration'], 'beats': len(beats) - 1,
                                  'bpm': 60., 'complete': True, 'key': None, 'pattern': [1., 0.] * (len(beats) - 1)}]}
        return value

    monkeypatch.setattr(harmony, "analyze_harmony", recognize)
    from biliktv.harmony.external import MODELS, MODEL_LABELS
    for model in MODELS:
        response = client.post(f"/api/assets/{identifier}/harmony/analyze", json={"model": model})
        assert response.status_code == 202, response.text
        assert wait_job(client, response.json()["id"])["status"] == "completed"
    result = client.get(f"/api/assets/{identifier}/harmony").json()
    assert result["analyses"]["spectral"]["analysis"]["segments"] == spectral_segments
    exported = client.post(f"/api/assets/{identifier}/produce", json={"format": "project", "mix": {}})
    assert exported.status_code == 202, exported.text
    job = wait_job(client, exported.json()["id"])
    assert job["status"] == "completed", job
    archive = Path(studio.get("asset", job["asset_id"])["path"])
    with zipfile.ZipFile(archive) as bundle:
        record = json.loads(bundle.read("project.json"))["harmony"]
        assert studio.harmony_service.audio_name(record) in bundle.namelist()
        assert record["analysis"]["segments"] == result["analysis"]["segments"]
        assert set(json.loads(bundle.read("project.json"))["harmony_records"]) == set(MODEL_LABELS)
    imported = client.post("/api/assets/import", json={"path": str(archive)})
    job = wait_job(client, imported.json()["id"])
    assert job["status"] == "completed", job
    restored = client.get(f"/api/assets/{job['asset_id']}/harmony").json()
    assert not restored["source_changed"]
    assert restored["analysis"] == result["analysis"]
    assert set(restored["analyses"]) == set(MODEL_LABELS)
    assert client.get(f"/api/assets/{job['asset_id']}/harmony/audio", headers={"Range": "bytes=0-99"}).status_code == 206
    assert restored['analysis']['structure']['melody_source'] == 'vocals'
    song(project_dir / 'vocals.wav', (2, 11, 7, 9))
    changed = client.get(f'/api/assets/{identifier}/harmony').json()
    assert changed['analyses']['structured']['source_changed']
    assert not changed['analyses']['spectral']['source_changed']


def test_source_replacement_flags_analysis_and_rejects_corrections(workspace):
    client, studio, folder = workspace
    path = song(folder / "replace.wav")
    identifier = studio.register(path)["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    initial = analyze(client, identifier)
    song(path, (2, 11, 7, 9))
    assert client.get(endpoint).json()["source_changed"]
    assert client.get(endpoint + "/audio").status_code == 409
    assert client.put(endpoint, json={"revision": initial["revision"], "analysis": initial["analysis"]}).status_code == 409


def test_cancel_retry_and_alias_lease_preserve_manual_edits(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony
    client, studio, folder = workspace
    path = song(folder / "cancel.wav")
    asset = studio.register(path)
    identifier = asset["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    initial = analyze(client, identifier)
    studio.put("asset", {**asset, "id": "historical-alias"})
    started = threading.Event()
    original = harmony.analyze_harmony

    def slow(path, runner, progress):
        started.set()
        while not runner.cancelled.wait(.02):
            runner.check()
        runner.check()

    monkeypatch.setattr(harmony, "analyze_harmony", slow)
    job = client.post(endpoint + "/analyze", json={"source": "source"}).json()
    assert started.wait(3)
    assert client.get(endpoint).json()["job_id"] == job["id"]
    assert client.put("/api/assets/historical-alias/harmony", json={"revision": initial["revision"], "analysis": initial["analysis"]}).status_code == 409
    assert client.post(endpoint + "/analyze", json={}).status_code == 409
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    assert wait_job(client, job["id"])["status"] == "cancelled"
    assert client.get(endpoint).json()["analysis"] == initial["analysis"]
    monkeypatch.setattr(harmony, "analyze_harmony", original)
    retry = client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait_job(client, retry.json()["id"])["status"] == "completed"


def test_running_analysis_rejects_changed_source_without_overwriting(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony
    client, studio, folder = workspace
    path = song(folder / "concurrent.wav")
    identifier = studio.register(path)["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    initial = analyze(client, identifier)
    captured = copy.deepcopy(initial["analysis"])
    captured.pop("source")
    started, release = threading.Event(), threading.Event()

    def paused(path, runner, progress):
        started.set()
        assert release.wait(5)
        return captured

    monkeypatch.setattr(harmony, "analyze_harmony", paused)
    job = client.post(endpoint + "/analyze", json={}).json()
    try:
        assert started.wait(3)
        song(path, (2, 11, 7, 9))
    finally:
        release.set()
    result = wait_job(client, job["id"])
    assert result["status"] == "failed" and "音源" in result["error"]
    assert client.get(endpoint).json()["analysis"] == initial["analysis"]


def test_video_audio_is_analyzed_and_listened_without_picture_or_transposition(workspace):
    client, studio, folder = workspace
    source = song(folder / "soundtrack.wav")
    other = song(folder / "other.wav", (2, 11, 7, 9))
    samples, rate = sf.read(other)
    sf.write(other, np.column_stack((samples, samples)), rate)
    video = folder / "movie.mp4"
    Runner().ffmpeg("-f", "lavfi", "-i", "color=size=64x64:rate=10:duration=8", "-i", source, "-i", other,
                    "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0", "-c:v", "libx264", "-c:a", "aac", "-shortest", video)
    identifier = studio.register(video)["id"]
    result = analyze(client, identifier)
    assert result["analysis"]["source"]["kind"] == "source"
    assert next(s for s in result["analysis"]["segments"] if s["start"] <= 1 < s["end"])["root"] == 0
    assert studio.harmony_audio(identifier).suffix == ".wav"
    samples, rate = sf.read(studio.harmony_audio(identifier))
    spectrum = np.abs(np.fft.rfft(samples[rate // 2:rate * 3 // 2, 0]))
    assert spectrum[131] > spectrum[147] * 10
    assert client.post(f"/api/assets/{identifier}/harmony/analyze", json={"source": "instrumental"}).status_code == 400


def test_project_external_revision_change_cannot_be_overwritten_by_analysis(workspace, monkeypatch):
    from biliktv.harmony import analyzer as harmony
    client, studio, folder = workspace
    source = song(folder / "project-source.wav")
    project = {"version": 1, "title": "Before analysis", "duration": 8, "key": 0, "language": "zh", "cues": [],
               "video": source.name, "audio": source.name, "stems": {"source": source.name}}
    path = folder / "project.json"
    save_project(path, project)
    identifier = studio.register(path)["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    initial = analyze(client, identifier)
    captured = copy.deepcopy(initial["analysis"])
    captured.pop("source")
    started, release = threading.Event(), threading.Event()

    def paused(path, runner, progress):
        started.set()
        assert release.wait(5)
        return captured

    monkeypatch.setattr(harmony, "analyze_harmony", paused)
    job = client.post(endpoint + "/analyze", json={}).json()
    try:
        assert started.wait(3)
        external = load_project(path)
        external["title"] = "Saved in another editor"
        save_project(path, external)
    finally:
        release.set()
    result = wait_job(client, job["id"])
    assert result["status"] == "failed" and "修改" in result["error"]
    assert load_project(path)["title"] == "Saved in another editor"
    assert client.get(endpoint).json()["analysis"] == initial["analysis"]


def test_nonproject_analysis_is_durable_across_worker_restart(tmp_path):
    path = song(tmp_path / "persistent.wav")
    root = tmp_path / "state"
    app = create_app(root, token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": "Bearer " + TOKEN}) as client:
        identifier = app.state.studio.register(path)["id"]
        initial = analyze(client, identifier)
    app = create_app(root, token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": "Bearer " + TOKEN}) as client:
        result = client.get(f"/api/assets/{identifier}/harmony").json()
        assert result == initial
        assert client.get(f"/api/assets/{identifier}/harmony/audio").status_code == 200


def test_bundle_is_not_an_analysis_source(workspace):
    client, studio, folder = workspace
    path = folder / "bundle.zip"
    path.write_bytes(b"fixture")
    identifier = studio.register(path)["id"]
    assert client.get(f"/api/assets/{identifier}/harmony").status_code == 400
    assert client.post(f"/api/assets/{identifier}/harmony/analyze", json={}).status_code == 400


def test_get_and_range_requests_reuse_the_source_digest_cache(workspace, monkeypatch):
    client, studio, folder = workspace
    source = song(folder / "cached.wav")
    identifier = studio.register(source)["id"]
    analyze(client, identifier)
    reads = []
    original = Path.open

    def tracked(path, *args, **kwargs):
        if path == source:
            reads.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracked)
    for _ in range(3):
        assert not client.get(f"/api/assets/{identifier}/harmony").json()["source_changed"]
        assert client.get(f"/api/assets/{identifier}/harmony/audio", headers={"Range": "bytes=0-99"}).status_code == 206
    assert reads == []
    song(source, (2, 11, 7, 9))
    assert client.get(f"/api/assets/{identifier}/harmony").json()["source_changed"]
    assert len(reads) == 1
    assert client.get(f"/api/assets/{identifier}/harmony").json()["source_changed"]
    assert len(reads) == 1


def test_source_hashing_is_queued_cancellable_and_does_not_lock_the_server(workspace, monkeypatch):
    client, studio, folder = workspace
    identifier = studio.register(song(folder / "queued.wav"))["id"]
    started = threading.Event()

    def slow_hash(path, runner=None, refresh=False):
        assert runner is not None
        started.set()
        while not runner.cancelled.wait(.02):
            runner.check()
        runner.check()

    monkeypatch.setattr(studio, "source_fingerprint", slow_hash)
    response = client.post(f"/api/assets/{identifier}/harmony/analyze", json={})
    assert response.status_code == 202, response.text
    assert started.wait(3)
    job = response.json()
    assert client.get("/api/state").status_code == 200
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    assert wait_job(client, job["id"])["status"] == "cancelled"


def test_internal_symlink_cannot_overwrite_source_during_analysis(workspace):
    client, studio, folder = workspace
    source = song(folder / "safe-original.wav")
    project = folder / "project.json"
    save_project(project, {"version": 1, "title": "Internal source", "duration": 8, "key": 0, "language": "zh", "cues": [],
                           "video": source.name, "audio": source.name, "stems": {"source": source.name}})
    identifier = studio.register(project)["id"]
    analyze(client, identifier)
    playback = studio.harmony_audio(identifier)
    original = source.read_bytes()
    playback.unlink()
    try:
        playback.symlink_to(source)
    except OSError:
        pytest.skip("Creating Windows symlinks requires developer mode or privilege")
    response = client.post(f"/api/assets/{identifier}/harmony/analyze", json={})
    assert response.status_code == 202, response.text
    job = wait_job(client, response.json()["id"])
    assert job["status"] == "failed" and "试听音轨" in job["error"]
    assert source.read_bytes() == original


def test_resolved_internal_audio_redirection_is_rejected(workspace, monkeypatch):
    client, studio, folder = workspace
    source = song(folder / "unmodified.wav")
    project = folder / "project.json"
    save_project(project, {"version": 1, "title": "Path guard", "duration": 8, "key": 0, "language": "zh", "cues": [],
                           "video": source.name, "audio": source.name, "stems": {"source": source.name}})
    asset = studio.register(project)
    record = {"binding": {"fingerprint": "a" * 64}}
    expected = folder / studio.harmony_service.audio_name(record)
    resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        return source if path == expected else resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirected)
    with pytest.raises(ValueError, match="试听音轨"):
        studio.harmony_service.audio_path(asset, record)


def test_harmony_waveform_uses_bound_stereo_audio_and_checks_revision_before_cache(workspace, monkeypatch):
    import wave
    client, studio, folder = workspace
    source = song(folder / "instrumental.wav")
    samples, rate = sf.read(source)
    sf.write(source, np.column_stack((np.zeros_like(samples), samples)), rate)
    sf.write(folder / "review.wav", np.zeros(rate * 8), rate)
    project = folder / "project.json"
    save_project(project, {"version": 1, "title": "Stereo waveform", "duration": 8, "key": 5, "language": "zh", "cues": [],
                           "video": source.name, "audio": source.name, "stems": {"instrumental": source.name}})
    identifier = studio.register(project)["id"]
    endpoint = f"/api/assets/{identifier}/waveform"
    review = client.get(endpoint, params={"bins": 256})
    assert review.status_code == 200 and not any(review.json()["peaks"])
    result = analyze(client, identifier)
    params = {"bins": 256, "source": "harmony", "revision": result["revision"]}
    response = client.get(endpoint, params=params)
    assert response.status_code == 200, response.text
    shape = response.json()
    assert shape["duration"] == 8 and len(shape["peaks"]) == 256
    assert max(shape["peaks"]) > .4 and all(0 <= peak <= 1 for peak in shape["peaks"])
    assert client.get(endpoint, params={"source": "harmony"}).status_code == 400
    assert client.get(endpoint, params={"source": "arbitrary"}).status_code == 422
    opens = []
    original = wave.open

    def tracked(*args, **kwargs):
        opens.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(wave, "open", tracked)
    assert client.get(endpoint, params=params).json() == shape
    assert opens == []
    correction = {"key": {"root": 9, "mode": "minor", "confidence": 1, "reviewed": True}}
    saved = client.put(f"/api/assets/{identifier}/harmony", json={"revision": result["revision"], "analysis": correction})
    assert saved.status_code == 200, saved.text
    assert client.get(endpoint, params=params).status_code == 409
    params["revision"] = saved.json()["revision"]
    assert client.get(endpoint, params=params).json() == shape
    assert opens == []
    sf.write(source, np.zeros((rate * 8, 2)), rate)
    assert client.get(endpoint, params=params).status_code == 409


def test_finite_chord_edits_preserve_model_evidence(workspace):
    client, studio, folder = workspace
    identifier = studio.register(song(folder / "finite-chords.wav"))["id"]
    endpoint = f"/api/assets/{identifier}/harmony"
    result = analyze(client, identifier)
    evidence = {key: copy.deepcopy(value) for key, value in result["analysis"].items() if key not in ("key", "segments")}
    segments = [
        {"start": 0., "end": 2., "root": 0, "quality": "maj", "bass": 4, "confidence": .5, "reviewed": True},
        {"start": 2., "end": 4., "root": 2, "quality": "sus4", "confidence": .5, "reviewed": True},
        {"start": 4., "end": 6., "root": 7, "quality": "7", "confidence": .5, "reviewed": True},
        {"start": 6., "end": 8., "root": None, "quality": "N", "confidence": 0., "reviewed": True},
    ]
    response = client.put(endpoint, json={"revision": result["revision"], "analysis": {"key": None, "segments": segments}})
    assert response.status_code == 200, response.text
    saved = client.get(endpoint).json()["analysis"]
    assert [{key: stored[key] for key in expected} for stored, expected in zip(saved["segments"], segments)] == segments
    assert {key: value for key, value in saved.items() if key not in ("key", "segments")} == evidence


def test_structure_preview_and_save_preserve_raw_evidence_and_reject_stale_sources(workspace):
    from test_harmony_corrections import corrected_analysis
    client, studio, folder = workspace
    source = folder / 'correction.wav'
    sf.write(source, np.zeros(44100), 22050)
    identifier = studio.register(source)['id']
    original = corrected_analysis()
    correction = original.pop('structure_correction')
    _, _, _, _, revision = studio.harmony_service.context(identifier)
    studio.harmony_service.store(identifier, {'analysis': original, 'binding': {'selector': 'media', 'fingerprint': studio.source_fingerprint(source)}}, revision)
    endpoint = f'/api/assets/{identifier}/harmony'
    snapshot = client.get(endpoint).json()
    request = {'revision': snapshot['revision'], 'analysis': {'structure_correction': correction}}
    preview = client.post(endpoint + '/structure/preview', json=request)
    assert preview.status_code == 200, preview.text
    assert client.get(endpoint).json()['analysis']['structure_correction'] is None
    assert client.post(endpoint + '/structure/preview', json={**request, 'analysis': {'segments': []}}).status_code == 400
    saved = client.put(endpoint, json=request)
    assert saved.status_code == 200, saved.text
    analysis = client.get(endpoint).json()['analysis']
    assert analysis['structure'] == original['structure']
    assert analysis['structure_correction']['confirmed']
    assert client.post(endpoint + '/structure/preview', json=request).status_code == 409
    request['revision'] = client.get(endpoint).json()['revision']
    sf.write(source, np.ones(44100) * .05, 22050)
    assert client.post(endpoint + '/structure/preview', json=request).status_code == 409
    assert client.put(endpoint, json=request).status_code == 409
