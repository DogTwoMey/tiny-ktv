import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from biliktv.server import create_app
from biliktv.lyrics.subtitles import save_project


def test_recording_upload_offset_and_source_changes_preserve_original_media(tmp_path):
    token = 'practice-recording-http-test-token'
    app = create_app(tmp_path / 'state', token=token)
    folder = tmp_path / 'project'
    folder.mkdir()
    sf.write(folder / 'audio.wav', np.zeros(32000), 16000)
    (folder / 'video.mp4').write_bytes(b'original-video')
    save_project(folder / 'project.json', {'version': 1, 'title': 'Practice', 'language': 'en', 'duration': 2.,
        'key': 0, 'video': 'video.mp4', 'audio': 'audio.wav', 'stems': {'source': 'audio.wav'}, 'cues': []})
    before = (folder / 'audio.wav').read_bytes()
    studio = app.state.studio
    asset = studio.register(folder / 'project.json')
    with TestClient(app, base_url='http://127.0.0.1', headers={'Authorization': 'Bearer ' + token}) as client:
        source = studio.project(asset['id'])
        reference = f'/api/assets/{asset["id"]}/practice-reference/audio'
        assert client.get(reference, params={'revision': source['revision']}).content == before
        assert client.get(reference, params={'revision': 'stale'}).status_code == 409
        assert client.get(reference, headers={'Authorization': ''}).status_code == 401
        capture = tmp_path / 'capture.wav'
        sf.write(capture, .1 * np.sin(2 * np.pi * 440 * np.arange(44100) / 44100), 44100)
        uploaded = client.post('/api/uploads', headers={'X-Filename': 'capture.wav'}, content=capture.read_bytes()).json()
        endpoint = f'/api/assets/{asset["id"]}/practice-recordings'
        assert client.post(endpoint, json={'revision': 'stale', 'upload_id': uploaded['id']}).status_code == 409
        job = client.post(endpoint, json={'revision': source['revision'], 'upload_id': uploaded['id'], 'offset': .2})
        assert job.status_code == 202, job.text
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status = studio.get('job', job.json()['id'])
            if status['status'] not in ('queued', 'running'):
                break
            time.sleep(.02)
        assert status['status'] == 'completed', status
        records = client.get(endpoint).json()
        assert len(records) == 1 and records[0]['duration'] == pytest.approx(1.)
        assert not records[0]['source_changed']
        assert 'path' not in records[0]
        assert (folder / 'audio.wav').read_bytes() == before
        assert (folder / 'video.mp4').read_bytes() == b'original-video'
        record = records[0]
        assert client.put(f'/api/practice-recordings/{record["id"]}', json={'offset': .1}).status_code == 200
        assert client.put(f'/api/practice-recordings/{record["id"]}', json={'offset': 'NaN'}).status_code == 422
        assert client.put(f'/api/practice-recordings/{record["id"]}', json={'offset': 5.}).status_code == 400
        audio = client.get(f'/api/assets/{record["audio_asset_id"]}/audio')
        assert audio.status_code == 200
        source_path, _ = studio.harmony_service.resolve_source(studio.get('asset', asset['id']), studio.project(asset['id']), 'source')
        sf.write(source_path, np.ones(32000) * .01, 16000)
        assert client.get(endpoint).json()[0]['source_changed']
