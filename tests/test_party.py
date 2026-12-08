from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from biliktv.room.party import PartyQueue
from biliktv.server import create_app
from biliktv.core.studio import Studio

TOKEN = 'party-queue-http-test-access-token'


def add_song(studio, folder):
    path = folder / 'song.wav'
    sf.write(path, np.zeros(22050, dtype='float32'), 22050)
    return studio.register(path)['id']


def command(party, operation, **kwargs):
    snapshot = party.snapshot()
    return party.command({'revision': snapshot['revision'], 'request_id': 'request-' + snapshot['revision'], 'operation': operation, **kwargs})


def test_queue_conflicts_idempotency_duplicate_songs_and_restart(tmp_path):
    studio = Studio(tmp_path / 'state')
    try:
        asset = add_song(studio, tmp_path)
        party = PartyQueue(studio)
        initial = party.snapshot()
        request = {'operation': 'add', 'revision': initial['revision'], 'request_id': 'same-request', 'entry': {'asset_id': asset, 'singer': 'A'}}
        first = party.command(request)
        assert party.command(request) == first
        with pytest.raises(ValueError, match='重复'):
            party.command({**request, 'entry': {'asset_id': asset, 'singer': 'B'}})
        with pytest.raises(ValueError, match='更新'):
            party.command({**request, 'request_id': 'second-request'})
        second = command(party, 'add', entry={'asset_id': asset, 'singer': 'B', 'rate': .8})
        assert len(second['entries']) == 2
        assert second['entries'][0]['id'] != second['entries'][1]['id']
        current = command(party, 'start', entry_id=first['entries'][0]['id'])
        assert current['entries'][0]['status'] == 'current'
        finished = command(party, 'finish', entry_id=first['entries'][0]['id'], advance=True)
        assert [e['status'] for e in finished['entries']] == ['completed', 'current']
        final_revision = finished['revision']
    finally:
        studio.close()
    restored = Studio(tmp_path / 'state')
    try:
        saved = PartyQueue(restored).snapshot()
        assert saved['revision'] == final_revision
        assert saved['entries'][0]['status'] == 'completed'
        assert saved['entries'][1]['rate'] == .8
    finally:
        restored.close()


def test_guest_requests_are_concurrent_scoped_idempotent_and_revocable(tmp_path):
    app = create_app(tmp_path / 'state', token=TOKEN)
    with TestClient(app, base_url='http://127.0.0.1', headers={'Authorization': 'Bearer ' + TOKEN}) as client:
        studio = app.state.studio
        asset = add_song(studio, tmp_path)
        party = PartyQueue(studio)
        session, token = party.create_session()
        clients = ['guest-client-' + str(i).zfill(20) for i in range(5)]
        def submit(index):
            return party.request_song(token, clients[index], {'asset_id': asset, 'singer': str(index), 'request_id': 'guest-request-' + str(index)})
        with ThreadPoolExecutor(max_workers=5) as executor:
            receipts = list(executor.map(submit, range(5)))
        assert len({r['id'] for r in receipts}) == 5
        assert submit(0) == receipts[0]
        headers = {'Authorization': '', 'X-Guest-Token': token, 'X-Guest-ID': clients[0]}
        assert client.get('/api/party/guest/catalog', headers=headers).status_code == 200
        mine = client.get('/api/party/guest/state', headers=headers).json()['requests']
        assert len(mine) == 1 and mine[0]['singer'] == '0'
        for path in ('/api/state', '/api/settings', '/api/party/queue', '/api/diagnostics'):
            assert client.get(path, headers=headers).status_code == 401
        assert client.post(f'/api/assets/{asset}/harmony/analyze', headers=headers, json={}).status_code == 401
        assert client.delete('/api/party/sessions/' + session['id']).status_code == 204
        assert client.get('/api/party/guest/catalog', headers=headers).status_code == 401
        assert client.get('/api/party/guest/state', headers=headers).status_code == 401


def test_old_browser_queue_migrates_once_without_resurrecting_finished_songs(tmp_path):
    studio = Studio(tmp_path / 'state')
    try:
        asset = add_song(studio, tmp_path)
        party = PartyQueue(studio)
        saved = command(party, 'migrate', legacy_assets=[asset])
        assert saved['migrated']
        command(party, 'start', entry_id=saved['entries'][0]['id'])
        command(party, 'finish', entry_id=saved['entries'][0]['id'])
        saved = command(party, 'migrate', legacy_assets=[asset])
        assert len(saved['entries']) == 1
        assert saved['entries'][0]['status'] == 'completed'
    finally:
        studio.close()


def test_guest_wait_uses_current_original_clock_without_changing_queue_revision(tmp_path, monkeypatch):
    from biliktv.lyrics.subtitles import save_project
    studio = Studio(tmp_path / 'state')
    try:
        folder = tmp_path / 'project'
        folder.mkdir()
        (folder / 'video.mp4').write_bytes(b'video')
        (folder / 'preview.mp4').write_bytes(b'preview')
        sf.write(folder / 'audio.wav', np.zeros(22050), 22050)
        save_project(folder / 'project.json', {'version': 1, 'title': 'Clock', 'language': 'en', 'duration': 100., 'key': 0,
            'video': 'video.mp4', 'audio': 'audio.wav', 'cues': []})
        asset = studio.register(folder / 'project.json')['id']
        party = PartyQueue(studio)
        first = command(party, 'add', entry={'asset_id': asset})['entries'][0]
        current = command(party, 'start', entry_id=first['id'])
        _, token = party.create_session()
        client = 'guest-client-with-clock-estimate'
        requested = party.request_song(token, client, {'asset_id': asset, 'request_id': 'clock-song-request'})
        revision = command(party, 'approve', entry_id=requested['id'])['revision']
        monkeypatch.setattr('biliktv.room.party.time.time', lambda: 1000.)
        party.update_clock({'entry_id': first['id'], 'time': 40., 'rate': .5, 'playing': False})
        assert party.snapshot()['revision'] == revision
        assert party.guest_state(token, client)['requests'][0]['wait_seconds'] == 120.
        party.update_clock({'entry_id': first['id'], 'time': 40., 'rate': .5, 'playing': True})
        monkeypatch.setattr('biliktv.room.party.time.time', lambda: 1030.)
        assert party.guest_state(token, client)['requests'][0]['wait_seconds'] == 110.
        with pytest.raises(ValueError, match='变化'):
            party.update_clock({'entry_id': 'stale', 'time': 40., 'rate': .5, 'playing': True})
    finally:
        studio.close()


def test_missing_preparation_and_invalid_next_recipe_keep_queue_recoverable(tmp_path):
    studio = Studio(tmp_path / 'state')
    try:
        asset = add_song(studio, tmp_path)
        party = PartyQueue(studio)
        first = command(party, 'add', entry={'asset_id': asset})['entries'][0]
        command(party, 'add', entry={'asset_id': asset, 'key': 2})
        command(party, 'add', entry={'asset_id': asset})
        state = party.load()
        state['entries'][0].update(status='preparing', preparation_job_id='missing', prepared_asset_id='stale')
        party.publish(state)
        assert party.snapshot()['entries'][0]['status'] == 'queued'
        assert command(party, 'start', entry_id=first['id'])['entries'][0].get('prepared_asset_id') is None
        finished = command(party, 'finish', entry_id=first['id'], advance=True)
        assert [entry['status'] for entry in finished['entries']] == ['completed', 'queued', 'current']
        assert finished['entries'][1]['preparation_failed']
    finally:
        studio.close()


def test_guest_render_limits_private_assets_and_safe_task_history(tmp_path, monkeypatch):
    from biliktv.lyrics.subtitles import save_project
    studio = Studio(tmp_path / 'state')
    try:
        party = PartyQueue(studio)
        session, token = party.create_session()
        guest = 'guest-prerender-limits-client'
        folder = tmp_path / 'song'
        folder.mkdir()
        (folder / 'video.mp4').write_bytes(b'video')
        (folder / 'preview.mp4').write_bytes(b'preview')
        sf.write(folder / 'audio.wav', np.zeros(22050), 22050)
        save_project(folder / 'project.json', {'version': 1, 'title': 'Render', 'language': 'en',
            'duration': 1., 'key': 0, 'video': 'video.mp4', 'audio': 'audio.wav', 'cues': []})
        asset = studio.register(folder / 'project.json')['id']
        audio = add_song(studio, tmp_path)
        with pytest.raises(ValueError, match='歌曲工程'):
            party.prerender(token, guest, {'asset_id': audio})
        monkeypatch.setattr('biliktv.room.party.time.time', lambda: 1000.)
        for i in range(25):
            studio.put('job', {'id': f'history-{i}', 'status': 'completed', 'created_at': i})
        for i in range(4):
            studio.put('job', {'id': f'active-{i}', 'status': 'running', 'created_at': i})
            studio.put('party_render', {'id': f'cache-{i}', 'job_id': f'active-{i}'})
        assert len(party.guest_jobs(token, guest)) == 24
        with pytest.raises(ValueError, match='多个预渲染'):
            party.prerender(token, guest, {'asset_id': asset})
        for i in range(4):
            studio.put('job', {'id': f'active-{i}', 'status': 'failed', 'created_at': i})
        saved = studio.get('party_session', session['id'])
        saved['last_render_at'] = 999.
        studio.put('party_session', saved)
        with pytest.raises(ValueError, match='过于频繁'):
            party.prerender(token, guest, {'asset_id': asset})
        recording = studio.get('asset', asset)
        recording['practice_recording_id'] = 'private-recording'
        studio.put('asset', recording)
        with pytest.raises(ValueError, match='歌曲工程'):
            party.prerender(token, guest, {'asset_id': asset})
    finally:
        studio.close()


def test_previous_switch_clear_history_and_update_current(tmp_path):
    studio = Studio(tmp_path / 'state')
    try:
        asset = add_song(studio, tmp_path)
        party = PartyQueue(studio)
        e1 = command(party, 'add', entry={'asset_id': asset, 'singer': '1'})['entries'][0]['id']
        e2 = command(party, 'add', entry={'asset_id': asset, 'singer': '2'})['entries'][1]['id']
        e3 = command(party, 'add', entry={'asset_id': asset, 'singer': '3'})['entries'][2]['id']

        with pytest.raises(ValueError, match='没有可返回的上一首'):
            command(party, 'previous')

        command(party, 'start', entry_id=e1)
        command(party, 'finish', entry_id=e1, advance=True)
        # Now e1=completed, e2=current, e3=queued
        updated = command(party, 'update', entry_id=e2, entry={'asset_id': asset, 'singer': '2-edited', 'rate': 1.1})
        assert updated['entries'][1]['status'] == 'current'
        assert updated['entries'][1]['singer'] == '2-edited'
        assert updated['entries'][1]['rate'] == 1.1

        # Go back to e1: e2 returns to queued so it is not lost
        backed = command(party, 'previous')
        assert [e['status'] for e in backed['entries']] == ['current', 'queued', 'queued']

        # Switch directly to e3: e1 becomes skipped, e3 becomes current
        switched = command(party, 'switch', entry_id=e3)
        assert [e['status'] for e in switched['entries']] == ['skipped', 'queued', 'current']

        # Clear history removes skipped e1, keeps queued e2 and current e3
        cleared = command(party, 'clear_history')
        assert [e['id'] for e in cleared['entries']] == [e2, e3]
        assert [e['status'] for e in cleared['entries']] == ['queued', 'current']
    finally:
        studio.close()
