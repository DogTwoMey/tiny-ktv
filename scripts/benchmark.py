"""Compare CPU and CUDA gender separation on identical extracted vocal samples."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def worker(options):
    import torch
    import soundfile as sf
    import numpy as np
    from biliktv.core.config import media_environment
    from biliktv.media.separate import create_separator, prepare_models, select_device, verify_model_device, GENDER_MODEL
    os.environ.update(media_environment())
    device, reason = select_device()
    assert device.type == options.worker, (device.type, reason)
    folder = options.output / options.worker
    folder.mkdir(parents=True, exist_ok=True)
    separator = create_separator(folder, prepare_models('male'), device)
    started = time.perf_counter()
    separator.load_model(model_filename=GENDER_MODEL)
    backend = verify_model_device(separator)
    load_seconds = time.perf_counter() - started
    elapsed = []
    for index in range(options.repeats):
        if device.type == 'cuda': torch.cuda.synchronize()
        started = time.perf_counter()
        separator.separate(str(options.source), custom_output_names={'Male': 'male', 'Female': 'female'})
        if device.type == 'cuda': torch.cuda.synchronize()
        elapsed.append(time.perf_counter() - started)
        for stem in ('male', 'female'):
            samples, rate = sf.read(folder / f'{stem}.wav')
            assert len(samples) > 0 and np.isfinite(samples).all()
    result = {'device': device.type, 'backend': backend, 'load_seconds': load_seconds,
              'runs_seconds': elapsed, 'median_seconds': statistics.median(elapsed),
              'torch': torch.__version__, 'cuda': torch.version.cuda, 'torch_threads': torch.get_num_threads()}
    (folder / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--start', type=float, default=120)
    parser.add_argument('--duration', type=float, default=30)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--worker', choices=('cpu', 'cuda'))
    options = parser.parse_args()
    if options.worker:
        worker(options)
        return
    from biliktv.core.models import sha256
    from biliktv.core.config import Runner, media_environment
    from biliktv.media.separate import separate, GENDER_MODEL, prepare_models
    import soundfile as sf
    os.environ.update(media_environment())
    options.output.mkdir(parents=True, exist_ok=True)
    prepared = options.output / 'prepared'
    prepared.mkdir(exist_ok=True)
    sample = prepared / 'source.wav'
    Runner().ffmpeg('-ss', str(options.start), '-i', options.source, '-t', str(options.duration),
                    '-vn', '-ac', '2', '-ar', '44100', '-c:a', 'pcm_f32le', sample)
    separate(sample, prepared, 'all')
    vocals = prepared / 'vocals.wav'
    results = {}
    for device in ('cpu', 'cuda'):
        env = dict(os.environ)
        if device == 'cpu': env['CUDA_VISIBLE_DEVICES'] = '-1'
        else: env.pop('CUDA_VISIBLE_DEVICES', None)
        with (options.output / f'{device}.log').open('w', encoding='utf-8') as log:
            subprocess.run([sys.executable, __file__, '--worker', device, '--source', str(vocals),
                            '--output', str(options.output), '--repeats', str(options.repeats)],
                           env=env, check=True, stdout=log, stderr=log)
        results[device] = json.loads((options.output / device / 'result.json').read_text(encoding='utf-8'))
    info = sf.info(vocals)
    report = {'source_id': 'BV1DuZFBbEdE', 'start_seconds': options.start, 'duration_seconds': info.duration,
              'sample_rate': info.samplerate, 'channels': info.channels, 'input_sha256': sha256(vocals),
              'model': GENDER_MODEL, 'model_sha256': sha256(prepare_models('male') / GENDER_MODEL),
              'precision': 'fp32', 'overlap': 8, 'batch_size': 1, 'repeats': options.repeats,
              'results': results, 'speedup': results['cpu']['median_seconds'] / results['cuda']['median_seconds']}
    for result in results.values(): result['rtf'] = result['median_seconds'] / info.duration
    (options.output / 'benchmark.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
