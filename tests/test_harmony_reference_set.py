import json

import pytest

from scripts.evaluate_harmony_set import digest, evaluate_set


def test_reference_set_requires_material_hash_and_independent_splits(tmp_path):
    audio = tmp_path / 'audio.wav'
    audio.write_bytes(b'synthetic-audio-fixture')
    sample = {'id': 'one', 'split': 'acceptance', 'categories': ['triads'], 'rights': 'licensed', 'audio': audio.name}
    path = tmp_path / 'manifest.json'
    def report():
        path.write_text(json.dumps({'version': 1, 'songs': [sample]}), encoding='utf-8')
        return evaluate_set(path)
    assert report()['songs'][0]['status'] == 'input_hash_mismatch'
    sample['audio_sha256'] = digest(audio)
    assert report()['songs'][0]['status'] == 'pending_reference'
    sample['rights'] = 'pending'
    assert report()['songs'][0]['status'] == 'pending_rights'
    assert not report()['baseline_complete']
    sample['split'] = 'unknown'
    with pytest.raises(ValueError):
        report()
