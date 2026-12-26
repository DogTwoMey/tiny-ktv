"""Exercise production, portable projects and scoped presentation over HTTP."""
import io
import json
import shutil
import time
import zipfile
from pathlib import Path

import av
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from biliktv.core.config import Runner
from biliktv.server import create_app
from biliktv.lyrics.subtitles import save_project

TOKEN = "production-http-test-token-" + "a" * 24


@pytest.fixture
def studio_client(tmp_path):
    app = create_app(tmp_path / "studio", token=TOKEN)
    folder = tmp_path / "song"
    folder.mkdir()
    runner = Runner()
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=2", "-f", "lavfi", "-i",
                  "sine=frequency=440:duration=2", "-c:v", "libx264", "-c:a", "aac", folder / "source.mp4")
    runner.ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-ac", "2", "-ar", "44100",
                  "-c:a", "pcm_f32le", folder / "audio.wav")
    runner.ffmpeg("-i", folder / "audio.wav", "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", folder / "review.wav")
    shutil.copy2(folder / "source.mp4", folder / "preview.mp4")
    project = {"version": 1, "title": "Band rehearsal", "language": "en", "duration": 2, "key": 0,
               "video": "source.mp4", "audio": "audio.wav", "stems": {"source": "audio.wav"},
               "cues": [{"start": .2, "end": 1.5, "tokens": [{"text": "La", "ruby": ""}], "reviewed": True}]}
    path = folder / "project.json"
    save_project(path, project)
    asset = app.state.studio.register(path)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000),
                    headers={"Authorization": "Bearer " + TOKEN}) as client:
        yield client, app.state.studio, asset["id"], folder


def finish(studio, response):
    assert response.status_code == 202, response.text
    result = wait_job(studio, response.json()["id"], 30)
    assert result["status"] in ("completed", "review"), result
    return studio.get("asset", result["asset_id"])


def wait_job(studio, identifier, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = studio.get("job", identifier)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(.01)
    raise AssertionError(f"Job {identifier} did not finish within {timeout}s")


def test_scoped_output_clock_media_rebinding_and_revocation(studio_client, monkeypatch):
    client, studio, identifier, folder = studio_client
    anonymous = {"Authorization": ""}
    assert client.post("/api/output", json={"asset_id": identifier}, headers=anonymous).status_code == 401
    response = client.post("/api/output", json={"asset_id": identifier, "time": .2, "playing": True, "rate": 1.2, "overlay": True})
    assert response.status_code == 201
    ticket = response.json()["ticket"]
    assert response.json()["url"].endswith("?output=" + ticket + "&overlay=1")
    endpoint = "/api/output/" + ticket
    initial = client.get(endpoint + "/state", headers=anonymous).json()
    with monkeypatch.context() as patch:
        patch.setattr("biliktv.room.output.time.time", lambda: initial["updated_at"] + .5)
        state = client.get(endpoint + "/state", headers=anonymous).json()
        assert state["time"] == pytest.approx(.8)
        assert state["playing"] and not state["stale"]
        patch.setattr("biliktv.room.output.time.time", lambda: initial["updated_at"] + 11)
        state = client.get(endpoint + "/state", headers=anonymous).json()
        assert state["time"] == 2 and state["stale"] and not state["playing"]
    assert not {"path", "audio", "video", "stems", "revision"} & state["project"].keys()
    assert str(folder) not in json.dumps(state)
    response = client.get(endpoint + "/media", headers={**anonymous, "Range": "bytes=0-31"})
    assert response.status_code == 206 and len(response.content) == 32
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert client.put(endpoint, json={"time": 0}, headers=anonymous).status_code == 401
    assert client.get("/api/state", headers={"Authorization": "Bearer " + ticket}).status_code == 401
    assert client.get(endpoint + "/media?revision=wrong", headers=anonymous).status_code == 404
    assert client.get(f"/api/assets/{identifier}/media?token={ticket}", headers=anonymous).status_code == 401
    other = studio.register(folder / "source.mp4", "Next song")
    updated = client.put(endpoint, json={"asset_id": other["id"], "time": 0, "playing": False}).json()
    assert updated["asset"]["id"] == other["id"]
    assert client.get(endpoint + "/media?asset=" + identifier, headers=anonymous).status_code == 404
    assert client.get(endpoint + "/state", headers=anonymous).json()["project"] is None
    assert client.delete(endpoint).json()["revoked"]
    assert client.get(endpoint + "/state", headers=anonymous).status_code == 404
    assert client.get(endpoint + "/media", headers=anonymous).status_code == 404


def test_count_in_respects_meter_and_leaves_original_project_intact(studio_client):
    client, studio, identifier, folder = studio_client
    endpoint = f"/api/assets/{identifier}"
    project = json.loads((folder / "project.json").read_text("utf-8"))
    project["bpm"] = 120
    project["cues"][0]["words"] = [{"text": "La", "start": .2, "end": 1.5}]
    save_project(folder / "project.json", project)
    info = client.get(endpoint + "/production").json()
    assert info["bpm"] == 120
    mix = {"quality": "standard", "tempo": 1.25, "sample_rate": 44100}
    bars = {"mode": "bars", "beats_per_bar": 3, "beat_unit": 8, "bars": 1, "extra_beats": 1}
    request = {"mix": mix, "count_in": bars, "revision": info["revision"]}
    video = finish(studio, client.post(endpoint + "/produce", json={**request, "format": "video", "burn_subtitles": True}))
    assert video["production"]["count_in"] == {**bars, "bpm": 120, "metronome": True}
    with av.open(video["path"]) as media:
        assert media.duration / 1e6 == pytest.approx(2.4, abs=.05)
        frames = list(media.decode(video=0))
        assert frames[-1].time == pytest.approx(2.36, abs=.05)
        intro, song = [min(frames, key=lambda frame: abs(frame.time - t)).to_ndarray(format="rgb24") for t in (.1, 1.2)]
        assert (intro[:, :, 1] > 160).sum() > 40
        assert song[0, 0, 2] > 230 and intro[0, 0, 2] < 100
    ticket = client.post("/api/output", json={"asset_id": video["id"], "overlay": True}).json()["ticket"]
    state = client.get(f"/api/output/{ticket}/state", headers={"Authorization": ""}).json()
    assert state["count_in_seconds"] == pytest.approx(.8)
    assert state["project"]["duration"] == pytest.approx(2.4)
    cue = state["project"]["cues"][0]
    assert cue["start"] == cue["words"][0]["start"] == pytest.approx(.96)
    audio = finish(studio, client.post(endpoint + "/produce", json={**request, "format": "audio"}))
    samples, rate = sf.read(audio["path"])
    assert len(samples) == round(2.4 * rate)
    beats = samples[:round(.8 * rate), 0].reshape(4, -1)
    assert (abs(beats[:, :round(.01 * rate)]).max(axis=1) > .15).all()
    assert not beats[:, round(.03 * rate):].any()
    assert (beats[0] == beats[3]).all() and (beats[0] != beats[1]).any()
    plain = finish(studio, client.post(endpoint + "/produce", json={"mix": mix, "format": "audio"}))
    assert (samples[round(.8 * rate):] == sf.read(plain["path"])[0]).all()
    assert studio.project(identifier)["revision"] == info["revision"]


def test_fixed_preparation_is_silent_and_independent_of_tempo(studio_client):
    client, studio, identifier, _ = studio_client
    endpoint = f"/api/assets/{identifier}/produce"
    request = {"mix": {"quality": "standard", "tempo": 1.25}, "count_in": {"mode": "seconds", "seconds": 1.2}}
    audio = finish(studio, client.post(endpoint, json={**request, "format": "audio"}))
    samples, rate = sf.read(audio["path"])
    assert len(samples) == round(2.8 * rate)
    assert not samples[:round(1.2 * rate)].any()
    assert samples[round(1.2 * rate):].any()
    video = finish(studio, client.post(endpoint, json={**request, "format": "video"}))
    with av.open(video["path"]) as media:
        assert media.duration / 1e6 == pytest.approx(2.8, abs=.05)
        first = next(media.decode(video=0)).to_ndarray(format="rgb24")
        assert first[:, :, 1].max() > 200


def test_invalid_count_in_rejected_before_job(studio_client):
    client, studio, identifier, _ = studio_client
    endpoint = f"/api/assets/{identifier}/produce"
    bars = {"mode": "bars", "bpm": 120, "bars": 1, "beats_per_bar": 4, "beat_unit": 4}
    for invalid in ({"mode": "seconds", "seconds": 0}, {**bars, "bpm": 0}, {**bars, "beat_unit": 3},
                    {**bars, "bars": 0}, {**bars, "extra_beats": 4}, {**bars, "bars": 16, "bpm": 40}):
        assert client.post(endpoint, json={"format": "video", "count_in": invalid}).status_code == 400
    assert client.post(endpoint, json={"format": "stems", "count_in": bars}).status_code == 400
    assert not studio.records("job")


def test_audio_video_and_preview_exports_use_saved_media(studio_client):
    client, studio, identifier, _ = studio_client
    endpoint = f"/api/assets/{identifier}"
    details = client.get(endpoint + "/production").json()
    assert any(stem["id"] == "source" and stem["available"] for stem in details["stems"])
    mix = {"quality": "standard", "sample_rate": 48000, "key": 2, "tempo": 1.25}
    audio = finish(studio, client.post(endpoint + "/produce", json={"format": "audio", "mix": mix}))
    response = client.get(f"/api/assets/{audio['id']}/download")
    assert audio["kind"] == "audio" and response.status_code == 200
    data, rate = sf.read(io.BytesIO(response.content), always_2d=True)
    assert rate == 48000 and data.shape == (76800, 2)
    preview = finish(studio, client.post(endpoint + "/preview-mix", json={"mix": mix, "start": 1.5}))
    assert sf.info(preview["path"]).frames == 19200
    assert preview["production"]["length"] == .5
    assert client.post(endpoint + "/preview-mix", json={"start": 2}).status_code == 400
    video = finish(studio, client.post(endpoint + "/produce", json={"format": "video", "mix": mix, "burn_subtitles": True}))
    with av.open(video["path"]) as media:
        assert media.streams.audio[0].codec_context.sample_rate == 48000
        assert float(media.streams.video[0].duration * media.streams.video[0].time_base) == pytest.approx(1.6, abs=.05)
    assert studio.project(identifier)["key"] == 0
    ticket = client.post('/api/output', json={'asset_id': video['id'], 'overlay': True}).json()['ticket']
    state = client.get(f'/api/output/{ticket}/state', headers={'Authorization': ''}).json()
    assert state['project']['duration'] == pytest.approx(1.6)
    assert state['project']['cues'][0]['start'] == pytest.approx(.2 / 1.25)
    assert state['project']['key'] == 2
    assert not {'source_fingerprint', 'stems', 'path', 'revision'} & state['project'].keys()
    project = studio.project(identifier)
    client.put(endpoint + '/edits', json={'revision': project['revision'], 'title': 'Updated lyrics source'})
    stale = client.get(f'/api/output/{ticket}/state', headers={'Authorization': ''}).json()
    assert stale['project'] is None and stale['presentation_warning']
    assert client.get(f'/api/output/{ticket}/media', headers={'Authorization': ''}).status_code == 200


def test_band_stem_portable_bundle_and_import_roundtrip(studio_client):
    client, studio, identifier, folder = studio_client
    endpoint = f"/api/assets/{identifier}"
    uploaded = client.post("/api/uploads", content=(folder / "audio.wav").read_bytes(), headers={"X-Filename": "drums.wav"}).json()
    finish(studio, client.post(endpoint + "/stems", json={"upload_id": uploaded["id"], "name": "drums"}))
    project = studio.project(identifier)
    assert sf.info(folder / project["stems"]["drums"]).frames == 88200
    bundle = finish(studio, client.post(endpoint + "/produce", json={"format": "project"}))
    assert bundle["kind"] == "bundle"
    with zipfile.ZipFile(bundle["path"]) as archive:
        assert "project.json" in archive.namelist()
        assert project["stems"]["drums"] in archive.namelist()
        assert "preview.mp4" not in archive.namelist()
        assert "revision" not in json.loads(archive.read("project.json"))
    imported = finish(studio, client.post("/api/assets/import", json={"path": bundle["path"]}))
    assert imported["kind"] == "project" and imported["id"] != identifier
    assert studio.project(imported["id"])["stems"].keys() == project["stems"].keys()
    assert client.get(f"/api/assets/{imported['id']}/media").status_code == 200


def test_browser_project_upload_reuses_bundle_validation_and_limits(studio_client, monkeypatch):
    import io
    from biliktv import server

    client, studio, identifier, folder = studio_client
    bundle = finish(studio, client.post(f"/api/assets/{identifier}/produce", json={"format": "project"}))
    data = Path(bundle["path"]).read_bytes()
    uploaded = client.post("/api/uploads/project", content=data, headers={"X-Filename": "song.zip"})
    assert uploaded.status_code == 201
    imported = finish(studio, client.post("/api/assets/import-upload", json={"upload_id": uploaded.json()["id"]}))
    assert imported["kind"] == "project"
    assert studio.project(imported["id"])["cues"] == studio.project(identifier)["cues"]
    assert client.post("/api/assets/import-upload", json={"upload_id": "../private"}).status_code == 422
    assert client.post("/api/uploads/project", content=data, headers={"X-Filename": "song.mp4"}).status_code == 400
    client.headers.pop("Authorization")
    assert client.post("/api/uploads/project", content=data, headers={"X-Filename": "song.zip"}).status_code == 401
    client.headers["Authorization"] = "Bearer " + TOKEN
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("../outside", b"invalid")
    uploaded = client.post("/api/uploads/project", content=bad.getvalue(), headers={"X-Filename": "unsafe.zip"})
    job = client.post("/api/assets/import-upload", json={"upload_id": uploaded.json()["id"]})
    assert wait_job(studio, job.json()["id"])["status"] == "failed"
    assert not list(studio.output.glob(".import-*"))
    monkeypatch.setattr(server, "MAX_UPLOAD", 2)
    before = set(studio.uploads.iterdir())
    assert client.post("/api/uploads/project", content=b"abc", headers={"X-Filename": "large.zip"}).status_code == 413
    assert set(studio.uploads.iterdir()) == before


def test_bundle_traversal_is_rejected_without_partial_library_asset(studio_client):
    client, studio, identifier, folder = studio_client
    project = studio.project(identifier)
    attack = folder / "unsafe.zip"
    with zipfile.ZipFile(attack, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("../outside.wav", b"private")
    response = client.post("/api/assets/import", json={"path": str(attack)})
    assert wait_job(studio, response.json()["id"])["status"] == "failed"
    assert len(studio.records("asset")) == 1
    assert not (studio.output / "outside.wav").exists()
    assert not list(studio.output.glob(".import-*"))


def test_retry_uses_durable_validated_descriptor_and_waveform_is_bounded(studio_client):
    client, studio, identifier, _ = studio_client
    def fail(*_args):
        raise ValueError("Synthetic processing failure")
    job = studio.submit("Retry mix", fail, recipe={"operation": "preview_mix", "asset_id": identifier,
                                                  "mix": {"quality": "standard"}, "start": 0})
    wait_job(studio, job["id"])
    assert studio.get("job", job["id"])["retryable"]
    result = finish(studio, client.post(f"/api/jobs/{job['id']}/retry"))
    assert result["kind"] == "audio"
    waveform = client.get(f"/api/assets/{identifier}/waveform?bins=256").json()
    assert waveform["duration"] == 2 and len(waveform["peaks"]) == 256
    assert 0 < max(waveform["peaks"]) <= 1
    assert client.get(f"/api/assets/{identifier}/waveform?bins=1").status_code == 400
    assert client.get("/api/capabilities").json()["compute_policy"] == "gpu_first"


def test_edit_layer_bookmarks_bundle_and_export_revision(studio_client):
    client, studio, identifier, _ = studio_client
    endpoint = f"/api/assets/{identifier}"
    original = studio.project(identifier)
    bookmark = {"id": "phrase-1", "name": "First phrase", "start": .2, "end": 1.5,
                "rate": .8, "repeats": 3, "count_in": 4, "bpm": 100, "rest": 1}
    response = client.put(endpoint + "/edits", json={"revision": original["revision"], "practice_bookmarks": [bookmark]})
    assert response.status_code == 200, response.text
    saved = response.json()
    for key in ("video", "audio", "duration", "key", "stems"):
        assert saved[key] == original[key]
    assert saved["source_fingerprint"] == original["source_fingerprint"]
    assert client.put(endpoint + "/edits", json={"revision": saved["revision"], "stems": {}}).status_code == 400
    assert client.put(endpoint + "/edits", json={"revision": original["revision"], "title": "Stale"}).status_code == 409
    for invalid in ({**bookmark, "end": 3}, {**bookmark, "repeats": 0}, {**bookmark, "rate": float('inf')}, {**bookmark, "unknown": True}):
        if invalid.get("rate") == float('inf'):
            invalid["rate"] = "Infinity"
        assert client.put(endpoint + "/edits", json={"revision": saved["revision"], "practice_bookmarks": [invalid]}).status_code == 400
    for operation, payload in (("produce", {"format": "audio"}), ("preview-mix", {})):
        assert client.post(endpoint + "/" + operation, json={"revision": original["revision"], **payload}).status_code == 409
    bundle = finish(studio, client.post(endpoint + "/produce", json={"revision": saved["revision"], "format": "project"}))
    assert bundle["source_revision"] == saved["revision"]
    with zipfile.ZipFile(bundle["path"]) as archive:
        assert json.loads(archive.read("project.json"))["practice_bookmarks"] == [bookmark]
    imported = finish(studio, client.post("/api/assets/import", json={"path": bundle["path"]}))
    assert studio.project(imported["id"])["practice_bookmarks"] == [bookmark]


def test_guest_tasks_and_prerender_are_scoped_cached_and_revocable(studio_client):
    client, studio, identifier, folder = studio_client
    from biliktv.room.party import PartyQueue
    party = PartyQueue(studio)
    session, token = party.create_session()
    guest = {'Authorization': '', 'X-Guest-Token': token, 'X-Guest-ID': 'guest-prerender-client-00000001'}
    endpoint = '/api/party/guest/prerender'
    body = {'asset_id': identifier}
    assert client.post(endpoint, json=body, headers={'Authorization': ''}).status_code == 401
    assert client.get('/api/party/guest/jobs', headers={'Authorization': ''}).status_code == 401
    assert client.post(endpoint, json={**body, 'format': 'stems'}, headers=guest).status_code == 422
    assert client.post(endpoint, json={**body, 'asset_id': 'missing'}, headers=guest).status_code == 400
    response = client.post(endpoint, json=body, headers=guest)
    assert response.status_code == 202, response.text
    first = response.json()
    duplicate = client.post(endpoint, json=body, headers=guest)
    assert duplicate.json()['id'] == first['id']
    job = wait_job(studio, first['id'], 30)
    assert job['status'] == 'completed', job
    output = studio.get('asset', job['asset_id'])
    assert output['kind'] == 'video' and output['source_asset_id'] == identifier
    assert studio.media(output['id']).is_file()
    assert client.post(endpoint, json=body, headers=guest).json()['id'] == first['id']
    assert len(studio.records('party_render')) == 1
    with av.open(str(studio.media(output['id']))) as container:
        assert container.streams.video and container.streams.audio
    studio.put('job', {'id': 'private-job', 'title': 'https://private.example/?token=secret',
                      'status': 'failed', 'stage': str(folder), 'error': 'private-password',
                      'created_at': time.time(), 'recipe': {'token': 'secret'}})
    tasks = client.get('/api/party/guest/jobs', headers=guest).json()
    assert {j['id'] for j in tasks} >= {first['id'], 'private-job'}
    private = next(j for j in tasks if j['id'] == 'private-job')
    assert private['title'] == '主机任务'
    assert set(private) == {'id', 'title', 'status', 'stage', 'operation', 'created_at'}
    assert str(folder) not in json.dumps(tasks) and 'secret' not in json.dumps(tasks)
    for path in ('/api/state', '/api/settings', '/api/party/queue'):
        assert client.get(path, headers=guest).status_code == 401
    assert client.post(f'/api/jobs/{first["id"]}/cancel', headers=guest).status_code == 401
    assert client.post(f'/api/assets/{identifier}/produce', json={'format': 'video'}, headers=guest).status_code == 401
    project = studio.project(identifier)
    project['title'] = 'Updated song'
    studio.save(identifier, project)
    saved = studio.get('party_session', session['id'])
    saved['last_render_at'] = 0
    studio.put('party_session', saved)
    second = client.post(endpoint, json=body, headers=guest)
    assert second.status_code == 202 and second.json()['id'] != first['id']
    assert wait_job(studio, second.json()['id'], 30)['status'] == 'completed'
    assert client.delete('/api/party/sessions/' + session['id']).status_code == 204
    assert client.get('/api/party/guest/jobs', headers=guest).status_code == 401
    assert client.post(endpoint, json=body, headers=guest).status_code == 401


def test_separate_with_split_voices_chains_multi_singer_identification_in_single_job(tmp_path, monkeypatch):
    import copy
    from biliktv.api.schemas import SeparationInput
    from biliktv.core.studio import Studio

    studio = Studio(tmp_path / "studio")
    try:
        folder = tmp_path / "song"
        folder.mkdir()
        runner = Runner()
        runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=2", "-f", "lavfi", "-i",
                      "sine=frequency=440:duration=2", "-c:v", "libx264", "-c:a", "aac", folder / "source.mp4")
        runner.ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-ac", "2", "-ar", "44100",
                      "-c:a", "pcm_f32le", folder / "audio.wav")
        runner.ffmpeg("-i", folder / "audio.wav", "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", folder / "review.wav")
        shutil.copy2(folder / "source.mp4", folder / "preview.mp4")
        project = {"version": 1, "title": "Band rehearsal", "language": "en", "duration": 2, "key": 0,
                   "video": "source.mp4", "audio": "audio.wav", "stems": {"source": "audio.wav"},
                   "cues": [{"start": .2, "end": 1.5, "tokens": [{"text": "La", "ruby": ""}], "reviewed": True}]}
        save_project(folder / "project.json", project)
        asset = studio.register(folder / "project.json")
        identifier = asset["id"]
        monkeypatch.setattr(studio, "require_ai", lambda *_: None)

        parsed = SeparationInput.model_validate({"mode": "all", "split_voices": True})
        assert parsed.split_voices is True

        with pytest.raises(ValueError, match="男女声分离"):
            studio.separate(identifier, "all", "standard", "vocal", split_voices=True)

        seen = {}

        def fake_separate_project(proj, target_folder, mode, _runner, _progress, **options):
            seen["separate_options"] = options
            result = copy.deepcopy(proj)
            for name in ("instrumental", "vocals", "male", "female"):
                shutil.copy2(target_folder / "audio.wav", target_folder / f"{name}.wav")
            result["stems"] = {**result.get("stems", {}), **{n: f"{n}.wav" for n in ("instrumental", "vocals", "male", "female")}}
            return result

        def fake_identify_singers(proj, male_path, female_path, mode, **kwargs):
            seen["singer_call"] = (Path(male_path).name, Path(female_path).name, mode, Path(kwargs["vocals_path"]).name)
            result = copy.deepcopy(proj)
            result["cues"][0].update(role="female", role_source="auto", singer_id="female-1", singer_score=0.95)
            result["singers"] = {"female-1": {"display_name": "女声 1", "color": "#FF91C3"}}
            return result

        monkeypatch.setattr("biliktv.media.production.separate_project", fake_separate_project)
        monkeypatch.setattr("biliktv.media.timbre.ensure_timbre_models", lambda **_kwargs: True)
        monkeypatch.setattr("biliktv.media.singers.identify_singers", fake_identify_singers)

        job = studio.separate(identifier, parsed.mode, parsed.quality, parsed.model_id, parsed.split_voices)
        done = wait_job(studio, job["id"], 30)
        assert done["status"] == "completed", done
        assert studio.get("recipe", job["id"])["split_voices"] is True
        assert seen["separate_options"]["model_id"] == "gender"
        assert seen["singer_call"] == ("male.wav", "female.wav", "voices", "vocals.wav")

        updated = studio.project(identifier)
        assert updated["singer_mode"] == "voices"
        assert updated["cues"][0]["singer_id"] == "female-1"
        assert updated["singers"]["female-1"]["display_name"] == "女声 1"
    finally:
        studio.close()


def test_project_and_retry_model_requirements_are_read_only(studio_client):
    client, studio, asset_id, folder = studio_client

    def required(check, target=asset_id):
        result = client.get("/api/capabilities", params={"check": check, "target": target})
        assert result.status_code == 200, result.text
        return result.json()["requested_operations"]

    align = {"id": "align", "model_id": "turbo"}
    gender = {"id": "separate", "model_id": "gender"}
    timbre = {"id": "singers", "model_id": "3dspeaker-timbre"}
    assert required("align") == [align, {"id": "separate", "model_id": "vocal"}]
    shutil.copyfile(folder / "audio.wav", folder / "vocals.wav")
    assert required("align") == [align]
    assert required("align-words") == [{"id": "align-whisper", "model_id": "turbo"}]
    assert required("voices") == [gender, timbre]
    studio.put("recipe", {"id": "create", "operation": "generate", "request": {"singer_mode": "voices", "model": "small"}})
    assert required("retry", "create") == [gender, {"id": "transcribe", "model_id": "small"}, timbre]
    studio.put("recipe", {"id": "mix", "operation": "separate", "mode": "all", "model_id": "gender", "split_harmony": True})
    assert required("retry", "mix") == [gender, {"id": "separate", "model_id": "karaoke"}]
    assert not studio.records("job") and client.app.state.ctx.model_downloads.active is None
