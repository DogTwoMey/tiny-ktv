import json

from fastapi.testclient import TestClient

from biliktv.server import create_app


def test_diagnostic_export_is_authenticated_and_excludes_private_job_content(tmp_path):
    app = create_app(tmp_path, token='diagnostic-private-test-token')
    with TestClient(app, base_url='http://127.0.0.1') as client:
        studio = app.state.studio
        studio.put('job', {'id': 'failure', 'status': 'failed', 'operation': 'harmony',
                          'created_at': 1, 'title': 'private-song-name',
                          'error': 'CUDA error secret-key cookie=password C:/private/audio.wav'})
        assert client.get('/api/diagnostics').status_code == 401
        report = client.get('/api/diagnostics', headers={'Authorization': 'Bearer diagnostic-private-test-token'})
        assert report.status_code == 200
        text = report.text
        for secret in ('private-song-name', 'secret-key', 'password', 'C:/private', 'diagnostic-private-test-token'):
            assert secret not in text
        assert report.json()['jobs'][0]['error_category'] == 'CUDA'
        assert report.json()['acceptance']['real_device'] == 'pending'
