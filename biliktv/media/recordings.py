import json
import math
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal

import soundfile as sf
from pydantic import BaseModel, ConfigDict, Field

from ..harmony.analyzer import PitchFrame
from ..core.store import Conflict


class RecordingInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    revision: str = Field(min_length=1, max_length=128)
    upload_id: str = Field(min_length=1, max_length=128)
    offset: float = Field(default=0., ge=-10, le=7200, allow_inf_nan=False)


class RecordingOffset(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    offset: float = Field(ge=-10, le=7200, allow_inf_nan=False)


class PitchResult(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    version: Literal[1]
    duration: float = Field(gt=0, le=7200)
    coverage: float = Field(ge=0, le=1)
    pitch_trace: list[PitchFrame] = Field(max_length=5000)
    device: Literal['cpu', 'cuda']
    model: Literal['CREPE-full']
    model_version: str = Field(max_length=80)
    weight_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    hop_seconds: float = Field(gt=0, le=1)
    sample_stride: int = Field(ge=1)


class PracticeRecordings:
    def __init__(self, studio):
        self.studio = studio

    def source(self, asset_id):
        asset = self.studio.get('asset', asset_id)
        project = self.studio.project(asset_id)
        path, _ = self.studio.harmony_service.resolve_source(asset, project, 'source')
        return project, path

    def list(self, asset_id):
        project, source = self.source(asset_id)
        fingerprint = self.studio.source_fingerprint(source)
        records = []
        for recording in self.studio.records('practice_recording'):
            if recording['asset_id'] == asset_id:
                public = {key: value for key, value in recording.items() if key != 'path'}
                public['source_changed'] = fingerprint != recording['source_fingerprint'] or project['revision'] != recording['source_revision']
                records.append(public)
        return records

    def attach(self, asset_id, value):
        value = RecordingInput.model_validate(value).model_dump()
        with self.studio.lock:
            project, reference = self.source(asset_id)
            if project['revision'] != value['revision']:
                raise Conflict('歌曲已更新，请重新载入后关联录音')
            if value['offset'] >= project['duration']:
                raise ValueError('录音起点必须位于歌曲时长内')
            upload = self.studio.get('upload', value['upload_id'])
            source = Path(upload['path']).resolve()
            if not source.is_relative_to(self.studio.uploads.resolve()) or source.stat().st_size > 256 * 1024 ** 2:
                raise ValueError('练习录音需为主机上传文件且不超过 256 MiB')
            fingerprint = self.studio.source_fingerprint(reference)
            signature = self.studio.source_signature(source)
            identifier = uuid.uuid4().hex
            folder = self.studio.root / 'recordings'
            folder.mkdir(exist_ok=True)
            target = folder / (identifier + '.wav')
            part = target.with_suffix('.part.wav')

            def action(runner, progress, _):
                try:
                    if self.studio.source_signature(source) != signature:
                        raise Conflict('上传录音已变化，请重新上传')
                    progress('准备独立练习录音…')
                    runner.ffmpeg('-i', source, '-vn', '-ac', '1', '-ar', '48000', '-t', '7200.1', '-c:a', 'pcm_s16le', part)
                    duration = sf.info(part).duration
                    if not 0 < duration <= 7200:
                        raise ValueError('录音时长无效')
                    runner.check()
                    with self.studio.lock:
                        if self.studio.source_signature(source) != signature:
                            raise Conflict('上传录音已变化，请重新上传')
                        current, current_source = self.source(asset_id)
                        if current['revision'] != value['revision'] or self.studio.source_fingerprint(current_source) != fingerprint:
                            raise Conflict('歌曲已变化，录音关联已取消，请重新提交')
                        part.rename(target)
                        asset = self.studio.register(target, project['title'] + ' · 练习录音', practice_recording_id=identifier)
                        self.studio.put('practice_recording', {'id': identifier, 'asset_id': asset_id, 'created_at': time.time(),
                            'path': str(target), 'duration': duration, 'offset': value['offset'],
                            'source_revision': value['revision'], 'source_fingerprint': fingerprint, 'pitch': None, 'audio_asset_id': asset['id']})
                    return asset
                finally:
                    part.unlink(missing_ok=True)
            return self.studio.submit(project['title'] + ' · 练习录音', action, asset_id,
                {'operation': 'practice_recording', 'asset_id': asset_id, **value})

    def set_offset(self, identifier, offset):
        with self.studio.lock:
            recording = self.studio.get('practice_recording', identifier)
            project, _ = self.source(recording['asset_id'])
            if offset >= project['duration']:
                raise ValueError('录音起点必须位于歌曲时长内')
            recording['offset'] = RecordingOffset(offset=offset).offset
            self.studio.put('practice_recording', recording)
            return {'id': identifier, 'offset': offset}

    def analyze(self, identifier):
        from ..harmony.external import model_python, model_root, model_status
        if not model_status()['structured']['ready']:
            raise ValueError('音高分析需先准备结构化和声的 CREPE 本地环境')
        with self.studio.lock:
            recording = self.studio.get('practice_recording', identifier)
            source = Path(recording['path'])
            fingerprint = self.studio.source_fingerprint(source)
            pitch_worker = Path(__file__).resolve().parents[1] / 'harmony' / 'pitch_worker.py'
            def action(runner, progress, _):
                progress('分析独唱音高…')
                with tempfile.TemporaryDirectory(prefix='practice-pitch-') as folder:
                    output = Path(folder) / 'pitch.json'
                    runner.run([str(model_python('chordformer')), str(pitch_worker), str(source), str(output)], cwd=model_root('chordformer'))
                    if not output.is_file() or output.stat().st_size > 2_000_000:
                        raise ValueError('音高结果缺失或过大')
                    result = PitchResult.model_validate(json.loads(output.read_text(encoding='utf-8'))).model_dump()
                    if abs(result['duration'] - recording['duration']) > .01 or any(not 0 <= p['time'] < result['duration'] for p in result['pitch_trace']) or any(a['time'] >= b['time'] for a, b in zip(result['pitch_trace'], result['pitch_trace'][1:])):
                        raise ValueError('音高结果时间轴无效')
                    runner.check()
                    with self.studio.lock:
                        if self.studio.source_fingerprint(source) != fingerprint:
                            raise Conflict('录音已变化，请重新分析')
                        current = self.studio.get('practice_recording', identifier)
                        current['pitch'] = {**result, 'audio_sha256': fingerprint}
                        self.studio.put('practice_recording', current)
                return self.studio.get('asset', recording['audio_asset_id'])
            return self.studio.submit('练习录音 · 音高分析', action, recording['asset_id'], {'operation': 'practice_pitch', 'recording_id': identifier})
