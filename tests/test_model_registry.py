import json

from biliktv import harmony_models, model_catalog, model_downloads, model_registry


def test_harmony_readiness_is_independent_of_download_and_quality(monkeypatch):
    monkeypatch.setattr(harmony_models, 'model_status', lambda: {
        'structured': {'label': 'Structured', 'ready': True, 'order': 0, 'capabilities': ['chords', 'key', 'beats', 'pitch']},
        'chordformer': {'label': 'ChordFormer', 'ready': False, 'order': 1, 'capabilities': ['chords', 'key']},
    })
    monkeypatch.setattr(model_downloads, 'CATALOG', {})
    result = model_downloads.ModelDownloads().snapshot()
    models = {model['id']: model for model in result['models']}
    assert result['model_bytes'] == 0 and result['active'] is None
    assert models['structured']['runtime_ready'] is True
    assert models['chordformer']['runtime_ready'] is False
    assert models['structured']['capabilities'] == ['chords', 'key', 'beats', 'pitch']
    assert models['practice-crepe']['runtime_ready'] is True
    assert models['practice-crepe']['group'] == 'pitch'
    assert models['practice-crepe']['capabilities'] == ['pitch']
    for model in models.values():
        assert model['runtime_status'] == 'integrated'
        assert model['installed'] is None and model['verified'] is None
        assert model['quality_status'] == 'pending'
        assert model['offline_tested'] is None and model['payment_required'] is None
        assert not model['download_available'] and model['assets'] == []
    assert models['structured']['components'][0]['weights_license'] == 'MIT'
    assert 'BILIKTV_' not in json.dumps(result)


def test_metadata_retains_unknowns_and_pinned_weight_provenance():
    unknown = model_registry.metadata('fixture', {})
    assert unknown['execution_mode'] == 'unknown'
    assert unknown['license_review']['code']['identifier'] is None
    assert unknown['license_review']['weights']['evidence_status'] == 'unverified'
    assert unknown['audio_upload_required'] is None
    medleyvox = model_registry.metadata('medleyvox', model_catalog.CATALOG['medleyvox'])
    assert medleyvox['selection_role'] == 'license_review_baseline_candidate'
    assert medleyvox['license_review']['weights']['identifier'] == 'CC-BY-4.0'
    assert medleyvox['license_review']['code']['identifier'] is None
    asset = medleyvox['assets'][0]
    assert asset['sha256'] == model_catalog.CATALOG['medleyvox']['files'][0][3]
    assert '/resolve/5c9e4e0d' in asset['url']
    assert medleyvox['offline_tested'] is None and medleyvox['quality_status'] == 'pending'


def test_operation_readiness_combines_environment_and_selected_weights():
    models = [
        {'id': 'vocal', 'installed': True, 'verified': False, 'runtime_status': 'integrated'},
        {'id': 'turbo', 'installed': True, 'verified': True, 'runtime_status': 'integrated'},
        {'id': 'spectral', 'group': 'harmony', 'runtime_ready': True, 'runtime_status': 'integrated'},
        {'id': 'structured', 'group': 'harmony', 'runtime_ready': False, 'runtime_status': 'integrated'},
    ]
    operations = {(item['id'], item.get('model_id')): item for item in model_registry.operation_status(
        models, {'separation': False, 'transcription': True, 'alignment': False}, True)}
    assert operations['export', None]['available'] is True
    assert operations['produce', None]['available'] is True
    assert operations['transcribe', 'turbo']['available'] is True
    assert operations['align', 'turbo']['blockers'] == [{'code': 'missing_dependency', 'dependency': 'alignment'}]
    assert operations['separate', 'vocal']['blockers'] == [
        {'code': 'missing_dependency', 'dependency': 'separation'},
        {'code': 'unverified_weights', 'model_id': 'vocal'}]
    assert operations['harmony', 'spectral']['available'] is True
    assert operations['harmony', 'structured']['available'] is False
    unknown = model_registry.operation_status([{'id': 'unknown', 'group': 'harmony', 'runtime_status': 'integrated'}], {}, False)
    assert unknown[-1]['available'] is None
    assert unknown[1]['blockers'] == [{'code': 'missing_media_runtime'}]


def test_singer_identity_readiness_uses_shared_catalog_cache(tmp_path, monkeypatch):
    root = tmp_path / 'models/singer-identity'
    checkpoint = root / 'byol/model.ts'
    monkeypatch.delenv('BILIKTV_SINGER_IDENTITY_ROOT', raising=False)
    monkeypatch.delenv('BILIKTV_SINGER_IDENTITY_PYTHON', raising=False)
    monkeypatch.setattr(model_catalog, 'model_path', lambda name: checkpoint)
    monkeypatch.setattr(model_registry.importlib.util, 'find_spec', lambda name: object())
    assert model_registry.identity_status()['runtime_ready'] is False
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(b'file-presence-fixture')
    assert model_registry.identity_status()['runtime_ready'] is True
    monkeypatch.setattr(model_registry.importlib.util, 'find_spec', lambda name: None if name == 'torchaudio' else object())
    assert model_registry.identity_status()['runtime_ready'] is False
    metadata = model_registry.metadata('sony-singer-identity', {})
    assert metadata['execution_mode'] == 'local' and metadata['audio_upload_required'] is False
    assert metadata['license_review']['code']['identifier'] == 'MIT'
    assert metadata['license_review']['weights']['identifier'] == 'MIT'
    assert metadata['license_review']['weights']['source_url'] == 'https://huggingface.co/BernardoTorres/singer-identity'
    assert metadata['quality_status'] == 'pending' and metadata['offline_tested'] is None


def test_singer_identity_readiness_checks_configured_interpreter(tmp_path, monkeypatch):
    checkpoint = tmp_path / 'model.ts'
    checkpoint.write_bytes(b'file-presence-fixture')
    monkeypatch.setenv('BILIKTV_SINGER_IDENTITY_ROOT', str(tmp_path))
    monkeypatch.setenv('BILIKTV_SINGER_IDENTITY_PYTHON', 'fixture-python')
    seen = []

    def check(command, **options):
        seen.append(command)
        assert options['timeout'] == 3
        return model_registry.subprocess.CompletedProcess(command, 0, stdout='True\n')

    monkeypatch.setattr(model_registry.subprocess, 'run', check)
    assert model_registry.identity_status()['runtime_ready'] is True
    assert seen[0][0] == 'fixture-python' and seen[0][1] == '-c'
