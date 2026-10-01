import gc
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
from beat_this.inference import Audio2Frames
from beat_this.model.postprocessor import Postprocessor

from harmony_model_worker import load_chordformer, parse_chord
from harmony_structure import (acoustic_chords, cadence_evidence, chord_segments, decode_beats,
                               estimate_keys, interval_mean, make_bars, pitch_points, track_beats)


# region Acoustic evidence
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


def chord_evidence(root, audio):
    load_chordformer(root)
    from chord_recognition import MODEL_NAMES, ChordNet, NetworkInterface, DataEntry, io, CQTV2
    from extractors.xhmm_ismir import XHMMDecoder
    entry = DataEntry()
    entry.prop.set('sr', 22050)
    entry.prop.set('hop_length', 512)
    entry.append_file(audio, io.MusicIO, 'music')
    entry.append_extractor(CQTV2, 'cqt')
    predictions = []
    for name in MODEL_NAMES:
        model = NetworkInterface(ChordNet(None), name, load_checkpoint=False)
        predictions.append(model.inference(entry.cqt))
        model_device = next(model.net.parameters()).device.type
        del model
        gc.collect()
        torch.cuda.empty_cache()
    probabilities = [np.maximum(np.mean([p[i] for p in predictions], axis=0), 1e-9) for i in range(6)]
    decoder = XHMMDecoder(template_file=str(root / 'data/submission_chord_list.txt'))
    labels, scores = decoder.get_chord_tag_obs(probabilities)
    candidates = [parse_chord(label) for label in labels]
    posterior = np.exp(scores - scores.max(axis=1, keepdims=True))
    posterior /= posterior.sum(axis=1, keepdims=True)
    pitches = np.zeros((len(candidates), 12))
    for index, chord in enumerate(candidates):
        pitches[index, chord.get('pitches', [])] = 1
    return candidates, scores, posterior @ pitches, posterior, model_device
# endregion


def inference_evidence(root, device, chord_device, raw_stride, pitch_stride, has_melody):
    from chord_recognition import MODEL_NAMES

    def weights(paths):
        result = []
        for path in paths:
            with path.open('rb') as handle:
                digest = hashlib.file_digest(handle, 'sha256').hexdigest()
            result.append({'name': path.name, 'sha256': digest})
        return result

    models = [{'name': 'BeatThis-final0', 'version': importlib.metadata.version('beat-this'),
               'device': device, 'method': '50Hz-beat-downbeat-logits',
               'weights': weights([root / 'structure/final0.ckpt'])},
              {'name': 'madmom-BeatDBN', 'version': importlib.metadata.version('madmom'),
               'device': 'cpu', 'method': '55-215BPM-transition100-threshold0.5', 'weights': []},
              {'name': 'ChordFormer-5fold', 'version': None, 'device': chord_device,
               'method': 'ensemble-6heads-chord-tag-observation',
               'weights': weights([*(root / 'cache_data' / (name + '.sdict') for name in MODEL_NAMES),
                                  root / 'data/submission_chord_list.txt'])}]
    if has_melody:
        models.append({'name': 'CREPE-full', 'version': importlib.metadata.version('torchcrepe'),
                       'device': next(torchcrepe.infer.model.parameters()).device.type,
                       'method': 'viterbi-65-1100Hz-20ms-silence-50dB-periodicity0.35',
                       'weights': weights([Path(torchcrepe.__file__).parent / 'assets/full.pth'])})
    score_types = {'raw_chords': 'uncalibrated_acoustic_softmax',
                   'decoded_chords': 'uncalibrated_beat_emission_softmax',
                   'local_keys': 'uncalibrated_key_profile_margin',
                   'bar_patterns': 'relative_onset_strength'}
    if has_melody:
        score_types['pitch_trace'] = 'uncalibrated_crepe_periodicity_after_silence_threshold'
    return {'device': device, 'models': models,
            'scores': [{'target': target, 'score_type': score_type, 'direction': 'higher_is_stronger',
                        'calibrated': False, 'is_probability': False} for target, score_type in score_types.items()],
            'raw_chord_hop_seconds': 512 / 22050, 'raw_chord_sample_stride': raw_stride,
            'pitch_hop_seconds': .02, 'pitch_sample_stride': pitch_stride}


def main():
    root, audio, target, rhythm_audio, vocal_audio = sys.argv[1:6]
    meter_sections = json.loads(Path(sys.argv[6]).read_text(encoding='utf-8')) if len(sys.argv) > 6 else []
    root, target = Path(root), Path(target)
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    music = read_audio(rhythm_audio, 22050)
    duration = sf.info(audio).duration
    if abs(len(music) / 22050 - duration) > .5:
        raise ValueError('节拍音轨与歌曲时长不一致')
    tracker = Audio2Frames(checkpoint_path=str(root / 'structure/final0.ckpt'), device=device)
    beat_logits, downbeat_logits = tracker(music, 22050)
    raw_beats, downbeats = Postprocessor()(beat_logits, downbeat_logits)
    raw_beats = raw_beats[(raw_beats >= 0) & (raw_beats <= duration)]
    beats = track_beats(beat_logits.sigmoid().cpu().numpy(), 50)
    device = next(tracker.model.parameters()).device.type
    del tracker
    beats = np.asarray(beats)
    beats = beats[(beats > .08) & (beats < duration - .08)]
    if len(beats) < 4 or len(beats) > 9998 or (not meter_sections and len(downbeats) < 2):
        raise ValueError('没有找到足够稳定的节拍和重拍，请使用原始模型分析')
    edges = np.r_[0., beats, duration]
    meter_sections = [{**section, 'start': float(edges[np.argmin(abs(edges - section['start']))])}
                      for section in meter_sections]
    bars = make_bars(edges, downbeats, meter_sections)
    melody, coverage, trace, pitch_stride = extract_melody(vocal_audio or None, duration, device)
    candidates, scores, backing, chord_posterior, chord_device = chord_evidence(root, audio)
    raw_chords, raw_stride = acoustic_chords(chord_posterior, 512 / 22050, duration, candidates)
    cadences = cadence_evidence(bars, chord_posterior, 512 / 22050, candidates)
    keys = estimate_keys(bars, melody, .02, backing, 512 / 22050, cadences)
    onset = librosa.onset.onset_strength(y=music, sr=22050, hop_length=512)[:, None]
    for bar, key in zip(bars, keys):
        bar['key'] = key
        bar_edges = edges[(edges >= bar['start']) & (edges <= bar['end'])]
        subdivisions = np.sort(np.r_[bar_edges, (bar_edges[:-1] + bar_edges[1:]) / 2])
        pattern = np.array([interval_mean(onset, 512 / 22050, a, b)[0] for a, b in zip(subdivisions, subdivisions[1:])])
        bar['pattern'] = (pattern / max(float(pattern.max()), 1e-9)).round(4).tolist()
    path, posterior = decode_beats(scores, 512 / 22050, edges, bars, candidates)
    segments = chord_segments(path, posterior, edges, candidates)
    structure = {'version': 1, 'beats': edges.tolist(), 'raw_beats': raw_beats.tolist(),
                 'raw_chords': raw_chords, 'decoded_chords': segments, 'pitch_trace': trace,
                 'evidence': inference_evidence(root, device, chord_device, raw_stride, pitch_stride, bool(vocal_audio)),
                 'bars': bars, 'meter_sections': meter_sections,
                 'melody_source': 'vocals' if vocal_audio else 'unavailable', 'melody_coverage': coverage,
                 'method': 'BeatThis-final0+BeatDBN+CREPE-full+ChordFormer+key-profile+beat-viterbi-v2'}
    target.write_text(json.dumps({'segments': segments, 'structure': structure}, allow_nan=False), encoding='utf-8')
    print(json.dumps({'device': device, 'segments': len(segments), 'bars': len(bars), 'melody_coverage': coverage}))


if __name__ == '__main__':
    main()
