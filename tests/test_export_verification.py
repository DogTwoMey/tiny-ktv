import json
import zipfile

import numpy as np
import soundfile as sf

from biliktv.core.config import Runner
from scripts.verify_exports import verify_exports


def test_export_verification_fully_decodes_media_and_checks_sound_expectations(tmp_path):
    rate = 8000
    sf.write(tmp_path / 'tone.wav', .1 * np.sin(2 * np.pi * 440 * np.arange(rate) / rate), rate)
    sf.write(tmp_path / 'silent.wav', np.zeros(rate), rate)
    Runner().ffmpeg('-f', 'lavfi', '-i', 'color=c=blue:size=160x90:rate=10:duration=1',
                    '-i', tmp_path / 'tone.wav', '-c:v', 'libx264', '-c:a', 'aac', '-shortest', tmp_path / 'video.mp4')
    (tmp_path / 'broken.mp4').write_bytes((tmp_path / 'video.mp4').read_bytes()[:100])
    exports = [
        {'file': 'tone.wav', 'format': 'audio', 'original_seconds': 1, 'has_sound': True},
        {'file': 'silent.wav', 'format': 'audio', 'original_seconds': 1, 'has_sound': False},
        {'file': 'video.mp4', 'format': 'video', 'original_seconds': 1, 'has_sound': True},
        {'file': 'tone.wav', 'format': 'audio', 'original_seconds': 2, 'has_sound': True},
        {'file': 'silent.wav', 'format': 'audio', 'original_seconds': 1, 'has_sound': True},
        {'file': 'broken.mp4', 'format': 'video', 'original_seconds': 1, 'has_sound': True},
        {'file': '../outside.wav', 'format': 'audio', 'original_seconds': 1, 'has_sound': True},
    ]
    manifest = tmp_path / 'exports.json'
    manifest.write_text(json.dumps({'version': 1, 'exports': exports}), encoding='utf-8')
    report = verify_exports(manifest)
    assert not report['ok'] and report['passed'] == 3 and report['total'] == 7
    assert report['exports'][0]['samples'] == rate
    assert report['exports'][2]['video_frames'] == 10
    assert report['tools']['ffmpeg'].startswith('ffmpeg version')
    assert report['exports'][3]['errors'] == ['audio_duration_mismatch']
    assert report['exports'][4]['errors'] == ['unexpected_silence']
    assert report['exports'][5]['errors']
    assert report['exports'][6]['errors'] == ['file_outside_manifest_directory']


def test_export_verification_checks_zip_crc_and_manifest_references(tmp_path):
    with zipfile.ZipFile(tmp_path / 'valid.zip', 'w') as archive:
        archive.writestr('session.json', json.dumps({'version': 1, 'stems': [], 'settings': {}}))
        archive.writestr('mix.wav', b'media')
    corrupted = bytearray((tmp_path / 'valid.zip').read_bytes())
    with zipfile.ZipFile(tmp_path / 'valid.zip') as archive:
        member = archive.getinfo('mix.wav')
        corrupted[member.header_offset + 30 + len(member.filename)] ^= 1
    (tmp_path / 'crc.zip').write_bytes(corrupted)
    with zipfile.ZipFile(tmp_path / 'missing.zip', 'w') as archive:
        archive.writestr('session.json', json.dumps({'version': 1, 'stems': ['instrumental'], 'settings': {}}))
    with zipfile.ZipFile(tmp_path / 'unsafe.zip', 'w') as archive:
        archive.writestr('../private.wav', 'content')
    manifest = tmp_path / 'exports.json'
    manifest.write_text(json.dumps({'version': 1, 'exports': [
        {'file': 'missing.zip', 'format': 'stems'}, {'file': 'unsafe.zip', 'format': 'stems'},
        {'file': 'valid.zip', 'format': 'stems'}, {'file': 'crc.zip', 'format': 'stems'},
        {'file': 'valid.zip', 'format': 'project'}]}), encoding='utf-8')
    report = verify_exports(manifest)
    assert report['passed'] == 1
    assert report['exports'][0]['errors'] == ['missing_archive_media']
    assert report['exports'][1]['errors'] == ['unsafe_archive_path']
    assert report['exports'][2]['ok']
    assert report['exports'][3]['errors'] == ['archive_crc_failed']
    assert report['exports'][4]['errors'] == ['missing_archive_manifest']
