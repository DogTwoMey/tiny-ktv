import importlib.metadata
import importlib.util
import platform
import time
from collections import Counter


def diagnostic_report(studio, outputs):
    packages = {}
    for name in ('bili-ktv', 'fastapi', 'numpy', 'soundfile', 'torch', 'onnxruntime', 'imageio-ffmpeg'):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    with studio.lock:
        jobs = studio.records('job')
        library = studio.records('asset')
    with outputs.lock:
        sessions = sum(value['expires'] > time.time() for value in outputs.sessions.values())
    return {'schema_version': 1, 'app_version': packages.pop('bili-ktv'),
            'runtime': {'python': platform.python_version(), 'system': platform.system(), 'architecture': platform.machine(), 'packages': packages},
            'capabilities': {'separation': importlib.util.find_spec('audio_separator') is not None,
                             'transcription': importlib.util.find_spec('whisper') is not None},
            'library_counts': dict(Counter(asset['kind'] for asset in library)),
            'jobs': [{'id': job['id'], 'status': job['status'], 'operation': job.get('operation'),
                      'error_category': next((name for name in ('CUDA', 'FFmpeg', 'ONNX', 'timeout', '取消', '中断')
                                              if name.lower() in job.get('error', '').lower()), 'other') if job.get('error') else None}
                     for job in jobs[:100]],
            'output': {'active_sessions': sessions},
            'acceptance': {'real_device': 'pending', 'measured_latency': None}}
