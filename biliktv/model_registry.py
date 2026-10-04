import importlib.util
import os
from pathlib import Path
import subprocess
import sys

from . import harmony_models, model_catalog


CHECKED_AT = '2026-10-01'
SOURCES = {
    'chordmini-btc': 'https://github.com/ptnghia-j/ChordMini',
    'chordmini-chordnet': 'https://github.com/ptnghia-j/ChordMini',
    'chordformer': 'https://github.com/mwaseemrandhawa/ChordFormer',
    'structured': 'https://github.com/mwaseemrandhawa/ChordFormer',
    'crema': 'https://github.com/bmcfee/crema',
    'medleyvox': 'https://huggingface.co/Cyru5/MedleyVox',
    'unmixx': 'https://github.com/jihoojung0106/unmixx',
    'sony-singer-identity': 'https://github.com/SonyCSLParis/ssl-singer-identity',
}
LOCAL_MODELS = {'vocal', 'gender', 'small', 'turbo', 'large-v3', 'kana', 'medleyvox', 'unmixx', 'sony-singer-identity'}
CODE_LICENSES = {'chordmini-btc': 'MIT', 'chordmini-chordnet': 'MIT', 'crema': 'BSD-2-Clause', 'sony-singer-identity': 'MIT'}
WEIGHT_LICENSES = {'medleyvox': 'CC-BY-4.0', 'sony-singer-identity': 'MIT'}
WEIGHT_SOURCES = {'sony-singer-identity': 'https://huggingface.co/BernardoTorres/singer-identity'}
STRUCTURED_COMPONENTS = (
    {'id': 'beat-this', 'label': 'Beat This! final0', 'code_license': 'MIT', 'weights_license': 'MIT',
     'source_url': 'https://github.com/CPJKU/beat_this#license', 'checked_at': CHECKED_AT},
    {'id': 'torchcrepe', 'label': 'torchcrepe full', 'code_license': 'MIT', 'weights_license': None,
     'source_url': 'https://github.com/maxrmorrison/torchcrepe', 'checked_at': CHECKED_AT},
)


def dependency_blockers(dependencies, kinds):
    return [{'code': 'missing_dependency', 'dependency': kind}
            for kind in kinds if not dependencies.get(kind, False)]


def operation_status(models, dependencies, media_ready):
    operations = [
        {'id': 'export', 'available': True, 'blockers': []},
        {'id': 'produce', 'available': media_ready,
         'blockers': [] if media_ready else [{'code': 'missing_media_runtime'}]},
    ]
    for model in models:
        identifier = model['id']
        kinds = []
        if identifier in ('vocal', 'gender'):
            names, kinds = ['separate'], ['separation']
        elif identifier in ('small', 'turbo', 'large-v3'):
            names = ['transcribe', 'align']
        elif model.get('group') == 'harmony':
            names = ['harmony']
        else:
            continue
        for name in names:
            required = ['transcription' if name == 'transcribe' else 'alignment'] if name in ('transcribe', 'align') else kinds
            blockers = dependency_blockers(dependencies, required)
            if model.get('runtime_status') != 'integrated':
                blockers.append({'code': 'not_integrated', 'model_id': identifier})
            if model.get('installed') is False:
                blockers.append({'code': 'missing_weights', 'model_id': identifier})
            elif model.get('installed') is True and not model.get('verified'):
                blockers.append({'code': 'unverified_weights', 'model_id': identifier})
            if model.get('runtime_ready') is False:
                blockers.append({'code': 'missing_model_runtime', 'model_id': identifier})
            known = model.get('installed') is not None or model.get('runtime_ready') is True
            operations.append({'id': name, 'model_id': identifier,
                               'available': False if blockers else True if known else None,
                               'blockers': blockers})
    return operations


def metadata(identifier, spec):
    source = SOURCES.get(identifier)
    licenses = {}
    for kind, identifiers in (('code', CODE_LICENSES), ('weights', WEIGHT_LICENSES)):
        license_id = identifiers.get(identifier)
        licenses[kind] = {'identifier': license_id, 'evidence_status': 'web_verified' if license_id else 'unverified',
                          'source_url': WEIGHT_SOURCES.get(identifier, source) if kind == 'weights' else source,
                          'checked_at': CHECKED_AT if source else None}
    return {
        'license_review': {**licenses, 'intended_use_compatibility': 'pending_review', 'training_data': 'not_audited'},
        'source_url': source,
        'repository_commit': spec.get('repository_commit'),
        'assets': [{'path': name, 'url': url, 'bytes': size, 'sha256': digest}
                   for name, url, size, digest in spec.get('files', ())],
        'quality_status': spec.get('quality_status', 'pending'),
        'payment_required': spec.get('payment_required'),
        'billing_unit': spec.get('billing_unit'),
        'execution_mode': spec.get('execution_mode', 'local' if identifier in LOCAL_MODELS else 'unknown'),
        'offline_tested': spec.get('offline_tested'),
        'audio_upload_required': spec.get('audio_upload_required', False if identifier in LOCAL_MODELS else None),
        'paid_or_cloud_approval': spec.get('paid_or_cloud_approval'),
        'selection_role': 'license_review_baseline_candidate' if identifier == 'medleyvox' else None,
        'components': list(STRUCTURED_COMPONENTS) if identifier == 'structured' else [],
        **(identity_status() if identifier == 'sony-singer-identity' else {}),
    }


def harmony_entries():
    entries = []
    for identifier, status in harmony_models.model_status().items():
        spec = {'execution_mode': 'local', 'audio_upload_required': False}
        description = ('Beat This! 节拍、CREPE 单音旋律与 ChordFormer 和弦概率联合分析。'
                       if identifier == 'structured' else '在和声分析页选择并运行；复用独立准备的本地环境。')
        entries.append({
            'id': identifier, 'label': status['label'], 'order': status['order'], 'capabilities': status['capabilities'], 'source': 'BiliKTV' if identifier == 'spectral' else '官方源码 · 本地环境',
            'description': description, 'group': 'harmony', 'runtime_status': 'integrated',
            'runtime_ready': status['ready'], 'validation_status': 'pending',
            'status': 'builtin' if identifier == 'spectral' else 'external', 'stage': 'idle',
            'installed': None, 'verified': None, 'bytes': 0, 'expected_bytes': 0,
            'completed_bytes': 0, 'partial_bytes': 0, 'download_available': False,
            **metadata(identifier, spec),
        })
    structured = next((entry for entry in entries if entry['id'] == 'structured'), None)
    if structured:
        entries.append({**structured, **metadata('practice-crepe', {'execution_mode': 'local', 'audio_upload_required': False}),
                        'id': 'practice-crepe', 'label': 'CREPE-full · 独唱音高', 'group': 'pitch',
                        'description': '练习页录音音高已接入；复用结构化和声环境，轨迹质量需人工听审。',
                        'capabilities': ['pitch'], 'components': [STRUCTURED_COMPONENTS[1]],
                        'source_url': STRUCTURED_COMPONENTS[1]['source_url']})
    return entries


def identity_status():
    root = Path(os.environ.get('BILIKTV_SINGER_IDENTITY_ROOT') or model_catalog.model_path('singer-identity/byol/model.ts').parent.parent)
    model_exists = any((root / name).is_file() for name in ('model.ts', 'byol/model.ts'))
    python = os.environ.get('BILIKTV_SINGER_IDENTITY_PYTHON', sys.executable)
    ready = False
    if model_exists:
        try:
            if Path(python).resolve() == Path(sys.executable).resolve():
                ready = all(importlib.util.find_spec(name) is not None for name in ('numpy', 'soundfile', 'torch', 'torchaudio'))
            else:
                check = subprocess.run([python, '-c', "import importlib.util; print(all(importlib.util.find_spec(name) is not None for name in ('numpy', 'soundfile', 'torch', 'torchaudio')))"],
                                       capture_output=True, text=True, timeout=3,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                ready = check.returncode == 0 and check.stdout.strip() == 'True'
        except (OSError, ValueError, ImportError, subprocess.SubprocessError):
            pass
    return {'runtime_ready': ready}
