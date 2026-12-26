import copy
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from biliktv.server import create_app
from biliktv.core.studio import Conflict, Studio, StudioBusy
from biliktv.lyrics.subtitles import load_project, save_project


def sample_project():
    return {"version": 1, "title": "Studio test", "language": "zh", "duration": 4,
            "key": 0, "video": "source.mp4", "audio": "audio.wav",
            "cues": [{"start": .5, "end": 3.5, "reviewed": True,
                      "tokens": [{"text": "春风", "ruby": ""}],
                      "words": [{"text": "春", "start": .8, "end": 1.2},
                                {"text": "风", "start": 2.4, "end": 3}]}]}


def test_delete_selected_exports_checks_the_whole_selection_and_retains_sources(workspace):
    client, studio, identifier, path = workspace
    endpoint = f"/api/assets/{identifier}/exports/delete"
    files = [studio.output / name for name in ("song.mp4", "song.wav", "backup.zip", "raw.mp4")]
    for file in files:
        file.write_bytes(b"media")
    video, audio, bundle = [studio.register(file, source_asset_id=identifier)["id"] for file in files[:3]]
    original = studio.register(files[-1], project_id=identifier)
    external = studio.register(path.parent / "source.mp4", source_asset_id=identifier)
    for invalid in (identifier, original["id"], external["id"]):
        assert client.post(endpoint, json=[video, invalid]).status_code == 400
        assert files[0].is_file()
    assert client.post(endpoint, json=[video, "missing"]).status_code == 404
    assert client.post(endpoint, json=[video, audio]).json() == {"failed": []}
    assert [file.exists() for file in files] == [False, False, True, True]
    assert {item["id"] for item in studio.state()["library"]} == {identifier, bundle, original["id"], external["id"]}
    assert client.post(endpoint, json=[bundle]).json() == {"failed": []}
    assert not files[2].exists() and path.exists() and (path.parent / "source.mp4").exists()


def test_delete_exports_skips_locked_files_and_blocks_active_queue(workspace, monkeypatch):
    client, studio, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}/exports/delete"
    video = studio.output / "playing.mp4"
    audio = studio.output / "locked.wav"
    video.write_bytes(b"playing")
    audio.write_bytes(b"locked")
    ids = [studio.register(file, source_asset_id=identifier)["id"] for file in (video, audio)]
    unlink = Path.unlink

    def remove(file, **options):
        if file == audio:
            raise PermissionError
        return unlink(file, **options)

    monkeypatch.setattr(Path, "unlink", remove)
    assert client.post(endpoint, json=[ids[1]]).json() == {"failed": [ids[1]]}
    assert studio.get("asset", ids[1])["path"] == str(audio)
    queue = client.get("/api/party/queue").json()
    added = client.post("/api/party/queue", json={
        "revision": queue["revision"], "request_id": "add-video", "operation": "add", "entry": {"asset_id": ids[0]},
    })
    assert added.status_code == 200
    assert client.post(endpoint, json=ids).status_code == 409
    assert video.is_file() and audio.is_file()


def test_cast_production_returns_versioned_tracks_and_rejects_stale_mix(workspace):
    client, studio, identifier, path = workspace
    response = client.get(f"/api/assets/{identifier}/production")
    assert response.status_code == 200
    info = response.json()
    assert info["revision"] == studio.project(identifier)["revision"]
    assert info["cue_count"] == 1
    assert [s["id"] for s in info["stems"] if s["available"]] == ["processed"]
    before = path.read_bytes()
    result = client.post(f"/api/assets/{identifier}/produce", json={
        "format": "video", "mix": {"key": 1, "tempo": .9, "gains": {"processed": 0}}, "revision": "old",
    })
    assert result.status_code == 409 and path.read_bytes() == before


def test_output_workspace_and_lease_follow_project_id(workspace):
    client, studio, identifier, path = workspace
    output = path.parent / "output.mp4"
    output.write_bytes(b"output")
    asset = studio.register(output, "Studio test", source_asset_id=identifier)
    assert client.post(f"/api/assets/{asset['id']}/workspace").json()["asset"]["id"] == identifier
    release = threading.Event()
    job = studio.submit("输出和声", lambda *_: release.wait(5) and asset, asset["id"],
                        {"operation": "harmony", "asset_id": asset["id"]})
    try:
        assert job["project_id"] == identifier
        with pytest.raises(Conflict):
            studio.submit("工程混音", lambda *_: asset, identifier)
        assert studio.asset_busy(identifier)
        public = next(item for item in studio.state()["library"] if item["id"] == asset["id"])
        assert public["project_id"] == identifier and "path" not in public
    finally:
        release.set()
        assert wait_job(studio, job["id"])["status"] == "completed"
    assert not studio.asset_busy(identifier)


def test_legacy_output_recovers_project_from_finished_job(workspace):
    client, studio, identifier, path = workspace
    output = path.parent / "legacy.mp4"
    output.write_bytes(b"legacy")
    asset = studio.register(output)
    studio.put("job", {"id": "legacy-export", "status": "completed", "title": "Export", "created_at": 1,
                       "operation": "export", "asset_id": asset["id"], "source_asset_id": identifier})
    assert studio.project_id(asset["id"]) == identifier
    assert client.post(f"/api/assets/{asset['id']}/workspace").json()["asset"]["id"] == identifier


def test_video_workspace_preparation_preserves_original_and_reuses_id(tmp_path, monkeypatch):
    from contextlib import closing
    from biliktv.core.config import Runner
    runner = Runner()
    video = tmp_path / "original.mp4"
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=160x90:rate=10:duration=1",
                  "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac", video)
    original = video.read_bytes()
    monkeypatch.setattr("biliktv.media.pipeline.DATA_ROOT", tmp_path)
    with closing(Studio(tmp_path / "state")) as studio:
        asset = studio.register(video, "旧成片")
        job = studio.open_workspace(asset["id"])["job"]
        finished = wait_job(studio, job["id"], timeout=20)
        assert finished["status"] == "completed", finished
        assert job["project_id"] == finished["project_id"] == finished["asset_id"]
        assert studio.project(finished["asset_id"])["title"] == "旧成片"
        assert studio.project(finished["asset_id"])["stems"]["source"]
        assert studio.open_workspace(asset["id"])["asset"]["id"] == finished["asset_id"]
        assert studio.get("asset", asset["id"])["kind"] == "video"
        assert video.read_bytes() == original


def test_separation_model_is_validated_and_saved_for_retry(workspace, monkeypatch):
    from biliktv.media.separate import separation_model
    from biliktv.core.config import separator_command
    client, studio, identifier, _ = workspace
    assert separation_model("all", "gender") == "gender"
    assert separation_model("harmony") == "karaoke"
    assert separator_command("source", "work", "roles", model_id="gender")[-2:] == ["standard", "gender"]
    assert separator_command("source", "work", "harmony", model_id="karaoke", split_harmony=True)[-3:] == ["standard", "karaoke", "harmony"]
    assert client.post(f"/api/assets/{identifier}/separate", json={"mode": "male", "model_id": "vocal"}).status_code == 400
    assert client.post(f"/api/assets/{identifier}/separate", json={"mode": "harmony", "model_id": "vocal"}).status_code == 400
    assert client.post(f"/api/assets/{identifier}/separate", json={"mode": "male", "model_id": "unmixx"}).status_code == 422
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    release = threading.Event()
    studio.executor.submit(lambda: release.wait(5))
    try:
        result = client.post(f"/api/assets/{identifier}/separate", json={"mode": "male", "model_id": "gender", "split_harmony": True})
        assert result.status_code == 202
        recipe = studio.get("recipe", result.json()["id"])
        assert recipe["model_id"] == "gender"
        assert recipe["split_harmony"] is True
        studio.cancel(result.json()["id"])
    finally:
        release.set()


def wait_job(studio, identifier, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = studio.get("job", identifier)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(.01)
    raise AssertionError(f"Job {identifier} did not finish within {timeout}s")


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


def test_queued_asset_job_exposes_identity_and_operation(workspace):
    client, studio, identifier, _ = workspace
    started, release = threading.Event(), threading.Event()

    def blocker():
        started.set()
        release.wait(timeout=5)

    studio.executor.submit(blocker)
    assert started.wait(timeout=2)
    try:
        job = studio.submit("歌词对齐", lambda *_: studio.get("asset", identifier), identifier,
                            {"operation": "align", "asset_id": identifier})
        assert job["status"] == "queued"
        assert job["asset_id"] == identifier
        assert job["operation"] == "align"
        state_job = next(item for item in client.get("/api/state").json()["jobs"] if item["id"] == job["id"])
        assert state_job["asset_id"] == identifier
        assert state_job["operation"] == "align"
    finally:
        release.set()
        studio.executor.submit(lambda: None).result(timeout=5)


def test_independent_media_jobs_run_together_while_model_jobs_remain_serial(tmp_path):
    studio = Studio(tmp_path)
    entered = [threading.Event() for _ in range(3)]
    release = threading.Event()

    def action(index):
        def run(*_):
            entered[index].set()
            assert release.wait(5)
            return {"kind": "project", "id": str(index)}
        return run

    try:
        first = studio.submit("Model", action(0), recipe={"operation": "align"})
        second = studio.submit("Harmony", action(1), recipe={"operation": "harmony"})
        third = studio.submit("Export", action(2), recipe={"operation": "export"})
        assert all(event.wait(2) for event in entered)
        queued = studio.submit("Next model", lambda *_: {"kind": "project", "id": "next"},
                               recipe={"operation": "singers"})
        assert studio.get("job", queued["id"])["status"] == "queued"
        release.set()
        studio.executor.submit(lambda: None).result(timeout=5)
        studio.media_executor.submit(lambda: None).result(timeout=5)
        for job in (first, second, third, queued):
            assert wait_job(studio, job["id"])["status"] == "completed"
    finally:
        release.set()
        studio.close()


@pytest.mark.parametrize("format,text,estimated", [
    ("txt", "春风\n秋雨", True),
    ("lrc", "[offset:100]\n[00:00.50]春风\n[00:02.00]秋雨", False),
])
def test_generate_imports_lyrics_before_registration_and_preserves_retry(workspace, monkeypatch, format, text, estimated):
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    target = path.parent / f"import-{format}.json"
    monkeypatch.setattr("biliktv.media.downkyi.bridge_available", lambda: True)
    monkeypatch.setattr("biliktv.core.studio.make_ktv", lambda *_args, **_kwargs: (save_project(target, sample_project()), target)[1])
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    request = JobRequest(link="BV1Yq4y1h77V", mode="none", lyrics_source="import", lyrics_text=text, lyrics_format=format)
    job = studio.generate(request)
    finished = wait_job(studio, job["id"])
    assert finished["status"] == "completed"
    project = studio.project(finished["asset_id"])
    assert ["".join(token["text"] for token in cue["tokens"]) for cue in project["cues"]] == ["春风", "秋雨"]
    assert all(not cue["reviewed"] for cue in project["cues"])
    assert bool(project["cues"][0].get("alignment", {}).get("estimated")) is estimated
    assert studio.get("recipe", job["id"])["request"]["lyrics_text"] == text
    if format == "lrc":
        assert project["cues"][0]["start"] == .6


def test_imported_lyrics_reject_invalid_timing_and_readiness_counts(workspace):
    from biliktv.lyrics.subtitles import imported_cues

    client, studio, identifier, path = workspace
    for text in ("[00:01]甲\n[00:01]乙", "[00:05]超出", "[00:61]无效", "没有时间"):
        with pytest.raises(ValueError):
            imported_cues(text, 4, "zh", "lrc")
    project = sample_project()
    project["cues"][0].update(reviewed=False, alignment={"estimated": True, "uncertain": True, "probability": 0})
    save_project(path, project)
    asset = next(item for item in client.get("/api/state").json()["library"] if item["id"] == identifier)
    assert asset["edited_at"] == path.stat().st_mtime
    assert asset["created_at"] == studio.get("asset", identifier)["created_at"]
    assert asset["todo"] == {"import": 0, "align": 1, "lyrics-review": 1, "harmony-review": 0}


def test_generated_job_uses_resolved_title_and_refreshes_to_saved_video_title(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest

    client, studio, _, project_path = workspace
    path = project_path.parent / "resolved-title.json"
    project = sample_project()
    project["title"] = "视频实际标题"

    def make_project(*_args, **_kwargs):
        save_project(path, project)
        return path

    monkeypatch.setattr("biliktv.media.downkyi.bridge_available", lambda: True)
    monkeypatch.setattr("biliktv.core.studio.make_ktv", make_project)
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    request = JobRequest(link="BV1Yq4y1h77V", mode="none", lyrics_source="none",
                         resolved_title="解析后的视频标题")
    job = studio.generate(request)
    assert job["title"] == "解析后的视频标题"
    finished = wait_job(studio, job["id"])
    assert finished["status"] == "completed"
    assert finished["title"] == "视频实际标题"

    # Existing finished tasks also show their registered resource title.
    studio.put("job", {**finished, "title": "BV1Yq4y1h77V"})
    state_job = next(item for item in client.get("/api/state").json()["jobs"] if item["id"] == job["id"])
    assert state_job["title"] == "视频实际标题"


def test_online_lyrics_uses_assigned_song_and_artist(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    studio.put("upload", {"id": "manual-query", "path": str(path.parent / "source.mp4"),
                          "title": "【活动】很长的视频标题"})
    target = path.parent / "manual-query.json"
    monkeypatch.setattr("biliktv.core.studio.make_ktv", lambda *_args, **_kwargs: (save_project(target, sample_project()), target)[1])
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", lambda: {})

    def search(_config, song, artist, check, *, duration):
        assert duration == 4
        assert (song, artist) == ("布虎记", "Vsinger六人")
        check()
        return {"status": "not_found", "sources": []}

    monkeypatch.setattr("biliktv.lyrics.lyrics_api.search_reference", search)
    job = studio.generate(JobRequest(upload_id="manual-query", mode="none", lyrics_source="online",
                                     lyrics_song="布虎记", lyrics_artist="Vsinger六人"))
    studio.executor.submit(lambda: None).result(timeout=5)
    result = studio.get("job", job["id"])
    assert result["status"] == "completed"
    assert studio.project(result["asset_id"])["reference"]["artist"] == "Vsinger六人"


def test_voice_analysis_runs_after_gender_project_is_ready(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    started, release = threading.Event(), threading.Event()
    target = path.parent / "voices-created.json"
    for name in ("male", "female"):
        (path.parent / f"{name}.wav").write_bytes(b"stem")

    def make_project(*_args, **_kwargs):
        project = sample_project()
        project.update(singer_mode="gender", stems={"male": "male.wav", "female": "female.wav"})
        save_project(target, project)
        return target

    def analyze(project, _male, _female, mode):
        assert mode == "voices"
        assert project["singer_mode"] == "gender"
        started.set()
        assert release.wait(timeout=5)
        return project

    monkeypatch.setattr("biliktv.media.downkyi.bridge_available", lambda: True)
    monkeypatch.setattr("biliktv.core.studio.make_ktv", make_project)
    monkeypatch.setattr("biliktv.media.timbre.ensure_timbre_models", lambda **_kwargs: True)
    monkeypatch.setattr("biliktv.media.singers.identify_singers", analyze)
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    try:
        created = studio.generate(JobRequest(link="BV1Yq4y1h77V", mode="all", lyrics_source="transcribe",
                                             singer_mode="voices"))
        finished = wait_job(studio, created["id"])
        assert finished["status"] == "completed"
        assert started.wait(timeout=2)
        singer_job = next(job for job in studio.records("job") if job.get("operation") == "singers"
                          and job.get("asset_id") == finished["asset_id"])
        assert singer_job["status"] == "running"
    finally:
        release.set()
    assert wait_job(studio, singer_job["id"])["status"] == "completed"
    assert studio.project(finished["asset_id"])["singer_mode"] == "voices"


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


def test_cached_stems_identify_singers_and_save_display_name(workspace, monkeypatch):
    import numpy as np
    import soundfile as sf
    client, studio, identifier, path = workspace
    rate = 16000
    time = np.arange(rate * 4) / rate
    sf.write(path.parent / "male.wav", 0.08 * np.sin(2 * np.pi * 220 * time), rate)
    sf.write(path.parent / "female.wav", np.zeros_like(time), rate)
    project = load_project(path)
    project["stems"] = {"male": "male.wav", "female": "female.wav"}
    save_project(path, project)
    monkeypatch.setattr(studio, "require_ai", lambda *_: pytest.fail("cached stems should not load AI"))
    response = client.post(f"/api/assets/{identifier}/singers", json={"mode": "gender"})
    assert response.status_code == 202
    studio.executor.submit(lambda: None).result(timeout=5)
    assert studio.get("job", response.json()["id"])["status"] == "completed"
    identified = client.get(f"/api/assets/{identifier}/project").json()
    assert identified["cues"][0]["singer_id"] == "male-1"
    identified["singers"]["male-1"]["display_name"] = "主唱阿明"
    assert client.put(f"/api/assets/{identifier}/project", json=identified).status_code == 200
    assert load_project(path)["singers"]["male-1"]["display_name"] == "主唱阿明"


@pytest.mark.parametrize("found,expected", [
    ({"status": "lyrics_found", "text": "春风\n花开", "sources": [{"title": "来源", "url": "https://example.org"}]}, "春风"),
    ({"status": "not_found", "text": "未找到", "sources": []}, None),
])
def test_online_lyrics_create_keeps_editable_project_without_local_asr(workspace, monkeypatch, found, expected):
    from biliktv.core.preferences import JobRequest
    client, studio, _, path = workspace
    studio.put("upload", {"id": "online-test", "path": str(path.parent / "source.mp4"), "title": "【歌手】春风"})
    def make_project(*_args, **_kwargs):
        target = path.parent / "online.json"
        save_project(target, sample_project())
        return target
    monkeypatch.setattr("biliktv.core.studio.make_ktv", make_project)
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    monkeypatch.setattr(studio, "require_ai", lambda *_: pytest.fail("在线歌词请求触发本地 AI 环境"))
    monkeypatch.setattr("biliktv.lyrics.alignment.alignment_model_cached", lambda *_: False)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", lambda: {})
    def search(_config, song, artist, check, *, duration):
        assert duration == 4
        assert song == "春风" and artist == ""
        check()
        return found
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.search_reference", search)
    job = studio.generate(JobRequest(upload_id="online-test", mode="none", lyrics_source="online"))
    studio.executor.submit(lambda: None).result(timeout=5)
    result = studio.get("job", job["id"])
    assert result["status"] == "completed"
    created = studio.project(result["asset_id"])
    if expected:
        assert created["reference"]["text"] == "春风\n花开"
        assert created["cues"][0]["tokens"][0]["text"] == expected
        assert created["cues"][0]["alignment"] == {"uncertain": True, "estimated": True, "probability": 0}
    else:
        assert created["lyrics_search"]["status"] == "not_found"
        assert created["cues"] == sample_project()["cues"]


def test_online_lyrics_auto_aligns_with_cached_model_without_local_transcription(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest
    client, studio, _, path = workspace
    studio.put("upload", {"id": "online-aligned", "path": str(path.parent / "source.mp4"), "title": "春风"})
    target = path.parent / "online-aligned.json"
    monkeypatch.setattr("biliktv.core.studio.make_ktv", lambda *_args, **_kwargs: (save_project(target, sample_project()), target)[1])
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", lambda: {})
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.search_reference", lambda *_args, **_kwargs: {"status": "lyrics_found", "text": "春风\n花开", "sources": [{"title": "来源", "url": "https://example.org"}]})
    monkeypatch.setattr("biliktv.lyrics.alignment.alignment_model_cached", lambda *_: True)
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"alignment": True})
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    def align(project, _folder, _runner, _progress, *, separate_source):
        assert separate_source is False
        assert all(cue["alignment"]["estimated"] for cue in project["cues"])
        result = copy.deepcopy(project)
        for cue, start, end in zip(result["cues"], (1, 2), (2, 3)):
            cue.update(start=start, end=end, alignment={"uncertain": False, "probability": .9})
        return result
    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", align)
    job = studio.generate(JobRequest(upload_id="online-aligned", mode="none", lyrics_source="online"))
    studio.executor.submit(lambda: None).result(timeout=5)
    assert studio.get("job", job["id"])["status"] == "completed"
    created = studio.project(studio.get("job", job["id"])["asset_id"])
    assert [(cue["start"], cue["end"]) for cue in created["cues"]] == [(1, 2), (2, 3)]


def test_online_timing_uses_matching_recording_before_voice_assignment(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    studio.put("upload", {"id": "recording", "path": str(path.parent / "source.mp4"), "title": "テスト"})
    target = path.parent / "recording.json"
    for name in ("male", "female"):
        (path.parent / f"{name}.wav").touch()
    project = {**sample_project(), "cues": [], "stems": {"male": "male.wav", "female": "female.wav"}}
    save_project(target, project)
    candidate = {"song": "テスト", "artist": "A", "status": "lyrics_found", "text": "君が\nその日まで",
                 "duration": 4, "synced_lrc": "[00:00.20]君が\n[00:02.50]その日まで",
                 "sources": [{"title": "来源", "url": "https://example.org/song"}]}
    found = {"candidates": [{**candidate, "duration": 42, "artist": "B"}, candidate]}
    monkeypatch.setattr("biliktv.core.studio.make_ktv", lambda *_a, **_k: target)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", lambda: {})
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.search_reference", lambda *_a, **_k: found)
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"separation": True, "alignment": False})
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    seen = []
    monkeypatch.setattr("biliktv.media.singers.identify_singers", lambda p, _m, _f, mode: seen.append(mode) or p)
    job = studio.generate(JobRequest(upload_id="recording", mode="all", lyrics_source="online"))
    completed = wait_job(studio, job["id"])
    assert completed["status"] == "completed", completed
    result = studio.project(completed["asset_id"])
    assert seen == ["gender"]
    assert result["reference"]["timing"] == "synced_lrc"
    assert result["reference"]["artist"] == "A" and result["language"] == "ja"
    assert [c["start"] for c in result["cues"]] == [.2, 2.5]
    assert result["cues"][0]["tokens"][0]["ruby"] == "きみ"


def test_word_sync_import_survives_save_and_rejects_stale_times(workspace):
    client, studio, identifier, _ = workspace
    body = {"revision": studio.project(identifier)["revision"], "format": "lrc",
            "text": "[00:01]<00:01>晨<00:01.182>光<00:01.755>"}
    response = client.post(f"/api/assets/{identifier}/lyrics", json=body)
    assert response.status_code == 200, response.text
    project = studio.project(identifier)
    cue, = project["cues"]
    assert cue["word_timing_source"] == "synced_lrc"
    assert cue["words"] == [{"text": "晨", "start": 1, "end": 1.182},
                            {"text": "光", "start": 1.182, "end": 1.755}]
    cue["words"][1]["start"] = .5
    with pytest.raises(ValueError, match="逐字时间"):
        studio.save(identifier, project)


def test_online_search_overlaps_separation_and_keeps_exact_times(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    studio.put("upload", {"id": "prefetch", "path": str(path.parent / "source.mp4"), "title": "录像"})
    seen = []
    started = threading.Event()

    def search(title, artist, *, check, duration):
        seen.append((title, artist, duration))
        started.set()
        check()
        return {"status": "lyrics_found", "text": "晨光", "duration": duration,
                "synced_lrc": "[00:01]<00:01>晨<00:01.182>光<00:01.755>",
                "sources": [{"title": "词", "url": "https://example.org"}]}

    def create(*_, on_media_ready, **kwargs):
        fields = {"title": "临时名", "song": "清晨", "artist": "一号"}
        on_media_ready(fields, 4)
        assert started.wait(3)
        target = path.parent / "parallel.json"
        save_project(target, {**sample_project(), **fields, "cues": []})
        return target

    monkeypatch.setattr("biliktv.core.studio.make_ktv", create)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", search)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", lambda: {})
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"separation": True, "alignment": True})
    monkeypatch.setattr("biliktv.lyrics.alignment.alignment_model_cached", lambda *_: pytest.fail("不应加载模型"))
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    job = studio.generate(JobRequest(upload_id="prefetch", mode="all", lyrics_source="online"))
    result = wait_job(studio, job["id"])
    assert result["status"] == "completed", result
    assert seen == [("清晨", "一号", 4)]
    cue, = studio.project(result["asset_id"])["cues"]
    assert cue["words"][1]["start"] == 1.182 and cue["word_timing_source"] == "synced_lrc"


def test_separation_failure_stops_preloaded_search_without_provider(workspace, monkeypatch):
    from biliktv.core.config import Cancelled
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    studio.put("upload", {"id": "failed-source", "path": str(path.parent / "source.mp4"), "title": "本地"})
    started, failed, stopped = threading.Event(), threading.Event(), threading.Event()
    def lookup(*args, check, **kwargs):
        started.set()
        assert failed.wait(3)
        with pytest.raises(Cancelled):
            check()
        stopped.set()
        return None
    def create(*args, on_media_ready, **kwargs):
        on_media_ready({"title": "录音"}, 4)
        assert started.wait(3)
        raise ValueError("分离中断")
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"separation": True})
    monkeypatch.setattr("biliktv.core.studio.make_ktv", create)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.lrclib_reference", lookup)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.search_reference", lambda *_a, **_k: pytest.fail("多余的搜词请求"))
    job = studio.generate(JobRequest(upload_id="failed-source", mode="all", lyrics_source="online"))
    result = wait_job(studio, job["id"])
    failed.set()
    assert stopped.wait(3)
    assert result["status"] == "failed" and result["error"] == "分离中断"


def test_workbench_lrc_checks_revision_and_annotates_auto_language(workspace):
    client, studio, identifier, path = workspace
    save_project(path, {**sample_project(), "cues": [], "language_auto": True})
    revision = studio.project(identifier)["revision"]
    url = f"/api/assets/{identifier}/lyrics"
    body = {"revision": revision, "format": "lrc", "text": "[00:01]한국어"}
    response = client.post(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["language"] == "ko"
    [cue] = response.json()["cues"]
    assert cue["tokens"] == [{"text": "한국어", "ruby": "hangugeo"}] and cue["start"] == 1
    assert client.post(url, json={**body, "text": "[00:02]错误"}).status_code == 409
    assert studio.project(identifier)["cues"] == [cue]
    next_body = {**body, "revision": response.json()["revision"], "text": "[00:02]君が"}
    updated = client.post(url, json=next_body).json()
    assert updated["language"] == "ja" and updated["language_auto"]
    assert updated["cues"][0]["tokens"][0]["ruby"] == "きみ"


def test_singer_job_reuses_existing_vocal_track(workspace, monkeypatch):
    _, studio, identifier, path = workspace
    vocals = path.parent / "prior.wav"
    vocals.write_bytes(b"existing")
    save_project(path, {**sample_project(), "stems": {"vocals": vocals.name, "source": "audio.wav"}})
    seen = []

    def separate(_runner, command, **_kwargs):
        source, work, mode, _quality = command
        seen.append((source, mode))
        for name in ("male", "female"):
            (work / f"{name}.wav").touch()

    monkeypatch.setattr("biliktv.core.studio.separator_command", lambda *args: args)
    monkeypatch.setattr("biliktv.core.studio.Runner.run", separate)
    monkeypatch.setattr("biliktv.media.singers.identify_singers", lambda p, *_args: p)
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"separation": True})
    job = wait_job(studio, studio.identify_singers(identifier)["id"])
    assert job["status"] == "completed", job
    assert seen == [(vocals, "singers")]
    assert studio.project(identifier)["stems"]["vocals"] == vocals.name and vocals.read_bytes() == b"existing"


def test_online_voice_analysis_starts_from_aligned_gender_project(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    studio.put("upload", {"id": "voice-query", "path": str(path.parent / "source.mp4"), "title": "春风"})
    target = path.parent / "voice-query.json"
    for name in ("male", "female"):
        (path.parent / f"{name}.wav").write_bytes(b"stem")

    def make_project(*_args, **_kwargs):
        project = sample_project()
        project.update(singer_mode="gender", stems={"male": "male.wav", "female": "female.wav"})
        save_project(target, project)
        return target

    def align(project, _folder, _runner, _progress, **_options):
        result = copy.deepcopy(project)
        for cue in result["cues"]:
            cue.update(start=1, end=2, alignment={"uncertain": False, "probability": .9})
        return result

    def analyze(project, _male, _female, mode):
        assert mode == "voices"
        assert project["singer_mode"] == "gender"
        assert all(not cue.get("alignment", {}).get("estimated") for cue in project["cues"])
        return project

    monkeypatch.setattr("biliktv.core.studio.make_ktv", make_project)
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.load_config", lambda: {})
    monkeypatch.setattr("biliktv.lyrics.lyrics_api.search_reference", lambda *_args, **_kwargs: {"status": "lyrics_found", "text": "春风", "sources": [{"title": "来源", "url": "https://example.org"}]})
    monkeypatch.setattr("biliktv.lyrics.alignment.alignment_model_cached", lambda *_: True)
    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", align)
    monkeypatch.setattr("biliktv.media.timbre.ensure_timbre_models", lambda **_kwargs: True)
    monkeypatch.setattr("biliktv.media.singers.identify_singers", analyze)
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"separation": True, "alignment": True})
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    job = studio.generate(JobRequest(upload_id="voice-query", mode="all", lyrics_source="online", singer_mode="voices"))
    created = wait_job(studio, job["id"])
    assert created["status"] == "completed"
    singer_job = next(job for job in studio.records("job") if job.get("operation") == "singers"
                      and job.get("asset_id") == created["asset_id"])
    assert wait_job(studio, singer_job["id"])["status"] == "completed"


def test_cached_only_alignment_rejects_missing_model_before_queue(workspace, monkeypatch):
    client, studio, identifier, _ = workspace
    monkeypatch.setattr("biliktv.lyrics.alignment.alignment_model_cached", lambda *_: False)
    before = len(studio.records("job"))
    response = client.post(f"/api/assets/{identifier}/align", json={"cached_only": True})
    assert response.status_code == 400
    assert "缓存" in response.json()["detail"]
    assert len(studio.records("job")) == before


def test_cached_only_alignment_uses_original_audio_after_plain_text_import(workspace, monkeypatch):
    client, studio, identifier, path = workspace
    project = load_project(path)
    project.update(separation_mode="none", stems={})
    save_project(path, project)
    (path.parent / "review.wav").write_bytes(b"audio fixture")
    imported = client.post(f"/api/assets/{identifier}/lyrics", json={"text": "春雨"})
    assert imported.status_code == 200
    monkeypatch.setattr("biliktv.lyrics.alignment.alignment_model_cached", lambda *_: True)
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    seen = []
    def align(project, _folder, _runner, _progress, **options):
        assert project["separation_mode"] == "none"
        assert project["cues"][0]["tokens"][0]["text"] == "春雨"
        seen.append(options)
        return project
    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", align)
    response = client.post(f"/api/assets/{identifier}/align", json={"cached_only": True})
    assert response.status_code == 202
    studio.executor.submit(lambda: None).result(timeout=5)
    assert studio.get("job", response.json()["id"])["status"] == "completed"
    assert seen == [{"separate_source": False}]


def test_import_preserves_pending_alignment_marker(workspace):
    client, _, identifier, path = workspace
    project = load_project(path)
    project["cues"][0]["alignment"] = {"uncertain": True, "estimated": True, "probability": 0}
    save_project(path, project)
    response = client.post(f"/api/assets/{identifier}/lyrics", json={"text": "春雨"})
    assert response.status_code == 200
    assert response.json()["cues"][0]["alignment"] == {"uncertain": True, "estimated": True, "probability": 0}


def test_manual_timing_change_clears_provisional_alignment_marker(workspace):
    client, _, identifier, path = workspace
    project = load_project(path)
    project["cues"][0]["alignment"] = {"uncertain": True, "estimated": True, "probability": 0}
    save_project(path, project)
    draft = client.get(f"/api/assets/{identifier}/project").json()
    draft["cues"][0].update(start=.6, end=3.6)
    response = client.put(f"/api/assets/{identifier}/project", json=draft)
    assert response.status_code == 200
    assert "alignment" not in response.json()["cues"][0]


def test_resegmented_edits_keep_word_times_and_provisional_markers(workspace):
    client, _, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}"
    original = client.get(f"{endpoint}/project").json()
    row = original["cues"][0]
    cues = [{**row, "start": start, "end": end, "tokens": [{"text": word["text"], "ruby": ""}],
             "words": [word], "word_timing_source": "manual"}
            for start, end, word in [(row["start"], row["words"][0]["end"], row["words"][0]),
                                     (row["words"][1]["start"], row["end"], row["words"][1])]]
    response = client.put(f"{endpoint}/edits", json={"revision": original["revision"], "cues": cues})
    assert response.status_code == 200
    assert [cue["words"][0] for cue in response.json()["cues"]] == row["words"]
    restored = {**row, "word_timing_source": "manual"}
    response = client.put(f"{endpoint}/edits", json={"revision": response.json()["revision"], "cues": [restored]})
    assert response.status_code == 200 and response.json()["cues"][0]["words"] == row["words"]
    for cue, (start, end) in zip(cues, [(row["start"], 2), (2, row["end"])]):
        cue.update(start=start, end=end, alignment={"estimated": True, "uncertain": True, "probability": 0})
        cue.pop("words")
        cue.pop("word_timing_source")
    response = client.put(f"{endpoint}/edits", json={"revision": response.json()["revision"], "cues": cues})
    assert response.status_code == 200
    assert all(cue["alignment"]["estimated"] for cue in client.get(f"{endpoint}/project").json()["cues"])


def test_manual_timing_blocks_survive_save_and_reopen(workspace):
    client, _, identifier, path = workspace
    endpoint = f"/api/assets/{identifier}/project"
    draft = client.get(endpoint).json()
    cue = draft["cues"][0]
    cue.update(timing_blocks=[{"text": "春风", "start": 1, "end": 3}],
               words=[{"text": "春", "start": 1, "end": 2}, {"text": "风", "start": 2, "end": 3}],
               word_timing_source="manual")
    response = client.put(endpoint, json=draft)
    assert response.status_code == 200
    restored = client.get(endpoint).json()["cues"][0]
    assert restored["timing_blocks"] == cue["timing_blocks"]
    assert restored["words"] == cue["words"] and restored["word_timing_source"] == "manual"
    original = path.read_bytes()
    invalid = client.get(endpoint).json()
    invalid["cues"][0]["timing_blocks"][0]["end"] = 8
    assert client.put(endpoint, json=invalid).status_code == 400
    assert path.read_bytes() == original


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
    client, studio, identifier, path = workspace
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
    saved = path.read_bytes()
    assert client.post(f"/api/assets/{identifier}/export").status_code == 202
    studio.executor.submit(lambda: None).result(timeout=5)
    assert path.read_bytes() == saved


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


def test_confirmed_word_suggestion_allows_concurrent_edits_and_keeps_review(workspace, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from biliktv.lyrics import alignment

    client, studio, identifier, path = workspace
    project = load_project(path)
    words = project["cues"][0].pop("words")
    project["cues"][0]["tokens"] = [{"text": "明日", "ruby": "あした"}]
    words[0]["text"], words[1]["text"] = "明", "日"
    save_project(path, project)
    endpoint = f"/api/assets/{identifier}/word-timing"
    request = {"index": 0, "revision": studio.project(identifier)["revision"]}
    started, release = threading.Event(), threading.Event()

    def predict(draft, folder, runner, **options):
        assert options == {"indices": [0], "words_only": True, "separate_source": False}
        started.set()
        assert release.wait(timeout=5)
        draft["cues"][0].update(words=words, word_timing_source="aligned")
        draft["cues"][0]["tokens"][0]["ruby"] = "あす"
        return draft

    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    monkeypatch.setattr(alignment, "align_project", predict)
    monkeypatch.setattr(alignment, "whisper_model_cached", lambda _: False)
    assert client.post(endpoint, json=request).status_code == 400
    assert not started.is_set()
    monkeypatch.setattr(alignment, "whisper_model_cached", lambda _: True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, endpoint, json=request)
        try:
            assert started.wait(timeout=3)
            assert not studio.asset_busy(identifier)
            saved = studio.edit_project(identifier, {"revision": request["revision"], "title": "Edited"})
        finally:
            release.set()
        response = pending.result(timeout=5)
    assert response.status_code == 200 and response.json()["words"] == words
    assert studio.project(identifier) == saved and not studio.runners
    assert client.post(endpoint, json=request).status_code == 409
    result = studio.edit_project(identifier, {"revision": saved["revision"], "cues": [response.json()]})
    assert result["title"] == "Edited" and result["cues"][0]["reviewed"]
    assert result["cues"][0]["tokens"][0]["ruby"] == "あす"
    assert client.post(endpoint, json={"index": 0, "revision": result["revision"]}).status_code == 400


def test_editing_word_intervals_requires_review(workspace):
    client, _, identifier, _ = workspace
    endpoint = f"/api/assets/{identifier}/project"
    draft = client.get(endpoint).json()
    draft["cues"][0]["words"][0]["end"] = 1.3
    response = client.put(endpoint, json=draft)
    assert response.status_code == 200
    assert response.json()["cues"][0]["words"][0]["end"] == 1.3
    assert response.json()["cues"][0]["reviewed"] is False


def test_single_singer_reset_preserves_review_and_word_times(workspace):
    client, _, identifier, path = workspace
    project = load_project(path)
    original = copy.deepcopy(project["cues"])
    project.update(singer_mode="gender", singers={"male-1": {"display_name": "男声"}}, singer_analysis={"assigned": 1})
    project["cues"][0].update(role="male", singer_id="male-1", role_source="auto")
    save_project(path, project)
    endpoint = f"/api/assets/{identifier}"
    revision = client.get(endpoint + "/project").json()["revision"]
    response = client.put(endpoint + "/edits", json={
        "revision": revision, "singer_mode": "off", "singers": {}, "cues": original,
    })
    assert response.status_code == 200
    saved = load_project(path)
    assert saved["cues"] == original
    assert saved["singer_mode"] == "off" and not saved["singers"]
    assert "singer_analysis" not in saved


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
    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", align)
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
    trusted = client.post(f"/api/assets/{identifier}/lyrics", json={"text": "春风", "reference": reference, "trust_master": True})
    assert trusted.status_code == 200
    assert trusted.json()["reference"]["reviewed"] is True
    assert all(cue["reviewed"] for cue in trusted.json()["cues"])


@pytest.mark.parametrize("trust_master", [True, False, None])
def test_alignment_trust_applies_only_to_the_requested_scope(workspace, monkeypatch, trust_master):
    client, studio, identifier, path = workspace
    original = client.get(f"/api/assets/{identifier}/project").json()
    original["reference"] = {"text": "春风", "status": "lyrics_found", "sources": [], "reviewed": False}
    save_project(path, original)
    captured = []

    def align(project, *_args, **kwargs):
        captured.append((copy.deepcopy(project["reference"]), kwargs))
        return project

    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", align)
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    response = client.post(f"/api/assets/{identifier}/align", json={"indices": [0], "trust_master": trust_master})
    assert response.status_code == 202, response.text
    job = wait_job(studio, response.json()["id"])
    assert job["status"] == "completed", job.get("error")
    assert captured == [({**original["reference"], "reviewed": bool(trust_master)}, {"indices": [0]})]
    assert client.get(f"/api/assets/{identifier}/project").json()["reference"] == original["reference"]
    assert studio.get("recipe", job["id"])["options"].get("trust_master") is trust_master
    assert client.post(f"/api/assets/{identifier}/align", json={"trust_master": "yes"}).status_code == 422


def test_alignment_scope_is_forwarded_and_persisted_for_retry(workspace, monkeypatch):
    client, studio, identifier, _ = workspace
    captured = []
    def align(project, *_args, **kwargs):
        captured.append(kwargs)
        return project
    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", align)
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    response = client.post(f"/api/assets/{identifier}/align", json={"indices": [0], "role": "lead"})
    assert response.status_code == 202
    studio.executor.submit(lambda: None).result(timeout=5)
    assert captured == [{"indices": [0], "role": "lead"}]
    assert studio.get("recipe", response.json()["id"])["options"] == captured[0]
    assert client.post(f"/api/assets/{identifier}/align", json={"indices": [-1]}).status_code == 422


@pytest.mark.parametrize("silent", [True, False])
def test_single_line_timing_keeps_confirmed_range_and_other_cues(workspace, monkeypatch, silent):
    import sys
    from types import SimpleNamespace
    import numpy as np
    from biliktv.lyrics import alignment

    client, studio, identifier, path = workspace
    data = load_project(path)
    line = data["cues"][0]
    line.update(role="female", role_source="manual", word_timing_source="manual", timing_blocks=line["words"])
    data["cues"].insert(0, {"start": .1, "end": .4, "tokens": [{"text": "朝", "ruby": "zhao"}], "reviewed": True})
    save_project(path, data)
    (path.parent / "female.wav").touch()
    endpoint = f"/api/assets/{identifier}/align"
    request = {"words_only": True, "indices": [1], "revision": studio.project(identifier)["revision"]}
    monkeypatch.setattr(studio, "require_ai", lambda *_: None)
    for invalid in ({"indices": [0, 1]}, {"role": "female"}, {"indices": [2]}):
        assert client.post(endpoint, json={**request, **invalid}).status_code == 400
    assert client.post(endpoint, json={**request, "revision": "old"}).status_code == 409

    def ffmpeg(self, *args):
        assert args[1].name == "female.wav" and args[3:6] == ("0.5", "-t", "3.0")
        args[-1].touch()

    def run(self, command, **kwargs):
        assert command[-1] == "--words-only"
        alignment.main(command[-4:])

    def align(clip, text, **kwargs):
        assert text == "春\n风" and len(clip) == 48000
        return SimpleNamespace(to_dict=lambda: {"segments": [{"words": [
            {"word": "春", "start": .1, "end": .6, "probability": .9},
            {"word": "风", "start": .8, "end": 2.6, "probability": .9}]}]})

    monkeypatch.setattr(alignment.Runner, "ffmpeg", ffmpeg)
    monkeypatch.setattr(alignment.Runner, "run", run)
    monkeypatch.setattr(alignment, "_audio_bpm", lambda *_: 124.5)
    monkeypatch.setattr(alignment, "prepare_model", lambda _: ("fixture", "hash"))
    monkeypatch.setattr("biliktv.media.separate.select_device", lambda: ("cpu", ""))
    monkeypatch.setitem(sys.modules, "stable_whisper", SimpleNamespace(load_model=lambda *a, **kw: SimpleNamespace(align=align)))
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_audio=lambda _: np.full(48000, 0. if silent else .2)))
    response = client.post(endpoint, json=request)
    assert response.status_code == 202
    job = wait_job(studio, response.json()["id"])
    assert studio.get("recipe", job["id"])["options"] == request
    assert job["word_timing_index"] == 1
    if silent:
        assert job["status"] == "failed" and "逐字" in job["error"]
        assert load_project(path) == data
    else:
        assert job["status"] == "completed", job.get("error")
        line.pop("timing_blocks")
        line.update(words=[{"text": "春", "start": .6, "end": 1.1}, {"text": "风", "start": 1.3, "end": 3.1}],
                    word_timing_source="aligned", alignment={"uncertain": False, "probability": .9})
        assert load_project(path) == {**data, "bpm": 124.5}


def test_alignment_without_ai_dependencies_is_rejected_before_queueing(workspace, monkeypatch):
    client, studio, identifier, path = workspace
    before = path.read_bytes()
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"alignment": False})
    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", lambda *_args, **_kwargs: pytest.fail("Unavailable AI must not run"))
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
            context.setattr('biliktv.core.store.sqlite3.connect', lambda *_args, **_kwargs: pytest.fail('Second worker reached SQLite'))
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
        context.setattr('biliktv.core.store.sqlite3.connect', fail)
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
    monkeypatch.setattr("biliktv.lyrics.alignment.align_project", align)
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
    assert studio.get("job", job.json()["id"])["status"] == "completed"
    assert path.with_suffix(".backup.json").read_bytes() == before
    assert "revision" not in load_project(path)
    assert load_project(path)["cues"][0]["words"] == sample_project()["cues"][0]["words"]
    assert not studio.busy_assets


@pytest.mark.parametrize("custom_provider", [False, True])
def test_source_acquisition_runs_real_local_pipeline_without_bilibili(tmp_path, monkeypatch, custom_provider):
    import av
    from biliktv.media.pipeline import make_ktv
    from biliktv.core.config import Runner
    from biliktv.media.sources import LocalSource
    runner = Runner()
    video = tmp_path / "local source.mp4"
    runner.ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=320x180:rate=10:duration=1",
                  "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac", video)
    monkeypatch.setattr("biliktv.media.pipeline.DATA_ROOT", tmp_path)
    monkeypatch.setattr("biliktv.media.downkyi.Bridge.call", lambda *_args, **_kwargs: pytest.fail("Local media must not call Bilibili"))
    monkeypatch.setattr("biliktv.media.pipeline.separator_command", lambda *_: pytest.fail("None mode must not start inference"))
    source = LocalSource(video)
    calls = []
    class Provider:
        def acquire(self, directory, page=1):
            calls.append((Path(directory), page))
            result = source.acquire(directory, page)
            result["title"] = "Provider supplied title"
            return result
    output = make_ktv(2, "none", 0, tmp_path / "output", lambda _: None, runner,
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


def test_online_project_prepares_gender_stems_before_voice_analysis(tmp_path, monkeypatch):
    import shutil
    from biliktv.core.models import CATALOG
    from biliktv.media.pipeline import make_ktv
    from biliktv.core.config import Runner

    video = tmp_path / "song.mp4"
    real = Runner()
    real.ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=160x90:rate=10:duration=1",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac", video)
    monkeypatch.setattr("biliktv.media.pipeline.DATA_ROOT", tmp_path)
    monkeypatch.setitem(CATALOG, "gender", {"files": [("cached-test-model", "", video.stat().st_size, "")]})
    monkeypatch.setattr("biliktv.core.models.model_path", lambda _name: video)
    monkeypatch.setattr("biliktv.media.pipeline.separator_command", lambda source, folder, mode, quality: (source, folder, mode))

    class SeparatorRunner:
        ffmpeg = real.ffmpeg
        check = real.check

        def run(self, command, env=None):
            source, folder, mode = command
            assert mode == "roles"
            for name in ("processed", "instrumental", "vocals", "male", "female"):
                shutil.copy2(source, folder / f"{name}.wav")

    path = make_ktv(1, "all", 0, tmp_path / "output", lambda _: None,
                    SeparatorRunner(), local_video=video,
                    subtitle_options={"source": "online", "singer_mode": "voices"})
    project = load_project(path)
    assert project["singer_mode"] == "gender"
    assert {"male", "female"} <= project["stems"].keys()
    assert all((path.parent / project["stems"][name]).is_file() for name in ("male", "female"))


def _video_cues(*_args, **_kwargs):
    return [{"start": .5, "end": 1.8, "tokens": [{"text": "画面第一句", "ruby": ""}], "reviewed": False},
            {"start": 2.0, "end": 3.6, "tokens": [{"text": "画面第二句", "ruby": ""}], "reviewed": False}]


def test_generate_recognizes_video_lyrics(workspace, monkeypatch):
    from biliktv.core.preferences import JobRequest

    _, studio, _, path = workspace
    target = path.parent / "video-lyrics.json"
    project = sample_project()
    project["cues"] = []
    monkeypatch.setattr("biliktv.media.downkyi.bridge_available", lambda: True)
    monkeypatch.setattr("biliktv.core.studio.make_ktv", lambda *_a, **_k: (save_project(target, project), target)[1])
    monkeypatch.setattr(studio, "preview", lambda *_: None)
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"separation": True, "transcription": True, "alignment": False, "vision": True})
    monkeypatch.setattr("biliktv.lyrics.vision.video_lyric_cues", _video_cues)
    job = studio.generate(JobRequest(link="BV1Yq4y1h77V", mode="none", lyrics_source="video"))
    finished = wait_job(studio, job["id"])
    assert finished["status"] == "completed", finished
    saved = studio.project(finished["asset_id"])
    assert [cue["tokens"][0]["text"] for cue in saved["cues"]] == ["画面第一句", "画面第二句"]
    assert saved["reference"]["provider"] == "video_ocr"


def test_video_lyrics_job_replaces_existing_lyrics_and_reports_empty(workspace, monkeypatch):
    client, studio, identifier, _ = workspace
    monkeypatch.setattr("biliktv.lyrics.vision.vision_available", lambda: True)
    monkeypatch.setattr(studio, "ai_dependencies", lambda: {"alignment": False, "vision": True})
    monkeypatch.setattr("biliktv.lyrics.vision.video_lyric_cues", _video_cues)
    response = client.post(f"/api/assets/{identifier}/video-lyrics")
    assert response.status_code == 202
    assert wait_job(studio, response.json()["id"])["status"] == "completed"
    assert [cue["tokens"][0]["text"] for cue in studio.project(identifier)["cues"]] == ["画面第一句", "画面第二句"]
    assert studio.get("recipe", response.json()["id"])["operation"] == "video_lyrics"

    monkeypatch.setattr("biliktv.lyrics.vision.video_lyric_cues", lambda *_a, **_k: [])
    failed = wait_job(studio, client.post(f"/api/assets/{identifier}/video-lyrics").json()["id"])
    assert failed["status"] == "failed" and "歌词字幕" in failed["error"]
    assert len(studio.project(identifier)["cues"]) == 2
