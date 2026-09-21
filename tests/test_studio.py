import copy
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from biliktv.server import create_app
from biliktv.studio import Conflict, Studio, StudioBusy
from biliktv.subtitles import load_project, save_project


def sample_project():
    return {"version": 1, "title": "Studio test", "language": "zh", "duration": 4,
            "key": 0, "video": "source.mp4", "audio": "audio.wav",
            "cues": [{"start": .5, "end": 3.5, "reviewed": True,
                      "tokens": [{"text": "春风", "ruby": ""}],
                      "words": [{"text": "春", "start": .8, "end": 1.2},
                                {"text": "风", "start": 2.4, "end": 3}]}]}


@pytest.fixture
def workspace(tmp_path):
    app = create_app(tmp_path / "state", token="studio-unit-test-access-token")
    folder = tmp_path / "project"
    folder.mkdir()
    for name in ("source.mp4", "audio.wav"):
        (folder / name).write_bytes(b"registered fixture")
    path = folder / "subtitles.json"
    save_project(path, sample_project())
    asset = app.state.studio.register(path)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000),
                    headers={"Authorization": "Bearer studio-unit-test-access-token"}) as client:
        yield client, app.state.studio, asset["id"], path


def test_project_revision_and_edit_invalidation_are_atomic(workspace):
    client, studio, identifier, path = workspace
    endpoint = f"/api/assets/{identifier}/project"
    before = path.read_bytes()
    original = client.get(endpoint).json()
    unchanged = client.put(endpoint, json=original)
    assert unchanged.status_code == 200
    assert unchanged.json()["cues"][0]["words"] == original["cues"][0]["words"]
    assert path.read_bytes() == before
    edited = copy.deepcopy(original)
    edited["cues"][0]["tokens"][0]["text"] = "春雨"
    response = client.put(endpoint, json=edited)
    assert response.status_code == 200
    assert "words" not in response.json()["cues"][0]
    assert not response.json()["cues"][0]["reviewed"]
    assert path.with_suffix(".backup.json").read_bytes() == before
    changed_bytes = path.read_bytes()
    assert client.put(endpoint, json=original).status_code == 409
    assert path.read_bytes() == changed_bytes
    assert not studio.busy_assets


@pytest.mark.parametrize("cues", [None, {}, [None], [{}], ["bad"], [{"start": 1, "end": 2, "tokens": None}]])
def test_malformed_cues_reject_before_backup_or_file_mutation(workspace, cues):
    client, _, identifier, path = workspace
    endpoint = f"/api/assets/{identifier}/project"
    original = path.read_bytes()
    draft = client.get(endpoint).json()
    draft["cues"] = cues
    assert client.put(endpoint, json=draft).status_code == 400
    assert path.read_bytes() == original
    assert not path.with_suffix(".backup.json").exists()


def test_invalid_words_media_and_export_leave_original_intact(workspace):
    client, _, identifier, path = workspace
    endpoint = f"/api/assets/{identifier}/project"
    original = path.read_bytes()
    draft = client.get(endpoint).json()
    invalid = copy.deepcopy(draft)
    invalid["cues"][0]["words"][0]["end"] = 9
    assert client.put(endpoint, json=invalid).status_code == 400
    invalid = copy.deepcopy(draft)
    invalid["video"] = "../private.mp4"
    assert client.put(endpoint, json=invalid).status_code == 400
    assert path.read_bytes() == original
    assert not path.with_suffix(".backup.json").exists()
    draft["cues"][0]["reviewed"] = False
    assert client.put(endpoint, json=draft).status_code == 200
    assert client.post(f"/api/assets/{identifier}/export").status_code == 400
    assert client.get("/api/state").json()["jobs"] == []


def test_inserted_and_deleted_lines_preserve_unchanged_acoustic_timing(workspace):
    client, _, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}/project"
    original = client.get(endpoint).json()
    draft = copy.deepcopy(original)
    draft["cues"].insert(0, {"start": 0, "end": .3, "tokens": [{"text": "前奏", "ruby": ""}], "reviewed": True})
    response = client.put(endpoint, json=draft)
    assert response.status_code == 200
    inserted = response.json()
    assert inserted["cues"][1] == original["cues"][0]
    assert inserted["cues"][0]["reviewed"] is False
    inserted["cues"].pop(0)
    removed = client.put(endpoint, json=inserted)
    assert removed.status_code == 200
    assert removed.json()["cues"] == original["cues"]


def test_editing_word_intervals_requires_review(workspace):
    client, _, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}/project"
    draft = client.get(endpoint).json()
    draft["cues"][0]["words"][0]["end"] = 1.3
    response = client.put(endpoint, json=draft)
    assert response.status_code == 200
    assert response.json()["cues"][0]["words"][0]["end"] == 1.3
    assert response.json()["cues"][0]["reviewed"] is False


def test_role_only_edit_keeps_acoustic_words_and_requires_review(workspace):
    client, _, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}/project"
    draft = client.get(endpoint).json()
    words = copy.deepcopy(draft["cues"][0]["words"])
    draft["cues"][0]["role"] = "male"
    response = client.put(endpoint, json=draft)
    assert response.status_code == 200
    assert response.json()["cues"][0]["words"] == words
    assert response.json()["cues"][0]["reviewed"] is False


def test_shifted_and_manual_word_timing_survives_save_without_stale_review(workspace):
    client, _, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}/project"
    draft = client.get(endpoint).json()
    cue = draft["cues"][0]
    cue["alignment"] = {"uncertain": False, "probability": .9}
    for item in (cue, *cue["words"]):
        item["start"] += .1
        item["end"] += .1
    response = client.put(endpoint, json=draft)
    assert response.status_code == 200, response.text
    shifted = response.json()
    assert shifted["cues"][0]["words"] == cue["words"]
    assert not shifted["cues"][0]["reviewed"]
    assert "alignment" not in shifted["cues"][0]
    manual = shifted["cues"][0]
    manual["tokens"][0]["text"] = "春雨"
    manual["words"][-1]["text"] = "雨"
    manual["word_timing_source"] = "manual"
    response = client.put(endpoint, json=shifted)
    assert response.status_code == 200
    assert response.json()["cues"][0]["words"][-1]["text"] == "雨"
    invalid = response.json()
    invalid["cues"][0]["words"][0]["end"] = 9
    assert client.put(endpoint, json=invalid).status_code == 400


def test_boundary_edit_with_unshifted_words_discards_stale_timing(workspace):
    client, _, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}/project"
    draft = client.get(endpoint).json()
    draft["cues"][0]["start"] += .1
    draft["cues"][0]["end"] += .1
    response = client.put(endpoint, json=draft)
    assert response.status_code == 200
    assert "words" not in response.json()["cues"][0]


def test_reimport_deduplicates_and_historical_aliases_share_job_lock(workspace):
    client, studio, identifier, path = workspace
    assert studio.register(path)["id"] == identifier
    alias = {**studio.get("asset", identifier), "id": "historical-alias"}
    studio.put("asset", alias)
    entered, release = threading.Event(), threading.Event()
    def active(*_args):
        entered.set()
        assert release.wait(5)
        return studio.get("asset", identifier)
    studio.submit("Work on canonical project", active, identifier)
    assert entered.wait(2)
    try:
        draft = studio.project(alias["id"])
        draft["title"] = "Concurrent edit"
        assert client.put(f"/api/assets/{alias['id']}/project", json=draft).status_code == 409
        with pytest.raises(Conflict, match="已有对齐或导出任务"):
            studio.submit("Alias operation", active, alias["id"])
    finally:
        release.set()
        studio.executor.submit(lambda: None).result(timeout=5)
    assert load_project(path)["title"] == sample_project()["title"]


def test_async_alignment_rejects_external_project_revision_change(workspace, monkeypatch):
    _, studio, identifier, path = workspace
    entered, release = threading.Event(), threading.Event()
    def align(project, *_args, **_kwargs):
        entered.set()
        assert release.wait(5)
        return project
    monkeypatch.setattr("biliktv.alignment.align_project", align)
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    job = studio.align(identifier)
    assert entered.wait(2)
    external = load_project(path)
    external["title"] = "Saved by an external editor"
    save_project(path, external)
    release.set()
    studio.executor.submit(lambda: None).result(timeout=5)
    result = studio.get("job", job["id"])
    assert result["status"] == "failed" and "已被修改" in result["error"]
    assert load_project(path)["title"] == external["title"]


def test_imported_lyric_candidate_keeps_bounded_source_metadata(workspace):
    client, studio, identifier, _ = workspace
    reference = {"song": "春风", "artist": "演唱者", "version": "Live", "provider": "Test",
                 "retrieved_at": "2026-09-21", "retrieved_text": "春风", "reviewed": True,
                 "sources": [{"url": "https://example.org/song", "title": "Source"}]}
    response = client.post(f"/api/assets/{identifier}/lyrics", json={"text": "春风", "reference": reference})
    assert response.status_code == 200, response.text
    saved = response.json()["reference"]
    assert saved["version"] == "Live" and saved["sources"] == reference["sources"]
    assert saved["reviewed"] is False and saved["text"] == "春风"
    before = studio.project(identifier)["revision"]
    assert client.post(f"/api/assets/{identifier}/lyrics", json={"text": "春风", "reference": {"sources": None}}).status_code == 400
    assert studio.project(identifier)["revision"] == before


def test_alignment_scope_is_forwarded_and_persisted_for_retry(workspace, monkeypatch):
    client, studio, identifier, _ = workspace
    captured = []
    def align(project, *_args, **kwargs):
        captured.append(kwargs)
        return project
    monkeypatch.setattr("biliktv.alignment.align_project", align)
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    response = client.post(f"/api/assets/{identifier}/align", json={"indices": [0], "role": "lead"})
    assert response.status_code == 202
    studio.executor.submit(lambda: None).result(timeout=5)
    assert captured == [{"indices": [0], "role": "lead"}]
    assert studio.get("recipe", response.json()["id"])["options"] == captured[0]
    assert client.post(f"/api/assets/{identifier}/align", json={"indices": [-1]}).status_code == 422


def test_alignment_without_ai_dependencies_is_rejected_before_queueing(workspace, monkeypatch):
    client, studio, identifier, path = workspace
    before = path.read_bytes()
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"alignment": False})
    monkeypatch.setattr("biliktv.alignment.align_project", lambda *_args, **_kwargs: pytest.fail("Unavailable AI must not run"))
    response = client.post(f"/api/assets/{identifier}/align")
    assert response.status_code == 400 and "install-ai" in response.json()["detail"]
    assert studio.records("job") == [] and not studio.runners
    assert path.read_bytes() == before


def test_project_playback_rejects_links_outside_project(workspace, tmp_path):
    _, studio, identifier, path = workspace
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"private fixture")
    try:
        (path.parent / "preview.mp4").symlink_to(outside)
        (path.parent / "review.wav").symlink_to(outside)
    except OSError as error:
        pytest.skip(f"Symbolic links unavailable: {error}")
    for audio in (False, True):
        with pytest.raises(ValueError, match="路径不在工程目录"):
            studio.media(identifier, audio=audio)
    with pytest.raises(ValueError, match="预览路径不在工程目录"):
        studio.preview(path, None)


def test_queued_cancel_releases_project_without_waiting_for_active_job(workspace):
    client, studio, identifier, path = workspace
    entered, release = threading.Event(), threading.Event()
    def active(runner, progress, _):
        entered.set()
        assert release.wait(5)
        return studio.get("asset", identifier)
    studio.submit("First", active)
    assert entered.wait(2)
    called = []
    queued = studio.submit("Second", lambda *_: called.append(True), identifier)
    try:
        response = client.post(f"/api/jobs/{queued['id']}/cancel")
        assert response.status_code == 200 and response.json()["status"] == "cancelled"
        assert identifier not in studio.busy_assets
        assert queued["id"] not in studio.runners
        assert queued["id"] not in studio.futures
        assert not called
        draft = studio.project(identifier)
        assert client.put(f"/api/assets/{identifier}/project", json=draft).status_code == 200
    finally:
        release.set()
        studio.executor.submit(lambda: None).result(timeout=5)
    assert not called
    assert load_project(path)["cues"][0]["words"] == sample_project()["cues"][0]["words"]


def test_running_cancel_persists_terminal_status_and_releases_locks(workspace):
    client, studio, identifier, _ = workspace
    entered = threading.Event()
    def active(runner, progress, _):
        entered.set()
        assert runner.cancelled.wait(5)
        runner.check()
    job = studio.submit("Cancellable", active, identifier)
    assert entered.wait(2)
    draft = studio.project(identifier)
    assert client.put(f"/api/assets/{identifier}/project", json=draft).status_code == 409
    client.post(f"/api/jobs/{job['id']}/cancel")
    studio.executor.submit(lambda: None).result(timeout=5)
    assert studio.get("job", job["id"])["status"] == "cancelled"
    assert not studio.runners and not studio.futures and not studio.busy_assets


def test_restart_recovers_interrupted_jobs_and_local_preferences(tmp_path):
    studio = Studio(tmp_path)
    settings = studio.settings({"lyrics_source": "import", "theme": "light"})
    for status in ("queued", "running", "completed", "review", "cancelled", "failed"):
        studio.put("job", {"id": status, "status": status, "created_at": 1})
    studio.close()
    studio.close()
    reopened = Studio(tmp_path)
    try:
        assert reopened.settings() == settings
        assert [reopened.get("job", status)["status"] for status in ("queued", "running")] == ["failed", "failed"]
        for status in ("completed", "review", "cancelled", "failed"):
            assert reopened.get("job", status)["status"] == status
        assert not reopened.runners and not reopened.busy_assets
    finally:
        reopened.close()


def test_second_worker_cannot_open_database_or_recover_live_jobs(tmp_path, monkeypatch):
    studio = Studio(tmp_path)
    try:
        studio.put('job', {'id': 'running', 'status': 'running', 'created_at': 1})
        before = (tmp_path / 'studio.sqlite3').read_bytes()
        with monkeypatch.context() as context:
            context.setattr('biliktv.studio.sqlite3.connect', lambda *_args, **_kwargs: pytest.fail('Second worker reached SQLite'))
            with pytest.raises(StudioBusy, match='已有处理服务运行'):
                Studio(tmp_path)
        assert studio.get('job', 'running')['status'] == 'running'
        assert (tmp_path / 'studio.sqlite3').read_bytes() == before
    finally:
        studio.close()
    reopened = Studio(tmp_path)
    try:
        assert reopened.get('job', 'running')['status'] == 'failed'
    finally:
        reopened.close()


def test_failed_worker_initialization_releases_lock(tmp_path, monkeypatch):
    def fail(*_args, **_kwargs): raise RuntimeError('Synthetic database failure')

    with monkeypatch.context() as context:
        context.setattr('biliktv.studio.sqlite3.connect', fail)
        with pytest.raises(RuntimeError, match='Synthetic database failure'):
            Studio(tmp_path)
    studio = Studio(tmp_path)
    studio.close()
    studio.close()


def test_worker_lock_is_held_until_active_job_shutdown_finishes(tmp_path):
    studio = Studio(tmp_path)
    entered, cancelled, release = threading.Event(), threading.Event(), threading.Event()

    def active(runner, *_):
        entered.set()
        assert runner.cancelled.wait(5)
        cancelled.set()
        assert release.wait(5)
        runner.check()

    studio.submit('Active job', active)
    assert entered.wait(2)
    closer = threading.Thread(target=studio.close)
    closer.start()
    try:
        assert cancelled.wait(2)
        with pytest.raises(StudioBusy):
            Studio(tmp_path)
        with pytest.raises(RuntimeError, match='正在关闭'):
            studio.submit('Too late', lambda *_: None)
    finally:
        release.set()
        closer.join(5)
    assert not closer.is_alive()
    studio.close()
    reopened = Studio(tmp_path)
    try:
        assert reopened.records('job')[0]['status'] == 'cancelled'
    finally:
        reopened.close()


def test_preferences_and_job_inputs_validate_before_mutation(workspace):
    client, studio, _, _ = workspace
    original = studio.settings()
    for value in ({"lyric_offset": 100}, {"default_key": True}, {"theme": "unknown"}, {"path": "secret"}):
        assert client.put("/api/settings", json=value).status_code == 422
        assert studio.settings() == original
    for value in ({"mode": "unknown"}, {"key": True}, {"page": 0}, {"lyrics_source": "unknown"}, {}):
        assert client.post("/api/jobs", json=value).status_code in (400, 422)
        assert studio.records("job") == []
        assert not studio.runners


def test_alignment_job_locks_project_and_saves_recovery_revision(workspace, monkeypatch):
    client, studio, identifier, path = workspace
    entered, release = threading.Event(), threading.Event()
    before = path.read_bytes()
    def align(project, folder, runner, progress):
        entered.set()
        assert release.wait(5)
        result = copy.deepcopy(project)
        result["cues"][0]["reviewed"] = False
        return result
    monkeypatch.setattr("biliktv.alignment.align_project", align)
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    job = client.post(f"/api/assets/{identifier}/align")
    assert job.status_code == 202 and entered.wait(2)
    try:
        assert client.post(f"/api/assets/{identifier}/align").status_code == 409
        draft = studio.project(identifier)
        assert client.put(f"/api/assets/{identifier}/project", json=draft).status_code == 409
    finally:
        release.set()
        studio.executor.submit(lambda: None).result(timeout=5)
    assert studio.get("job", job.json()["id"])["status"] == "review"
    assert path.with_suffix(".backup.json").read_bytes() == before
    assert "revision" not in load_project(path)
    assert load_project(path)["cues"][0]["words"] == sample_project()["cues"][0]["words"]
    assert not studio.busy_assets


@pytest.mark.parametrize("custom_provider", [False, True])
def test_source_acquisition_runs_real_local_pipeline_without_bilibili(tmp_path, monkeypatch, custom_provider):
    import av
    from biliktv.pipeline import make_ktv
    from biliktv.runtime import Runner
    from biliktv.sources import LocalSource
    runner = Runner()
    video = tmp_path / "local source.mp4"
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=320x180:rate=10:duration=1",
                  "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac", video)
    monkeypatch.setattr("biliktv.pipeline.DATA_ROOT", tmp_path)
    monkeypatch.setattr("biliktv.runtime.Bridge.call", lambda *_args, **_kwargs: pytest.fail("Local media must not call Bilibili"))
    monkeypatch.setattr("biliktv.pipeline.separator_command", lambda *_: pytest.fail("None mode must not start inference"))
    source = LocalSource(video)
    calls = []
    class Provider:
        def acquire(self, directory, page=1):
            calls.append((Path(directory), page))
            result = source.acquire(directory, page)
            result["title"] = "Provider supplied title"
            return result
    output = make_ktv(None, None, 2, "none", 0, tmp_path / "output", lambda _: None, runner,
                      local_video=None if custom_provider else video, compatible=True,
                      source_provider=Provider() if custom_provider else None)
    assert output.is_file() and output.suffix == ".mp4"
    assert len(calls) == int(custom_provider)
    if custom_provider:
        assert calls[0][1] == 2 and not calls[0][0].exists()
        assert output.name.startswith("Provider supplied title")
    with av.open(str(output)) as media:
        assert media.streams.video[0].codec_context.name == "h264"
        assert media.streams.audio[0].codec_context.name == "aac"
        assert len(list(media.decode(video=0))) == 10
    assert not list((tmp_path / ".work").iterdir())
