import io
import json
import struct
import time
import zipfile

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from biliktv.server import create_app
from biliktv.harmony.service import analysis_bundle, build_report, csv_text, rhythm_events, tempo_midi
from biliktv.lyrics.subtitles import save_project


def midi_events(data):
    assert data[:4] == b'MThd' and data[14:18] == b'MTrk'
    division = struct.unpack('>H', data[12:14])[0]
    stream = io.BytesIO(data[22:])
    elapsed, tempo, events = 0.0, 500000, []

    def variable():
        value = 0
        while True:
            byte = stream.read(1)[0]
            value = (value << 7) | (byte & 127)
            if byte < 128:
                return value

    while stream.tell() < len(data) - 22:
        elapsed += variable() * tempo / division / 1000000
        assert stream.read(1) == b'\xff'
        kind = stream.read(1)[0]
        payload = stream.read(variable())
        events.append((elapsed, kind, payload))
        if kind == 0x51:
            tempo = int.from_bytes(payload, 'big')
    return events


def analysis(duration=3.0):
    return {'version': 1, 'duration': duration, 'hop_seconds': .1, 'key': None,
            'segments': [{'start': 0.0, 'end': duration, 'root': 0, 'quality': 'maj', 'confidence': .6}],
            'chroma': [], 'method': 'spectral-fft-v1', 'warnings': [], 'backend': 'cpu'}


def test_variable_tempo_preserves_audio_origin_and_meter_change():
    value = analysis(2.4)
    value['structure'] = {'beats': [0.0, .3, .8, 1.3, 1.7, 2.1, 2.4],
                          'bars': [{'start': 0.0, 'end': 1.3}, {'start': 1.3, 'end': 2.4}],
                          'meter_sections': [{'start': .3, 'numerator': 5, 'denominator': 4},
                                             {'start': 1.3, 'numerator': 3, 'denominator': 4}]}
    beats, tempos, meters = rhythm_events(value)
    assert [b['time_s'] for b in beats] == [.3, .8, 1.3, 1.7, 2.1]
    assert tempos[0]['start_s'] == 0 and tempos[-1]['end_s'] == 2.4
    assert [t['bpm'] for t in tempos] == pytest.approx([120, 120, 150, 150])
    events = midi_events(tempo_midi(tempos, meters))
    changes = [(seconds, payload[0]) for seconds, kind, payload in events if kind == 0x58]
    assert changes[0][0] == pytest.approx(.3, abs=.001) and changes[0][1] == 5
    assert changes[1][0] == pytest.approx(1.3, abs=.001) and changes[1][1] == 3
    assert events[-1][0] == pytest.approx(2.4, abs=.001)
    assert not [event for event in midi_events(tempo_midi(tempos, [])) if event[1] == 0x58]


def test_bundle_keeps_unknowns_raw_evidence_and_model_comparisons():
    value = analysis()
    value['segments'][0].update(root=None, quality='N', confidence=0.0)
    snapshot = {'analysis': value, 'analyses': {'spectral': {'analysis': value, 'source_changed': False}}}
    project = {'cues': [{'start': 0.0, 'end': 1.0, 'role': 'duet'},
                        {'start': 1.0, 'end': 2.0, 'alignment': {'estimated': True}}]}
    report = build_report('音色研究', 'revision', {'selector': 'media', 'fingerprint': 'a' * 64}, snapshot, project)
    assert report['chord_events'][0]['resolution_status'] == 'no_chord_or_unknown'
    assert report['provenance']['reviewed_key'] is None
    assert [e['status'] for e in report['vocal_events']] == ['overlap_detected', 'insufficient_evidence']
    assert report['vocal_events'][0]['score'] is None
    with zipfile.ZipFile(io.BytesIO(analysis_bundle(report))) as archive:
        assert 'tempo-meter.mid' not in archive.namelist()
        saved = json.loads(archive.read('analysis.json'))
        assert saved['harmony_analyses']['spectral']['analysis'] == value
        assert archive.read('vocal_events.csv').startswith(b'\xef\xbb\xbf')


def test_analysis_download_checks_auth_revision_and_source(tmp_path):
    app = create_app(tmp_path / 'state', token='song-analysis-test-access-token')
    sound = tmp_path / 'song.wav'
    sf.write(sound, np.zeros(3 * 22050), 22050)
    studio = app.state.studio
    with TestClient(app, base_url='http://127.0.0.1', headers={'Authorization': 'Bearer song-analysis-test-access-token'}) as client:
        identifier = studio.register(sound)['id']
        asset, project, _, _, revision = studio.harmony_service.context(identifier)
        source, selector = studio.harmony_service.resolve_source(asset, project)
        studio.harmony_service.store(identifier, {'analysis': analysis(), 'binding': {'selector': selector, 'fingerprint': studio.source_fingerprint(source)}}, revision)
        revision = studio.harmony(identifier)['revision']
        url = f'/api/assets/{identifier}/analysis/download'
        assert client.get(url, params={'revision': revision}, headers={'Authorization': ''}).status_code == 401
        assert client.get(url, params={'revision': 'old'}).status_code == 409
        response = client.get(url, params={'revision': revision})
        assert response.status_code == 200, response.text
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert json.loads(archive.read('analysis.json'))['revision'] == revision
        sf.write(sound, np.ones(3 * 22050) * .05, 22050)
        assert client.get(url, params={'revision': revision}).status_code == 409


def test_reference_identity_job_and_cue_edit_invalidation(tmp_path, monkeypatch):
    import biliktv.media.singer_identity
    folder = tmp_path / 'project'
    folder.mkdir()
    sf.write(folder / 'vocals.wav', np.zeros(3 * 22050), 22050)
    (folder / 'singer-references').mkdir()
    (folder / 'singer-references/library.json').write_text('{}')
    path = folder / 'project.json'
    save_project(path, {'version': 1, 'title': 'Identity', 'language': 'zh', 'video': 'vocals.wav',
                        'audio': 'vocals.wav', 'duration': 3.0, 'key': 0, 'stems': {'vocals': 'vocals.wav'},
                        'cues': [{'start': 0.0, 'end': 2.0, 'tokens': [{'text': '歌词', 'ruby': ''}], 'reviewed': False}]})
    calls = []
    def match(project, vocals, library, model_root, runner, progress, *, reference_root):
        calls.append((vocals, library, reference_root))
        return {'version': 1, 'events': [], 'identities': [], 'receipt': {}}
    monkeypatch.setattr(biliktv.media.singer_identity, 'analyze_identities', match)
    app = create_app(tmp_path / 'state', token='song-analysis-test-access-token')
    studio = app.state.studio
    with TestClient(app, base_url='http://127.0.0.1', headers={'Authorization': 'Bearer song-analysis-test-access-token'}) as client:
        identifier = studio.register(path)['id']
        response = client.post(f'/api/assets/{identifier}/singers', json={'mode': 'references'})
        assert response.status_code == 202, response.text
        job_id = response.json()['id']
        for _ in range(200):
            job = studio.get('job', job_id)
            if job['status'] not in ('queued', 'running'):
                break
            time.sleep(.01)
        assert job['status'] == 'completed', job
        assert calls[0][2] == folder.resolve()
        project = studio.project(identifier)
        assert project['singer_identity']['binding']['vocals_sha256'] == studio.source_fingerprint(folder / 'vocals.wav')
        project['cues'][0]['end'] = 2.1
        updated = studio.save(identifier, project)
        assert 'singer_identity' not in updated

def test_null_alignment_overlap_changes_and_csv_text_are_safe():
    from biliktv.core.studio import Studio
    from biliktv.media.singer_identity import cue_events
    project = {"duration": 3.0, "cues": [{"start": 0.0, "end": 2.0, "role": "lead", "alignment": None}]}
    before = Studio.identity_cue_digest(project)
    assert cue_events(project)[0]["status"] == "pending"
    project["cues"][0]["overlap_state"] = "confirmed"
    assert Studio.identity_cue_digest(project) != before
    assert cue_events(project)[0]["status"] == "overlap_detected"
    snapshot = {"analysis": analysis(), "analyses": {}}
    report = build_report("Song", "v1", {"selector": "media", "fingerprint": "a" * 64}, snapshot, project)
    assert report["identity_annotations"][0]["overlap_state"] == "confirmed"
    assert "'=1+1" in csv_text([{"singer_id": "=1+1", "score": -.2}]).decode("utf-8-sig")


def test_oversized_identity_result_preserves_saved_project(tmp_path):
    from biliktv.lyrics.subtitles import MAX_PROJECT_BYTES, load_project
    path = tmp_path / "project.json"
    original = {"version": 1, "title": "Song", "language": "zh", "video": "song.wav",
                "audio": "song.wav", "duration": 3.0, "key": 0, "cues": []}
    save_project(path, original)
    before = path.read_bytes()
    oversized = {**original, "singer_identity": {"receipt": {"references": "x" * MAX_PROJECT_BYTES}}}
    with pytest.raises(ValueError, match="字幕工程过大"):
        save_project(path, oversized)
    assert path.read_bytes() == before and load_project(path) == original
    assert not list(tmp_path.glob("*.tmp"))


def test_small_lyric_save_preserves_large_immutable_evidence(tmp_path):
    path = tmp_path / "project.json"
    sf.write(tmp_path / "song.wav", np.zeros(3 * 22050), 22050)
    save_project(path, {"version": 1, "title": "Song", "language": "zh", "video": "song.wav",
                        "audio": "song.wav", "duration": 3.0, "key": 0, "cues": []})
    app = create_app(tmp_path / "state", token="song-analysis-test-access-token")
    studio = app.state.studio
    with TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": "Bearer song-analysis-test-access-token"}) as client:
        identifier = studio.register(path)["id"]
        asset, project, _, _, revision = studio.harmony_service.context(identifier)
        source, selector = studio.harmony_service.resolve_source(asset, project)
        studio.harmony_service.store(identifier, {"analysis": analysis(), "binding": {"selector": selector, "fingerprint": studio.source_fingerprint(source)}}, revision)
        project = studio.project(identifier)
        project.pop("revision")
        project["singer_identity"] = {"version": 1, "events": [], "identities": [], "receipt": {"padding": "x" * 2_100_000}}
        save_project(path, project)
        edits = studio.project(identifier)
        original_evidence = {key: edits.pop(key) for key in ("harmony", "harmony_records", "singer_identity")}
        edits["title"] = "Edited"
        response = client.put(f"/api/assets/{identifier}/project", json=edits)
        assert response.status_code == 200, response.text
        updated = response.json()
        assert updated["title"] == "Edited"
        assert all(updated[key] == original_evidence[key] for key in original_evidence)
        for key in original_evidence:
            updated.pop(key)
        updated["singer_identity"] = {}
        assert client.put(f"/api/assets/{identifier}/project", json=updated).status_code == 400
