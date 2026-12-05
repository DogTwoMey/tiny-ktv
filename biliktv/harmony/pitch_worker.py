import hashlib
import importlib.metadata
import json
import sys
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
import torch
import torchcrepe
from harmony_structure import pitch_points

def read_audio(path, rate):
    samples, original_rate = sf.read(path, dtype='float32', always_2d=True)
    samples = samples.mean(axis=1)
    if original_rate != rate:
        samples = librosa.resample(samples, orig_sr=original_rate, target_sr=rate)
    return samples


def extract_melody(path, duration, device):
    hop = .02
    histogram = np.zeros((int(np.ceil(duration / hop)), 12))
    # NOTE: ponytail: 5000 observed frames bound JSON size; use a separate artifact for full-resolution pitch editing.
    stride = max(1, int(np.ceil(len(histogram) / 5000)))
    trace = []
    if not path:
        return histogram, 0., trace, stride
    voice = read_audio(path, 16000)
    if abs(len(voice) / 16000 - duration) > .5:
        raise ValueError('人声音轨与歌曲时长不一致')
    voiced = 0
    for first in range(0, len(voice), 30 * 16000):
        audio = torch.from_numpy(voice[first:first + 30 * 16000]).unsqueeze(0)
        pitch, periodicity = torchcrepe.predict(audio, 16000, 320, 65, 1100, 'full',
                                              batch_size=256, device=device, return_periodicity=True)
        periodicity = torchcrepe.threshold.Silence(-50)(periodicity, audio, 16000, 320)
        pitch = pitch[0].cpu().numpy()
        confidence = periodicity[0].cpu().numpy()
        offset = first // 320
        count = min(int(np.ceil(audio.shape[1] / 320)), len(pitch), len(histogram) - offset)
        trace.extend(pitch_points(pitch[:count], confidence[:count], offset, hop, duration, stride))
        indices = np.flatnonzero((confidence[:count] >= .35) & np.isfinite(pitch[:count]) & (pitch[:count] > 0))
        notes = np.rint(librosa.hz_to_midi(pitch[indices])).astype(int) % 12
        histogram[offset + indices, notes] = confidence[indices]
        voiced += len(indices)
    return histogram, voiced / max(1, len(histogram)), trace, stride


if __name__ == '__main__':
    source, target = map(Path, sys.argv[1:])
    duration = sf.info(source).duration
    if not 0 < duration <= 7200:
        raise ValueError('Recording duration must be in (0, 7200] seconds')
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    _, coverage, trace, stride = extract_melody(source, duration, device)
    weight = Path(torchcrepe.__file__).parent / 'assets/full.pth'
    result = {'version': 1, 'duration': duration, 'coverage': coverage, 'pitch_trace': trace,
              'device': device, 'model': 'CREPE-full', 'model_version': importlib.metadata.version('torchcrepe'),
              'weight_sha256': hashlib.sha256(weight.read_bytes()).hexdigest(), 'hop_seconds': .02, 'sample_stride': stride}
    target.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
